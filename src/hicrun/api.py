"""measure(), compare(), query(): the three calls. Composition is plain Python in the caller's script or in a verified
query; there is no plan and no compile step.

Inputs of a measure are bound explicitly by the caller:
  map        built from the dataset and `resolution` for each sample (the registry's file; its layer must exist);
  any other  a MeasureResult of a per-sample measure (each sample gets its own table), a MeasureResult of a group
             measure (its one table, for every sample), a path (for every sample), or {sample: path}.
Parameters: the measure's YAML default unless the caller sets one; an unknown name or a value outside `choices` is
refused with the list of what is allowed. Every value and whether it was a default goes into the ledger and the card."""
import hashlib
import json
import math
import os
import time
from pathlib import Path

from hicrun import catalog, compare_page, comparison, config, design as study_design, fetch, ledger, maps
from hicrun import measure_findings, measure_inputs, measure_page, outputs, problems as gates, queries, readings
from hicrun import result_values as rv, run, runlog, schedule
from hicrun.artifacts import write_tsv
from hicrun.asset_rules import rule as asset_rule
from hicrun.call_result import CompareResult, MeasureResult, QueryResult, summary_rows
from hicrun.data import Sample, dataset as load_dataset
from hicrun.definitions import InputRules, MeasureError
from hicrun.reading_rows import id_columns
from hicrun.run import PlanOnly, clause_matches, run_job, run_many

# Existing asset scripts import these helpers from hicrun.api.
input_form = measure_inputs.input_form
_input_tables = measure_inputs.input_tables
_page_findings = queries._page_findings
EFFECT_KINDS = comparison.EFFECT_KINDS


def measure(name, ds=None, samples=None, cores_per_job=None, label=None, units='registry', depth_draws=None, _draw=None,
            cores=None, **given):
    """Run a measure (_measure says how its arguments bind). `cores`: the cores its jobs may use together (as
    `cores=<n>` on the command line; config.call_cores)."""
    with config.call_cores(cores), schedule.use():
        return _logged('measure', name, label,
                       lambda: _measure(name, ds, samples, cores_per_job, label, units, depth_draws, _draw, **given),
                       lambda stop: {'dataset': getattr(ds, 'name', ds),
                                     'samples': [getattr(s, 'name', s) for s in samples] if samples is not None else None,
                                     'units': units, 'depth_draws': depth_draws, 'cores_per_job': cores_per_job,
                                     'given': given})


def compare(values, ds, value=None, reference=None, conditions=None, strata='auto', effect_kind='difference',
            samples=None, label=None, units='registry', within=None, level=None, pair_by=None, weight=None, where=None):
    def run_():
        out = comparison.evaluate(run_job, values, ds, value, reference, conditions, strata, effect_kind,
                                  samples, label, units, within, level, pair_by=pair_by, weight=weight, where=where)
        out.measured = values if isinstance(values, MeasureResult) else None
        return out
    return _logged('compare', value or 'value', label, run_,
                   lambda stop: {'values': str(getattr(values, 'name', None) or values)[:300],
                                 'dataset': getattr(ds, 'name', ds), 'value': value, 'reference': reference,
                                 'conditions': conditions, 'strata': strata, 'effect_kind': effect_kind, 'units': units,
                                 'within': within, 'level': level, 'pair_by': pair_by, 'weight': weight,
                                 **({'where': where} if where else {})},
                   logged_name=lambda out: out.design.get('value') or value or 'value')


compare.__doc__ = comparison.evaluate.__doc__


def query(name, ds, cores=None, **params):
    """Run a verified query: a sourced, tested composition of measures and comparisons for one question type. The
    agent's own call appends its entry to the run log when it ends and prints the query's page (RESULT.md: its gates,
    choices, readings and forks). The measures and comparisons inside it write no entry of their own. `cores`: the
    cores its jobs may use together (as `cores=<n>` on the command line; config.call_cores)."""
    with config.call_cores(cores), schedule.use():
        return _logged('query', name, None, lambda: queries.evaluate(name, ds, **params),
                       lambda stop: {'dataset': getattr(ds, 'name', ds), 'given': params,
                                     'resolved': getattr(stop, 'resolved', None)})


def _logged(kind, name, label, run, plan_call, logged_name=None):
    """Run one call (`run`). The agent's own call (not one inside a query or inside another call) adds its line to the
    run log and prints its result file when it ends (`logged_name(result)` names it there, else `name`), writes its
    plan record (`plan_call(stop)`: how it was called) when it stops at the plan, and its failure when it fails."""
    with runlog.call(kind, name, label) as top:
        try:
            out = run()
        except PlanOnly as stop:
            if top:
                runlog.planned(kind, name, stop, label=label, call=plan_call(stop))
            raise
        except Exception as exc:
            if top:
                runlog.failed(kind, name, exc, label=label)
            raise
        if top and isinstance(out, (MeasureResult, CompareResult, QueryResult)):
            more = {'forks': out.forks, 'readings': out.records if isinstance(out, MeasureResult) else out.readings}
            if isinstance(out, CompareResult):
                more['strata'] = compare_page.strata_lines(out)
            call_name = logged_name(out) if logged_name else name
            sources = outputs.sources(out)
            out.entry = runlog.write(kind, call_name, out.status, out.result_path, label=label,
                                     sources=[s.reference() for s in sources if s.ledger_id],
                                     problems=out.gates, choices=out.choices, **more)
            out.text = outputs.publish(kind, call_name, out, sources)
            runlog.show(out.text)
        return out


# ------------------------------------------------------------------------------------------------------------- depth


def _redone(value):
    """Whether an input is redone on the drawn maps of an equal-depth branch: a result computed from maps, unless its
    measure says it is used as it is (`equal_depth_branch: as_given`: a fixed set, made once and read at the depth it
    was made at); a dict, when one of its values is."""
    if isinstance(value, dict) and not isinstance(value, MeasureResult):
        return any(_redone(v) for v in value.values())
    return (isinstance(value, MeasureResult) and bool(value.depth) and bool(value.call)
            and value.record.get('equal_depth_branch') != 'as_given')


