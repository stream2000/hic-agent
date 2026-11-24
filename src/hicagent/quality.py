"""The quality facts of a product (DESIGN-QUALITY §2), built from what the product already says.

`Contract.quality` is a read-time record, not an object fact: object ids hash type, content and provenance, reuse keys hash
only the facts a step lists in `reads_facts`, operator versions hash the operator spec; a record assembled from what the
objects already carry, with the producer-side mapping in the set's `quality.yaml` (`facts:`), moves none of them. The
consumer side (`requires:`) is read by the planner, which compiles each requirement into check rows of the generic `quality`
check, and by the plan page; `quality.yaml`'s hash is part of the query version (DESIGN-QUALITY §2.1, §3).

What is recorded, and who decides it:
- `converged`: per weight column of a matrix, `{value, tol, iterations, method, cap_reached}`: the reader's, from the
  cooler weight attributes (`iterations` and `cap_reached` when the file records them, else None). A stored .hic vector has
  no flag, so a .hic contract records none.
- `finite_fraction`: the share of bins that have a finite value, on the grid asked for (its bin size and chromosomes): the
  reader's for a stored weight column or vector (`Contract.finite_fraction`), the producing operator's for a table or a
  track (`facts:`: a stat or a fact the output already writes).
- `orientation`: the producer's correlations (`rho_from`: facts of the track) per unit; the check's verdict is a later stage.
- `fraction_retained`: per chromosome of each fit, the share of its bins a fit kept (`from: fact`: a list of {sample, fit, chrom,
  n_bins_chosen, n_bins_retained, fraction_retained} the producer writes); the units are the chromosomes.

`quality.yaml` `facts:` maps `<operator>.<output>` to the facts that output holds:
  compartment_call.track: {orientation: {rho_from: [gc_correlation], unit: region}, finite_fraction: {from: track_column, column: E1}}
  bin_signal.bins:        {finite_fraction: {from: stats, key: fraction_covered}}
  trans_gaussian_hmm.fits: {converged: {from: fact, key: fit_diagnostics}}
`from: stats` reads the output's stats, `from: fact` its fact of that name; `from: track_column` (a column of the output's own
table) is assembled at read time from the table itself (`track_fraction`, by `FactView.quality_units`), since `produced` sees no file."""
from __future__ import annotations

FACTS = ('converged', 'finite_fraction', 'orientation', 'fraction_retained')
SOURCES = {'stats': 'key', 'fact': 'key', 'track_column': 'column'}
# the keys a producer declaration of each fact may carry
DECLARES = {'converged': {'from', 'key', 'column'}, 'finite_fraction': {'from', 'key', 'column'},
            'orientation': {'rho_from', 'unit', 'result_from'}, 'fraction_retained': {'from', 'key', 'column'}}


def facts_problems(table, outputs, checks):
    """[problem] of a `facts:` mapping. outputs: {operator: [its output names]}; checks: the library's check names."""
    if not isinstance(table, dict):
        return ['quality.yaml: facts must be a mapping of <operator>.<output> to the facts that output holds']
    problems = []
    for where, declared in table.items():
        operator, _, output = str(where).partition('.')
        if operator not in outputs:
            problems.append(f'quality.yaml facts {where}: no operator {operator!r}')
            continue
        if output not in outputs[operator]:
            problems.append(f'quality.yaml facts {where}: operator {operator!r} has no output {output!r} '
                            f'(it has {", ".join(sorted(outputs[operator]))})')
            continue
        if not isinstance(declared, dict) or not declared:
            problems.append(f'quality.yaml facts {where}: give a mapping of the facts it holds ({", ".join(FACTS)})')
            continue
        for fact, how in declared.items():
            at = f'quality.yaml facts {where}.{fact}'
            if fact not in FACTS:
                problems.append(f'{at}: no fact {fact!r} a producer declares (one of {", ".join(FACTS)})')
            elif not isinstance(how, dict):
                problems.append(f'{at}: give a mapping')
            elif extra := sorted(set(how) - DECLARES[fact]):
                problems.append(f'{at}: no key {extra[0]!r} (one of {", ".join(sorted(DECLARES[fact]))})')
            elif fact == 'orientation':
                rho = how.get('rho_from')
                if not (isinstance(rho, list) and rho and all(isinstance(r, str) for r in rho)):
                    problems.append(f'{at}: rho_from is a list of the track facts that hold the correlations')
                if not isinstance(how.get('unit'), str):
                    problems.append(f'{at}: name the unit the correlations are per (unit)')
                result = how.get('result_from')
                if result is not None and not (isinstance(result, dict) and result.get('check') in checks):
                    problems.append(f'{at}: result_from is {{check: <a check of the library>}}')
            else:
                source = how.get('from')
                if source not in SOURCES:
                    problems.append(f'{at}: from is one of {", ".join(SOURCES)}')
                elif not isinstance(how.get(SOURCES[source]), str):
                    problems.append(f'{at}: from {source} names a {SOURCES[source]}')
    return problems


