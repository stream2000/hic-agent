"""describe(name): the page of a verified query or a measure, from its YAML. Plain text, written for the reader."""
import textwrap

from hicrun import catalog
from hicrun.result import fork_base, reading_name


def _para(text, indent=''):
    return textwrap.fill(' '.join(str(text).split()), 110, initial_indent=indent, subsequent_indent=indent)


def param_entry(key, entry):
    """One parameter as describe prints it: the measure's own definition, with the shared definition of the name
    (catalog.shared_parameters) filling what the measure leaves empty: its meaning (`says`), its source, and the text of
    each value it accepts (`choices` other than the default, and `alternatives` keys written with no text). A locked
    parameter is printed as defined. A number among the choices with no text is left to the choices list. Returns the
    entry with `alternatives` as a list of (value, text or None)."""
    entry = dict(entry) if isinstance(entry, dict) else {'default': entry}
    own = entry.get('alternatives') or {}
    shared = {} if entry.get('level') == 'locked' else (catalog.shared_parameters().get(key) or {})
    told = {str(k): v for k, v in (shared.get('alternatives') or {}).items()}
    for field in ('says', 'source'):
        entry[field] = entry.get(field) or shared.get(field)
    values = list(own) + [c for c in entry.get('choices') or [] if str(c) not in {str(v) for v in own}
                          and str(c) != str(entry.get('default'))]
    texts = [(v, own.get(v) or told.get(str(v))) for v in values]
    entry['alternatives'] = [(v, t) for v, t in texts if t or v in own or isinstance(v, bool) or not isinstance(v, (int, float))]
    return entry


def _param_lines(spec, keys):
    """Each parameter of `keys` once: its default and choices, its decision (why this value, what the other would do,
    when to change it) and auto rule when it has them, then its meaning, source and the text of each other value."""
    lines = []
    for key in keys:
        raw = spec[key] if isinstance(spec[key], dict) else {'default': spec[key]}
        entry = param_entry(key, raw)
        lines.append(f'  {key} = {entry.get("default")!r}' + (f'   (one of {entry["choices"]})' if entry.get('choices') else ''))
        if raw.get('decision'):
            lines.append(_para(raw['decision'], '      '))
        auto = raw.get('auto')
        if auto:
            needs = ', '.join(auto.get('needs') or [])
            lines.append(_para(f'rule: {auto["rule"]}' + (f' (source: {auto["source"]})' if auto.get('source') else ''),
                               '      '))
            if needs or 'fallback' in auto:
                lines.append(_para((f'reads: {needs}. ' if needs else '') + (f'Without it: {auto.get("fallback")!r}, '
                                   'reported as a problem of the call.' if 'fallback' in auto else ''), '      '))
        if entry.get('says'):
            lines.append(_para(entry['says'], '      '))
        if entry.get('source'):
            lines.append(_para(f'source: {entry["source"]}', '      '))
        for alt, why in entry['alternatives']:
            lines.append(_para(f'alternative {alt}: {why}' if why else f'alternative {alt}', '      '))
    return lines


def _items(value):
    return [value] if isinstance(value, str) else list(value or [])


def caution_lines(record):
    """`read_first`, the method notes and `limits` as one list, each text once (an exact repeat is left out)."""
    seen, out = set(), []
    for text in [*_items(record.get('read_first')), *method_lines(record), *_items(record.get('limits'))]:
        flat = ' '.join(str(text).split())
        if flat.lower() not in seen:
            seen.add(flat.lower())
            out.append(_para(f'- {flat}', '  '))
    return out


def output_lines(record):
    """The output tables: each table with its file, then one line per column with what it holds."""
    out = []
    for table, spec in (record.get('outputs') or {}).items():
        spec = spec if isinstance(spec, dict) else {'file': spec}
        out.append(f'  {table} ({spec.get("file", table)})')
        for col, text in (spec.get('columns') or {}).items():
            out.append(_para(f'{col}: {text}', '      '))
        if spec.get('id_columns'):
            out.append(_para(f'rows named by: {", ".join(spec["id_columns"])} (other text columns are facts of a row)',
                             '      '))
        for k, v in spec.items():
            if k not in ('file', 'columns', 'id_columns'):
                out.append(_para(f'{k}: {v}', '      '))
    return out


