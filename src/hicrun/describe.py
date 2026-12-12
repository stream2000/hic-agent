"""describe(name): the page of a verified query or a measure, from its YAML. Plain text, written for the reader."""
import functools
import textwrap
from pathlib import Path

from hicrun import catalog, config
from hicrun.catalog import param_entry  # noqa: F401  (describe prints it; tests and checks import it here)
from hicrun.result import reading_base, neutral_of, reading_name


def _para(text, indent=''):
    return textwrap.fill(' '.join(str(text).split()), 110, initial_indent=indent, subsequent_indent=indent)


class _Seen:
    """The texts already printed by the pages before this one in one output (`hic describe a b c --detail`), each with
    the page that printed it, so a page names a text printed above instead of printing it again. `page` is the page
    being written; None (one page) prints everything."""
    def __init__(self):
        self.texts, self.page = {}, None

    def earlier(self, text):
        """The page above that printed `text`, else None (and `text` is counted as printed by this page)."""
        if self.page is None:
            return None
        at = self.texts.setdefault(' '.join(str(text).split()), self.page)
        return at if at != self.page else None


def check_text(check, param):
    """A `check:` block (hicrun.result.depth_check_choice) in one sentence: from which depth ratio of the compared maps a
    full-depth reading is put in question, on which facts, and its source."""
    facts = ', '.join(f'{k} {v}' for k, v in (check.get('facts') or {}).items())
    return (f'Checked by the data: where the compared maps differ in depth by {check.get("ratio")}× or more'
            + (f' ({facts})' if facts else '') + f', the Choices line of a call at full depth gives the ratio and '
            f'{param}={check.get("rerun", 1)} (source: {check.get("source", "")})')


def _param_lines(spec, keys, seen=None, asset=None):
    """Each parameter of `keys` once: its default and choices, its decision (why this value, what the other would do,
    when to change it) and auto rule when it has them, then its meaning, source and the text of each other value. With
    `seen` (several pages in one output), a meaning, source or other value's text that a page above printed word for
    word is named on one line ('source, alternative X: as on <page> above'); the default, choices, decision and rule
    are always printed."""
    from hicrun import settings
    seen = seen or _Seen()
    lab = settings.lab_defaults({'name': asset, 'parameters': spec}) if asset else {}
    lines = []
    for key in keys:
        raw = spec[key] if isinstance(spec[key], dict) else {'default': spec[key]}
        entry = param_entry(key, raw)
        lines.append(f'  {key} = {entry.get("default")!r}' + (f'   (one of {entry["choices"]})' if entry.get('choices') else ''))
        if key in lab:
            lines.append(_para(f'laboratory default here: {lab[key]["value"]!r} (set by {lab[key]["by"]} on '
                               f'{lab[key]["at"][:10]}: {lab[key]["reason"]}); a call that does not give {key}= '
                               'reads it, and its Choices say so', '      '))
        if raw.get('decision'):
            lines.append(_para(raw['decision'], '      '))
        if isinstance(raw.get('check'), dict):
            lines.append(_para(check_text(raw['check'], key), '      '))
        auto = raw.get('auto')
        if auto:
            needs = ', '.join(auto.get('needs') or [])
            lines.append(_para(f'rule: {auto["rule"]}' + (f' (source: {auto["source"]})' if auto.get('source') else ''),
                               '      '))
            if needs or 'fallback' in auto:
                lines.append(_para((f'reads: {needs}. ' if needs else '') + (f'Without it: {auto.get("fallback")!r}.'
                                                                        if 'fallback' in auto else ''), '      '))
        above = {}
        texts = ([('meaning', entry['says'])] if entry.get('says') else []) \
            + ([('source', f'source: {entry["source"]}')] if entry.get('source') else []) \
            + [(f'alternative {alt}', f'alternative {alt}: {why}' if why else f'alternative {alt}')
               for alt, why in entry['alternatives']]
        for what, text in texts:
            at = seen.earlier(text) if len(text) >= SAME_TEXT_MIN else None
            if at:
                above.setdefault(at, []).append(what)
            else:
                lines.append(_para(text, '      '))
        lines += [_para(f'{", ".join(whats)}: as on {at} above (word for word)', '      ') for at, whats in above.items()]
    return lines