# what a requirement may name: the criterion keys each fact answers to, the consequences, and the `on:` forms
CRITERIA = {'converged': {'value'}, 'finite_fraction': {'above'}, 'orientation': {'min_abs_rho'}, 'fraction_retained': {'above'}}
CONSEQUENCES = ('unchecked', 'refuse')      # withhold is declared in the design and built with stage 3, when a row needs it
# `readers_of`: the steps that read a matrix's balancing weights; `carried`: every step that reads an object whose producer
# declares the requirement's fact in `facts:`; `slot` only narrows the slots. No list of measures or operators: a list is a way for
# a consumer to be left out without anyone saying so.
ON_FORMS = ('readers_of', 'carried', 'slot')
REQUIRE_KEYS = {'id', 'on', 'fact', 'criterion', 'source', 'consequence', 'remedy', 'units', 'sensitivity'}
READERS = ('weight',)           # what `readers_of:` may name: the steps that read a matrix's balancing weights


def requires_problems(requires, *, measures=(), operators, outputs, checks, facts=None, types=None):
    """[problem] of the `requires:` list. operators: {name: [input slots]}; outputs: {operator: [output names]}; checks: the
    library's check names (the generic `quality` check must be there); facts: the `facts:` mapping (what `carried` is read
    against); types: {'inputs': {operator: {slot: type}}, 'outputs': {operator: {output: type}}} (for the slot check below)."""
    if not isinstance(requires, list):
        return ['quality.yaml: requires must be a list of requirements']
    problems = [] if 'quality' in checks else ['quality.yaml: requires needs the generic check `quality` in checks/']
    seen = set()
    for i, entry in enumerate(requires):
        at = f'quality.yaml requires[{i}]'
        if not isinstance(entry, dict):
            problems.append(f'{at}: give a mapping')
            continue
        at = f'quality.yaml requires {entry.get("id") or i}'
        if extra := sorted(set(entry) - REQUIRE_KEYS):
            problems.append(f'{at}: no key {extra[0]!r} (one of {", ".join(sorted(REQUIRE_KEYS))})')
        if not isinstance(entry.get('id'), str) or entry['id'] in seen:
            problems.append(f'{at}: give a unique id (the name its check rows and units go by)')
        seen.add(entry.get('id'))
        fact = entry.get('fact')
        if fact not in CRITERIA:
            problems.append(f'{at}: no fact {fact!r} a requirement can name (one of {", ".join(CRITERIA)})')
        else:
            criterion = entry.get('criterion')
            if not (isinstance(criterion, dict) and len(criterion) == 1 and set(criterion) <= CRITERIA[fact]):
                problems.append(f'{at}: criterion of {fact} is one of {", ".join("{" + k + ": <value>}" for k in sorted(CRITERIA[fact]))}')
        if entry.get('consequence') not in CONSEQUENCES:
            problems.append(f'{at}: consequence is one of {", ".join(CONSEQUENCES)} (withhold is built with stage 3)')
        if entry.get('consequence') == 'refuse' and not entry.get('remedy'):
            problems.append(f'{at}: refuse needs a remedy (what the caller can do)')
        if not (isinstance(entry.get('source'), dict) and entry['source']):
            problems.append(f'{at}: give the criterion\'s source ({{paper: …}} or {{library: <the reason>}})')
        if not isinstance(entry.get('units'), str):
            problems.append(f'{at}: units names what is counted ("oriented units")')
        on = entry.get('on')
        if not isinstance(on, dict) or len(set(on) & {'readers_of', 'carried'}) != 1 or set(on) - set(ON_FORMS):
            problems.append(f'{at}: on is readers_of or carried (a requirement applies by what the consumer reads, not by a list '
                            'of measures or operators), and optionally slot')
            continue
        slots = [on['slot']] if isinstance(on.get('slot'), str) else on.get('slot') or []
        if on.get('readers_of') is not None and on['readers_of'] not in READERS:
            problems.append(f'{at}: readers_of is one of {", ".join(READERS)}')
        for slot in slots:
            if not any(slot in have for have in operators.values()):
                problems.append(f'{at}: on matches no step: no operator has an input slot {slot!r}')
        if on.get('carried'):
            where = {w for w, declared in (facts or {}).items() if fact in (declared or {})}
            if facts is not None and not where:
                problems.append(f'{at}: carried matches no step: no producer in facts: declares {fact!r}')
            elif slots and types:
                # a narrowing by slot may not leave a consumer of a carrying object out
                carried_types = {(types['outputs'].get(w.partition('.')[0]) or {}).get(w.partition('.')[2]) for w in where} - {None}
                for operator, by_slot in sorted(types['inputs'].items()):
                    for slot, kind in by_slot.items():
                        if kind in carried_types and slot not in slots:
                            problems.append(f'{at}: {operator}.{slot} reads a {kind} that a producer declares {fact!r} for, and '
                                            'the requirement does not reach it (add the slot, or drop the narrowing)')
    return problems