def reading_lines(record):
    """`readings:` as the page prints it: the main reading, then each reading to read beside it."""
    spec = record['readings']
    summary = (record.get('summary') or {}).get('table')

    def where(r):
        table = r.get('table') or summary
        file = 'values.tsv' if table == summary and not r.get('where') else \
            ((record.get('outputs') or {}).get(table) or {}).get('file', table)
        rows = ', '.join(f'{k}={v}' for k, v in (r.get('where') or {}).items())
        return f'{r["column"]} in {file}' + (f' (rows {rows})' if rows else '')

    def against(r):
        return (f' Each {r["ranks"]} is set against the one {r["against"]}= names (every row against it first, then '
                'the other pairs).' if r.get('against') else '')
    main = spec['main']
    out = [_para(f'Main reading: {where(main)}' + (f': {main["answers"]}' if main.get('answers') else '') + against(main))]
    for a in spec.get('also') or []:
        out.append(_para(f'Main reading of another comparison: {where(a)}' + (f': {a["answers"]}' if a.get('answers')
                                                                              else '') + against(a)
                         + ' (printed as a Main line when the call makes it; not set against the main reading)', '  '))
    for b in spec.get('beside') or []:
        out.append(_para(f'Read beside it: {where(b)}' + (f': {b["answers"]}' if b.get('answers') else '')
                         + (f' (differs by {b["differs_by"]}'
                            + (f'; another way to read {reading_name(b["of"])}' if b.get('of') else '') + ')'
                            if b.get('differs_by') else ''), '  '))
    for a in spec.get('across') or []:
        file = ((record.get('outputs') or {}).get(a['table']) or {}).get('file', a['table'])
        rows = ', '.join(f'{k}={v}' for k, v in (a.get('where') or {}).items())
        base = a.get('of') or main
        base_column = base.get('column') if isinstance(base, dict) else base
        against_text = (f', set against {reading_name(base)}' if base_column != a['column'] else '') + (
            '' if a.get('param') else f' at {a["by"]} {a["at"]}')
        out.append(_para(f'Read along {a.get("param") or a["by"]}: {a["column"]} in {file}'
                         + (f' (rows {rows})' if rows else '') + against_text + f': {a["answers"]}.', '  '))
    if spec.get('across'):
        out.append(_para('Each of these holds its column at every value of the choice in its table, set against the '
                         'rows at the call\'s value; a value whose rows point the other way, or are apart from 0 where '
                         'those are not, is reported as a problem (depends on choice) with every value\'s numbers.', '  '))
    signed = []         # the forks set against their base by direction, as result.readings sets them
    for b in spec.get('beside') or []:
        base = fork_base(spec, b)
        if base is None:
            continue
        same = (b.get('table') or summary) == (base.get('table') or summary)
        if not (spec.get('change') or (b['column'] == base['column'] and same
                                       and (b.get('where') or {}) != (base.get('where') or {}))):
            continue
        counts = ((b.get('test') or {}).get('binomial')) or ((base.get('test') or {}).get('binomial'))
        how = ('its sign read the other way' if b.get('sense') == 'opposite' else
               'which of the two counts is larger' if counts else 'sign')
        rows = lambda r: f' (rows {", ".join(f"{k}={v}" for k, v in r["where"].items())})' if r.get('where') else ''
        signed.append(f'{b["column"]}{rows(b)} against {base["column"]}{rows(base)} ({how})')
    if signed:
        out.append(_para('Set against each other by direction: ' + '; '.join(signed) + '. Where they point opposite '
                         'ways, or only one of them is apart from 0, the call reports it as a problem (depends on '
                         'choice): give the reading the question asks for and say why, or both where the question '
                         'does not settle it, and say which reading each claim uses.', '  '))
    return out