SAME_TEXT_MIN = 60     # a text this long or longer, printed word for word on a page above, is named, not printed again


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
    """The output tables: each table with its file, then one line per column with what it holds (a column listed with no
    text takes the shared meaning), then the shared meanings of the columns a table does not describe itself
    (catalog.shared_columns)."""
    out = []
    for table, spec in (record.get('outputs') or {}).items():
        spec = spec if isinstance(spec, dict) else {'file': spec}
        out.append(f'  {table} ({spec.get("file", table)})')
        for col, text in (spec.get('columns') or {}).items():
            out.append(_para(f'{col}: {text if text is not None else catalog.column_meaning(str(col).split("/")[0], None, record)}',
                             '      '))
        if spec.get('id_columns'):
            out.append(_para(f'rows named by: {", ".join(spec["id_columns"])} (other text columns are facts of a row)',
                             '      '))
        for k, v in spec.items():
            if k not in ('file', 'columns', 'id_columns'):
                out.append(_para(f'{k}: {v}', '      '))
    shared = catalog.shared_columns()
    if shared:
        out += ['  Columns a table above does not describe mean what they mean in every table of the set (columns.yaml; '
                '<x> is the column it qualifies):', *[_para(f'{k}: {v}', '      ') for k, v in shared.items()]]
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

    def basis(r):
        return ((f' Each value is read against {r["against"]["column"]} ({r["against"]["label"]}), in its sentence.'
                 if r.get('against') else '') + (f' Beside each value: {", ".join(r["basis"])}.' if r.get('basis') else '')
                + (f' A fork: it opens where the two read a change differently (a direction on a row, by its interval '
                   f'where it gives one, or the order of the rows; compare on its contrasts, this page on rows of '
                   f'changes), and the two are one sentence where they agree; {r["fork"].rstrip(".")}.'
                   if r.get('fork') else ''))
    main = spec['main']
    out = [_para(f'Main reading: {where(main)}' + (f': {main["answers"]}' if main.get('answers') else '') + basis(main))]
    for a in spec.get('also') or []:
        out.append(_para(f'Main reading of another comparison: {where(a)}' + (f': {a["answers"]}' if a.get('answers')
                                                                              else '') + basis(a)
                         + ' (a row of the page when the call makes it)', '  '))
    for b in spec.get('beside') or []:
        out.append(_para(f'Read beside it: {where(b)}' + (f': {b["answers"]}' if b.get('answers') else '')
                         + (f' (differs by {b["differs_by"]}'
                            + (f'; another way to read {reading_name(b["of"])}' if b.get('of') else '') + ')'
                            if b.get('differs_by') else '') + basis(b), '  '))
    for a in spec.get('across') or []:
        file = ((record.get('outputs') or {}).get(a['table']) or {}).get('file', a['table'])
        rows = ', '.join(f'{k}={v}' for k, v in (a.get('where') or {}).items())
        base = a.get('of') or main
        base_column = base.get('column') if isinstance(base, dict) else base
        of_text = (f', another way to read {reading_name(base)}' if base_column != a['column'] else '') + (
            '' if a.get('param') else f' at {a["by"]} {a["at"]}')
        out.append(_para(f'Read along {a.get("param") or a["by"]}: {a["column"]} in {file}'
                         + (f' (rows {rows})' if rows else '') + of_text + f': {a["answers"]}.'
                         + (f' The row of {reading_name(base)} says whether each row\'s direction holds at every '
                            f'{a["by"]}.' if a.get('direction') else ''), '  '))
    if spec.get('across'):
        out.append(_para('Each of these is a section of the page: one row per value of the choice in its table, the '
                         'call\'s value marked.', '  '))
    signed = []         # the readings whose sign is set side by side with their base's, as result.readings does
    for b in spec.get('beside') or []:
        base = reading_base(spec, b)
        if base is not None and neutral_of(b, spec.get('change')) is not None \
                and neutral_of(base, spec.get('change')) is not None:
            signed.append(f'{reading_name(b)} against {reading_name(base)}')
    if signed:
        out.append(_para('Signed, side by side: ' + '; '.join(signed) + '. Where a row of one has the other sign than '
                         'the same row of the other, the page says so in that row (opposite sign to ...); the rows '
                         'are in sign_differs.tsv. Which one the question asks for is yours to say.', '  '))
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


@functools.lru_cache(maxsize=4)
def _figure_catalog(root, changed):
    """The figure catalog of an asset set, read once while its figures/ folder is unchanged (a catalog page describes
    every measure: reading it for each one took seconds)."""
    from hicrun import figures
    return figures.catalog(Path(root).parent)