def quality_problems(document, outputs, checks, *, measures=(), operators=None, types=None):
    """[problem] of a whole `quality.yaml`: a mapping of `facts:` (the producers') and `requires:` (the consumers'); the
    facts pass facts_problems and the requirements requires_problems."""
    if not isinstance(document, dict):
        return ['quality.yaml: expected a mapping with facts: and requires:']
    extra = sorted(set(document) - {'facts', 'requires'})
    problems = [f'quality.yaml: no key {extra[0]!r} (facts: and requires:)'] if extra else []
    problems += facts_problems(document.get('facts') or {}, outputs, checks)
    if 'requires' in document:
        problems += requires_problems(document['requires'], operators=operators if operators is not None else {n: () for n in outputs},
                                      outputs=outputs, checks=set(checks), facts=document.get('facts') or {}, types=types)
    return problems


def converged_record(column, attrs):
    """The `converged` fact of one weight column from its cooler attributes (NaN already cleaned to None)."""
    attrs = attrs or {}
    return {'value': attrs.get('converged'), 'tol': attrs.get('tol'), 'iterations': attrs.get('iterations'),
            'method': 'ICE' if column == 'weight' else column, 'cap_reached': attrs.get('cap_reached')}


def converged_of(weights):
    """{column: converged fact} of a contract's weight columns (none: {})."""
    return {column: converged_record(column, attrs) for column, attrs in (weights or {}).items() if attrs}


def fraction_record(counts, bin_size, chroms):
    """The `finite_fraction` fact of reader counts ({n_bins, n_finite, by_chrom: {chromosome: [bins, finite]}}) on the grid
    named: its bin size and chromosomes (as the file spells them). None when there are no counts."""
    if not counts:
        return None
    n, finite = counts['n_bins'], counts['n_finite']
    return {'grid': {'bin_size': None if bin_size is None else int(bin_size), 'chroms': list(counts['by_chrom'])},
            'value': finite / n if n else None, 'n_bins': n, 'n_finite': finite,
            'per_unit': {c: (f / b if b else None) for c, (b, f) in counts['by_chrom'].items()}}


def produced(identity, table):
    """The facts a computed object holds that its producing operator declares (`table`: the `facts:` mapping), read from the
    object's own stats and facts: {fact: record}. {} for an object nothing is declared for."""
    provenance = (identity or {}).get('provenance') or {}
    declared = (table or {}).get(f'{provenance.get("operator")}.{provenance.get("output")}')
    if not declared:
        return {}
    facts = identity.get('facts') or {}
    stats = provenance.get('stats') or {}
    out = {}
    for fact, how in declared.items():
        if fact == 'orientation':
            rho = {name: (facts.get(name) or {}).get('value') for name in how['rho_from'] if name in facts}
            if rho:
                out[fact] = {'rho': rho, 'unit': how['unit']}
        elif how['from'] == 'stats' and stats.get(how['key']) is not None:
            out[fact] = {'value': stats[how['key']], 'from': f'stats.{how["key"]}'}
        elif how['from'] == 'fact' and how['key'] in facts:
            out[fact] = {'value': (facts[how['key']] or {}).get('value'), 'from': f'fact.{how["key"]}'}
    return out


