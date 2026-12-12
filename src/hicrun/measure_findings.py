"""Collect a measure's gates and decisions, including evidence from earlier calls and job facts."""
import csv
from pathlib import Path

from hicrun import catalog, choices, config, design as study_design, ledger, maps, problems as gates
from hicrun import result_values as rv, runlog
from hicrun.call_result import MeasureResult
from hicrun.maps import EQUAL
from hicrun.readings import readings


def _method_flags(result):
    """{note: [(job label, text)]} from the jobs' facts `method_flags`: what a job found that changes how the note's
    reading is read in this call (for example an off-centre permutation null), in job order."""
    flags = {}
    for job in result.jobs.values():
        for note, items in ((getattr(job, 'facts', None) or {}).get('method_flags') or {}).items():
            for text in ([items] if isinstance(items, str) else items):
                flags.setdefault(note, []).append((job.label, text))
    return flags


def collect(result, rows, problems, run_choices, why, inputs_given, unit_samples, resolution, order, spec,
              draws, units, drawn=False, fixed=False, given=None, reads_maps=None):
    """Sets result.problems, result.choices and result.readings: what this call found, kept as structure where it is
    found (hicrun.result). Nothing here enters a job, a job key or the result folder's name. An equal-depth branch
    (`drawn`) reads maps already drawn to equal depth: it reports no depth problem of its own."""
    record, name, params = result.record, result.name, result.params
    if reads_maps is None:
        reads_maps = bool({'map', 'maps'} & set(record.get('inputs') or {}))
    problems = list(problems)
    jobs = list(result.jobs.values())
    if result.errors:
        firsts = list(dict.fromkeys(e.splitlines()[0] for e in result.errors))
        bad = [j.label for j in jobs if j.error]
        problems.append(gates.problem(
            'failed jobs', f'jobs of {name}', '; '.join(firsts) + '.',     # every failed job with its reason
            'these have no values in this call', "each job's log.txt (jobs.tsv) says why; the same call reuses "
            'the jobs that ended', n=len(bad), of=len(jobs), unit='jobs', items=bad, measure=name))
    finer, ratio = maps.depth_status(result.depth, resolution, order) if result.depth else ([], None)
    # the equal-depth branch's resolution: said in the same problem as full depth's, not carried as its own copy
    equal = next(((b.depth, maps.depth_status(b.depth, resolution, list(b.depth))[0]) for b in result.equal_depth
                  if not drawn and b.depth), None)
    equal = equal if equal and equal[1] else None
    upstream = [v for value in inputs_given.values()
                for v in (value.values() if isinstance(value, dict) else value if isinstance(value, list) else [value])
                if isinstance(v, MeasureResult)]
    # Rao et al. 2014 map resolution is a per-bin criterion for local features; aggregate readings (P(s), eigenvectors,
    # saddles, class/chromosome sums, multi-window pile-ups) pool many bins and are not gated by this per-bin cutoff.
    # Non-map measures carry their upstream input's resolution problem rather than fabricating one from depth alone.
    resolution_applies = (record.get('resolution_scope', 'per_bin') != 'aggregate'
                          and (reads_maps or any(p['kind'] == 'resolution' for u in upstream for p in u.problems)))
    if resolution_applies and (finer or equal):
        problems.append(maps.resolution_problem(result.depth, finer, resolution,
                                                result.dataset.name if result.dataset else '<dataset>', equal=equal))
    ratio_text = maps.ratio_text(ratio)
    # lists given as they are, each called on its own sample's map (_given_lists): the ratio of those maps
    given_ratios = {k: (v, maps.depth_status(result.depth, None, v[0])[1]) for k, v in (given or {}).items()}
    for key, ((lists, again, both), r) in given_ratios.items():
        if r and not drawn:
            problems.append(maps.given_calls_problem(name, key, lists, r, again, both))
    if drawn:
        pass
    elif result.equal_depth:
        run_choices.append({'param': 'depth_draws', 'value': draws, 'how': 'hicrun', 'default': None,
                            'text': f'equal depth: redone on maps drawn to the lowest cis contacts ({ratio_text}; '
                                    f'depth_draws={draws}); columns <name>_equal_depth in values.tsv'})
    elif ratio and spec and fixed:
        # a fixed set (a given table, or a set made once): nothing to redo on drawn maps; said, not a problem, unless
        # it is lists called each on its own map, whose problem is above
        if not any(r for _, r in given_ratios.values()):
            run_choices.append({'param': 'depth_draws', 'value': 0, 'how': 'hicrun', 'default': None,
                                'text': f'equal depth: not redone, read at the depth the given set was called at '
                                        f'({ratio_text}): the set was made once and nothing in this call reads a map'})
    elif ratio and spec and not draws and spec.get('why_off') \
            and not spec.get('draws'):
        # the measure says why depth leaves its expected value alone: the library decided, a choice and not a problem
        run_choices.append({'param': 'depth_draws', 'value': 0, 'how': 'default', 'default': 0,
                            'text': f'depth_draws = 0 (default): not redone at equal depth although the maps differ in '
                                    f'depth ({ratio_text}), because {spec["why_off"]}; depth_draws=1 redoes it',
                            'fact': spec['why_off'] if spec.get('reading') else f'maps differ in depth: {ratio_text}',
                            'decision': choices.first_sentence(f'not redone at equal depth because {spec["why_off"]}')})
    elif ratio and spec.get('check') and not draws:
        # a step of a query leaves this to the query, which reads the ratio between its conditions and knows whether
        # it already reads at equal depth (its own depth parameter carries the check); otherwise:
        # the library measured from which depth ratio this reading moves with depth (depth_sensitive `check`): at or
        # over it the data decide and the Choices line says so; under it, or where no job's facts are those the check
        # names (`facts`: compartment_strength on own-E1 corners only), the full-depth reading stands as it is
        check = spec['check']
        wanted = (check.get('facts') or {}).items()     # one job has to hold every fact the check names
        named = any(all(str((getattr(j, 'facts', None) or {}).get(k)) == str(v) for k, v in wanted) for j in jobs)
        step = (runlog._FRAME.get() or {}).get('step')
        choice = choices.depth_check_choice(check, ratio['value'], 'depth_draws', 0, 0, 1, of=name) \
            if named and not step else None
        if choice:
            run_choices.append(choice)
    elif ratio and spec and not spec.get('reading'):
        problems.append(gates.problem(
            'depth', name, f'The compared maps differ in depth ({ratio_text}) and the measure was not redone at equal '
            f'depth (depth_draws=0{"; " + spec["why_off"] if spec.get("why_off") else ""}).',
            'this measure follows depth, so part of a difference between the maps can come from depth',
            'depth_draws=1 redoes it on maps drawn to equal depth (the full-depth jobs are reused)',
            n=None, measure=name))
    if spec.get('reading') and not drawn and not result.equal_depth and not fixed:
        result.depth_range = maps.pileup_depth(result.depth, order)
    flags = _method_flags(result)
    for note, found in flags.items():
        texts = choices.same_text_merged([t for _, t in found])
        hit = list(dict.fromkeys(label for label, _ in found))
        problems.append(gates.problem(
            'validity', note, '; '.join(texts[:2]) + (f'; +{len(texts) - 2} other findings on the card' if len(texts) > 2
                                                      else '') + '.',
            _flag_means(note), _flag_action(note, rows),
            n=len(hit), of=len(jobs), unit='samples' if result.per == 'sample' else 'jobs', items=hit, measure=name))
    problems += study_design.measure_problems(record, name, unit_samples, units)
    per_condition = study_design.units_per_condition(unit_samples or [], units)   # also for a declared problem's `when`
    problems += study_design.one_unit_problems(per_condition)
    problems += gates.declared_problems(record, rows, params, ({c: len(u) for c, u in per_condition.items()},
                                                            {x.name: x.condition for x in unit_samples or []}))
    rule_choices = choices.rule_choices(record, params, result.call.get('given', {}), jobs)
    branch = result.equal_depth[0] if result.equal_depth and not drawn else None
    result.readings = readings(record, rows, jobs, equal=(branch.values(), list(branch.jobs.values()))
                                  if branch is not None else None, params=params, draws=len(result.equal_depth))
    for item in result.readings:
        if item.get('depth') == 'equal':          # where the equal-depth reading is written
            plain = not item['where'] and item['file'] == 'values.tsv'
            if item.get('projection') or (plain and not item.get('depth_draw')):
                item['file'] = f'values.tsv, {item["column"]}{EQUAL}'
            else:
                item['file'] = f'{item["file"]} of the equal-depth result {branch.result_path}'
    for branch in result.equal_depth:
        problems += gates.carried([p for p in branch.problems if p['kind'] != 'resolution'], 'the equal-depth branch')
    for key, value in inputs_given.items():
        if ((result.record.get('made_by') or {}).get(key) or {}).get('each'):
            continue        # the same measure on the same maps, layer by layer: this call reports its own problems
        ups = [value] if isinstance(value, MeasureResult) else \
              [v for v in value.values() if isinstance(v, MeasureResult)] if isinstance(value, dict) else []
        made = key in (result.record.get('made_by') or {}) and key not in (result.call.get('given') or {})
        for up in ups:
            # an input this call made itself (made_by): the agent has not seen its page, so its problems are said
            # here in full; a given input's point to the page it was read from
            problems += (gates.carried(up.problems, f'input {key} ({up.name}, made by this call)') if made else
                         gates.carried(up.problems, f'input {key} ({up.name})', up.result_path, up.entry))
    result.problems = gates.merge(runlog.once_a_run(problems, result.result_path))
    result.choices = (choices.param_choices(record, params, result.changed, result.call.get('given', {}),
                                       params.get('_resolved'),
                                       shown={c['param'] for c in rule_choices} | set(params.get('_not_read', [])), why=why,
                                       jobs=jobs)
                      + rule_choices + run_choices + ([] if drawn else _input_sources(inputs_given)))