def figure_line(name, kind, record):
    """The library's figures of this measure (or of the measures a query runs), drawn from the call's tables; '' when
    it has none."""
    from hicrun import figures
    root = Path(config.assets()) / 'figures'
    try:
        found = _figure_catalog(str(root), root.stat().st_mtime_ns)
    except OSError:
        return ''
    measures = set(catalog.query_steps(record)) if kind == 'query' else {name}
    hits = [f for f in found.values() if measures & set(figures.measures_of(f))]
    if not hits:
        return ''
    return ('Figure: ' + '; '.join(f'{f["name"]} ({f["title"][:1].lower() + f["title"][1:]})' for f in hits)
            + ', drawn from the call\'s tables: hic figure render <figure> <call>... (several calls of one measure in '
            'one figure).')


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
    """A query's `readings_by_section`: per section of its page, the main reading and the readings beside it, each
    with the step whose table holds it."""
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
    return ['Readings by section of the page:', *out] if out else []


# The characters of definition pages one `describe --detail` prints whole (about 6,000 tokens). An agent's shell cuts
# a long output in the middle (Codex: 10,000 tokens by default, and agents often ask for 4,000-8,000): of 35 runs,
# every one received a cut output, 48 of them definition pages asked several in one command, the cut part (often
# the output tables near the end) read again in slices. The first page is always printed whole.
PAGES_BUDGET = 24000


CODE_LIMIT = PAGES_BUDGET        # the length of a definition page: a part reaches an agent whole, not cut in the middle by its shell


def code_text(name, from_line=1):
    """The code behind a measure (its recipe) or a query (its script), numbered, from line `from_line`, at most CODE_LIMIT
    characters; says how to go on when the file is longer. For an agent that cannot open the file by the path of
    `describe --detail`; a method note has no code."""
    found = catalog.get(str(name or ''))
    if not found or found[0] == 'method':
        raise ValueError(f'{name!r} is not a measure or a query with code (hic list names them)')
    kind, record = found
    path = (catalog.recipe_path(record) if kind == 'measure' else catalog.query_code(record)).resolve()
    root = config.assets().resolve()
    if root not in path.parents or not path.is_file():
        raise ValueError(f'{name}: its code is not in the asset set')
    lines = path.read_text(errors='replace').splitlines()
    start = max(int(from_line), 1)
    out, size, n = [], 0, start
    while n <= len(lines) and size + len(lines[n - 1]) + 8 <= CODE_LIMIT:
        out.append(f'{n:>5}  {lines[n - 1]}')
        size += len(lines[n - 1]) + 8
        n += 1
    head = f'{path.relative_to(root)}: lines {start}-{n - 1} of {len(lines)}'
    if n <= len(lines):
        head += f'; the rest: hic describe {name} --code --from-line {n}'
    return head + '\n\n' + '\n'.join(out)


def describe(*names, detail=False):
    """An asset in two parts. By default, for deciding which assets to use: what tells the candidates apart
    (catalog.brief_text: what each answers and what not, a query's steps; a method note's report). detail=True, for
    running one: the definition page of each name, read before writing its call, without what the first part gives
    (a query's steps are given in full here, by measure name there). Pages are printed whole, in the order named,
    while they fit PAGES_BUDGET; remaining names are grouped in one follow-up command, so no
    page reaches the reader cut in the middle."""
    if not detail:
        return catalog.brief_text(names)
    out, used, held, seen = [], 0, [], _Seen()
    for name in names:
        before = dict(seen.texts)
        seen.page = name if len(names) > 1 else None
        page = _describe(name, seen)
        if held or (out and used + len(page) > PAGES_BUDGET):
            seen.texts = before       # not printed here: printed whole on its own, nothing named above
            held.append(name)
        else:
            out.append(page)
            used += len(page)
    if held:
        pages = 'page' if len(held) == 1 else 'pages'
        out.append(f'For the remaining {len(held)} {pages}, run this one command in the next shell call so the reply fits:\n'
                   + '  hic describe --detail ' + ' '.join(held))
    return '\n\n'.join(out)