# ---- the requirements, evaluated -------------------------------------------------------------------------------------

def units_of(fact, record, label, finite=None):
    """[(unit, value)] of one object's `fact` record (an item of `Contract.quality`): the units the requirement judges and what
    each measured. label: the object's name (its sample). finite: {region: finite E1 bins} of an E1 track (see finite_bins); a
    region with none is not a unit (no readout reads it), one with some but an undefined correlation stays. An object that
    holds no such fact has no units, and nothing is claimed for it."""
    if fact == 'converged':
        out = []
        for column, item in (record or {}).items():
            value = item.get('value')
            if isinstance(value, list):     # one flag per chromosome (cooler balance --cis-only): the column holds only if all do
                known = [v for v in value if v is not None]
                item = dict(item, value=all(known) if known else None, per_chromosome=value)
            if item.get('value') is not None:
                out.append((f'{label} {column}', dict(item)))
        return out
    if fact == 'finite_fraction':
        return [(label, dict(record))] if record and record.get('value') is not None else []
    if fact == 'fraction_retained':
        # one unit per chromosome of each fit: the producer's list of {sample, fit, chrom, n_bins_chosen, n_bins_retained, fraction_retained}
        return [(f"{label} {item.get('fit')} {item['chrom']}" if item.get('fit') else f"{label} {item['chrom']}",
                 {'value': item['fraction_retained'], 'chrom': item['chrom'], 'fit': item.get('fit'), 'sample': label,
                  'n_bins_chosen': item.get('n_bins_chosen'), 'n_bins_retained': item.get('n_bins_retained')})
                for item in ((record or {}).get('value') or []) if item.get('fraction_retained') is not None]
    if fact == 'orientation':
        by_basis = (record or {}).get('rho') or {}
        name = next((n for n in ('gene_density_correlation', 'gc_correlation') if by_basis.get(n)), None)
        if name is None:
            return []
        basis = 'gene density' if name == 'gene_density_correlation' else 'GC'
        return [(f'{label} {region}', {'rho': (values or {}).get('E1'), 'basis': basis, 'region': region, 'sample': label})
                for region, values in by_basis[name].items()
                if (finite or {}).get(region, 1) > 0]       # a region with no finite E1 is read by no readout: not a unit
    return []


def track_fraction(identity, path, table):
    """The `finite_fraction` fact of a track the producer declares `from: track_column` (the library's evaluable bin: a bin whose
    column, E1 for an E1 track, is finite): {value, n_bins, n_finite, from}, read from the object's own table; None for an object
    nothing is declared for, a table that cannot be read, or one with no row."""
    provenance = (identity or {}).get('provenance') or {}
    how = (((table or {}).get(f'{provenance.get("operator")}.{provenance.get("output")}') or {}).get('finite_fraction') or {})
    if how.get('from') != 'track_column':
        return None
    column = how['column']
    try:
        import pandas as pd
        frame = (pd.read_parquet(path, columns=[column]) if str(path).endswith('.parquet')
                 else pd.read_csv(path, sep='\t', usecols=[column]))
    except Exception:       # a table that cannot be read says nothing of its bins
        return None
    n = len(frame)
    if not n:
        return None
    finite = int(pd.to_numeric(frame[column], errors='coerce').notna().sum())
    return {'value': finite / n, 'n_bins': n, 'n_finite': finite, 'from': f'track_column.{column}'}


def finite_bins(identity, path):
    """{region: number of bins with a finite E1} of an E1 track, from the track's own table and the regions its facts record
    (view rows [chrom, start, end, name]); None when either is not there (every region then counts as read)."""
    try:
        import pandas as pd
        regions = ((identity.get('facts') or {}).get('regions') or {}).get('value', {}).get('regions')
        if not regions:
            return None
        table = (pd.read_parquet(path, columns=['chrom', 'start', 'end', 'E1']) if str(path).endswith('.parquet')
                 else pd.read_csv(path, sep='\t', usecols=['chrom', 'start', 'end', 'E1']))
        table['chrom'] = table['chrom'].astype(str)
        good = table[table['E1'].notna()]
        return {str(name): int(((good['chrom'] == str(chrom)) & (good['start'] < end) & (good['end'] > start)).sum())
                for chrom, start, end, name in regions}
    except Exception:       # a table that cannot be read is not evidence that a region has no value
        return None


