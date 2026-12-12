"""The design of a call, read from the registry: who is compared (the reference and the conditions, or a registry
field's values with level=), what one unit is (units=), the field that splits the samples into strata (strata,
within, a series), the registered pairs; and the lines and gates these give (no unit registered, a unit field
empty, a p over bins with one unit a side).

compare reads its whole design here (read); a measure reads its units and strata here for its group jobs (group_item,
strata_of) and its card (unit_line). What one sample counts as under units= is the sample's own (data.Sample.unit_for).
compare also reads here the pipeline QC registered beside the compared maps (library_problems). Nothing here runs a
job."""
import re

from hicrun import problems as gates, result_values as rv
from hicrun.definitions import MeasureError


P_COLUMN = re.compile(r'^(p|q)(_|$)|_(p|q)$|^p_|_p_')


def unregistered_conditions(samples):
    """'c1 (2 libraries); c2 (3 libraries)': the conditions whose samples have no registered unit, or ''."""
    out = {}
    for s in samples:
        if not s.unit_registered:
            out.setdefault(s.condition, []).append(s.name)
    return '; '.join(f'{c} ({len(v)} libraries)' for c, v in out.items())


def unit_bases(samples, units):
    """What n counts with units= other than 'registry': each distinct unit basis of these samples, sorted."""
    return '; '.join(sorted({s.unit_basis_for(units) for s in samples}))


def unit_line(samples, units='registry'):
    """The line on what n counts (card, run log entry). With no unit registered, n counts libraries: said with the way to change it."""
    if units != 'registry':
        return f'Units: units={units!r}, so n counts: {unit_bases(samples, units)}.' if samples else ''
    unregistered = unregistered_conditions(samples)
    if not unregistered:
        return ''
    return (f'Units: no biological unit is registered for {unregistered}, so each library counts as one unit and n '
            'counts libraries. If they are technical repeats or libraries of one source, a test over them overstates n '
            "(its p is too small): units='pooled' averages a condition's replicate libraries into one unit, "
            'units=<registry field> takes the unit from a field.')


def group_item(s, path, units, strata_of, extra=lambda s: {}):
    """One table of a group job's list input (its maps, or a per-sample result): the sample, its condition, unit and
    registered pair, its stratum when the measure splits by one (strata_of), and what else the measure reads of the
    sample (extra: alignment_stats_of)."""
    return {'label': s.name, 'path': path, 'group': s.condition, 'unit': s.unit_for(units),
            'unit_basis': s.unit_basis_for(units), 'pair_with': s.pair_with or '', **strata_of(s), **extra(s)}


def strata_of(record, params, ds, samples):
    """For a measure with a stratum_field parameter: resolve 'auto' to the registry field that splits these samples
    (cohort, batch or series; none when no field does) and give each sample's item its stratum. Other measures get
    nothing, so no other job key moves."""
    if 'stratum_field' not in (record.get('parameters') or {}):
        return lambda s: {}
    field_name = params.get('stratum_field')
    if field_name == 'auto':
        field_name = ds.stratum_field(samples) if ds is not None else None
    elif field_name in (None, '', 'none'):
        field_name = None
    params['stratum_field'] = field_name or 'none'
    if not field_name:
        return lambda s: {}
    return lambda s: {'stratum': s.stratum(field_name) or ''}


def alignment_stats_of(record):
    """For a measure that declares `alignment_stats: true` (it reads the pipeline QC registered beside each map, as
    library_batches does): each sample's registered alignment_stats file in its group item. Other measures, and
    samples with none registered, get nothing, so no other job key moves."""
    if not record.get('alignment_stats'):
        return lambda s: {}
    return lambda s: {'alignment_stats': path} if (path := s.alignment_stats()) else {}


LIBRARY_NUMBERS = ('pairs_cis_fraction', 'valid_fraction', 'dup_fraction', 'valid_pairs')


