"""The maps a measure reads, made ready before its jobs run, and what hicrun says about them.

  layer and normalization  the layer read when resolution= is finest, coarsest or nearest; normalization auto settled
                           once for the whole call (shared_layer, prefer_normalization)
  conversion and weights   .hic maps converted (through the caller's hic_to_cool call), maps drawn to equal depth
                           (map_draw), ICE weights checked and recovered once per map (map_weights); balancing that did
                           not converge is a problem (prepare)
  depth                    each map's contacts and map resolution (map_depth jobs run beside the measure's own), the
                           card's depth line and the resolution problem (depth_job, depth_line, resolution_problem)
  equal depth              the per-chromosome targets of the draws and the <column>_equal_depth columns merged beside
                           the full-depth ones (targets, merge_equal)

api.measure calls these; nothing here binds a measure's inputs, builds its jobs or writes its result file."""
import csv
from collections import Counter
from itertools import combinations

from hicrun import catalog, config, result as rs, run
from hicrun.result import MeasureError


# ---------------------------------------------------------------------------------------------- layer and normalization

def shared_layer(record, samples, which):
    """`resolution: finest | coarsest | nearest`: (the layer, how it was chosen, the layers every chosen sample has).
    finest: the finest shared layer at or above the parameter's `finest.min` (loops, stripes and region counts are read
    at the finest shared layer); coarsest: the coarsest shared layer; nearest: the shared layer nearest to the
    parameter's `nearest.target`, on a tie the finer one."""
    name, entry = record['name'], (record.get('parameters') or {}).get('resolution', {})
    if not samples:
        raise MeasureError(f'{name}: resolution {which} needs the samples; give samples= or resolution=')
    shared = set.intersection(*[set(s.resolutions()) for s in samples])
    if which == 'finest':
        floor = int((entry.get('finest') or {}).get('min', 0))
        usable = sorted(r for r in shared if r >= floor)
        if not usable:
            raise MeasureError(f'{name}: no layer of at least {floor} bp is shared by every sample '
                               f'(shared: {sorted(shared)}); give resolution=')
        return usable[0], which, shared
    target = (entry.get('nearest') or {}).get('target') if which == 'nearest' else None
    if which == 'nearest' and target is None:
        raise MeasureError(f'{name}: resolution nearest needs nearest.target in the definition')
    if not shared:
        raise MeasureError(f'{name}: no layer is shared by every sample; give resolution=')
    if which == 'coarsest':
        return max(shared), which, shared
    return min(shared, key=lambda r: (abs(r - int(target)), r)), f'nearest to {int(target)} bp', shared


def has_map(sample):
    try:
        sample.map_record()
        return True
    except ValueError:
        return False


def prefer_normalization(name, record, params, samples, input_names):
    """Resolve normalization 'auto' once for the whole call when the parameter has a `prefer:` list (for example SCALE, then KR):
    the first preferred vector that every selected sample's .hic stores
    (registry files.hic.normalizations; the map record when the measure takes no `hic` input). Returns the note, or ''.
    A measure without `prefer` is untouched (the recipe decides per job, as before). When a sample's record does not
    list its vectors, 'auto' is left to each job and the note names those samples."""
    spec = (record.get('parameters') or {}).get('normalization') or {}
    if params.get('normalization') != 'auto' or not spec.get('prefer') or not samples:
        return ''
    prefer = list(spec['prefer'])

    def stored(s):
        rec = (s.record.get('files') or {}).get('hic') if 'hic' in input_names else s.map_record()[1]
        return None if not rec or 'normalizations' not in rec else set(rec.get('normalizations') or [])

    held = {s.name: stored(s) for s in samples}
    unknown = sorted(n for n, h in held.items() if h is None)
    if unknown:
        return (f'normalization auto: the registry does not list the stored vectors of {", ".join(unknown)}, so each '
                f'job picks the first of {prefer} its file holds; give normalization= to fix one for every sample')
    common = set.intersection(*held.values())
    pick = next((n for n in prefer if n in common), None)
    if pick is None:
        raise MeasureError(f'{name}: no normalization of {prefer} is stored in every selected sample ('
                           + '; '.join(f'{n}: {sorted(h) or "none"}' for n, h in held.items())
                           + '); give normalization= one they all hold, or leave out the samples without it')
    params['normalization'] = pick
    params['_resolved'] = params.get('_resolved', []) + [f'normalization auto -> {pick}']
    return (f'normalization auto: {pick}, the first of {prefer} that every selected sample stores (one vector for the '
            'whole call)')


# ---------------------------------------------------------------------------------------- conversion, draws and weights

WEIGHT_STEPS = ('hic_to_cool', 'map_draw', 'map_weights', 'map_depth')
# `balancing` (a measure's parameter): how the compared maps are balanced. stored: each map's own vector (a .hic's
# SCALE, else KR, carried by hic_to_cool; a cooler's weight column; per-chromosome ICE where a map has none);
# cis_ice: every map fitted per chromosome; genome_ice: every map fitted genome-wide (a .hic converted with ICE).
BALANCINGS = ('stored', 'cis_ice', 'genome_ice')
MAP_WEIGHTS_SCOPE = {'stored': 'stored', 'cis_ice': 'cis-only', 'genome_ice': 'genome-wide'}
STORED_VECTORS = (('SCALE', 'juicer_scale_mult'), ('KR', 'juicer_kr_mult'))     # read in this order


def _resolved(params, line):
    params['_resolved'] = params.get('_resolved', []) + [line]