SOURCE_PARAMS = 4          # changed parameters named for an input made by an earlier call


def _call_text(number, name, label, changed):
    shown = [f'{k}={v["value"]!r}' if isinstance(v, dict) else f'{k}={v!r}' for k, v in (changed or {}).items()]
    return (f'call {number} ({name}' + (f', label {label}' if label else '')
            + ('; ' + ', '.join(shown[:SOURCE_PARAMS]) + (f', +{len(shown) - SOURCE_PARAMS} more' if len(shown) > SOURCE_PARAMS
                                                          else '') if shown else '') + ')')


def _input_sources(inputs_given):
    """Choices 'domains from call 12 (arrowhead_domains, label wt; resolution=25000)': each input (domains, classes, a
    set of objects) that an earlier call of this run made, given as its result or as a table of its jobs, so the agent
    reads whose domains or classes this call used. An input made inside this call or a query has no line of its own."""
    out, calls = [], None
    for key, value in inputs_given.items():
        found = []
        for v in (value.values() if isinstance(value, dict) else [value]):
            if isinstance(v, MeasureResult):
                text = (_call_text(v.entry, v.name, v.call.get('label'), v.changed) if v.entry else
                        f'{v.name} {v.folder}' if v.call.get('given_as') else None)
            elif isinstance(v, (str, Path)) and _under_work(v):
                calls = _calls_by_job_folder() if calls is None else calls
                text = _call_of_path(v, calls)
            else:
                text = None
            if text and text not in found:
                found.append(text)
        if found:
            out.append({'param': key, 'value': None, 'how': 'note', 'default': None,
                        'text': f'{key} from ' + '; '.join(found[:2]) + (f'; +{len(found) - 2} more' if len(found) > 2 else '')})
    return out