def _pipeline_qc():
    """The asset set's reader of the pipeline QC beside a map (recipes/_pipeline_qc.py, standard library only: the one
    library_batches reads in its image), loaded by its path."""
    import importlib.util
    from hicrun import config
    path = config.assets() / 'recipes' / '_pipeline_qc.py'
    spec = importlib.util.spec_from_file_location('hicrun_pipeline_qc', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def library_problems(design, compared):
    """The registered pipeline QC of the compared samples (alignment_stats: pairtools stats, CustardPy's
    mapping_stats.txt or Juicer's statistics) that sets a condition apart from the reference beyond the spread within
    a condition: one problem with each side's numbers. The rule is library_batches' own cut, applied to the conditions
    as compared: the distance between two libraries is the largest difference of their cis, duplicate and valid shares,
    and the conditions stand apart when the smallest distance across them exceeds the largest within a condition by
    its gap_factor and the counting noise by its counting_z. Nothing when a sample has no pipeline QC, the formats
    differ, or fewer than three libraries are compared (library_batches needs three for groups)."""
    import itertools
    import math
    from hicrun import catalog
    cond_of = (lambda s: s.stratum(design['level'])) if design.get('level') else (lambda s: s.condition)
    ref = design['reference']
    params = (catalog.measures().get('library_batches') or {}).get('parameters') or {}
    gap_factor = float((params.get('gap_factor') or {}).get('default', 2.0))
    z = float((params.get('counting_z') or {}).get('default', 1.96))
    try:
        reader = _pipeline_qc()
    except (OSError, ImportError, AttributeError):
        return []
    split, numbers = [], {}
    for cond in design['conditions']:
        samples = [s for s in compared if cond_of(s) in (ref, cond)]
        if len(samples) < 3:
            continue
        qc = {}
        for s in samples:
            path = s.alignment_stats()
            if not path:
                break
            try:
                kind, counts, _ = reader.pipeline_stats(path)
            except (OSError, ValueError, KeyError):
                break
            qc[s.name] = (kind, reader.qc_shares(kind, counts), reader.pipeline_qc(kind, counts), cond_of(s))
        if len(qc) < len(samples) or len({k for k, *_ in qc.values()}) > 1:
            continue
        within, across = [0.0], []
        for a, b in itertools.combinations(qc, 2):
            gaps = [(abs(qc[a][1][f][0] - qc[b][1][f][0]), f) for f in qc[a][1]]
            dist, feature = max(gaps)
            if qc[a][3] == qc[b][3]:
                within.append(dist)
            else:
                (pa, na), (pb, nb) = qc[a][1][feature], qc[b][1][feature]
                p = (pa + pb) / 2
                across.append((dist, math.sqrt(max(p * (1 - p), 0) * (1 / max(na, 1) + 1 / max(nb, 1)))))
        low, high = min(d for d, _ in across), max(within)
        if low > high and low >= gap_factor * high and low > z * max(n for _, n in across):
            split.append(cond)
            numbers[cond] = (low, high, qc)
    if not split:
        return []

    def side(qc, c, column):
        got = [v[2][column] for v in qc.values() if v[3] == c and v[2].get(column) == v[2].get(column)]
        if not got:
            return ''
        g = (lambda v: f'{v:,.0f}') if column == 'valid_pairs' else rv.g
        return f'{c} {g(sum(got) / len(got))}' + (f' ({g(min(got))}-{g(max(got))})' if len(got) > 1 else '')
    text = []
    for c in split:
        low, high, qc = numbers[c]
        text.append(f'{c} against {ref}: the closest libraries of the two differ by {rv.g(low)} in a share, the '
                    f'farthest of one condition by {rv.g(high)}; '
                    + '; '.join(f'{col} ' + ', '.join(t for t in (side(qc, ref, col), side(qc, c, col)) if t)
                                for col in LIBRARY_NUMBERS))
    return [gates.problem(
        'design', 'library composition and condition',
        'The registered pipeline QC sets the conditions apart (library_batches\' rule: the largest difference of the cis, '
        'duplicate and valid shares between two libraries; across the conditions above gap_factor x the largest within '
        'a condition and above counting noise). ' + '. '.join(text) + '. Per condition, mean (smallest-largest).',
        'a difference between these conditions in a reading the library moves (the short-range contact decay, cis and '
        'trans shares, calls that depend on depth) can be the libraries as well as the condition; a treatment that '
        'changes the cis share (cohesin or condensin loss) moves it too',
        'set the change against these library numbers when you read it (library_batches gives every sample and the '
        'composition read from the maps), or say that the difference is the condition and the libraries together',
        n=len(split), of=len(design['conditions']) or None, unit='contrasts', items=split, measure='compare')]


def measure_problems(record, name, samples, units):
    """A measure whose summary holds a p over bins, genes or regions, called with one unit on a side: that p is the
    only one, and it does not count units (compare gives no test over units with one unit a side). A p the measure declares as a reading
    is left out: its `answers` say on the Result line what it compares, which is the reading (not a problem to raise
    on every call)."""
    spec = record.get('readings') or {}
    declared = {r.get('column') for r in [spec.get('main') or {}, *(spec.get('also') or []), *(spec.get('beside') or [])]}
    cols = [c for c in (record.get('summary') or {}).get('columns') or [] if P_COLUMN.search(c)
            and not c.endswith(('_floor', '_counts')) and not c.startswith('n_') and c not in declared]
    counts = record.get('p_counts') or {}
    cols = [c for c in cols if 'unit' not in str(counts.get(c, ''))]
    if not cols or not samples:
        return []
    per = units_per_condition(samples, units)
    if len(per) < 2 or min(len(v) for v in per.values()) > 1:
        return []
    said = '; '.join(f'{c} counts {counts[c]}' for c in cols if counts.get(c)) or f'{", ".join(cols)} count bins, genes or regions'
    return [gates.problem(
        'design', 'units', f'{said}, not biological units, and this call has '
        + '; '.join(f'{c} {len(u)}' for c, u in per.items()) + ' units per condition.',
        'with one unit on a side no test over units is possible: this p says that the objects differ between the '
        'samples of this call, not that the conditions differ',
        f'give the effect with each sample\'s value; this p ({", ".join(cols)}) describes how the objects differ '
        'between these samples, not the conditions. For the condition, read the within-map evidence where this call or '
        'the measure gives it (a block interval over chromosomes, a split half; replicates_are_the_unit) and say what it '
        'shows (the difference runs through the genome of these maps) and what it does not (another sample of the '
        'condition); hic.compare on a per-sample reading tests over units from two units a side (its smallest p is '
        'printed beside it: 2 vs 2 gives 1/3)',
        n=min(len(v) for v in per.values()), of=None, measure=name)]


def one_unit_problems(per):
    """The design gate of a call over two or more conditions where a condition has one unit: what differs between it
    and another condition is a difference between these maps (units), whatever reading or order shows it; that the
    condition differs needs biological replicates. Read from the registered design alone, so every measure, compare
    and query step of the call raises the same gate (merged on a query page, its steps named). per: {condition:
    its units} as compared."""
    one = [c for c, u in per.items() if len(u) == 1]
    if len(per) < 2 or not one:
        return []
    more = [f'{c} {len(u)}' for c, u in per.items() if len(u) > 1]
    return [gates.problem(
        'design', 'one unit a condition', f'One unit a condition for {", ".join(one)}'
        + (f' (units: {", ".join(more)})' if more else '') + ': a reading compared or ordered between these conditions '
        'has no test over biological units.',
        'this is a difference between these maps; to say it is a difference between the conditions needs biological '
        'replicates',
        'say it as a difference between these maps; within-map evidence (a block interval over chromosomes) shows '
        'that it runs through these maps, not that another sample of the condition would show it; a call count (or a '
        'share of calls not called again) is read against the same where nothing changed: two libraries of the '
        'condition called apart and matched give it, and with one map, map_halves (each map\'s reads split in two, '
        'the same call on the two halves); with two units a condition or more, hic.compare tests over units',
        n=len(one), of=len(per), unit='conditions', items=one)]


def units_per_condition(samples, units):
    """{condition: set of units} of these samples under units=."""
    per = {}
    for s in samples:
        per.setdefault(s.condition, set()).add(s.unit_for(units))
    return per


def read(ds, by_sample, reference, conditions, strata, samples, units, within, level):
    """The design of one comparison of `by_sample` ({sample: value}): (rows, design, compared). rows: one per
    compared sample with its value, condition, unit, unit basis, stratum and registered pair (compare.py's input);
    design: the reference and conditions as compared, the strata field, within and level as resolved (within='series'
    and level='series' read the registry's series), the units of each side and what they count, the registered pairs,
    the rows the registry does not have and the samples that are their own unit for want of the units field. A
    reference with no values, or a level, within or units field empty for every sample, is refused."""
    chosen = [ds.sample(s) for s in by_sample if s in {x.name for x in ds.samples()}]
    if samples:
        keep = {s if isinstance(s, str) else s.name for s in samples}
        chosen = [s for s in chosen if s.name in keep]
    unknown = sorted(set(by_sample) - {s.name for s in ds.samples()})
    series = ds.record.get('series') or {}
    if within == 'series':
        within = series.get('by') or 'series'
    if level == 'series':
        level = series.get('time')
    if level:
        missing = [s.name for s in chosen if s.record.get(level) in (None, '')]
        if len(missing) == len(chosen):
            raise MeasureError(f'compare: level={level!r} is empty for every sample with a value')
        names = {s.condition: s.stratum(level) for s in chosen}
        if reference in names:
            reference = names[reference]
        if conditions:
            conditions = [names.get(c, c) for c in ([conditions] if isinstance(conditions, str) else conditions)]
            conditions = list(dict.fromkeys(str(c) for c in conditions))
        reference = None if reference is None else str(reference)
        chosen = [s for s in chosen if s.name not in missing]
    else:
        ds.check_conditions('compare', reference=reference, conditions=conditions)
    cond_of = (lambda s: s.stratum(level)) if level else (lambda s: s.condition)
    present = []
    for s in chosen:
        if cond_of(s) not in present:
            present.append(cond_of(s))
    if reference is None:
        raise MeasureError(f'compare: give reference= (one of the conditions with values: {present})')
    if reference not in present:
        raise MeasureError(f'compare: reference {reference!r} has no values; conditions with values: {present}')
    conditions = conditions or [c for c in present if c != reference]
    if isinstance(conditions, str):
        conditions = [conditions]
    compared = [s for s in chosen if cond_of(s) in set(conditions) | {reference}]
    field_name = within or (ds.stratum_field(compared) if strata == 'auto' else strata)
    if within and not any(s.stratum(within) for s in compared):
        raise MeasureError(f'compare: within={within!r} is empty for every compared sample')
    own_unit = []
    if units not in ('registry', 'samples', 'pooled'):
        own_unit = [s.name for s in compared if not s.stratum(units)]
        if len(own_unit) == len(compared):
            fields = sorted({k for s in compared for k, v in s.record.items() if isinstance(v, (str, int)) and k != 'files'})
            raise MeasureError(f'compare: units={units!r} is empty for every compared sample; registry fields: {fields}')
    rows = [{'sample': s.name, 'value': by_sample[s.name], 'condition': cond_of(s), 'unit': s.unit_for(units),
             'unit_basis': s.unit_basis_for(units), 'stratum': s.stratum(field_name) if field_name else '',
             'pair_with': s.pair_with} for s in compared]
    design = {'reference': reference, 'conditions': list(conditions), 'strata_field': field_name,
              'within': within, 'level': level, 'order': series_order(series, compared, cond_of),
              'series': series if series.get('by') and not within else None,
              'units': {c: sorted({s.unit_for(units) for s in compared if cond_of(s) == c}) for c in [reference, *conditions]},
              'unit_source': units, 'unit_line': unit_line(compared, units),
              'pairs': [(s.name, s.pair_with) for s in compared if s.pair_with and cond_of(s) in conditions],
              'not_in_registry': unknown, 'own_unit': own_unit}
    return rows, design, compared


def series_order(series, compared, cond_of):
    """{field, levels} of the compared conditions in the order of the registry's series time (series: time), when
    three or more are compared and each has one numeric value of that field; else None (compare then reads no trend)."""
    field = series.get('time')
    if not field:
        return None
    times = {}
    for s in compared:
        times.setdefault(cond_of(s), set()).add(s.record.get(field))
    try:
        at = {c: float(next(iter(v))) for c, v in times.items() if len(v) == 1}
    except (TypeError, ValueError):
        return None
    if len(at) < 3 or len(at) < len(times) or len(set(at.values())) < len(at):
        return None
    return {'field': field, 'levels': sorted(at, key=at.get)}


def unit_problems(design, compared, has_p):
    """The unit gates of a comparison: no unit registered while a p rests on the units (the libraries are counted),
    and samples that are their own unit for want of the units= field."""
    problems = []
    counted = unregistered_conditions(compared) if design['unit_source'] == 'registry' else ''
    if counted and has_p:
        # said plainly that no unit is registered and that the libraries are counted as units (a run read an earlier
        # wording as the registry having checked the libraries)
        problems.append(gates.problem(
            'design', 'units', f'No unit is registered for {counted}: libraries are counted as units, so n is the '
            'number of libraries; the registry does not say whether they are independent biological replicates.',
            'if they are technical repeats or libraries of one source, n is larger than the number of independent units '
            'and the p is too small',
            "units='pooled' averages a condition's replicate libraries into one unit; units=<registry field> takes the "
            'unit from a field', measure='compare'))
    if design.get('own_unit'):
        problems.append(gates.problem(
            'design', 'units field', f'Without the field {design["unit_source"]}, each is its own unit: '
            + ', '.join(design['own_unit']) + '.', 'these samples count as separate units', "give units= another "
            "field, or units='pooled'; say which unit each p counts", n=len(design['own_unit']), items=design['own_unit'], measure='compare'))
    return problems