def resolve_balancing(name, record, params, given, samples, draw=None):
    """Settle a measure's `balancing` once for the whole call, before its maps are converted: the weight column every
    job reads (params weight) and the balancing in force (params balancing), with a 'Defaults resolved' line when they
    differ from what was asked. A measure without the parameter is untouched.

    stored: a .hic is read with the first of SCALE, KR that every compared .hic stores (the registry's list), as the
    weight column hic_to_cool carries (juicer_scale_mult, juicer_kr_mult); a cooler with its weight column. It becomes
    cis_ice when the call mixes .hic and cooler maps or a .hic stores neither vector (one balancing for every compared
    map), and genome_ice when the call reads balanced trans contacts (a per-chromosome vector does not balance them).
    A weight the caller names (a column, NONE) is read as named. On the drawn maps of an equal-depth branch only their
    per-chromosome `weight` exists, and it is read."""
    spec = (record.get('parameters') or {}).get('balancing')
    if spec is None:
        return
    asked = params.get('balancing') or spec.get('default')
    weight = str(params.get('weight') or 'weight')
    if draw is not None:
        if weight.startswith('juicer_'):
            params['weight'] = 'weight'
        return
    if 'weight' in given and weight != 'weight':
        if weight.startswith('juicer_') and asked != 'stored':
            raise MeasureError(f'{name}: weight={weight!r} reads a .hic\'s stored vector, which is balancing=stored; '
                               f'balancing={asked!r} fits ICE into the weight column: give one of the two')
        return
    if not samples:
        return
    hic = [s for s in samples if s.map_kind() == 'hic']
    cool = [s for s in samples if s.map_kind() != 'hic']
    effective, why = asked, ''
    if asked == 'stored' and rs.reads_balanced_trans(record, params):
        effective, why = 'genome_ice', 'this call reads balanced trans contacts, which a per-chromosome vector does not balance'
    elif asked == 'stored' and hic and cool:
        effective, why = 'cis_ice', ('the call compares .hic and cooler maps, which store different vectors: every map '
                                     'is fitted per-chromosome ICE, one balancing for all')
    elif asked == 'stored' and hic:
        def stored(s):
            rec = (s.record.get('files') or {}).get('hic') or s.map_record()[1]
            return None if not rec or 'normalizations' not in rec else set(rec.get('normalizations') or [])
        held = [stored(s) for s in hic]
        if any(h is None for h in held):
            effective, why = 'cis_ice', ('the registry does not list the vectors stored in '
                                         + ', '.join(s.name for s, h in zip(hic, held) if h is None)
                                         + ' (register the maps again to read them): every map is fitted per-chromosome ICE')
        else:
            common = set.intersection(*held)
            pick = next(((v, col) for v, col in STORED_VECTORS if v in common), None)
            if pick is None:
                effective, why = 'cis_ice', ('not every compared .hic stores SCALE or KR (' + '; '.join(
                    f'{s.name}: {", ".join(sorted(h)) or "none"}' for s, h in zip(hic, held))
                    + '): every map is fitted per-chromosome ICE')
            else:
                params['weight'] = pick[1]
                _resolved(params, f'balancing stored -> the .hic\'s own {pick[0]} vector ({pick[1]}), the first of '
                                  f'{", ".join(v for v, _ in STORED_VECTORS)} every compared .hic stores; a decision: '
                                  f'hic describe {name} --detail')
    params['balancing'] = effective
    if effective != asked:
        _resolved(params, f'balancing {asked} -> {effective}: {why}; a decision: hic describe {name} --detail')


def stored_vector_missing(params, conv):
    """The converted maps (conv: the hic_to_cool result) that lack the stored vector params weight names: a .hic
    the registry lists with SCALE may not hold it at this resolution."""
    weight = str(params.get('weight') or '')
    if not weight.startswith('juicer_'):
        return []
    return [n for n, j in conv.jobs.items() if not j.error and weight not in ((j.facts or {}).get('carried') or {}).values()]


def _weight_param(name, record, params):
    """The weight column a measure reads its maps with ('' when unset), or None for the steps that make weights and a
    measure without a weight parameter."""
    if name in WEIGHT_STEPS or 'weight' not in (record.get('parameters') or {}):
        return None
    return str(params.get('weight') or '')


def _carried_weight(name, record, params):
    """True when the measure reads its maps with a Juicer vector carried by hic_to_cool (weight juicer_*_mult), so a
    .hic map needs no ICE for it."""
    return (_weight_param(name, record, params) or '').startswith('juicer_')


def _converts_with_ice(name, record, params):
    """Whether a .hic this measure reads is converted with genome-wide ICE: a measure with a `balancing` parameter only
    under genome_ice (stored reads a carried vector, cis_ice fits per chromosome afterwards); any other measure unless
    it reads a carried Juicer vector."""
    if 'balancing' in (record.get('parameters') or {}):
        return params.get('balancing') == 'genome_ice' and _ice_weight(name, record, params) is not None
    return not _carried_weight(name, record, params)


def _ice_weight(name, record, params):
    """The ICE weight column a measure reads its maps with, or None (no weight parameter, raw values, a Juicer vector)."""
    weight = _weight_param(name, record, params)
    if not weight or weight.upper() == 'NONE' or weight.startswith('juicer_') or weight in ('KR', 'VC', 'SQRT_VC', 'VC_SQRT'):
        return None
    return weight


def _ice_converted(ds, sample, resolution):
    """True when the ICE conversion of this .hic at this resolution would be reused (run.reused: the work folder, the
    cache, an earlier heavy folder or the shared heavy-job store); it carries the Juicer columns too, so a reading of a
    carried vector reuses it instead of converting again."""
    _, record = catalog.get('hic_to_cool')
    params, _ = catalog.resolve_params(record, {'resolution': int(resolution), 'normalization': 'ICE'})
    rec = (sample.record.get('files') or {}).get('hic') or sample.map_record()[1]
    return run.reused('hic_to_cool', sample.name, record['recipe'], {'hic': rec['path']}, params, {},
                      record.get('image', run.DEFAULT_IMAGE), ds.nuclear_chromosomes() if ds is not None else None,
                      sample.map_normalization() or None, contig_base=ds.contig_base() if ds is not None else None)


def prepare(ds, name, record, params, given, samples, map_norm, job_extra, draw, convert):
    """Every map the call reads made ready: {uris ({sample: URI}), samples (those with one), notes, problems, choices,
    weights (the card's weights line), forced, why_forced}. .hic maps are converted and, in an equal-depth branch, every
    map drawn (_map_uris); at full depth the weights are checked once per map (_map_weights). `convert(samples,
    resolution, normalization)` converts .hic maps: the caller's hic_to_cool measure call, so the conversion is a call
    of its own with its card, reused when done. Genome-wide ICE that did
    not converge changes no reading of a call that does not read balanced trans contacts (rs.reads_balanced_trans): for
    it a Choices line, not a problem."""
    def converted(hic, resolution, mode):
        """convert, then a stored vector the converted maps do not all carry at this resolution turns the call to
        cis_ice (resolve_balancing): every map then gets per-chromosome ICE from map_weights."""
        conv = convert(hic, resolution, mode)
        lacking = stored_vector_missing(params, conv)
        if lacking:
            asked = params['weight']
            params.update(weight='weight', balancing='cis_ice')
            _resolved(params, f'balancing stored -> cis_ice: {", ".join(lacking)} do not hold {asked} at '
                              f'{rs.size(resolution)} (the registry lists the vector at another resolution): every '
                              'map is fitted per-chromosome ICE')
        return conv

    uris, notes, problems = _map_uris(ds, samples, params['resolution'], converted, draw=draw,
                                      carried=not _converts_with_ice(name, record, params))
    choices = []
    if not rs.reads_balanced_trans(record, params):
        for p in [p for p in problems if p['object'] == 'genome-wide balancing']:
            problems.remove(p)
            choices.append({'param': 'weights', 'value': 'cis-only', 'how': 'hicrun', 'default': None,
                            'text': f'weights: cis-only ICE for {", ".join(p["items"])} (genome-wide ICE did not '
                                    'converge); cis readings unaffected'})
    samples = [s for s in samples if s.name in uris]
    ready = {'uris': uris, 'samples': samples, 'notes': notes, 'problems': problems, 'choices': choices,
             'weights': '', 'weight_scopes': {}, 'forced': False, 'why_forced': None}
    if draw is None:
        ready['uris'], w = _map_weights(ds, name, record, params, given, samples, uris, map_norm, job_extra)
        ready.update(weights=w['line'], weight_scopes=w.get('scopes', {}), forced=w['forced'],
                     why_forced=w.get('why_forced'), forced_param=w.get('forced_param'),
                     forced_value=w.get('forced_value'))
        ready['problems'] += w['problems']
        ready['choices'] += w['choices']
    return ready