def _given_lists(record, inputs_given, ds):
    """{input: (samples, the library call that makes the same calls at equal depth or None, whether this measure reads
    that call's result at both depths)} of the inputs given as files named after registered samples ({sample: file}:
    a caller's lists, each made on that sample's own map, read as they are), when the measure's readings follow depth
    (it declares equal depth primary): the lists whose maps' depth the call reads and sets beside each other."""
    if ds is None or not readings.primary_at_equal_depth(record):
        return {}
    from hicrun.register import feature_kind
    samples = {s.name: s for s in ds.samples()}
    both = bool((record.get('depth_sensitive') or {}).get('draws'))
    out = {}
    for key, value in inputs_given.items():
        if not isinstance(value, dict) or isinstance(value, MeasureResult):
            continue
        names = [k for k, v in value.items() if k in samples and isinstance(v, (str, Path))]
        if len(names) < 2:
            continue
        # a registered list says which caller made it (its role); another list, what makes this input when not given
        roles = {next((r for r, rec in ds.features(samples[n]).items()
                       if os.path.realpath(rec['path']) == os.path.realpath(str(value[n]))), None) for n in names}
        agains = {feature_kind(r)[1] for r in roles if r is not None}
        again = agains.pop() if None not in roles and len(agains) == 1 else \
            ((record.get('made_by') or {}).get(key) or {}).get('measure')
        out[key] = (names, again, both and again is not None)
    return out


def _again(name, ds, call, **kw):
    """`name` run on the samples, cores and units of `call` (a result's call record) at full depth, keywords over the
    call's label: an input made again (_redo_inputs, _remade, _beside_at) or made (_made)."""
    return measure(name, ds, **{'samples': call.get('samples'), 'cores_per_job': call.get('cores_per_job'),
                                'label': call.get('label'), 'units': call.get('units', 'registry'), 'depth_draws': 0,
                                **kw})


def _beside_input(record, ds, samples, call, params, inputs):
    """Read a per-sample summary on a second input at full depth. Queries compose their own steps.

    The definition pairs two input measures. A series can supply the group input from all the selected maps,
    without choosing a time point as the reference. A supplied group input can be read beside individual ones.
    """
    spec = record['beside_input']
    if not runlog.top_level() or not ds or len(samples) < 2:
        return
    key = spec['input']
    source = inputs.get(key)
    if not isinstance(source, MeasureResult) or not clause_matches(spec.get('when') or {}, params):
        return
    rule = spec['sources'].get(source.name)
    if not rule or not clause_matches(rule.get('when') or {}, source.params):
        return
    if rule.get('series'):
        time = (ds.record.get('series') or {}).get('time')
        if not time or len({s.record[time] for s in samples if s.record.get(time) is not None}) < 2:
            return
    elif len({s.condition for s in samples}) < 2:
        return
    # Keep the input's analysis settings, and read the same maps and layer as the outer call.
    making = {k: source.params[k] for k in spec['inherit'] if k in source.params}
    making.update({k: params[k] for k in spec['params']})
    inherited = source.call.get('given', {})
    if spec.get('inputs') and 'given_as' in source.call:
        # A folder or run number has no Python arguments. Recover shared files such as the orientation track.
        job = next(j for j in source.jobs.values() if not j.error)
        try:
            inherited = json.loads((job.folder / 'job.json').read_text())['inputs']
        except (OSError, ValueError, KeyError) as exc:
            raise MeasureError(f'cannot recover inputs of {source.name} from {job.folder}') from exc
    for k in spec.get('inputs') or []:
        if k in inherited:
            making[k] = inherited[k]
    selected = {**call, 'samples': samples}
    other = _again(rule['measure'], ds, selected, label=None, **making)
    if other.errors:
        raise MeasureError(f'{key} beside the supplied input: {other.errors[0]} ({other.folder})')
    branch = _again(record['name'], ds, selected, **{**call['given'], key: other})
    if branch.errors:
        raise MeasureError(f'{record["name"]} on {other.name}: {branch.errors[0]} ({branch.folder})')
    return rule, branch, other


def _redo_inputs(value, draw):
    """An input redone on the drawn maps when it was computed from maps (_redone); anything else as given."""
    if _redone(value) and isinstance(value, MeasureResult):
        memo = draw.setdefault('_memo', {})
        if id(value) not in memo:
            call = value.call
            memo[id(value)] = _again(value.name, value.dataset, call, _draw=draw,
                                     label=f'{call.get("label") or "x"}-equal-depth-s{draw["seed"]}',
                                     **{k: _redo_inputs(v, draw) for k, v in call.get('given', {}).items()})
        return memo[id(value)]
    if isinstance(value, dict) and any(isinstance(v, MeasureResult) for v in value.values()):
        return {k: _redo_inputs(v, draw) for k, v in value.items()}
    return value


def _inputs_at(record, params, inputs_given, given):
    """A measure owns the settings of its inputs it declares in `inputs_at:` ({input: {input_param: own_param}}, or
    {input_param: {param: own_param}}): a given result made at another setting is made again at the measure's own, as
    the same job of the same measure (so reused when it was run before and shared with other callers). The values are
    compared as given: an input recipe that reads a value on its own grid (a window on the bin grid) does so itself.
    Updates inputs_given and given (so the equal-depth branch redoes the remade input); returns the card lines. An
    entry with `beside: <own_param>` also makes the input at that parameter's value, handed to the recipe as
    `<input>_beside` and read beside the main one;
    the parameter at 0, or at the main value, makes none; an `<input>_beside` given (by the caller, or redone on the
    drawn maps of an equal-depth branch) is kept."""
    lines = []
    for key, spec in (record.get('inputs_at') or {}).items():
        value = inputs_given.get(key)
        if not isinstance(value, MeasureResult) or not value.call:
            continue          # tables given as paths: the recipe checks them
        lines += _remade(key, spec, value, params, inputs_given, given)
        lines += _beside_at(key, spec, params, inputs_given, given)
    return lines


def _remade(key, spec, value, params, inputs_given, given):
    """The input made again at the measure's own settings (see _inputs_at)."""
    lines = []
    want, said = {}, []
    for theirs, own in spec.items():
        own_name = own if isinstance(own, str) else own['param']
        target = params[own_name]
        if str(value.params.get(theirs)) != str(target):
            want[theirs] = target
            said.append((theirs, own_name, target, value.params.get(theirs)))
    if not want:
        return lines
    remade = _again(value.name, value.dataset, value.call, **{**value.call.get('given', {}), **want})
    inputs_given[key] = given[key] = remade
    for theirs, own_name, target, old in said:
        unit = rv.size if 'window' in theirs or theirs.endswith('_bp') else str
        lines.append(f'{key} ({value.name}) made again at {theirs}={unit(target)} (given: {unit(old)}); '
                     f'pass {own_name}={old!r} to compare at the given {theirs}'
                     + (f'; {len(remade.errors)} of its jobs failed' if remade.errors else ''))
    return lines