def meets(fact, criterion, value):
    """Whether one unit's measured `value` (a dict of units_of) meets the requirement's criterion; a number that is missing
    does not meet it."""
    (key, wanted), = criterion.items()
    if key == 'min_abs_rho':
        rho = value.get('rho')
        return isinstance(rho, (int, float)) and rho == rho and abs(rho) >= wanted
    got = value.get('value')
    if key == 'above':
        return isinstance(got, (int, float)) and got > wanted
    return got == wanted


def _say(fact, criterion, value):
    (key, wanted), = criterion.items()
    if key == 'min_abs_rho':
        rho = value.get('rho')
        return (f"orientation is not established: |ρ| {abs(rho):.3g} with {value['basis']}, below {wanted:g}"
                if isinstance(rho, (int, float)) and rho == rho else
                f"orientation is not established: the correlation with {value['basis']} is undefined")
    if fact == 'fraction_retained':
        return (f"{value['chrom']} kept {value.get('n_bins_retained')} of {value.get('n_bins_chosen')} bins in the "
                f"{value.get('fit') or 'fit'} ({value['value']:.0%}), not above {wanted:.0%}")
    if fact == 'converged':
        return (f"the balance did not converge (tol {value.get('tol')}"
                + (f", {value['iterations']} iterations" if value.get('iterations') is not None else '') + ')')
    return f"{fact} is {value.get('value')}, not {'above' if key == 'above' else 'equal to'} {wanted}"


def judge(units, params):
    """[(unit, result, measured, required, reason)] of a requirement over units_of's units: `pass`, or the consequence's result
    for the failing unit (`unchecked`: used and named; `unavailable`: the branch cannot be answered, the reason is the remedy).
    params: the check row's parameters {fact, criterion, consequence, remedy?, source?}."""
    fact, criterion = params['fact'], params['criterion']
    required = f'{fact}: {", ".join(f"{k} {v}" for k, v in criterion.items())}'
    out = []
    for unit, value in units:
        if meets(fact, criterion, value):
            out.append((unit, 'pass', value, required, ''))
        elif params['consequence'] == 'refuse':
            remedy = params.get('remedy') or ''
            try:
                remedy = remedy.format_map({**{k: '?' for k in ('value', 'n_bins')}, **value})
            except (KeyError, ValueError, IndexError):
                pass
            out.append((unit, 'unavailable', value, required, f'{unit}: {_say(fact, criterion, value)}; {remedy}'))
        else:
            out.append((unit, 'unchecked', value, required, _say(fact, criterion, value)))
    return out


def object_record(library, store, object_id, requirements):
    """{requirement id: [[unit, result, measured]]}: what the requirements say of the units one object holds, judged by the same
    code the `quality` check runs (`judge` over `units_of`). It is the pseudo-fact `quality` of an input a step lists in `reads_facts`:
    the executor hands it to the step and `reuse_key` hashes it, so a step that reports the judgments (measure_summary) is a function
    of its inputs and parameters, whatever the criterion or the stored measurements say. requirements: [{id, fact, criterion,
    consequence}] as the planner copied them to the step."""
    from .checks import FactView
    view = FactView({'objects': [object_id]}, store, getattr(library, 'quality', None))
    out = {}
    for r in requirements:
        verdicts = judge(view.quality_units(r['fact']), {'fact': r['fact'], 'criterion': r['criterion'], 'consequence': r['consequence']})
        out[r['id']] = [[unit, result, measured] for unit, result, measured, *_ in verdicts]
    return out


def row_record(spec, result):
    """What a `quality` check row carries for the pages (the card's "Rests on k of n …" line reads it from the receipt):
    which requirement and fact, the criterion, the units' name, how many units meet it and the ones that do not, with what
    was measured. A record of the verdicts the check gave; nothing is computed here."""
    params = spec['params']
    verdicts = result.get('verdicts') or []
    failing = [{'unit': v['unit'], 'result': v['result'], 'reason': v.get('reason') or '', 'measured': v.get('measured')}
               for v in verdicts if v['result'] != 'pass']
    return {'requirement': spec.get('requirement'), 'fact': params['fact'], 'criterion': params['criterion'],
            'consequence': params['consequence'], 'units': params['units'], 'n': len(verdicts),
            'k': len(verdicts) - len(failing), 'not_established': failing,
            'met': [v['unit'] for v in verdicts if v['result'] == 'pass']}