def _companion_cost(record):
    """Extra jobs on a direct call, in the same measured units as each definition's cost."""
    def job(measure):
        minutes = (measure.get('cost') or {}).get('minutes_per_sample_100kb')
        unit = 'group job' if measure.get('per') == 'group' else 'sample'
        timing = f'{minutes} min per {unit}' if minutes is not None else 'time unmeasured'
        return f'{measure["name"]} ({timing})'

    for source, rule in (record.get('beside_input') or {}).get('sources', {}).items():
        companion = catalog.measures()[rule['measure']]
        when = 'in a time series' if rule.get('series') else 'across conditions'
        yield _para(f'Additional cost for {rule["column"]} with {source} {when} (direct calls, 100 kb): '
                    f'{job(companion)} plus a second {job(record)}.')


def _describe(name, seen=None):
    """The page in the order a call is composed: what it does, one line naming every parameter with its default, the
    parameters (those the question sets, the decisions, the others: what is computed and at which resolution, all
    before the long blocks), the readings, what to read first (cautions, method notes, limits), the call (inputs,
    depth), the output tables, the sources, the cost and where the definition is. Each thing is said once, and what
    the first part gives (what it answers and what not) is left to it; a query's steps are here in full, the first
    part names their measures."""
    kind, r = catalog.get(name)
    if kind == 'method':
        return _describe_method(name, r)
    seen = seen or _Seen()

    def once(text, what, indent=''):
        at = seen.earlier(text)
        return [_para(f'{what}: as on {at} above (word for word)', indent)] if at else [_para(text, indent)]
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
    if spec:
        default = lambda k: param_entry(k, spec[k] if isinstance(spec[k], dict) else {'default': spec[k]}).get('default')
        parts = (('for your question', question), ('decisions', decided), ('others' if question or decided else 'all', rest))
        lines += [_para('Parameters (each below; unknown names are refused): ' + '; '.join(
            f'{what}: ' + ', '.join(f'{k}={default(k)!r}' for k in keys) for what, keys in parts if keys)), '']
    if question:
        lines += ['Set for your question (each with its options):', *_param_lines(spec, question, seen, name), '']
    if decided:
        lines += [f'Decisions in this {kind} (each call lists their values under Choices):',
                  *_param_lines(spec, decided, seen, name), '']
    if rest:
        lines += [('Other parameters' if question or decided else 'Parameters')
                  + ' (default unless you set one):', *_param_lines(spec, rest, seen, name), '']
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
        if figure_line(name, kind, r):
            lines += [_para(figure_line(name, kind, r)), '']
    else:
        lines += ['Call:', f'  hic.measure({name!r}, ds, samples=[...], <input>=<result or path>, <param>=<value>)',
                  *once("every measure also takes units= ('registry' default, 'pooled', 'samples', a registry field) "
                        'and, when it reads maps, depth_draws= (equal-depth draws)', 'units= and depth_draws=', '  '),
                  f'  per {r.get("per", "sample")}; recipe {r["recipe"]} in image {r.get("image")}']
        if r.get('inputs'):
            from hicrun.api import input_form
            forms = {}
            for k in r['inputs']:
                forms.setdefault(input_form(r, k), []).append(k)
            lines += ['Inputs:', *[_para(f'{k}: {v}', '  ') for k, v in r['inputs'].items()],
                      '  Python forms they take (keyword=):',
                      *[_para(f'{"=, ".join(ks)}=: {form}', '    ') for form, ks in forms.items()]]
        lines.append('')
        if figure_line(name, kind, r):
            lines += [_para(figure_line(name, kind, r)), '']
        if region_line(r):
            lines += [*once(region_line(r), 'Region figure'), '']
        depth = r.get('depth_sensitive')
        if depth:
            draws = int(depth.get('draws', 0) or 0)
            meaning = depth.get('reading', 'this measure follows depth')
            lines += [_para(f'Depth: {meaning}. depth_draws default {draws}'
                            + (' (when the compared depths differ, every map is drawn to the lowest cis contacts and the '
                               'measure redone beside full depth)' if draws else '')
                            + f'; source: {depth.get("source", "")}'
                            + (f'; off because {depth["why_off"]}' if depth.get('why_off') else '')
                            + (f'. {check_text(depth["check"], "depth_draws")}' if isinstance(depth.get('check'), dict)
                               else '')), '']
        if r.get('p_counts'):
            lines += [_para('p and q count: ' + '; '.join(f'{k} = {v}' for k, v in r['p_counts'].items())), '']
    if kind == 'measure' and r.get('outputs'):
        lines += ['Output tables (file) and their columns:', *output_lines(r), '']
    if r.get('sources'):
        lines += ['Sources:', *[_para('- ' + (', '.join(f'{k}: {v}' for k, v in x.items()) if isinstance(x, dict) else str(x)), '  ')
                                for x in r['sources']], '']
    cost = r.get('cost')
    if cost:
        lines += ['Cost: ' + ('; '.join(f'{k} {v}' for k, v in cost.items()) if isinstance(cost, dict) else str(cost)),
                  *_companion_cost(r), '']
    lines.append(f'Definition: {r["_path"]}' + (f'; code: {catalog.recipe_path(r)}' if kind == 'measure' else
                                                f'; code: {catalog.query_code(r)}')
                 + f' (hic describe {name} --code prints it)')
    return '\n'.join(lines)


