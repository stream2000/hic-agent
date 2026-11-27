"""describe(name): the page of a verified query or a measure, from its YAML. Plain text, written for the reader."""
import textwrap

from hicrun import catalog


def _para(text, indent=''):
    return textwrap.fill(' '.join(str(text).split()), 110, initial_indent=indent, subsequent_indent=indent)


def _param_lines(spec):
    lines = []
    for key, entry in (spec or {}).items():
        entry = entry if isinstance(entry, dict) else {'default': entry}
        line = f'  {key} = {entry.get("default")!r}'
        if entry.get('choices'):
            line += f'   (one of {entry["choices"]})'
        lines.append(line)
        if entry.get('source'):
            lines.append(_para(f'source: {entry["source"]}', '      '))
        for alt, why in (entry.get('alternatives') or {}).items():
            lines.append(_para(f'alternative {alt}: {why}', '      '))
        if entry.get('says'):
            lines.append(_para(entry['says'], '      '))
    return lines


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


def describe(name):
    kind, r = catalog.get(name)
    lines = [f'{r.get("title", name)}  [{kind} {name}]', '', _para(r.get('says', '')), '']
    items = r.get('read_first') or []
    items = [items] if isinstance(items, str) else items
    if items:
        lines += ['Read first:', *[_para(f'- {x}', '  ') for x in items]]
    if r.get('robust'):
        lines.append(_para(f'Robust reading: {r["robust"]}'))
    question = [(k, (v if isinstance(v, dict) else {'default': v}).get('default'))
                for k, v in (r.get('parameters') or {}).items() if isinstance(v, dict) and v.get('level') == 'question']
    if question:
        lines += ['Set for your question:', *[f'  {k} = {d!r}' for k, d in question]]
    if items or r.get('robust') or question:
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
    lines += ['Parameters (default unless you set one; unknown names are refused):', *_param_lines(r.get('parameters')), '']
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