def _map_uris(ds, samples, resolution, convert, draw=None, carried=False):
    """({sample: cooler URI}, notes, problems). Samples registered as .hic are converted first (`convert`, the hic_to_cool
    measure, reused when done); a sample whose conversion fails is left out (a problem of kind 'left out'). With `carried` (the measure reads
    a Juicer vector the conversion carries), the conversion skips ICE (normalization juicer) unless the ICE conversion
    is already done. With `draw` ({targets, seed}), every map is then drawn to the targets (map_draw, reused when done)
    and the drawn maps are returned. Balancing that did not converge (the conversion's or the draw's facts) is a
    problem of kind 'balance'."""
    uris, notes, problems = {}, [], []
    left, unconverged, cis_only, why = [], {}, [], {}
    hic = []
    for s in samples:
        if s.map_kind() == 'hic':
            hic.append(s)
        else:
            uris[s.name] = s.map_uri(resolution)
    if hic:
        mode = 'ICE'
        if carried and draw is None:
            try:
                ice_done = all(_ice_converted(ds, s, resolution) for s in hic)
            except (KeyError, TypeError):
                ice_done = False
            mode = 'ICE' if ice_done else 'juicer'
        conv = convert(hic, resolution, mode)
        done = []
        for s in hic:
            job = conv.jobs.get(s.name)
            if job is None or job.error or 'cool' not in job.files:
                why[s.name] = job.error.splitlines()[0] if job and job.error else 'no output'   # with its reason
                notes.append(f'{s.name}: the .hic could not be converted at {resolution} bp, so it is left out: '
                             + why[s.name])
                left.append(s.name)
                continue
            uris[s.name] = job.files['cool']
            done.append(s.name)
            facts = job.facts or {}
            if facts.get('ice_nonconverged_chromosomes'):
                unconverged[s.name] = list(facts['ice_nonconverged_chromosomes'])
            if str(facts.get('genome_wide_balance', '')).endswith('replaced by cis-only'):
                cis_only.append(s.name)
            # the conversion's own facts (cis-only fallback, retries, unconverged chromosomes) reach every card that reads it
            notes += [f'{s.name} (conversion): {n}' for n in job.notes]
        if done:
            stored = [s.name for s in hic if s.name in done and conv.jobs[s.name].extra.get('heavy_store')]
            notes.append(f'{len(done)} samples read from their .hic converted at {resolution} bp (hictk convert, '
                         + ('ICE balanced into weight; ' if mode == 'ICE' else
                            'no ICE (balancing stored reads the stored vector, cis_ice fits per chromosome after); ')
                         + f'Juicer vectors as juicer_*_mult columns): card {conv.folder}/CARD.md'
                         + (f'; {len(stored)} of them reused from the shared heavy-job store {config.heavy_store()} '
                            '(the same .hic file, parameters, image and conversion version; nothing recomputed)'
                            if stored else ''))
    if draw is not None and uris:
        _, record = catalog.get('map_draw')
        params, _ = catalog.resolve_params(record, {'targets': draw['targets'], 'seed': draw['seed'],
                                             'resolution': int(resolution)})
        jobs = [dict(measure='map_draw', label=n, recipe_name=record['recipe'], inputs={'map': u}, params=params,
                     references={}, image_name=record.get('image', run.DEFAULT_IMAGE),
                     context={'dataset': ds.name if ds else None, 'for': 'equal depth'}) for n, u in uris.items()]
        drawn, failed_draws, loose = {}, {}, []
        for n, job in zip(list(uris), run.run_many(jobs, cores_per_job=1)):
            if job.error or 'cool' not in job.files:
                failed_draws[n] = job.error.splitlines()[0] if job.error else 'no output'
                notes.append(f'{n}: the equal-depth draw failed, so it is left out of the equal-depth reading: '
                             + failed_draws[n])
                continue
            drawn[n] = job.files['cool']
            notes += [f'{n} (equal-depth draw): {x}' for x in job.notes]
            conv = (job.facts or {}).get('converged') or []
            if False in conv:
                loose.append((n, conv.count(False), len(conv)))
        if failed_draws:
            problems.append(rs.problem(
                'left out', 'equal-depth draws', f'The equal-depth draw of {", ".join(failed_draws)} failed: '
                + '; '.join(dict.fromkeys(failed_draws.values())) + '.',
                'the equal-depth reading leaves these maps out', 'read the map_draw job log (hic ledger)',
                n=len(failed_draws), of=len(uris), unit='maps', items=list(failed_draws)))
        if loose:
            # map_draw's facts give one flag a chromosome, not their names: the count each map, said so
            problems.append(rs.problem(
                'balance', 'equal-depth balancing', 'The cis rebalancing of the drawn map did not converge on '
                + '; '.join(f'{k} of {t} chromosomes of {n}' for n, k, t in loose) + ' (the final weights were kept; the '
                'draw\'s facts do not name the chromosomes).', 'the equal-depth values of those chromosomes may be off',
                'compare the full-depth and equal-depth columns chromosome by chromosome, or leave chromosomes out with '
                'chroms=', n=len(loose), of=len(uris), unit='maps', items=[n for n, *_ in loose]))
        notes.append(f'{len(drawn)} maps drawn to equal depth (map_draw seed {draw["seed"]}; only the weight column '
                     'exists on a drawn map)')
        uris = drawn
    if left:
        problems.append(rs.problem(
            'left out', 'maps', f'The .hic of {", ".join(left)} could not be converted at {rs.size(resolution)}: '
            + '; '.join(dict.fromkeys(why.values())) + '.', 'these samples have no values in this call',
            'read the conversion job log (hic ledger); another resolution= may convert', n=len(left),
            of=len(samples), unit='maps', items=left))
    if unconverged:
        problems.append(rs.problem(
            'balance', 'balancing', 'ICE of the converted map did not converge on '
            + '; '.join(f'{n}: {", ".join(c[:6])}' + (f' +{len(c) - 6} more' if len(c) > 6 else '') for n, c in unconverged.items())
            + f' at {rs.size(resolution)} (the final weights were kept).',
            'balanced values on those chromosomes may be off', 'leave them out with chroms=, or read another resolution=',
            n=len(unconverged), of=len(samples), unit='maps', items=list(unconverged)))
    if cis_only:
        problems.append(rs.problem(
            'balance', 'genome-wide balancing', f'Genome-wide ICE did not converge for {", ".join(cis_only)} at '
            f'{rs.size(resolution)}; their weights come from per-chromosome (cis) ICE.',
            'cis readings are balanced; balanced trans readings of these maps are not available',
            'a trans reading of these maps needs genome-wide weights: another resolution= may converge',
            n=len(cis_only), of=len(samples), unit='maps', items=cis_only))
    return uris, notes, problems