# ---- the card's interim line (DESIGN-QUALITY §3.3, until measure_summary carries the record) ----

SHOWN = 8       # failing units named in the line; the rest are counted


def _criterion_text(fact, criterion, bases):
    (key, wanted), = criterion.items()
    if key == 'min_abs_rho':
        return f'{fact}: |ρ| ≥ {wanted:g}' + (f' with {" / ".join(sorted(bases))}' if bases else '')
    if fact == 'converged':
        return 'converged'
    if fact == 'fraction_retained':
        return f'fraction of its bins a chromosome keeps in the fit above {wanted:g}'
    return f'{fact} {"above" if key == "above" else "="} {wanted}'


def _undefined(fact, failing):
    """Whether a failing unit is one whose correlation is undefined (finite E1 values, no rho), as against a weak one."""
    measured = failing.get('measured') if isinstance(failing.get('measured'), dict) else {}
    rho = measured.get('rho')
    return fact == 'orientation' and not (isinstance(rho, (int, float)) and rho == rho)


def _unit_text(fact, failing):
    measured = failing.get('measured') if isinstance(failing.get('measured'), dict) else {}
    if fact == 'orientation':
        return f"{failing['unit']} ρ {measured['rho']:.3g}"
    return failing['unit']


def _undefined_clause(failing):
    """'ρ undefined (too few bins): chr21_p, chr22_p in 14 samples': the units whose correlation is undefined, grouped by region
    (regions in as many samples as each other are said together)."""
    samples = {}
    for unit in failing:
        measured = unit['measured'] if isinstance(unit.get('measured'), dict) else {}
        samples.setdefault(measured.get('region') or unit['unit'], set()).add(measured.get('sample') or unit['unit'])
    by_count = {}
    for region in sorted(samples):
        by_count.setdefault(len(samples[region]), []).append(region)
    said = [f"{', '.join(regions)} in {n} sample{'s' if n != 1 else ''}" for n, regions in sorted(by_count.items(), reverse=True)]
    return 'ρ undefined (too few bins): ' + '; '.join(said)


def rests_on_quality_line(rows, measure, always=('orientation',)):
    """['Rests on k of n <units> (<fact>: <criterion>); not established: <unit value>, …'] for the `quality` check rows (a card's
    receipt rows) whose requirement reached `measure` (the row's `quality.measures`): one line per requirement. Orientation is
    always said (every readout of an E1 sign says on how many oriented units it rests); the other facts only when some unit
    does not meet them. Read from the engine's record of verdicts, not computed again."""
    by_requirement = {}
    for row in rows or []:
        record = row.get('quality')
        if record and measure in (record.get('measures') or []) and record.get('consequence') == 'unchecked' and record.get('n'):
            by_requirement.setdefault(record['requirement'], []).append(record)
    lines = []
    for records in by_requirement.values():
        first = records[0]
        fact, failing = first['fact'], {}
        for record in records:
            for unit in record['not_established']:
                failing.setdefault(unit['unit'], unit)
        met = {unit for r in records for unit in r.get('met') or []} - failing.keys()      # a unit read through two rows counts once
        n, k = len(met) + len(failing), len(met)
        if not failing and fact not in always:
            continue
        weak = [failing[unit] for unit in sorted(failing) if not _undefined(fact, failing[unit])]
        undefined = [failing[unit] for unit in sorted(failing) if _undefined(fact, failing[unit])]
        said = [_unit_text(fact, u) for u in weak]       # by name: the same line on every card and rerun
        bases = {u['measured']['basis'] for u in failing.values() if isinstance(u.get('measured'), dict) and u['measured'].get('basis')}
        line = f"Rests on {k} of {n} {first['units']} ({_criterion_text(fact, first['criterion'], bases)})"
        clauses = []
        if said:
            clauses.append('not established: ' + ', '.join(said[:SHOWN]) + (f' and {len(said) - SHOWN} more' if len(said) > SHOWN else ''))
        if undefined:
            clauses.append(_undefined_clause(undefined))
        if clauses:
            line += '; ' + '; '.join(clauses)
        lines.append(line)
    return lines