def _beside_at(key, spec, params, inputs_given, given):
    """The input made at a second setting (`beside:` in an inputs_at entry), as `<key>_beside` (see _inputs_at)."""
    lines, side_key = [], f'{key}_beside'
    value = inputs_given.get(key)
    if side_key in inputs_given or not isinstance(value, MeasureResult) or not value.call:
        return lines
    for theirs, own in spec.items():
        if not isinstance(own, dict) or not own.get('beside'):
            continue
        alt = params.get(own['beside'])
        if alt in (None, '', 0, '0'):
            continue
        main_value = value.params.get(theirs)
        if str(alt) == str(main_value):
            continue
        side = _again(value.name, value.dataset, value.call, **{**value.call.get('given', {}), theirs: alt})
        inputs_given[side_key] = given[side_key] = side
        unit = rv.size if 'window' in theirs or theirs.endswith('_bp') else str
        lines.append(f'{side_key} ({value.name}) made at {theirs}={unit(alt)} beside the {unit(main_value)} input and '
                     f'read beside it; pass {own["beside"]}=0 to skip it'
                     + (f'; {len(side.errors)} of its jobs failed' if side.errors else ''))
        break
    return lines


def _layer_samples(ds, call):
    return ([ds.sample(n) for n in call['samples']] if call['samples'] else
            [s for s in ds.samples() if maps.has_map(s)])


def _stored_layers(record, ds, call, params, key, spec_record=None):
    """Keep explicit layers. For missing defaults, select among the layers all samples store.
    A parameter with bounds delegates to its asset rule. Refuse an empty eligible range before running jobs."""
    entry = dict((record.get('parameters') or {}).get(key) or {})
    if not entry.get('layers') and spec_record is not None:
        entry = {**((spec_record.get('parameters') or {}).get(key) or {}), **entry}
    default = entry.get('default')
    if ds is None or key in call['given'] or params.get(key) != default or not isinstance(default, list):
        return ''
    chosen = _layer_samples(ds, call)
    stored = [set(s.resolutions()) for s in chosen if s.resolutions()]
    if not stored:
        return ''
    shared = set.intersection(*stored)
    if all(int(v) in shared for v in default):
        return ''
    bounds = entry.get('layers')
    if bounds:
        lo, hi = int(bounds['min']), int(bounds['max'])
        eligible = sorted(r for r in shared if lo <= r <= hi)
        if not eligible:
            have = '; '.join(f'{s.name}: {sorted(s.resolutions())}' for s in chosen if s.resolutions())
            raise MeasureError(
                f'{record["name"]}: no shared layer in {rv.size(lo)}-{rv.size(hi)} for default {key} {default} '
                f'(shared layers {sorted(shared)}; {have}); give {key}= on maps with an eligible layer, or see '
                f'hic describe {record["name"]} --detail for alternatives')
        selector = asset_rule(bounds.get('select', 'nearest_log'))
        kept = selector.select(default, eligible)
        if not kept or not set(kept) <= set(eligible):
            raise MeasureError(f'{record["name"]}: {key} selection {kept} must use available layers {eligible}')
    else:
        kept = [v for v in default if int(v) in shared]
        if not kept:
            return ''
    if kept == default:
        return ''
    params[key] = kept
    missing = ', '.join(str(v) for v in default if int(v) not in shared)
    if not bounds or (len(kept) == 1 and kept[0] in default):
        how = (f'so this is made at {", ".join(map(str, kept))} bp alone, without what the other layer adds '
               f'({key} on hic describe {record["name"]} --detail); give {key}= to choose')
    else:
        how = (f'so this is made at {", ".join(map(str, kept))} bp ({selector.description} in '
               f'{rv.size(int(bounds["min"]))}-{rv.size(int(bounds["max"]))} to {default}; '
               f'{key} on hic describe {record["name"]} --detail); give {key}= to choose')
    if bounds:
        usual = ' + '.join(rv.size(v) for v in default)
        how += f'. These are not the {usual} calls'
    return f'{key} {default} -> {kept}: {missing} bp is not a layer every map stores (shared layers {sorted(shared)}), {how}'


def _calling_layer(record, ds, call, params, target, layers):
    """With just one layer there is no child job. The parent must read that layer itself."""
    chosen = params[layers][0]
    try:
        layer = int(chosen)
    except (ValueError, TypeError):
        raise MeasureError(f'{record["name"]}: give {layers} as a list of bin sizes in bp') from None
    asked = params[target]
    if target in call['given']:
        actual = asked
        if asked in ('finest', 'coarsest', 'nearest'):
            actual, _, _ = maps.shared_layer(record, _layer_samples(ds, call), asked)
        if actual != layer:
            raise MeasureError(f'{record["name"]}: {target}={asked!r} conflicts with {layers}={params[layers]}. '
                               f'The single calling layer is {layer} bp. Omit {target} or set {target}={layer}.')
    params[target] = layer
    change = f'{asked} ->' if asked != layer else '='
    return f'{target} {change} {layer} bp (single calling layer of {layers})'