def _map_weights(ds, name, record, params, given, samples, uris, map_norm, extra=None):
    """(uris, {line, forced, problems, choices}): every map the measure reads with an ICE weight is checked once by map_weights
    (reused when done): a map whose weights are unusable or unconverged in the chosen chromosomes is recovered once
    (prepare_weights retries; a map with no weight column is fitted per chromosome, or genome-wide for a reading of
    balanced trans contacts) and every job reads the recovered copy. balancing cis_ice asks every map for
    per-chromosome weights, genome_ice for genome-wide ones, each fitted by the library whatever is stored (fit), and the
    Choices line names the weights every map was read with. When the maps then differ in scope (one has only cis-only
    weights) and the measure has a balancing (or balance_scope) parameter the caller did not set, every map is asked
    for cis-only weights, so the compared maps share one balancing (forced True; the parameter becomes cis_ice)."""
    weight = _ice_weight(name, record, params)
    none = {'line': '', 'forced': False, 'problems': [], 'choices': []}
    if weight is None or not samples:
        return uris, none
    try:
        _, step = catalog.get('map_weights')
    except KeyError:
        return uris, none      # an asset set without the step: each recipe reads the weights it is given
    chroms = params.get('chroms', 'autosomes')

    def check(names, scope, fit=False):
        jobs = [dict(measure='map_weights', label=n, recipe_name=step['recipe'], inputs={'map': uris[n]},
                     params={'resolution': int(params['resolution']), 'weight': weight, 'chroms': chroms, 'scope': scope,
                             **({'fit': True} if fit else {})},
                     references={}, image_name=step.get('image', run.DEFAULT_IMAGE),
                     **(extra or {}), **({'map_normalization': map_norm[n]} if n in map_norm else {}),
                     context={'dataset': ds.name if ds else None, 'for': name}) for n in names]
        return dict(zip(names, run.run_many(jobs, cores_per_job=int((step.get('cost') or {}).get('cores', 1)))))

    names = [s.name for s in samples]
    spec = record.get('parameters') or {}
    key = 'balancing' if 'balancing' in spec else 'balance_scope' if 'balance_scope' in spec else None
    cis_value = 'cis_ice' if key == 'balancing' else 'cis-only'
    genome = params.get('balancing') == 'genome_ice' if key == 'balancing' else rs.reads_balanced_trans(record, params)
    # balancing cis_ice or genome_ice: every map fitted in that scope by the library, stored weights already in it
    # included (fit); stored reads each map's own weights, recovered only when unusable
    fit = key == 'balancing' and params.get('balancing') in ('cis_ice', 'genome_ice')
    if fit and not genome:
        checked = check(names, 'cis-only', fit=True)
    else:
        checked = check(names, 'genome-wide' if genome else 'stored', fit=fit)
    scopes = {n: (j.facts or {}).get('weight_scope') for n, j in checked.items() if not j.error}
    cis = sorted(n for n, sc in scopes.items() if sc == 'cis-only')
    forced = False
    if cis and len(cis) < len(scopes) and key and key not in given and not genome \
            and params.get(key) != cis_value:
        params[key] = cis_value
        forced = True
        checked.update(check([n for n in names if n not in cis], 'cis-only'))
    elif key and params.get(key) == cis_value and not fit:
        checked.update(check([n for n in names if scopes.get(n) != 'cis-only'], 'cis-only'))
    out, parts = dict(uris), []
    failed, loose, recovered, read = {}, {}, {}, {}
    for n in names:
        job = checked[n]
        if job.error:
            failed[n] = job.error.splitlines()[0]
            parts.append(f'{n}: the weight check failed ({failed[n]}); read with its stored weights')
            continue
        facts = job.facts or {}
        if 'cool' in job.files:
            out[n] = job.files['cool']
            rec = facts.get('recovery') or {}
            masked = rec.get('masked_chromosomes')
            converged = all(a.get('converged') for a in (rec.get('attempts') or [])[-1:])
            how = f"{rec.get('scope')} ICE" + (f" with {', '.join(masked)} masked" if masked else '')
            parts.append(f'{n}: {how}' + ('' if converged else ', not converged') + f' ({rec.get("reason")})')
            (recovered if converged else loose)[n] = f'{how} ({rec.get("reason")})'
        else:
            read[n] = f'its stored {weight!r} ({facts.get("weight_scope") or "scope not recorded"})'
    line = ''
    if parts:
        line = (f'Weights recovered once per map (map_weights, {weight!r} at {params["resolution"]} bp; every job reads '
                'the recovered copy): ' + '; '.join(parts) + '.')
    info = {'forced': forced, 'forced_param': key, 'forced_value': cis_value, 'problems': [], 'choices': [],
            'scopes': {n: (j.facts or {}).get('weight_scope') for n, j in checked.items() if not j.error}}
    if key == 'balancing' and (recovered or read):
        # a measure with balancing names the weights every map was read with, fitted or stored
        info['choices'].append({'param': 'weights', 'value': None, 'how': 'hicrun', 'default': None,
                                'text': f'weights read ({weight!r} at {rs.size(params["resolution"])}, balancing '
                                        f'{params.get("balancing")}): ' + '; '.join(
                                            f'{n} {recovered.get(n) or read.get(n)}' for n in names
                                            if n in recovered or n in read)})
    elif recovered:
        info['choices'].append({'param': 'weights', 'value': None, 'how': 'hicrun', 'default': None,
                                'text': f'weights recovered once (map_weights, {weight!r} at {rs.size(params["resolution"])}; '
                                        'every job reads the recovered copy): '
                                        + '; '.join(f'{n} {v}' for n, v in recovered.items())})
    if loose:
        info['problems'].append(rs.problem(
            'balance', 'balancing', f'ICE did not converge for {", ".join(loose)} after recovery: '
            + '; '.join(f'{n} {v}' for n, v in loose.items()) + '.', 'balanced values of these maps may be off',
            'leave the chromosomes out with chroms=, or read another resolution=', n=len(loose), of=len(names),
            unit='maps', items=list(loose)))
    if failed:
        info['problems'].append(rs.problem(
            'balance', 'weight check', f'The weight check failed for {", ".join(failed)} ('
            + '; '.join(dict.fromkeys(failed.values())) + '); they are read with their stored weights.',
            'their weights were not checked', 'read the map_weights job log (hic ledger)', n=len(failed), of=len(names),
            unit='maps', items=list(failed)))
    if forced:
        line += (f' {", ".join(cis)}: only per-chromosome (cis-only) ICE gave usable converged weights, so every one of '
                 f'the {len(names)} maps is read with cis-only ICE weights ({key}={cis_value!r}); give '
                 f"{key}='stored' to read each map with its own weights.")
        info['why_forced'] = f'{", ".join(cis)} has only cis-only weights; one balancing for every compared map'
    elif cis and len(cis) < len(scopes):
        line += (f' {", ".join(cis)} carry only cis-only weights and the other maps genome-wide weights'
                 + (' (genome-wide ICE did not converge on them).' if genome else ' (this measure has no balancing).'))
        info['problems'].append(rs.problem(
            'balance', 'balancing scope', f'{", ".join(cis)} carry only per-chromosome (cis-only) weights and the other '
            'maps genome-wide weights.', 'the compared maps are balanced differently'
            + (' (genome-wide ICE did not converge on them)' if genome else ' (this measure has no balancing)'),
            'compare readings of maps balanced the same way, or say so', n=len(cis), of=len(scopes), unit='maps',
            items=cis))
    info['line'] = line.strip()
    return out, info