def _first(doc):
    """The first sentence of a docstring, on one line ('' without one)."""
    import re
    text = ' '.join(str(doc or '').split())
    end = re.search(r'\.\s(?=[A-Z`(])', text)
    return text if end is None else text[:end.start() + 1]


def _sig(obj, name=None):
    import inspect
    try:
        sig = inspect.signature(obj)
    except (TypeError, ValueError):
        return name or obj.__name__
    sig = str(sig.replace(parameters=[p for p in sig.parameters.values()      # not self, not internal (_draw)
                                      if p.name != 'self' and not p.name.startswith('_')]))
    return f'{name or obj.__name__}{sig}'


def api_text():
    """The call contract of `import hicrun as hic`, generated from the code: each public function's signature with
    the first sentence of its docstring and the values an argument takes where the code fixes them; each result and
    registry class's fields, properties and methods. Nothing here is written by hand, so it cannot drift from the code;
    the measures' own parameters and inputs are on their definition pages."""
    import dataclasses
    import inspect
    import hicrun as hic
    from hicrun import api, data
    choices = {'compare': {'effect_kind': api.EFFECT_KINDS}}
    lines = ['Call contract of `import hicrun as hic`, generated from the code\'s signatures and docstrings '
             f'(source: {inspect.getsourcefile(api)}, {inspect.getsourcefile(data)}). A measure\'s or query\'s own '
             'parameters and inputs (and the Python forms each input takes) are on hic describe <name> --detail.', '']
    lines.append('Functions:')
    for name in ('datasets', 'dataset', 'describe', 'measure', 'compare', 'query'):
        fn = getattr(hic, name)
        doc = fn.__doc__ or getattr(getattr(api, '_' + name, None), '__doc__', None)
        lines.append(_para(f'hic.{_sig(fn)}', '  '))
        for arg, values in choices.get(name, {}).items():
            lines.append(_para(f'{arg}: one of {list(values)}', '      '))
        if doc:     # a function's docstring is its contract: whole
            lines.append(_para(doc, '      '))
    lines.append('')
    for cls in (data.Dataset, data.Sample, api.MeasureResult, api.CompareResult, api.QueryResult):
        lines.append(f'{cls.__name__}' + (f': {_first(cls.__doc__)}' if _first(cls.__doc__) and not
                                          _first(cls.__doc__).startswith(cls.__name__ + '(') else ''))
        if dataclasses.is_dataclass(cls):
            fields = [f.name for f in dataclasses.fields(cls) if not f.name.startswith('_')]
        else:       # the attributes its __init__ sets
            import re
            fields = list(dict.fromkeys(n for line in inspect.getsource(cls.__init__).splitlines() if ' = ' in line
                                        for n in re.findall(r'self\.([a-z]\w*)', line.split(' = ')[0])))
        if fields:
            lines.append(_para('fields: ' + ', '.join(f'.{f}' for f in fields), '  '))
        props, methods = [], []
        for n, member in sorted(vars(cls).items()):
            if n.startswith('_'):
                continue
            if isinstance(member, property):
                props.append(f'.{n}' + (f' ({_first(member.fget.__doc__)})' if _first(member.fget.__doc__) else ''))
            elif callable(member):
                methods.append(f'.{_sig(member, n)}' + (f': {_first(member.__doc__)}' if _first(member.__doc__) else ''))
        if props:
            lines.append(_para('properties: ' + '; '.join(props), '  '))
        lines += [_para(m, '  ') for m in methods]
        lines.append('')
    return '\n'.join(lines).rstrip()