def _made(name, record, ds, call, params, changed, inputs_given, draw=None):
    """(card lines, notes) of the inputs a measure makes itself when they are not given (`made_by: {input: {measure,
    params}}`: that measure on the call's samples with these parameters (`all`: every one the call was given), at full
    depth or on this call's drawn maps, so its jobs are reused by every call that makes the same input; reference_loops:
    each condition's pooled loop_calls). `when`: only under these parameters. `each: {param: list param}`: one call per
    value of the list, the input a dict {value: result} read by the job of the same label (loop_calls: dots at each of
    dots_resolutions), none with one value. Given, the input is read as it is: those parameters are not read, and
    changing one is refused."""
    lines, notes = [], []
    for key, spec in (record.get('made_by') or {}).items():
        names = list(call['given']) if spec.get('params') == 'all' else spec.get('params') or []
        (target, over), = (spec.get('each') or {None: None}).items()
        if ds is not None and key not in inputs_given and clause_matches(spec.get('when') or {}, params):
            # a list of layers at its default, one made input a layer (here, or in the measure that makes the input):
            # the layers every map stores (or nearest in `layers: {min, max}` when a default layer is absent)
            inner_record = None if over else catalog.get(spec['measure'])[1]
            inner = [] if over else [m for m in (inner_record.get('made_by') or {}).values()
                                     if clause_matches(m.get('when') or {}, params)]
            pairs = ([(target, over)] if over else
                     [(t, o) for m in inner for t, o in (m.get('each') or {}).items() if o in names])
            for tgt, layers in pairs:
                said = _stored_layers(record, ds, call, params, layers, spec_record=inner_record)
                if said:
                    lines.append(said)
                if not tgt or tgt not in params or not isinstance(params.get(layers), (list, tuple)) or not params[layers]:
                    continue
                if len(params[layers]) == 1:
                    lines.append(_calling_layer(record, ds, call, params, tgt, layers))
                elif said and tgt not in call['given'] and params[tgt] in ('finest', 'coarsest', 'nearest'):
                    aligned = min(int(v) for v in params[layers])
                    asked = params[tgt]
                    params[tgt] = aligned
                    lines.append(f'{tgt} {asked} -> {aligned} bp (finest layer of {layers} {params[layers]}); '
                                 f'give {tgt}= to read another layer')
        if not clause_matches(spec.get('when') or {}, params) or (over and len(params[over]) < 2):
            continue
        if key in inputs_given:
            if spec.get('params') == 'all':
                continue
            stray = [n for n in names if n in changed and n in call['given']]   # not a laboratory default
            if stray:
                raise MeasureError(f'{name}: {", ".join(stray)} make {key} ({spec["measure"]}), and {key}= is given, so '
                                   f'they are not read: leave them out to read the given {key}, or leave {key}= out to '
                                   f'make it with them')
            params['_not_read'] = params.get('_not_read', []) + names     # no Choices line for them
            continue
        kw = {n: call['given'][n] if spec.get('params') == 'all' else params[n] for n in names}
        try:
            # each (another layer of the same map) is made on the parent's maps, drawn ones included; any other made
            # input (reference_loops' set) is made once at full depth and read on the drawn maps: one set at both depths
            made = ({str(v): _again(spec['measure'], ds, call, label=None, _draw=draw, **{**kw, target: v, over: [v]})
                     for v in params[over]} if over else
                    {None: _again(spec['measure'], ds, call, label=None, **kw)})
        except (MeasureError, ValueError) as e:
            raise MeasureError(f'{name}: {key} made by {spec["measure"]} failed: {e}'
                               + (f'; give {over}= values every map has' if over else '')) from e
        for at, m in made.items():
            setting = ', '.join(([] if spec.get('params') == 'all' else
                                 [f'{n}={m.params.get(n, params[n])}' for n in names]) + ([f'{target}={at}'] if over else []))
            if m.errors:
                raise MeasureError(f'{name}: {key} made by {spec["measure"]} ({setting}) failed: '
                                   f'{m.errors[0].splitlines()[0]} (result {m.folder})')
            lines.append(f'{key} made by {spec["measure"]} ({setting}; {len(m.jobs)} jobs: {", ".join(m.jobs)}); '
                         f'result {m.folder}')
            notes += [f'{spec["measure"]} {j.label}: {n}' for j in m.jobs.values() for n in j.notes]
        inputs_given[key] = made if over else made[None]
    return lines, notes


def _pooled_jobs(name, record, params, sample_objs, uris, cores, inputs_given, input_names, rules,
                 references, image, job_extra, ds, bound_desc, sample_job):
    """(jobs, labels) of a measure that pools its samples per condition (`pooled_by: <param>`; loop_calls pool full_depth
    or equal_depth): one job per condition, labelled by it, reading its samples' maps as `maps`. With equal_depth the
    conditions deeper than the shallowest carry draw_cis, the shallowest's cis contacts (map_depth, every chromosome
    of the map), so the shallowest's job is its full_depth job and each key holds the depth drawn to. A condition of
    one map not drawn is that sample's own job (`sample_job`, its parameter none: the cache of a per-sample call, the
    sample's own .hic where read), labelled by the sample."""
    # only an input made by condition (made_by each: named files, one per label) is bound per condition
    stray = [k for k in inputs_given if not ((record.get('made_by') or {}).get(k) or {}).get('each')]
    if stray:
        raise MeasureError(f'{name}: {record["pooled_by"]}={params[record["pooled_by"]]} reads each condition\'s maps only; '
                           f'{", ".join(stray)} is read per sample: give {record["pooled_by"]}=\'none\' with it')
    conditions = {}
    for s in sample_objs:
        conditions.setdefault(str(s.condition), []).append(s)
    cis = {}
    if params[record['pooled_by']] == 'equal_depth' and len(conditions) > 1:
        depth, _ = maps.depths(sample_objs, run_many(
            [maps.depth_job(s, uris[s.name], params.get('resolution'), True, None) for s in sample_objs],
            cores_per_job=cores))
        missing = [s.name for s in sample_objs if s.name not in depth]
        if missing:
            raise MeasureError(f'{name}: pool equal_depth: no cis contacts for {", ".join(missing)} (map_depth failed)')
        cis = {c: sum(float(depth[s.name]['cis_contacts']) for s in members) for c, members in conditions.items()}
    target = int(min(cis.values())) if cis else None
    own = {k: v for k, v in params.items() if not k.startswith('_') and k != record['pooled_by']}
    jobs, labels = [], []
    for c, members in conditions.items():
        if len(members) == 1 and not (cis and cis[c] > target):
            jobs.append(sample_job(members[0], {**params, record['pooled_by']: 'none'}))
            labels.append(members[0].name)
            continue
        job_inputs = {'maps': [{'label': s.name, 'path': uris[s.name], 'group': c} for s in members],
                      **{k: measure_inputs.bind_named(record, k, v, c)[0] for k, v in inputs_given.items()}}    # made per layer
        measure_inputs.content_and_given(name, record, job_inputs, input_names - {'map'}, rules)
        jobs.append(dict(measure=name, label=c, recipe_name=record['recipe'], inputs=job_inputs,
                         params={**own, **({'draw_cis': target} if cis and cis[c] > target else {})},
                         references=references, image_name=image, **job_extra,
                         context={'dataset': ds.name if ds else None, 'condition': c}))
        labels.append(c)
    bound_desc['maps'] = (f'{len(sample_objs)} maps pooled per condition ({params[record["pooled_by"]]}): '
                          + '; '.join(f'{c}: {", ".join(s.name for s in m)}' + (' (its own job)' if len(m) == 1 and
                                      not (cis and cis[c] > target) else '') for c, m in conditions.items()))
    return jobs, labels


def _minutes(x):
    return f'{x:.2g}' if x < 10 else f'{x:.0f}'