# ---------------------------------------------------------------------------------------------------------------- depth

def depth_job(s, uri, resolution, layered, draw):
    """One map_depth job: an mcool is read at its coarsest registered layer (its layers hold the same contacts) and its
    map resolution searched down to the layer the measure reads; a converted .hic, a .cool or a drawn map at that layer."""
    _, record = catalog.get('map_depth')
    params, _ = catalog.resolve_params(record, {})
    if layered and not draw and s.map_kind() == 'mcool' and s.resolutions():
        uri, layer = s.map_uri(max(s.resolutions())), max(s.resolutions())
    else:
        layer = resolution
    params.update(resolution=int(layer) if str(layer).isdigit() else layer,
                  search_to_bp=int(resolution) if str(resolution).isdigit() else 0)
    return dict(measure='map_depth', label=s.name, recipe_name=record['recipe'], inputs={'map': uri}, params=params,
                references={}, image_name=record.get('image', run.DEFAULT_IMAGE),
                contig_base=s.dataset.contig_base() if s.dataset else None,
                nuclear_chromosomes=s.dataset.nuclear_chromosomes() if s.dataset else None,
                context={'dataset': s.dataset.name if s.dataset else None, 'for': 'depth line'})


def depth_rows(job):
    if job.error or 'depth' not in job.tables:
        return None
    with open(job.tables['depth']) as handle:
        row = next(csv.DictReader(handle, delimiter='\t'), None)
    if row is None:
        return None
    row = dict(row)
    row['chroms_table'] = job.tables.get('chroms', '')
    return row


def depths(samples, jobs):
    """({sample: map_depth row}, notes) of the map_depth jobs run for `samples` (in their order); a failed job is a
    note, its sample left out."""
    depth, notes = {}, []
    for s, job in zip(samples, jobs):
        row = depth_rows(job)
        if row is not None:
            depth[s.name] = row
        elif job.error:
            notes.append(f'{s.name}: contacts not counted (map_depth failed: {job.error.splitlines()[0]})')
    return depth, notes


def depth_line(depth, resolution, samples_order, scope='per_bin'):
    """The card's depth line: each sample's contacts and per-bin map resolution, and the depth ratio of the compared maps."""
    names = [n for n in samples_order if n in depth] or list(depth)
    if not names:
        return ''
    parts = []
    for n in names[:12]:
        d = depth[n]
        res = d.get('map_resolution_bp', '')
        at_finest = rs.is_number(res) and str(res) == str(d.get('finest_examined_bp'))
        res_text = (f'map resolution {"<= " if at_finest else ""}{rs.size(res)}' if rs.is_number(res) and float(res) == float(res) else
                    f'no examined size passes ({rs.size(d.get("finest_examined_bp"))}: '
                    f'{float(d.get("fraction_enough_at_finest_examined") or "nan"):.0%} of bins)')
        share = float(d['cis_share']) if rs.is_number(d.get('cis_share')) else float('nan')
        parts.append(f'{n} total {rs.g(d["total_contacts"])}, cis {rs.g(d["cis_contacts"])} ({share:.0%}), {res_text}')
    more = f'; ... {len(names) - 12} more in depth.tsv' if len(names) > 12 else ''
    ends = _cis_ends(depth, names)
    ratio = ''
    if ends:
        (lo, low), (hi, high) = ends
        ratio = f' Cis contacts from {rs.g(low)} ({lo}) to {rs.g(high)} ({hi}): depth ratio {high / low:.3g}.'
    finer = _finer(depth, resolution, names)
    if finer:
        if scope == 'aggregate':
            finer_text = (f' The read layer {rs.size(resolution)} is finer than the per-bin map resolution of '
                          f'{", ".join(finer[:12])} (aggregate reading: pools across bins; the Rao et al. 2014 '
                          'criterion is for per-bin local features).')
        else:
            finer_text = (f' The read layer {rs.size(resolution)} is finer than the per-bin map resolution of '
                          f'{", ".join(finer[:12])}.')
    else:
        finer_text = ''
    return ('Depth (raw contacts; per-bin map resolution = smallest stored bin size with >= 80 % of bins holding '
            '>= 1,000 contacts, Rao et al. 2014, for local features, searched down to the read layer; <= when the '
            'finest examined size passes): ' + '; '.join(parts) + more + '.' + ratio + finer_text)