def region_line(record):
    """A pointer to the region figure on the card of a measure that reads maps and does not draw a region itself."""
    inputs = set(record.get('inputs') or {})
    if not inputs & {'map', 'maps'} or record.get('depth_line', True) is False or 'region' in (record.get('parameters') or {}):
        return ''
    known = catalog.measures()
    if 'contact_map' not in known:
        return ''
    return ("Region figure: hic.measure('contact_map', ds, samples=[...], region='chrN:start-end', resolution=<bp>) draws "
            "these maps at a locus (values='oe'; equal_depth=True when their depths differ)"
            + ("; contact_map_ratio gives the log2 ratio to a reference condition" if 'contact_map_ratio' in known else '')
            + '.')


def method_lines(record):
    """One line per method note the definition applies (`methods:`): its title and the reading to report."""
    out = []
    for name in record.get('methods') or []:
        note = catalog.methods().get(name)
        if note is None:
            out.append(f'Method note {name}: not in this asset set.')
            continue
        out.append(' '.join(f'Method note {name} ({note.get("title", name)}): {note.get("report", "")} '
                            f'(hic describe {name})'.split()))
    return out


def _describe_method(name, r):
    lines = [f'{r.get("title", name)}  [method note {name}]',
             _para(f'Its report, the reading to give, is on hic describe {name}.'), '', _para(r.get('says', '')), '']
    for key, head in (('approach', 'Settled approach:'), ('deviate', 'When to deviate:')):
        items = r.get(key) or []
        items = [items] if isinstance(items, str) else items
        if items:
            lines += [head, *[_para(f'- {x}', '  ') for x in items], '']
    users = catalog.applied_by(name)
    lines += [_para('Applied by: ' + (', '.join(users) if users else 'no measure or query yet')), '']
    if r.get('sources'):
        lines += ['Sources:', *[_para(f'- {x}', '  ') for x in r['sources']], '']
    lines.append(f'Definition: {r["_path"]}')
    return '\n'.join(lines)


def section_reading_lines(record):
    """A query's `readings_by_section`: per part of its result answer block, the main reading and the readings beside
    it, each with the step whose table holds it."""
    out = []
    for section, spec in (record.get('readings_by_section') or {}).items():
        spec = spec or {}

        def where(r):
            rows = ', '.join(f'{k}={v}' for k, v in (r.get('where') or {}).items())
            return (f'{r["column"]} (step {r.get("step")}' + (f', table {r["table"]}' if r.get('table') else '')
                    + (f', rows {rows}' if rows else '') + ')')
        main = spec.get('main') or {}
        if main:
            out.append(_para(f'{section}: main reading {where(main)}' + (f': {main["answers"]}' if main.get('answers') else ''), '  '))
        for a in spec.get('also') or []:
            out.append(_para(f'main reading of another question {where(a)}' + (f': {a["answers"]}' if a.get('answers') else ''),
                             '      '))
        for b in spec.get('beside') or []:
            out.append(_para(f'beside it {where(b)}' + (f': {b["answers"]}' if b.get('answers') else '')
                             + (f' (differs by {b["differs_by"]})' if b.get('differs_by') else ''), '      '))
    return ['Readings by part of the result answer block:', *out] if out else []


def describe(*names, detail=False):
    """An asset in two parts. By default, for deciding which assets to use: what tells the candidates apart
    (catalog.brief_text: what each answers and what not, a query's steps; a method note's report). detail=True, for
    running one: the definition page of each name, read before writing its call, without what the first part gives
    (a query's steps are given in full here, by measure name there)."""
    if not detail:
        return catalog.brief_text(names)
    return '\n\n'.join(_describe(name) for name in names)