def _job_times(name, record, resolution):
    """(median, low, high, what they are, measured in this work folder) of the minutes a job of `name` at `resolution` takes: from the jobs of it at
    this resolution already run in this work folder, else from its cost (minutes_per_sample_100kb: the median minutes
    of a job at 100 kb in earlier runs, minutes_range_100kb: their 10th to 90th percentile; a job at another
    resolution scales by sqrt(100 kb / resolution), which put 83 % of 13,559 recorded jobs within 2x). None: no
    measured time."""
    import math
    import statistics
    res = resolution if isinstance(resolution, int) and not isinstance(resolution, bool) and resolution > 0 else None
    layer = f' at {res // 1000} kb' if res and res % 1000 == 0 else (f' at {res} bp' if res else '')
    here = [r['seconds'] / 60 for r in ledger.read('job') if r.get('measure') == name and not r.get('reused')
            and r.get('seconds') and (r.get('params') or {}).get('resolution') == resolution]
    if here:
        return (statistics.median(here), min(here), max(here),
                f'its {len(here)} job(s){layer} in this work folder took {{}} each', True)
    cost = (record or {}).get('cost') or {}
    if cost.get('minutes_range_100kb') and cost.get('minutes_per_sample_100kb') is not None:
        scale = math.sqrt(1e5 / res) if res else 1.0
        lo, hi = (float(x) * scale for x in cost['minutes_range_100kb'])
        return (float(cost['minutes_per_sample_100kb']) * scale, lo, hi,
                f'earlier jobs of it{layer} took {{}} each (10th to 90th percentile of earlier runs)', False)
    return None