def _finer(depth, resolution, names):
    """The maps among `names` whose map resolution is not known to be at or finer than the read layer."""
    if not rs.is_number(resolution):
        return []
    out = []
    for n in names:
        res = depth[n].get('map_resolution_bp')
        if not (rs.is_number(res) and float(res) == float(res) and float(res) <= float(resolution)):
            out.append(n)
    return out


def _cis_ends(depth, names):
    """((name, cis contacts) of the shallowest map, the same of the deepest) among `names`, or None with fewer than two
    counted or a count at 0."""
    cis = {n: float(depth[n]['cis_contacts']) for n in names if rs.is_number(depth[n].get('cis_contacts'))}
    if len(cis) < 2 or min(cis.values()) <= 0:
        return None
    hi, lo = max(cis, key=cis.get), min(cis, key=cis.get)
    return (lo, cis[lo]), (hi, cis[hi])


def pileup_depth(depth, names):
    """Cis contacts on the maps compared, including ties and single-map pileups."""
    names = [n for n in names if n in depth] or list(depth)
    counted = sorted((float(depth[n]['cis_contacts']), n) for n in names if rs.is_number(depth[n].get('cis_contacts')))
    if not counted:
        return ''
    low, lo = counted[0]
    if len(counted) == 1:
        return f'{low:,.0f} cis contacts ({lo})'
    high, hi = counted[-1]
    ratio = f'{rs.g(high / low)}×' if low else 'ratio undefined'
    return f'{low:,.0f} ({lo}) to {high:,.0f} ({hi}) cis contacts ({ratio})'


def depth_status(depth, resolution, names):
    """(maps whose map resolution is coarser than the read layer, {value, low, high} of the cis depth ratio, or None
    when the maps hold the same cis contacts)."""
    names = [n for n in names if n in depth] or list(depth)
    ends = _cis_ends(depth, names)
    ratio = None
    if ends and ends[0][1] != ends[1][1]:
        (lo, low), (hi, high) = ends
        ratio = {'value': high / low, 'low': f'{rs.g(low)} {lo}', 'high': f'{rs.g(high)} {hi}'}
    return _finer(depth, resolution, names), ratio


def ratio_text(ratio):
    """'depth ratio 1.4, cis contacts 1e8 A to 1.4e8 B' of a depth_status ratio, or ''."""
    return f'depth ratio {rs.g(ratio["value"])}, cis contacts {ratio["low"]} to {ratio["high"]}' if ratio else ''


def given_calls_problem(name, key, lists, ratio, again=None, both=False):
    """The depth problem of calls given as they are, one list a sample ({sample: file}: a registered caller's lists,
    each called on that sample's own map), when those maps differ in depth (depth_status `ratio`): what the library
    says of its own calls (methods/depth_dependent_readings), here of calls it did not make. `again`: the library call
    that makes the same kind of calls at equal depth (register.feature_kind), None where there is none; `both`: the
    measure reads such calls at both depths when given that call's result."""
    if again:
        action = (f'{again} on these samples calls them at equal depth (maps drawn to the lowest cis contacts, its count '
                  'read there, full depth beside)' + (f'; given as {key}=, {name} reads its calls at both depths'
                                                       if both else '') + '; or report these counts with the depth ratio')
    else:
        action = ('no library call makes these calls at equal depth: map_draw the maps to the lowest cis contacts and '
                  'call them again with the same tool, or report these counts with the depth ratio')
    return rs.problem(
        'depth', name, f'The {key}= lists, read as given, were called on maps that differ in depth '
        f'({ratio_text(ratio)}).', 'the number of calls grows with the depth of the map they were called on, so part of '
        'a difference between these lists can come from depth', action,
        n=len(lists), of=len(lists), unit='lists', items=lists, measure=name)


def depths_differ(depth, names=None):
    """True when the compared maps (map_depth rows) hold different cis contacts."""
    names = names or list(depth)
    cis = [float(depth[n]['cis_contacts']) for n in names if depth.get(n) and rs.is_number(depth[n].get('cis_contacts'))]
    return len(cis) >= 2 and max(cis) != min(cis)


RULE_SHARE = 0.8          # Rao et al. 2014: >= 80 % of bins holding >= 1,000 contacts


def _below_rule(row, resolution):
    """(size examined, share of its bins with enough contacts) of a map whose map resolution is not known because no
    stored size it was examined at passes the rule (map_depth: map_resolution_bp empty, the share at the coarsest size
    examined under 80 %), when the read layer is at most that size: the layer is then finer than the map resolution
    too (four human maps said 'not known' while each held 70-79 % at 40 kb). None otherwise."""
    size, share = row.get('finest_examined_bp'), row.get('fraction_enough_at_finest_examined')
    if not (rs.is_number(size) and rs.is_number(share) and rs.is_number(resolution)):
        return None
    size, share = float(size), float(share)
    if share == share and share < RULE_SHARE and float(resolution) <= size:
        return size, share
    return None


def pooled_windows(column, values):
    """How many windows contribute to a value, independent of any per-bin depth warning."""
    counts = [num for v in values if (num := rs.num(v)) is not None]
    if not counts:
        return ''
    lo, hi = min(counts), max(counts)
    many = f'{lo:,.0f}' if lo == hi else f'{lo:,.0f} to {hi:,.0f}'
    return f'{many} windows per row ({column}).'