def _describe(name):
    """The page in the order a call is composed: what it does, the parameters the question sets, the decisions, the
    readings, what to read first (cautions, method notes, limits), the call (inputs, depth), the other parameters, the
    output tables, the sources, the cost and where the definition is. Each thing is said once, and what the first part
    gives (what it answers and what not) is left to it; a query's steps are here in full, the first part names their
    measures."""
    kind, r = catalog.get(name)
    if kind == 'method':
        return _describe_method(name, r)
    lines = [f'{r.get("title", name)}  [{kind} {name}]',
             _para(f'For writing the call of this asset. Choosing among assets is done on hic describe {name}: '
                   'what it answers and what not' + (', and the measures it runs' if kind == 'query' else '') + '.'),
             '', _para(r.get('says', '')), '']
    if kind == 'query' and r.get('answers'):
        lines += ['Answers questions like:', *[f'  - {x}' for x in r['answers']], '']
    spec = r.get('parameters') or {}
    question = [k for k, v in spec.items() if isinstance(v, dict) and v.get('level') == 'question']
    decided = [k for k, v in spec.items() if isinstance(v, dict) and (v.get('decision') or v.get('auto'))
               and k not in question]
    rest = [k for k in spec if k not in question and k not in decided]
    if question:
        lines += ['Set for your question (each with its options):', *_param_lines(spec, question), '']
    if decided:
        lines += [f'Decisions in this {kind} (each call lists their values under Choices):',
                  *_param_lines(spec, decided), '']
    if r.get('readings'):
        lines += [*reading_lines(r), '']
    elif r.get('readings_by_section'):
        lines += [*section_reading_lines(r), '']
    elif r.get('robust'):
        lines += [_para(f'Robust reading: {r["robust"]}'), '']
    cautions = caution_lines(r)
    if cautions:
        lines += ['Read first (cautions, method notes, limits):', *cautions, '']
    if kind == 'query':
        lines += ['Call:', f'  hic.query({name!r}, ds, ...)   or   hic query {name} <dataset> key=value ...',
                  '  A query takes the parameters of this page only: label=, units=, depth_draws= and cores_per_job= '
                  'are options of hic.measure, and a query refuses them.']
        if r.get('steps'):
            lines += ['Steps (each a measure or comparison; all run by hic.query):',
                      *[_para(f'{i}. {step}', '  ') for i, step in enumerate(r['steps'], 1)]]
        lines.append('')
    else:
        lines += ['Call:', f'  hic.measure({name!r}, ds, samples=[...], <input>=<result or path>, <param>=<value>)',
                  "  every measure also takes units= ('registry' default, 'pooled', 'samples', a registry field) and, when "
                  'it reads maps, depth_draws= (equal-depth draws)',
                  f'  per {r.get("per", "sample")}; recipe {r["recipe"]} in image {r.get("image")}']
        if r.get('inputs'):
            lines += ['Inputs:', *[_para(f'{k}: {v}', '  ') for k, v in r['inputs'].items()]]
        lines.append('')
        if region_line(r):
            lines += [_para(region_line(r)), '']
        depth = r.get('depth_sensitive')
        if depth:
            draws = int(depth.get('draws', 0) or 0)
            lines += [_para(f'Depth: this measure follows depth. depth_draws default {draws}'
                            + (' (when the compared depths differ, every map is drawn to the lowest cis contacts and the '
                               'measure redone beside full depth)' if draws else '')
                            + f'; source: {depth.get("source", "")}'
                            + (f'; off because {depth["why_off"]}' if depth.get('why_off') else '')), '']
        if r.get('p_counts'):
            lines += [_para('p and q count: ' + '; '.join(f'{k} = {v}' for k, v in r['p_counts'].items())), '']
    if rest:
        lines += [('Other parameters' if question or decided else 'Parameters')
                  + ' (default unless you set one; unknown names are refused):', *_param_lines(spec, rest), '']
    if kind == 'measure' and r.get('outputs'):
        lines += ['Output tables (file) and their columns:', *output_lines(r), '']
    if r.get('sources'):
        lines += ['Sources:', *[_para('- ' + (', '.join(f'{k}: {v}' for k, v in x.items()) if isinstance(x, dict) else str(x)), '  ')
                                for x in r['sources']], '']
    cost = r.get('cost')
    if cost:
        lines += ['Cost: ' + ('; '.join(f'{k} {v}' for k, v in cost.items()) if isinstance(cost, dict) else str(cost)), '']
    lines.append(f'Definition: {r["_path"]}' + (f'; code: {catalog.recipe_path(r)}' if kind == 'measure' else
                                                f'; code: {catalog.query_code(r)}'))
    return '\n'.join(lines)