def _start_text(name, record, params, jobs, cores, draws=0, n_maps=0):
    """What the starting line says about a measure's jobs: how many run, on how many cores at a time, in how many
    rounds, and how long a job takes (_job_times). An expected end is given only from the jobs of this measure at this
    resolution already run in this work folder, when they lie within 2x of their median (the range spans at most 4x)
    and nothing else follows the jobs: set against the calls of 12-06 and 12-05 such a number was within 2x of the
    call's time for 84 % of 494 calls, one from the cost alone for 57 % of 92 (a job's time differs with its
    parameters), so from the cost the line gives the measured range only. With `draws` equal-depth draws to follow
    (each draws the `n_maps` maps and redoes the measure on them; they made most of the long calls of 12-06) no end
    either: the times of the jobs and of a map draw. None when every job is reused (a call run again: its draws are
    reused too)."""
    import math
    todo = run.would_run(jobs, cores_per_job=cores)
    if not todo:
        return None
    total = config.cores()
    per = max(1, min(int(cores or 1), total))
    at_once = min(max(1, total // per), len(todo))
    rounds = math.ceil(len(todo) / at_once)
    head = (f'{len(todo)} of {len(jobs)} job(s) to run ({len(jobs) - len(todo)} already computed), {per} core(s) a job, '
            f'{at_once} at a time on {config.cores_text(total, runlog.once("cores"))} ({rounds} round(s)); ')
    tail = '. Its run log line comes when the call ends.'
    own = _job_times(name, record, params.get('resolution'))
    spread = own[3].format(f'{_minutes(own[1])} to {_minutes(own[2])} min') if own else 'no measured time for its jobs'
    if draws:
        drawn = _job_times('map_draw', catalog.get('map_draw')[1], params.get('resolution'))
        return (head + f'no expected end for the whole call: {spread}; then, where the maps differ in depth, {draws} '
                f'equal-depth draw(s), each drawing the {n_maps} maps (map_draw, reused when done: ' +
                (drawn[3].format(f'{_minutes(drawn[1])} to {_minutes(drawn[2])} min') if drawn else 'no measured time')
                + ') and redoing the measure and its inputs on them' + tail)
    if not own or not own[4] or own[2] > 4 * max(own[1], 1e-9):
        return head + f'no expected end: {spread}' + tail
    minutes = rounds * own[0]
    end = time.strftime('%H:%M', time.gmtime(time.time() + 60 * minutes))
    return head + (f'about {_minutes(minutes)} min, ending about {end} UTC (about {_minutes(own[0])} min a job; '
                   f'{spread})') + tail


def _measure(name, ds=None, samples=None, cores_per_job=None, label=None, units='registry', depth_draws=None,
             _draw=None, **given):
    """Run a measure. Per-sample measures run one job per sample in parallel; group measures run one job.
    `samples`: names, Sample objects, or None (every sample of the dataset with a map). Inputs other than the map are
    keyword arguments named as in the measure's `inputs:` (see describe(name)).
    `units`: what one independent unit is for the measures that test or average over units ('registry' default: the
    registered unit field, else each library; 'pooled', 'samples' or a registry field, as in compare).
    `depth_draws`: equal-depth draws for a measure that reads maps (directly or through its inputs): every compared map
    is drawn per chromosome (cis) to the lowest cis contacts among them, rebalanced, and the measure redone; the
    results come beside the full-depth ones (<column>_equal_depth; a row or column left empty is named on the card).
    Default: the measure's `depth_sensitive.draws` (0 when it has none)."""
    kind, record = catalog.get(name)
    if kind != 'measure':
        raise MeasureError(f'{name} is a verified query: use query({name!r}, ...)' if kind == 'query' else
                           f'{name} is a method note: hic describe {name}')
    if isinstance(ds, str):
        ds = load_dataset(ds)
    call = {'samples': [s.name if isinstance(s, Sample) else s for s in samples] if samples is not None else None,
            'given': dict(given), 'label': label, 'units': units, 'cores_per_job': cores_per_job}
    input_names = set((record.get('inputs') or {}).keys())
    rules = InputRules(record)
    for key in rules.optional.intersection(given):
        if given[key] is None:
            del given[key], call['given'][key]
    inputs_given = {k: given.pop(k) for k in list(given) if k in input_names and k != 'map'}
    if record.get('registered_inputs'):
        record = measure_inputs.registered_inputs(record, ds, inputs_given, call['given'])
    if record.get('maps_with') and record['maps_with'] not in inputs_given:
        # an optional maps input read only beside another input (object_change reads maps with objects=)
        input_names -= {'maps'}
    if 'map' in given and input_names & {'map', 'maps'}:
        # the map is no keyword: hicrun binds each sample's registered map (converted, drawn) to its job
        raise MeasureError(
            f'{name}: map is not given by keyword: each job reads the contact map of a sample, so give the maps as '
            'samples=[...] (each sample\'s registered mcool, cool or .hic at resolution=; hicrun converts a .hic and '
            'draws equal-depth maps itself). A map file that is not registered is read as the map of a sample whose '
            "files name it: dataclasses.replace(s, record={**s.record, 'files': {'cool': {'path': <file>}}}) with "
            'resolution= its bin size')
    params, changed = catalog.resolve_params(record, given)
    said = gates.refused(record, params)
    if said:
        raise MeasureError(f'{name}: {said}')
    for key, when in (record.get('inputs_when') or {}).items():
        # an input read only under some parameters (loop_calls: the .hic with caller hiccups): else neither bound
        # nor in the job key
        if not clause_matches(when, params):
            if key in inputs_given:
                raise MeasureError(f'{name}: {key}= is read only with {when}; leave it out or set ' +
                                   ', '.join(f'{k}={v!r}' for k, v in when.items()))
            input_names.discard(key)
    for key, value in inputs_given.items():
        inputs_given[key] = ({k: measure_inputs.called(name, record, key, v) for k, v in value.items()} if isinstance(value, dict) else
                             [measure_inputs.called(name, record, key, v) for v in value] if isinstance(value, list) else
                             measure_inputs.called(name, record, key, value))
    remade = _inputs_at(record, params, inputs_given, call['given'])
    made_lines, made_notes = _made(name, record, ds, call, params, changed, inputs_given, _draw)
    remade += made_lines
    cores = cores_per_job or int((record.get('cost') or {}).get('cores', 1))
    recipe = record['recipe']
    image = record.get('image', run.DEFAULT_IMAGE)
    per = record.get('per', 'sample')
    sample_objs = []
    if samples is None and ds is not None and (per == 'sample' or input_names & {'map', 'maps'}):
        # no samples given: every registered sample with a map (said on the card's Inputs line)
        sample_objs = [s for s in ds.samples() if maps.has_map(s)]
    elif samples is not None:
        sample_objs = [s if isinstance(s, Sample) else ds.sample(s) for s in samples]
    notes = list(made_notes)
    problems, run_choices, card, why = [], [], {}, {}    # structure of this call (hicrun.result), rendered twice
    picked = maps.prefer_normalization(name, record, params, sample_objs, input_names)
    if picked:
        notes.append(picked)
    reads_maps = bool(input_names & {'map', 'maps'})
    if reads_maps and params.get('resolution') in ('finest', 'coarsest', 'nearest'):
        params['resolution'], which, layers = maps.shared_layer(record, sample_objs, params['resolution'])
        params['_resolved'] = params.get('_resolved', []) + [
            f'resolution {which} -> {params["resolution"]} bp (shared layers {sorted(layers)}); give resolution= to '
            'read another layer']
    references, ref_notes = measure_inputs.references(ds, record, params.get('resolution'))
    notes += ref_notes
    nuclear = ds.nuclear_chromosomes() if ds is not None else None
    job_extra = {'nuclear_chromosomes': nuclear} if nuclear else {}
    contig_base = ds.contig_base() if ds is not None else None
    if contig_base:
        job_extra['contig_base'] = contig_base
    # how each sample's stored values are normalized (sample record, else the registration's defaults), when set
    map_norm = {s.name: s.map_normalization() for s in sample_objs if s.map_normalization()}
    jobs, labels = [], []
    bound_desc = {}
    uris = {}
    weight_scopes = {}
    if reads_maps and params.get('resolution') is None and 'resolution' in (record.get('parameters') or {}):
        raise MeasureError(f'{name}: give resolution= (the map layer it reads)')
    if reads_maps:
        maps.resolve_balancing(name, record, params, call['given'], sample_objs, _draw)
        convert = lambda hic, res, mode: measure('hic_to_cool', ds, samples=hic, resolution=int(res), normalization=mode)
        ready = maps.prepare(ds, name, record, params, call['given'], sample_objs, map_norm, job_extra, _draw, convert)
        uris, sample_objs = ready['uris'], ready['samples']
        weight_scopes = ready.get('weight_scopes', {})
        notes += ready['notes']
        problems += ready['problems']
        run_choices += ready['choices']
        if _draw is None:
            card['weights'] = ready['weights']
        if ready['forced']:
            # hicrun, not the default, chose it: the card and the ledger say so like any changed parameter
            key = ready['forced_param']
            changed[key] = {'default': record['parameters'][key].get('default'), 'value': ready['forced_value']}
            why[key] = ready['why_forced']
    # a measure that pools its samples per condition (`pooled_by: <param>` not none; loop_calls) runs one job per
    # condition and draws no equal-depth branch (pool equal_depth draws the conditions before pooling)
    pooled = per == 'sample' and params.get(record.get('pooled_by')) not in (None, 'none')
    spec = {} if pooled else record.get('depth_sensitive') or {}
    draws = 0 if pooled else int(depth_draws) if depth_draws is not None else int(spec.get('draws', 0) or 0)
    branch_ahead = False
    own_hic = ('hic' in input_names and 'hic' in rules.optional
               and any((s.record.get('files') or {}).get('hic') for s in sample_objs))
    if (own_hic and _draw is None and draws and len(sample_objs) >= 2
            and reads_maps and record.get('depth_line', True) is not False):
        # will an equal-depth branch run? It reads drawn maps only, so the full-depth reading must read the same maps
        # the same way: no .hic beside the cooler (the depth jobs are reused below)
        early = run_many([maps.depth_job(s, uris[s.name], params.get('resolution'), True, None) for s in sample_objs],
                         cores_per_job=cores)
        branch_ahead = maps.depths_differ(maps.depths(sample_objs, early)[0])
    if branch_ahead:
        notes.append(f'{name}: the equal-depth branch reads the drawn maps, so the full-depth reading reads the maps they '
                     "are drawn from, not the samples' own .hic (one route at both depths); depth_draws=0 reads the .hic")
    if _draw is None and ('map' if per == 'sample' else 'maps') in input_names:
        for s in sample_objs:
            notes += s.weight_notes(params['resolution'], params.get('weight', 'weight'))

    def sample_job(s, job_params):
        """One sample's job: its map (and its own .hic where read), the inputs given bound to it."""
        job_inputs = {}
        if 'map' in input_names:
            job_inputs['map'] = uris[s.name]
        if 'hic' in input_names:
            # the sample's own .hic, also when a cooler is registered beside it (it is the map record or not);
            # an equal-depth branch reads the drawn map instead (the .hic is the full-depth file)
            rec = (s.record.get('files') or {}).get('hic')
            if rec and _draw is None and not branch_ahead:
                job_inputs['hic'] = rec['path']
            elif 'hic' not in rules.optional:
                raise MeasureError(f'{name}: sample {s.name} has no .hic in the registry'
                                   + (' (an equal-depth branch reads drawn maps)' if _draw is not None else ''))
        for key, value in inputs_given.items():
            job_inputs[key], bound_desc[key] = (measure_inputs.bind_named(record, key, value, s.name) if key in rules.named else
                                                measure_inputs.bind(key, value, s.name, record))
        measure_inputs.content_and_given(name, record, job_inputs, input_names, rules)
        return dict(measure=name, label=s.name, recipe_name=recipe, inputs=job_inputs,
                    params={k: v for k, v in job_params.items() if not k.startswith('_')},
                    references=references, image_name=image, **job_extra,
                    **measure_inputs.provenance(record, inputs_given, s.name),
                    **({'map_normalization': map_norm[s.name]} if s.name in map_norm else {}),
                    context={'dataset': ds.name if ds else None, 'condition': s.condition})

    if pooled:
        jobs, labels = _pooled_jobs(name, record, params, sample_objs, uris, cores, inputs_given, input_names, rules,
                                    references, image, job_extra, ds, bound_desc, sample_job)
    elif per == 'sample':
        for s in sample_objs:
            jobs.append(sample_job(s, params))
            labels.append(s.name)
    else:
        job_inputs, bound_desc, groups = measure_inputs.group(
            record, params, ds, sample_objs, uris, units, inputs_given, input_names, rules, call)
        tag = label or 'group'
        jobs.append(dict(measure=name, label=tag, recipe_name=recipe, inputs=job_inputs,
                         params={k: v for k, v in params.items() if not k.startswith('_')}, references=references,
                         image_name=image, context={'dataset': ds.name if ds else None}, **job_extra,
                         **measure_inputs.provenance(record, inputs_given),
                         **({'input_groups': groups} if groups else {}),
                         # a group job carries it only when every sample it reads says the same
                         **({'map_normalization': next(iter(set(map_norm.values())))}
                            if sample_objs and len(map_norm) == len(sample_objs) and len(set(map_norm.values())) == 1
                            else {})))
        labels.append(tag)
    # Keep visual settings on the call and the ledger, outside the recipe and its computation key.
    visual = {k for k, entry in (record.get('parameters') or {}).items() if entry.get('render_only')}
    if visual:
        for job in jobs:
            job['context']['render'] = {k: job['params'].pop(k) for k in sorted(visual & job['params'].keys())}
    params['_inputs'] = bound_desc
    if remade:
        params['_resolved'] = params.get('_resolved', []) + remade
    unit_samples = []
    if ds is not None and 'unit' not in str(record.get('per', '')):
        unit_samples = sample_objs or [ds.sample(n) for n in params.get('_members', []) if n in {x.name for x in ds.samples()}]
        card['units'] = study_design.unit_line(unit_samples, units)
    # depth of every map this measure reads, run beside its own jobs (map_depth; reused within the work folder)
    depth_jobs = []
    if reads_maps and record.get('depth_line', True) is not False:
        depth_jobs = [maps.depth_job(s, uris[s.name], params.get('resolution'), True, _draw) for s in sample_objs]
    # equal-depth draws follow when this is no draw itself, two maps or more are compared and it reads maps or an
    # input it can redo (the branch below; it runs only where the maps differ in depth)
    redo = reads_maps or any(_redone(v) for v in call['given'].values())
    will_draw = draws if _draw is None and redo and len(sample_objs or []) >= 2 else 0
    per_job = cores
    cost = record.get('cost') or {}
    limit = cost.get('max_cores')
    # Cis-only ICE groups pixels by nproc. Only checked genome-wide pools keep the same reduction at other widths.
    if sample_objs and all(weight_scopes.get(s.name) == 'genome-wide' for s in sample_objs):
        limit = limit or cost.get('max_cores_genome_wide')
    if cores_per_job is None and limit and jobs and schedule.independently():
        # Share spare capacity across the measure's own recipes. An explicit per-job request takes priority.
        per_job = max(cores, min(int(limit), config.cores() // len(jobs)))
        for job in jobs:
            job['allocated_cores'] = per_job
    runlog.starting('measure', name, lambda: _start_text(name, record, params, jobs, per_job, will_draw,
                                                         len(sample_objs or [])), label=label)
    results_all = run_many(jobs + depth_jobs, cores_per_job=cores)
    results, depth_results = results_all[:len(jobs)], results_all[len(jobs):]
    depth, depth_notes = maps.depths(sample_objs if depth_jobs else [], depth_results)
    notes += depth_notes
    upstream = [v for value in inputs_given.values()
                for v in (value.values() if isinstance(value, dict) else value if isinstance(value, list) else [value])
                if isinstance(v, MeasureResult)]
    read_resolution = params.get('resolution')
    for value in upstream:
        if value.depth:
            for k, v in value.depth.items():
                depth.setdefault(k, v)
            read_resolution = read_resolution or value.params.get('resolution')
    # calls given as they are, one list a registered sample, to a measure that reads no map: each list was called on
    # its own sample's map, so the depth of those maps is read (map_depth, as hic samples --depth) for the depth problem
    given = _given_lists(record, inputs_given, ds) if _draw is None and not reads_maps else {}
    named = list(dict.fromkeys(n for names, _, _ in given.values() for n in names))
    if len(named) >= 2 and not all(n in depth for n in named):
        try:
            got = measure('map_depth', ds, samples=named)
        except MeasureError as exc:
            notes.append(f'the depth of the maps the given lists were called on was not read (map_depth: '
                         f'{str(exc).splitlines()[0]})')
        else:
            for n, job in got.jobs.items():
                row = maps.depth_rows(job)
                if row is not None:
                    depth.setdefault(n, row)
    beside = None
    if record.get('beside_input') and not any(r.error for r in results):
        started = time.monotonic()
        try:
            beside = _beside_input(record, ds, sample_objs, call, params, inputs_given)
        except MeasureError as exc:
            params.setdefault('_resolved', []).append(f'additional reading unavailable: {str(exc).splitlines()[0]}')
    if beside:
        rule, branch, other = beside
        if any(not job.reused for part in (other, branch) for job in part.jobs.values()):
            minutes = (time.monotonic() - started) / 60
            card['companion'] = (f'{rule["column"]} took {_minutes(minutes)} min this run '
                                 f'({other.name} and the second {name} together).')
        params.setdefault('_resolved', []).append(
            f'{rule["column"]} on {other.name} ({other.folder}), full depth: {branch.folder}')
        problems += gates.carried(other.problems, f'{other.name} made by this call')
        problems += gates.carried(branch.problems, f'{name} on {other.name}', branch.result_path)
        read = record['readings']
        companion = {'column': rule['column'], 'answers': rule['answers']}
        record = {**record, 'readings': {**read, 'main': {**read['main'], 'answers': rule['given_answers']},
                                        'also': [companion, *read.get('also', [])]}}
    # the result folder is named by everything that changes the numbers: inputs, parameters and references
    key = hashlib.sha256(json.dumps([j['inputs'] for j in jobs] + [params, {k: str(v) for k, v in references.items()},
                                                                   units, depth_draws] + ([nuclear] if nuclear else [])
                                                                   + ([map_norm] if map_norm else [])
                                                                   + ([{'contig_base': contig_base}] if contig_base else []),
                                    sort_keys=True, default=str).encode()).hexdigest()[:10]
    folder = config.work() / run.path_name(name) / f'{run.path_name(label) + "-" if label else ""}{key}'
    folder.mkdir(parents=True, exist_ok=True)
    result = MeasureResult(name, record, params, changed, dict(zip(labels, results)), folder, ds, per,
                           notes=sorted(set(notes)), errors=[r.error for r in results if r.error], call=call, depth=depth)
    order = [s.name for s in sample_objs] or params.get('_members', [])
    result.weights_line = card.get('weights') or ''
    scope = record.get('resolution_scope')
    if scope is None:
        if reads_maps:
            scope = 'per_bin'
        elif upstream and all(u.record.get('resolution_scope') == 'aggregate' for u in upstream if u.depth):
            scope = 'aggregate'
        else:
            scope = 'per_bin'
    if depth:
        card['depth'] = result.depth_line = maps.depth_line(depth, read_resolution, order, scope=scope)
        write_tsv(folder / 'depth.tsv', [{'sample': n, **{k: v for k, v in d.items() if k != 'chroms_table'}}
                                          for n, d in depth.items()])
    by_label = {s.name: s for s in (ds.samples() if ds else [])}
    rows = summary_rows(result, by_label)
    if beside:
        values = {r['sample']: r[read['main']['column']] for r in branch.values()}
        for row in rows:
            row[rule['column']] = values.get(row['sample'], '')
    maps.add_depth_columns(rows, depth)
    # equal-depth branch; a measure that reads no map and no input it could redo reads a fixed set: none
    redone_inputs = [k for k, v in call['given'].items() if _redone(v)]
    fixed = not reads_maps and not redone_inputs
    if _draw is None and depth and len(depth) >= 2:
        compared = [n for n in order if n in depth] or list(depth)
        differ = maps.depths_differ(depth, compared)
        if draws and differ and not fixed:
            targets, pairs = maps.draw_targets(depth, compared, by_label)
            if pairs:
                write_tsv(folder / 'depth_targets.tsv', pairs)
                totals = [r['pair_target_cis'] for r in pairs]
                run_choices.append({'param': 'depth_target', 'value': 'group', 'how': 'hicrun', 'default': None,
                                    'text': f'one target across conditions for a common reference '
                                            f'({rv.g(pairs[0]["group_target_cis"])} cis contacts, per-chromosome minima). '
                                            f'Independent pairs would target {rv.g(min(totals))} to {rv.g(max(totals))} '
                                            'cis contacts. For a separate comparison, rerun with --samples from '
                                            'depth_targets.tsv for that pair'})
            for seed in range(draws):
                draw = {'targets': targets, 'seed': seed}
                branch = measure(name, ds, samples=call['samples'], cores_per_job=cores_per_job,
                                 label=f'{label or "x"}-equal-depth-s{seed}', units=units, depth_draws=0, _draw=draw,
                                 **{k: _redo_inputs(v, draw) for k, v in call['given'].items()})
                result.equal_depth.append(branch)
            summary = record.get('summary') or {}
            cols, unpaired = maps.merge_equal(rows, [b.values() for b in result.equal_depth],
                                              summary.get('columns') or [], set(by_label),
                                              id_columns=id_columns(record, summary.get('table')))
            card['equal_columns'] = cols
            result.equal_gaps = maps.equal_gaps(rows, cols, unpaired)
            card['equal'] = maps.drawn_line(spec, draws, compared, targets, cols, result.equal_depth,
                                            result.equal_gaps)
            if redone_inputs:
                card['equal'] += (f' Recomputed on each draw: {", ".join(redone_inputs)}. Objects called again can '
                                  'differ in identity and count from the full-depth set. Use each draw’s own counts.')
        elif given and fixed:
            card['equal'] = ('Equal depth: not drawn: the given lists were called elsewhere, each on its own map at '
                             'that map\'s depth, and are read as they are.')
        elif spec and fixed:
            card['equal'] = ('Equal depth: not drawn: the given set was made once, so it is read at the depth the '
                             'given set was called at.')
        elif spec:
            card['equal'] = maps.undrawn_line(spec, differ)
    elif _draw is not None:
        card['equal'] = (f'Equal-depth reading: maps drawn per chromosome (cis) to the lowest cis contacts among '
                                 f'the compared maps (seed {_draw["seed"]}), rebalanced cis; trans dropped.')
    card['p'] = measure_page.p_line(record, (record.get('summary') or {}).get('columns') or [])
    ran = sorted({(r.extra['image'], r.extra['substitute_for']) for r in results if r.extra.get('substitute_for')})
    if ran:
        card['image'] = 'Image: ' + '; '.join(fetch.substitute_text(*pair) for pair in ran) + '.'
    result.card_lines = [card.get(k, '') for k in ('units', 'weights', 'depth', 'equal', 'p', 'image', 'companion')]
    write_tsv(result.values_path, rows)
    stored = any(r.extra.get('heavy_store') for r in results)
    write_tsv(folder / 'jobs.tsv', [{'label': r.label, 'folder': str(r.folder), 'seconds': r.seconds,
                                      'reused': r.reused, 'error': r.error.splitlines()[0] if r.error else '',
                                      **({'heavy_store': r.extra.get('heavy_store', '')} if stored else {}),
                                      **{f'table:{k}': v for k, v in r.tables.items()}} for r in results])
    measure_findings.collect(result, rows, problems, run_choices, why, inputs_given, unit_samples or sample_objs,
                             read_resolution, order, spec, draws, units, drawn=_draw is not None, fixed=fixed,
                             given=given, reads_maps=reads_maps)
    measure_page.write(result, rows, read_resolution, label)
    ledger.append(kind='measure', measure=name, folder=str(folder), params=params, changed=changed,
                  jobs=[r.ledger_id for r in results], errors=len(result.errors),
                  dataset=ds.name if ds else None, assembly=ds.assembly if ds else None,
                  samples={s.name: s.condition for s in sample_objs}, equal_depth=[str(b.folder) for b in result.equal_depth],
                  problems=[{k: p[k] for k in ('kind', 'object', 'n', 'of')} for p in result.problems])
    return result


measure.__doc__ = _measure.__doc__ + '''
    Every call writes its result file, RESULT.md in its folder (result.text; result.problems, .choices, .readings).
    The agent's own call (not one inside a query or inside another call) prints it whole on stdout when it ends and
    adds one line to the run log (<work>/RUNLOG.md), the index of the calls.'''