def resolution_problem(depth, finer, resolution, ds_name, equal=None):
    """The resolution problem of a call whose read layer is finer than some maps' map resolution (`depth_status`):
    how many maps, their map resolutions from finest to coarsest; a map with no stored size that passes the rule,
    examined at a size at least the read layer, is finer too, said with the share of its bins at that size
    (`_below_rule`); a map whose resolution is otherwise not known said so apart, not counted as finer. The maps are
    the problem's objects; each map's numbers are in depth.tsv. The action names the coarsest resolution that reads
    every map within it. `equal`: (depth, finer) of the maps drawn to equal depth, when the call
    was redone on them: one problem says both, full depth and equal depth apart (drawn maps are sparser, so more of
    them are finer), not one problem a branch with other counts; the head counts the maps the text names finer."""
    rule = ('the smallest bin size with >= 80 % of bins holding >= 1,000 contacts, Rao et al. 2014, a per-bin criterion '
            'for local features')

    def part(depth, finer):
        res = {n: depth[n].get('map_resolution_bp') for n in finer}
        known = {n: float(v) for n, v in res.items() if rs.is_number(v) and float(v) == float(v)}
        below = {n: b for n in finer if n not in known for b in [_below_rule(depth[n], resolution)] if b}
        unknown = [n for n in finer if n not in known and n not in below]
        listed = sorted(known, key=lambda n: -known[n])
        shown = []
        if known:
            sizes = sorted(set(known.values()))
            shown.append(f'map resolution {rs.size(int(sizes[0]))}'
                         + (f' to {rs.size(int(sizes[-1]))}' if len(sizes) > 1 else ''))
        if below:
            sizes = ', '.join(rs.size(int(x)) for x in sorted({b[0] for b in below.values()}))
            shown.append(f'{len(below)} with no stored size passing the rule, coarser than {sizes}: '
                         f'{rs.span(100 * b[1] for b in below.values())} % of their {sizes} bins hold >= 1,000 contacts')
        hit = len(known) + len(below)
        text = (f'finer than the map resolution of {hit} of {len(depth)} maps ({"; ".join(shown)}; each map: '
                'depth.tsv)' if hit else '')
        if unknown:
            text += (('; ' if text else '') + f'set against no map resolution for {", ".join(unknown)} (not known, '
                     'so not counted as finer or coarser)')
        return (text or f'not finer than the map resolution of any of the {len(depth)} maps', known, below,
                (listed + sorted(below)) if hit else unknown, hit)
    full_text, known, below, items, n = part(depth, finer)
    if equal:
        eq_text, eq_known, eq_below, eq_items, eq_n = part(*equal)
        text = (f'The read layer {rs.size(resolution)} at full depth is {full_text}; at equal depth (the maps drawn to '
                f'the lowest cis contacts, sparser) it is {eq_text} ({rule})')
        known = {k: max(v, eq_known.get(k, 0)) for k, v in {**eq_known, **known}.items()}
        below = {**eq_below, **below}
        items = list(dict.fromkeys(items + eq_items))
        n = max(n, eq_n)
    elif known or below:
        text = f'The read layer {rs.size(resolution)} is {full_text} ({rule})'
    else:
        text = (f'The read layer {rs.size(resolution)} is set against the map resolution of these maps ({rule})'
                + (f'; {full_text}' if finer else ''))
    if not n:            # no map counted finer: the maps named are those whose resolution is not known
        n = len(items)
    coarsest = max(known.values()) if known else None
    means = ('individual bins at this layer hold fewer contacts than the per-bin rule asks; local per-bin features and '
             'single-bin values carry more sampling noise, most in the sparsest maps (aggregate readings that pool '
             'across chromosomes, classes or many windows are not governed by this per-bin cutoff)' if known or below
             else 'whether bins at this layer hold the contacts the per-bin rule asks is not known for these maps')
    action = ((f'a coarser resolution= at or above {rs.size(int(coarsest))} reads every map within the per-bin rule; ' if known else '')
              + (f'no stored size of {len(below)} of these maps passes the rule; ' if below else '')
              + f'hic samples {ds_name} --depth gives each map\'s resolution')
    return rs.problem('resolution', 'map resolution', text + '.', means, action, n=n, of=len(depth), unit='maps',
                      items=items)


# ---------------------------------------------------------------------------------------------------------- equal depth

def bare_chrom(name):
    """A chromosome name without 'chr' (any case), with M and MT as MT: '1' and 'chr1' are one chromosome."""
    name = str(name)
    name = name[3:] if name.lower().startswith('chr') else name
    return 'MT' if name.lower() in ('m', 'mt') else name


def targets(depth, names):
    """{chrom: lowest cis contacts among `names`} over the chromosomes every map has (map_depth chroms tables). A
    chromosome is matched with or without 'chr' (an archived map named '1' beside reprocessed ones named 'chr1'), and
    its target is given under every map's own spelling, so each map's draw finds its own names."""
    return _minimum_targets(_chromosome_depths(depth, names), names)


def _chromosome_depths(depth, names):
    per = {}
    for n in names:
        path = depth[n].get('chroms_table')
        if not path:
            raise MeasureError(f'equal depth: no per-chromosome contacts for {n} (map_depth failed)')
        with open(path) as handle:
            per[n] = {bare_chrom(r['chrom']): (r['chrom'], float(r['cis_contacts']))
                      for r in csv.DictReader(handle, delimiter='\t')}
    return per


def _minimum_targets(per, names):
    common = set.intersection(*(set(per[n]) for n in names))
    out = {}
    for c in common:
        low = int(min(per[n][c][1] for n in names))
        out.update({per[n][c][0]: low for n in names})
    return dict(sorted(out.items()))


def target_size(targets):
    # A target may be listed under both spellings so that each input map can find it.
    counts = {bare_chrom(c): v for c, v in targets.items()}
    return sum(counts.values()), len(counts)


def draw_targets(depth, names, by_label):
    """One target for all selected maps. For a series, also give the targets of independent two-condition calls
    (Abramo et al. 2019, time course; Yardımcı et al. 2019, pairwise). Each pair keeps all its selected replicates."""
    per = _chromosome_depths(depth, names)
    common = _minimum_targets(per, names)
    groups = {}
    for n in names:
        if n not in by_label or not by_label[n].condition:
            return common, []
        groups.setdefault(by_label[n].condition, []).append(n)
    if len(groups) < 3:
        return common, []
    group_cis, _ = target_size(common)
    rows = []
    for a, b in combinations(groups, 2):
        selected = groups[a] + groups[b]
        cis, chroms = target_size(_minimum_targets(per, selected))
        rows.append({'condition_a': a, 'condition_b': b, 'group_target_cis': group_cis,
                     'pair_target_cis': cis, 'pair_chromosomes': chroms, 'samples': ','.join(selected)})
    return common, rows


DEPTH_COLUMNS = ('cis_contacts', 'cis_ratio_a_over_b')


EQUAL = '_equal_depth'


SETTING_COLUMNS = ('window_bp', 'bin_size', 'resolution', 'window', 'tolerance_bins')


def _merged_columns(rows, cols):
    """Summary columns that get an _equal_depth twin: numeric ones that are not settings (window, bin size)."""
    return [c for c in cols if c not in SETTING_COLUMNS and any(rs.is_number(r.get(c)) for r in rows)]


