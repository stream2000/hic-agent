"""describe(name): the page of a verified query or a measure, from its YAML. Plain text, written for the reader."""
import textwrap

from hicrun import catalog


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


def _param_lines(spec, keys=None, above=()):
    lines = []
    for key, entry in (spec or {}).items():
        if (keys is not None and key not in keys) or key in above:
            continue
        entry = param_entry(key, entry)
        line = f'  {key} = {entry.get("default")!r}'
        if entry.get('choices'):
            line += f'   (one of {entry["choices"]})'
        lines.append(line)
        if entry.get('says'):
            lines.append(_para(entry['says'], '      '))
        if entry.get('source'):
            lines.append(_para(f'source: {entry["source"]}', '      '))
        for alt, why in entry['alternatives']:
            lines.append(_para(f'alternative {alt}: {why}' if why else f'alternative {alt}', '      '))
    return lines


def decision_lines(record):
    """The parameters marked `decision:` and the `auto:` rules: value, why, when to change it."""
    out = []
    for key, entry in (record.get('parameters') or {}).items():
        if not isinstance(entry, dict) or not (entry.get('decision') or entry.get('auto')):
            continue
        out.append(f'  {key} = {entry.get("default")!r}' + (f'   (one of {entry["choices"]})' if entry.get('choices') else ''))
        if entry.get('decision'):
            out.append(_para(entry['decision'], '      '))
        auto = entry.get('auto')
        if auto:
            needs = ', '.join(auto.get('needs') or [])
            out.append(_para(f'rule: {auto["rule"]}' + (f' (source: {auto["source"]})' if auto.get('source') else ''),
                             '      '))
            if needs or 'fallback' in auto:
                out.append(_para((f'reads: {needs}. ' if needs else '') + (f'Without it: {auto.get("fallback")!r}, '
                                 'reported as a problem of the call.' if 'fallback' in auto else ''), '      '))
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

    main = spec['main']
    out = [_para(f'Main reading: {where(main)}' + (f': {main["answers"]}' if main.get('answers') else ''))]
    for b in spec.get('beside') or []:
        out.append(_para(f'Read beside it: {where(b)}' + (f': {b["answers"]}' if b.get('answers') else '')
                         + (f' (differs by {b["differs_by"]}' + (f'; another way to read {b["of"]}' if b.get('of')
                                                                    else '') + ')' if b.get('differs_by') else ''), '  '))
    if spec.get('change'):
        out.append(_para('These readings are changes: a beside reading of the other sign is reported as a problem '
                         '(depends on choice); report both and say which one each claim uses.', '  '))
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
    lines = [f'{r.get("title", name)}  [method note {name}]', '', _para(r.get('says', '')), '']
    for key, head in (('approach', 'Settled approach:'), ('report', 'Report:'), ('deviate', 'When to deviate:')):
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


def family_lines(record):
    """What a placed asset answers, what it does not, and its place in an analysis family (families.yaml)."""
    if not record.get('question'):
        return []
    out = [_para(f'Answers: {record["question"]}')]
    if record.get('not_for'):
        out.append(_para(f'Not for: {record["not_for"]}'))
    fams = catalog.families()
    for fam, aspect in catalog.placements(record):
        if fam in fams:
            aspects = aspect if isinstance(aspect, list) else [aspect]
            out.append(_para(f'Family: {fams[fam].get("title", fam)}, sub-question {", ".join(map(str, aspects))} '
                             f'(the other sub-questions and their assets: hic catalog {fam})'))
    return out + ['']


def describe(name):
    kind, r = catalog.get(name)
    if kind == 'method':
        return _describe_method(name, r)
    lines = [f'{r.get("title", name)}  [{kind} {name}]', '', *family_lines(r), _para(r.get('says', '')), '']
    items = r.get('read_first') or []
    items = [items] if isinstance(items, str) else items
    if items:
        lines += ['Read first:', *[_para(f'- {x}', '  ') for x in items]]
    lines += [_para(x) for x in method_lines(r)]
    decided = decision_lines(r)
    if decided:
        lines += ['Decisions in this measure (each call lists their values under Choices):', *decided]
    if r.get('readings'):
        lines += reading_lines(r)
    elif r.get('robust'):
        lines.append(_para(f'Robust reading: {r["robust"]}'))
    question = [k for k, v in (r.get('parameters') or {}).items() if isinstance(v, dict) and v.get('level') == 'question']
    if question:
        lines += ['Set for your question (each with its options; the other parameters are under Parameters):',
                  *_param_lines(r.get('parameters'), keys=question)]
    if items or r.get('robust') or r.get('readings') or decided or question or r.get('methods'):
        lines.append('')
    if kind == 'query':
        if r.get('answers'):
            lines += ['Answers questions like:', *[f'  - {x}' for x in r['answers']], '']
        if r.get('steps'):
            lines += ['Steps (each a measure or comparison; all run by hic.query):']
            for i, step in enumerate(r['steps'], 1):
                lines.append(_para(f'{i}. {step}', '  '))
            lines.append('')
        lines += ['Call:', f'  hic.query({name!r}, ds, ...)   or   hic query {name} <dataset> key=value ...', '']
    else:
        lines += [f'Per: {r.get("per", "sample")}  recipe: {r["recipe"]}  image: {r.get("image")}']
        if r.get('inputs'):
            lines += ['Inputs:', *[_para(f'{k}: {v}', '  ') for k, v in r['inputs'].items()]]
        if r.get('outputs'):
            lines += [f'Outputs (tables; columns after Limits): {", ".join(r["outputs"])}']
        lines += ['', 'Call:', f'  hic.measure({name!r}, ds, samples=[...], <input>=<result or path>, <param>=<value>)',
                  "  every measure also takes units= ('registry' default, 'pooled', 'samples', a registry field) and, when "
                  'it reads maps, depth_draws= (equal-depth draws)', '']
        if region_line(r):
            lines += [_para(region_line(r)), '']
        spec = r.get('depth_sensitive')
        if spec:
            draws = int(spec.get('draws', 0) or 0)
            lines += [_para(f'Depth: this measure follows depth. depth_draws default {draws}'
                            + (' (when the compared depths differ, every map is drawn to the lowest cis contacts and the '
                               'measure redone beside full depth)' if draws else '')
                            + f'; source: {spec.get("source", "")}' + (f'; off because {spec["why_off"]}' if spec.get('why_off') else '')), '']
        if r.get('p_counts'):
            lines += [_para('p and q count: ' + '; '.join(f'{k} = {v}' for k, v in r['p_counts'].items())), '']
    lines += ['Parameters (default unless you set one; unknown names are refused):',
              *([_para(f'set for your question, above: {", ".join(question)}', '  ')] if question else []),
              *_param_lines(r.get('parameters'), above=question), '']
    if r.get('limits'):
        lines += ['Limits:', *[_para(f'- {x}', '  ') for x in r['limits']], '']
    if kind == 'measure' and r.get('outputs'):
        lines += ['Output columns:', *[_para(f'{k}: {v}', '  ') for k, v in r['outputs'].items()], '']
    if r.get('sources'):
        lines += ['Sources:', *[_para('- ' + (', '.join(f'{k}: {v}' for k, v in x.items()) if isinstance(x, dict) else str(x)), '  ')
                                for x in r['sources']], '']
    if r.get('cost'):
        lines += [f'Cost: {r["cost"]}', '']
    lines.append(f'Definition: {r["_path"]}' + (f'; code: {catalog.recipe_path(r)}' if kind == 'measure' else
                                                f'; code: {catalog.query_code(r)}'))
    return '\n'.join(lines)