def _calls_by_job_folder():
    """[(folder, call text)] of the measures in the run log, latest first: each job folder and result folder of the
    call, with its number, name, label and the parameters it changed (ledger)."""
    entries = [e for e in runlog.entries() if e['kind'] == 'measure' and e.get('result', '').endswith('RESULT.md')]
    if not entries:
        return []
    changed = {str(r.get('folder')): r.get('changed') or {} for r in ledger.read('measure')}
    out = []
    for e in reversed(entries):
        folder = Path(e['result']).parent
        text = _call_text(e['number'], e['name'], e.get('label'), changed.get(str(folder)))
        out.append((folder.resolve(), text))
        try:
            with (folder / 'jobs.tsv').open() as handle:
                out += [(Path(r['folder']).resolve(), text) for r in csv.DictReader(handle, delimiter='\t')
                        if r.get('folder')]
        except OSError:
            continue
    return out


def _under_work(value):
    try:
        Path(value).resolve().relative_to(config.work().resolve())
        return True
    except (ValueError, OSError, RuntimeError):
        return False


def _call_of_path(value, calls):
    """The call text of the earlier call whose job (or result) folder holds this file, or None."""
    p = Path(value).resolve()
    for folder, text in calls:
        if p == folder or folder in p.parents:
            return text
    return None


def _flag_means(note):
    """What a method note's flag means: the note's `flag_report.says` (what the number is and what it changes in the
    reading), else the note's title."""
    method = catalog.methods().get(note) or {}
    says = ' '.join(str((method.get('flag_report') or {}).get('says', '')).split())
    return says or method.get('title', '')


def _flag_action(note, rows):
    """What to do about a method note's flag: give the columns of this call that hold the number (the note's
    `flag_report.columns`) with the rows, when values.tsv has them, and the note's page; no order of reporting."""
    spec = (catalog.methods().get(note) or {}).get('flag_report') or {}
    cols = [c for c in spec.get('columns') or [] if any(rv.is_number(r.get(c)) for r in rows)]
    if not cols:
        return f'hic describe {note} says how to read it'
    return f'give {", ".join(cols)} of these rows together (values.tsv); hic describe {note}'