def _branch_key(row, free, names=()):
    # The columns that always tell rows apart: the registry's and the settings. Left out: the merged values and the
    # other summary columns (`free`: text such as selected_on_said can name a count that moves with depth), the
    # depth columns, and a group measure's row label (sample = 'group' or the call's label, not a sample). An empty
    # value counts as absent: a registry field set on some samples only (replicate) is a key of those rows, and a row
    # read back from values.tsv carries it empty on the others. Sorted: a row built in memory and one read back from
    # values.tsv list their columns in different orders (paired_control set on one condition only)
    return tuple(sorted((k, str(v)) for k, v in row.items() if k not in free and k not in DEPTH_COLUMNS
                        and EQUAL not in k and k != 'unit' and not (k == 'sample' and str(v) not in names)
                        and v is not None and str(v) != ''))


def _pair(rows, branch, free, merged, names):
    """{id(row): its branch row}. Rows are grouped on _branch_key; within a group, a free column that is not a merged
    value also tells rows apart when the branch rows hold only values the full-depth rows hold (site_set, caller: not
    a text that moves with depth). A row pairs only when its key is unique on both sides, so an ambiguous row stays
    unpaired."""
    def groups(side):
        out = {}
        for r in side:
            out.setdefault(_branch_key(r, free, names), []).append(r)
        return out

    def values(side, c):
        return {str(r.get(c, '')) for r in side}
    mains, others, out = groups(rows), groups(branch), {}
    for key, group in mains.items():
        other = others.get(key, [])
        keep = [c for c in free if c not in merged and values(other, c) <= values(group, c)]
        ours = Counter(tuple(str(r.get(c, '')) for c in keep) for r in group)
        theirs = {}
        for r in other:
            theirs.setdefault(tuple(str(r.get(c, '')) for c in keep), []).append(r)
        for r in group:
            k = tuple(str(r.get(c, '')) for c in keep)
            if ours[k] == 1 and len(theirs.get(k, ())) == 1:
                out[id(r)] = theirs[k][0]
    return out


def _pair_declared(rows, branch, ids):
    """Pair one declared identity per sample, leaving ambiguous and incomplete keys empty."""
    def by_identity(side):
        groups = {}
        for row in side:
            key = tuple(row.get(c) for c in ids)
            if all(v not in (None, '') for v in key):
                groups.setdefault((row.get('sample'), *key), []).append(row)
        return groups

    ours, theirs = by_identity(rows), by_identity(branch)
    return {id(group[0]): theirs[key][0] for key, group in ours.items()
            if len(group) == 1 and len(theirs.get(key, ())) == 1}


def merge_equal(rows, branches, cols, names=(), *, id_columns=None):
    """Add <column>_equal_depth beside each numeric summary column (the mean over draws; with several draws also
    _min/_max). `branches`: one list of value rows per draw; a row is paired with its counterpart (_pair). A column
    numeric in a draw only (0/0 at full depth) gets its twin too. Returns (the merged columns, the rows no draw
    paired)."""
    merged = _merged_columns(rows + [r for b in branches for r in b], [c for c in cols if c not in (id_columns or ())])
    if not branches:
        return merged, 0
    free = [c for c in cols if c not in SETTING_COLUMNS]
    pairs = ([_pair_declared(rows, b, id_columns) for b in branches] if id_columns else
             [_pair(rows, b, free, merged, names) for b in branches])
    for row in rows:
        for c in merged:
            vals = [float(p[id(row)][c]) for p in pairs if id(row) in p and rs.is_number(p[id(row)].get(c))]
            row[c + EQUAL] = sum(vals) / len(vals) if vals else ''
            if len(branches) > 1:
                row[c + EQUAL + '_min'], row[c + EQUAL + '_max'] = (min(vals), max(vals)) if vals else ('', '')
    return merged, sum(not any(id(r) in p for p in pairs) for r in rows)


def equal_gaps(rows, cols, unpaired):
    """What the merged equal-depth columns lack, in a few words for the card and the result page ('' when nothing):
    rows no draw paired, and columns empty on every row."""
    empty = [c + EQUAL for c in cols if not any(rs.is_number(r.get(c + EQUAL)) for r in rows)]
    out = []
    if unpaired:
        out.append(f'{unpaired} of {len(rows)} rows have no counterpart in the drawn maps (their {EQUAL} cells are '
                   'empty)')
    if empty and len(empty) == len(cols):
        out.append(f'every {EQUAL} column is empty')
    elif empty:
        out.append('empty on every row: ' + ', '.join(empty[:6]) + (f' (+{len(empty) - 6} more)' if len(empty) > 6
                                                                     else ''))
    return '; '.join(out)


def add_depth_columns(rows, depth):
    for row in rows:
        s = row.get('sample')
        if s in depth and rs.is_number(depth[s].get('cis_contacts')):
            row['cis_contacts'] = depth[s]['cis_contacts']
        a, b = row.get('sample_a'), row.get('sample_b')
        if a in depth and b in depth and rs.is_number(depth[a].get('cis_contacts')) and float(depth[b]['cis_contacts']):
            row['cis_ratio_a_over_b'] = float(depth[a]['cis_contacts']) / float(depth[b]['cis_contacts'])
    return rows


def drawn_line(spec, draws, compared, targets, cols, branches, gaps=''):
    """The card's equal-depth line of a call redone on drawn maps: how they were drawn, the columns beside the
    full-depth ones (`gaps`: what they lack, equal_gaps) and each branch's card."""
    errors = [e for b in branches for e in b.errors]
    cis, chroms = target_size(targets)
    return (f'Equal depth (depth_draws={draws}; ' + (spec.get('source') or 'asked by the caller') + '): every map drawn '
            f'per chromosome (cis) to the lowest cis contacts among the {len(compared)} compared maps '
            f'({rs.g(cis)} cis contacts on {chroms} chromosomes; trans dropped), rebalanced '
            'cis, and the measure redone; ' + ', '.join(f'{c}{EQUAL}' for c in cols[:6]) + ' beside the full-depth '
            'columns' + (' (mean over draws, with _min/_max)' if draws > 1 else '') + (f'; {gaps}' if gaps else '')
            + '. Card: '
            + '; '.join(str(b.folder / 'CARD.md') for b in branches)
            + (f'. {len(errors)} equal-depth job(s) failed (see that card)' if errors else '') + '.')


def undrawn_line(spec, differ):
    """The card's equal-depth line of a depth-sensitive measure (`spec`: its depth_sensitive) whose maps were not drawn."""
    if not differ:
        return 'Equal depth: not drawn, the compared maps hold the same cis contacts.'
    return ('Equal depth: not drawn (depth_draws=0' + (f'; {spec["why_off"]}' if spec.get('why_off') else '')
            + '). depth_draws=1 draws every compared map to the lowest cis contacts and redoes the measure beside the '
            'full-depth one.')
