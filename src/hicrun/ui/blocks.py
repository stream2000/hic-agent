"""The run's records as a person reads them: for each call what it read and how (computed_on), the choices it rests
on and who set each (decisions), what to keep in mind (care, own_problems), a failed call and the call that ran it
again (retries), a caveat several calls share said once (caveats), and the counts a page header shows (counts).

Everything here is read from the records (the run log, the ledger, `.problems.json`, a call's RESULT.md) and nothing
from the agent's answer: the same records give the same lines. The session page and the report (ui.reading) join
these to the answer the agent wrote; `hic_job` (serve.mcp_http) gives the summary lines to an agent."""
import re
from html import escape

from hicrun import result, settings

AGENTS = {'claude', 'codex', 'agy', 'gemini', 'claude chat', 'hic ask'}
WHO = {   # label, css class
    'default': ('default', ''),
    'data': ('default, the data decide', ''),
    'rule': ('library rule', ''),
    'lab': ('lab default', ''),
    'job': ('fixed for this run', ''),
    'agent': ('set by the agent', 'agent'),
    'call': ('set on the call', 'agent'),
}
CAVEATS = ('design',)       # a problem of the study's design: true of every call that reads it, said once
DISPLAY = {'figure', 'shape', 'depth_seed', 'balance_scope', 'weight', 'normalization', 'expected_value_col',
           'scaled_total', 'clip_percentile', 'reference_column', 'n_eigs', 'one_sided_share', 'trans_anchor'}
BP = {'resolution', 'window', 'flank', 'max_dist', 'max_distance', 'min_distance', 'long_range_bp', 'match_tolerance_bp',
      'loop_domain_max_offset', 'crane_flank_bp', 'search_to_bp', 'start', 'end', 'donut_size'}
WORDS = {'oe': 'observed/expected', 'all_nuclear': 'all nuclear chromosomes', 'autosomes': 'autosomes',
         'observed': 'observed contacts'}


def calls_text(numbers):
    numbers = sorted(dict.fromkeys(numbers))
    return ('call ' if len(numbers) == 1 else 'calls ') + ', '.join(map(str, numbers))


def span_text(numbers):
    """Call numbers as a reader writes them: 4, 5, 12–16."""
    numbers = sorted(dict.fromkeys(numbers))
    runs, out = [], []
    for n in numbers:
        if runs and n == runs[-1][1] + 1:
            runs[-1][1] = n
        else:
            runs.append([n, n])
    for a, b in runs:
        out.append(str(a) if a == b else f'{a}, {b}' if b == a + 1 else f'{a}–{b}')
    return ', '.join(out)


def calls_word(numbers):
    """'call 3' or 'calls 12–16'."""
    return ('call ' if len(set(numbers)) == 1 else 'calls ') + span_text(numbers)


def _chip(kind):
    label, css = WHO[kind]
    return f'<span class="chip{" " + css if css else ""}">{escape(label)}</span>'


def _value(value):
    if isinstance(value, str):
        return value
    return str(value)


# ---- plain values ------------------------------------------------------------------------------------------------

def bp(value):
    """A length in base pairs as a person writes it: 500 kb, 1.5 Mb, 800 bp."""
    try:
        n = float(value)
    except (TypeError, ValueError):
        return str(value)
    if n >= 1e6 and n % 1e5 == 0:
        return f'{n / 1e6:g} Mb'
    if n >= 1000:
        return f'{n / 1000:g} kb'
    return f'{n:g} bp'


def region_text(text):
    """chr21:24000000-32000000 as chr21:24–32 Mb; anything else as it is."""
    match = re.fullmatch(r'\s*([\w.]+):([\d,]+)-([\d,]+)\s*', str(text or ''))
    if not match:
        return str(text)
    a, b = (int(x.replace(',', '')) for x in match.group(2, 3))
    unit, scale = ('Mb', 1e6) if b - a >= 1e6 else ('kb', 1e3)
    return f'{match[1]}:{a / scale:g}–{b / scale:g} {unit}'


def plain(key, value):
    """One setting as a person reads it, without its key where the value says what it is."""
    if isinstance(value, (list, tuple)):
        value = ', '.join(map(str, value))
    if key == 'region':
        return region_text(value)
    if key == 'equal_depth':
        return 'every map drawn to the depth of the smallest' if value else 'each map at its own depth'
    if key in BP and isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 1000:
        return (bp(value) + ' window') if key == 'window' else bp(value) if key == 'resolution' else \
            f'{key.replace("_", " ")} {bp(value)}'
    if key in ('chroms', 'values', 'matrix') and str(value) in WORDS:
        return WORDS[str(value)]
    if key == 'reference_condition' and value:
        return f'against {value}'
    if value is None:
        return f'{key.replace("_", " ")} none'
    if isinstance(value, bool):
        return key.replace('_', ' ') + ('' if value else ' off')
    return f'{key.replace("_", " ")} {value}' if key not in ('chroms', 'chrom') else str(value)


def number(value):
    """A count as a person writes it: 9632 as 9,632; one written to three figures (9.63e+03) as ~9,630, so it does not
    read as exact; a fraction as it is."""
    text = str(value)
    try:
        n = float(text)
    except ValueError:
        return text
    rounded = 'e' in text.lower()
    if n == int(n) and abs(n) >= 1000:
        return ('~' if rounded else '') + f'{int(n):,}'
    return f'{n:g}'


def numbers_in(text):
    """`text` with each number written as 9.63e+03 said as a person writes it (number)."""
    return re.sub(r'(?<![\w.])\d+(?:\.\d+)?[eE][+-]?\d+', lambda m: number(m[0]), str(text or ''))


# ---- one call ----------------------------------------------------------------------------------------------------

def title_of(call):
    """The analysis's one-line title from the catalog (`hic describe`), or '' (a definition no longer there)."""
    from hicrun import catalog
    record = call.get('record') or {}
    if call.get('kind') == 'compare':
        return 'each condition against the reference over the registered design'
    try:
        entry = (catalog.queries() if call.get('kind') == 'query' else catalog.measures()).get(call.get('name')) or {}
    except Exception:          # the asset set cannot be read here: the record still reads
        return ''
    return catalog._one(entry.get('title')) if entry else str(record.get('title') or '')


def _samples(record):
    samples = record.get('samples') or {}
    names = list(samples) if isinstance(samples, dict) else list(samples)
    where = ', '.join(filter(None, [str(record.get('dataset') or ''), str(record.get('assembly') or '')]))
    if not names:
        return where
    said = ', '.join(names) if len(names) <= 4 else f'{len(names)} maps'
    return f'{said} ({where})' if where else said


def inputs(call):
    """The calls whose results this one read, from its RESULT.md (`from call 7`, `run log line 9`)."""
    path = call.get('path')
    try:
        text = path.read_text(encoding='utf-8', errors='replace') if path else ''
    except OSError:
        text = ''
    found = re.findall(r'\bfrom call (\d+)\b|\brun log line (\d+)\b', text)
    return sorted({int(a or b) for a, b in found} - {call['number']})


def computed_on(call):
    """What a call read and how, from its record: the maps, then each setting that decides what the numbers are (the
    region, chromosomes, resolution, values, depth, the reference), each value the agent set marked so. A list of
    (text, set by the agent)."""
    record = call.get('record') or {}
    params = {k: v for k, v in (record.get('params') or {}).items() if not k.startswith('_')}
    changed = record.get('changed') or {}
    out = [(_samples(record), False)] if _samples(record) else []
    design = record.get('design') or {}
    if call.get('kind') == 'compare' and design:
        units = design.get('units') or {}
        out.append((f'{design.get("value")}: ' + ', '.join(f'{c} {len(units.get(c) or [])}' for c in
                                                         [design.get('reference'), *(design.get('conditions') or [])]
                                                         if c) + ' units', False))
        if design.get('strata_field'):
            out.append((f'strata {design["strata_field"]}', False))
    if params.get('chrom') and params.get('start') is not None and params.get('end') is not None:
        params['region'] = f'{params.pop("chrom")}:{params.pop("start")}-{params.pop("end")}'
        if any(k in changed for k in ('chrom', 'start', 'end')):
            changed = {**changed, 'region': {}}
    order = ['region', 'chroms', 'chrom', 'resolution', 'values', 'matrix', 'equal_depth', 'window',
             'reference_condition', 'max_dist']
    if params.get('region') and params.get('chroms') in ('all_nuclear', 'autosomes'):
        params.pop('chroms')           # the region says where
    for key in order:
        if key in params and params[key] not in (None, '') and not (key == 'resolution' and params[key] == 'finest'):
            out.append((plain(key, params[key]), key in changed))
    for key, entry in changed.items():
        if key in order or key in DISPLAY or key not in params:
            continue
        out.append((plain(key, params[key]), True))
    if froms := inputs(call):
        out.append(('reads ' + calls_text(froms), False))
    return out


def computed_on_text(call):
    return ' · '.join(text + (' (set by the agent)' if mine else '') for text, mine in computed_on(call))


def main_reading(call, limit=300):
    """(the row of the call's RESULT.md marked main (`(main: …)`), else the first reading, as 'name: value', cut;
    what its column means, in one short line): the meaning is the column's in the asset set (`columns.yaml` or the
    measure's own table, as `hic describe --detail` prints it), else the reading's own words on the page."""
    path = call.get('path')
    try:
        text = path.read_text(encoding='utf-8', errors='replace') if path else ''
    except OSError:
        return '', ''
    body = text.split('\n## Result', 1)[1] if '\n## Result' in text else ''
    rows = [line for line in body.splitlines() if line.startswith('|') and not re.match(r'\|\s*-', line)]
    rows = [r for r in rows if not re.match(r'\|\s*reading\s*\|', r)]
    row = next((r for r in rows if '(main' in r), rows[0] if rows else '')
    cells = [c.strip() for c in row.strip().strip('|').split('|')]
    if len(cells) < 2:
        return '', ''
    own = re.search(r'\(main: (.+)\)\s*$', cells[0])
    name = re.sub(r'\s*\((?:main|differs)[^)]*\)+', '', cells[0]).strip() or cells[0]
    name = re.sub(r'\s*\([^)]*\.tsv\)', '', name).strip()
    said = numbers_in(f'{name}: {cells[1]}')
    said = said if len(said) <= limit else said[:limit].rsplit(' ', 1)[0] + ' …'
    return said, column_meaning(call, name.split()[0] if name else '', own[1] if own else '')


def column_meaning(call, column, page=''):
    """What `column` of a call's tables means, in one short line: the asset set's text (catalog.column_meaning, read
    for the call's measure or query), unless that is no more than the name (then `page`, the reading's own words)."""
    from hicrun import catalog
    try:
        record = (catalog.queries() if call.get('kind') == 'query' else catalog.measures()).get(call.get('name')) or {}
        text = catalog.column_meaning(column, None, record) or ''
    except Exception:            # the asset set cannot be read here: the page's own words
        text = ''
    if len(re.sub(r'[^a-z]', '', text.lower())) <= len(re.sub(r'[^a-z]', '', column.lower())) + 4:
        text = page or text
    text = ' '.join(str(text).split())
    depth = 0
    for i, char in enumerate(text):        # the first clause: up to a full stop or semicolon outside brackets
        depth += (char == '(') - (char == ')')
        if char in '.;' and depth == 0 and (i + 1 == len(text) or text[i + 1] == ' '):
            text = text[:i]
            break
    return text if len(text) <= 180 else text[:180].rsplit(' ', 1)[0] + ' …'


def failure_text(call):
    """Why a failed call failed, in one line: 'stopped' for a job that was terminated (exit 143 or 137), else the
    error's first line, paths cut to their last part."""
    from hicrun.ui import unpathed
    texts = [p.get('text') or '' for p in (call.get('detail') or {}).get('problems') or [] if p.get('kind') == 'failed jobs']
    text = texts[0] if texts else str(call.get('result') or '')
    if re.search(r'\(exit (143|137)\)', text):
        return 'stopped (its job was terminated, exit ' + re.search(r'exit (143|137)', text)[1] + ')'
    match = re.search(r'\(exit \d+\):\s*(.+?)(?:\s*\(log |$)', text)
    said = (match[1] if match else text).strip().rstrip('.')
    said = re.sub(r"'([^']*/[^']*)'", lambda m: '…/' + m[1].rstrip('/').rsplit('/', 1)[-1], said)
    return unpathed(said)[:200] or 'failed'


def retries(calls):
    """{failed call: the call that ran it again}: the first later call of the same analysis that did not fail."""
    out = {}
    for i, call in enumerate(calls):
        if call.get('status') != 'failed':
            continue
        later = next((c for c in calls[i + 1:] if (c['kind'], c['name']) == (call['kind'], call['name'])
                      and c.get('status') not in ('failed', 'running', 'queued')), None)
        if later:
            out[call['number']] = later['number']
    return out


def _problems(call):
    return [p for p in (call.get('detail') or {}).get('problems') or []]


def own_problems(call):
    """The problems a person keeps in mind for this call: not a failure (said by its status), not a caveat of the
    design (said once, caveats), not one carried from an input (said on the input's record)."""
    return [p for p in _problems(call) if p.get('kind') != 'failed jobs' and p.get('kind') not in CAVEATS
            and not p.get('carried')]


def problem_title(p):
    """A problem's title in plain words: 'Loops left out: 10 of 10 samples', 'One unit a condition'."""
    kind, obj = str(p.get('kind') or ''), str(p.get('object') or '')
    count = f'{p["n"]} of {p["of"]} {p.get("unit") or ""}'.rstrip() if p.get('n') is not None and p.get('of') else ''
    head = {'left out': f'{obj.capitalize()} left out', 'design': obj.capitalize() if obj else 'Design',
            'failed jobs': 'Failed'}.get(kind, f'{kind.capitalize()}: {obj}')
    return head + (f' ({count})' if count else '')


def problem_said(p):
    """What a problem says, numbers as a person writes them (no 9.63e+03)."""
    means = str(p.get('means') or '').strip()
    means = means[:1].upper() + means[1:] + ('' if means.endswith('.') else '.') if means else ''
    return numbers_in(' '.join(filter(None, [str(p.get('text') or '').strip(), means])))


def caveats(calls):
    """The design caveats of the calls, once each: [{title, said, calls}]."""
    groups = {}
    for call in calls:
        for p in _problems(call):
            if p.get('kind') in CAVEATS:
                entry = groups.setdefault(result.page_key(p), {'p': p, 'calls': []})
                entry['calls'].append(call['number'])
    return [{'title': problem_title(e['p']), 'said': problem_said(e['p']), 'calls': sorted(set(e['calls']))}
            for e in groups.values()]


def counts(calls):
    """(calls, calls with a problem to keep in mind, failed calls nothing ran again, failed calls run again): a design
    caveat is not counted (it is said once) and a failure a later call repaired is not counted as failed."""
    again = retries(calls)
    keep = sum(bool(own_problems(c)) and c.get('status') != 'failed' for c in calls)
    failed = sum(c.get('status') == 'failed' and c['number'] not in again for c in calls)
    return len(calls), keep, failed, len(again)


# ---- the choices -------------------------------------------------------------------------------------------------

def provenance(decision, call, session=None):
    """('default' | 'data' | 'rule' | 'lab' | 'job' | 'agent' | 'call', the default's text or '') of one decision of a
    call: where its value came from. A changed value says who changed it when the ledger recorded a laboratory default
    or a value fixed for the run; otherwise it was set on the call, by the agent in a session an agent ran."""
    how = decision.get('how')
    default = ''
    if match := re.search(r'definition default (.+?)\)|default (.+?)\)', decision.get('text') or ''):
        default = match[1] or match[2]
    changed = (call.get('record') or {}).get('changed') or {}
    entry = changed.get(decision.get('param'))
    lab = (entry.get('lab_default') or {}) if isinstance(entry, dict) else {}
    if lab or how == 'lab':
        return ('job' if str(lab.get('reason') or decision.get('text') or '').count(settings.JOB_REASON) else 'lab'), default
    if how in ('default', 'data', 'rule', 'job'):
        return how, default
    return ('agent' if str((session or {}).get('agent') or '') in AGENTS else 'call'), default


def decisions(calls, session=None):
    """The choices the calls rest on, once each: the measure or query, the parameter, its value, where the value came
    from, the calls and the first sentence of what the other value does (the definition's own `decision:`)."""
    groups = {}
    for call in calls:
        for d in (call.get('detail') or {}).get('decisions') or []:
            who, default = provenance(d, call, session)
            key = (d.get('of'), d.get('param'), repr(d.get('value')), who,
                   d.get('text') if d.get('how') == 'rule' else '')
            group = groups.setdefault(key, {'of': d.get('of'), 'param': d.get('param'), 'value': d.get('value'),
                                            'who': who, 'default': default, 'decision': d.get('decision') or '',
                                            'text': d.get('text') or '', 'how': d.get('how'), 'calls': []})
            group['calls'].append(call['number'])
    order = {'agent': 0, 'call': 0, 'job': 1, 'lab': 2, 'data': 3, 'rule': 4, 'default': 5}
    return sorted(groups.values(), key=lambda g: (order.get(g['who'], 9), g['of'] or '', g['param'] or ''))


def first_sentence(text):
    text = ' '.join(str(text or '').split())
    match = re.match(r'(.+?[.;:])(\s|$)', text)
    return (match[1] if match else text).rstrip(';:')


def rule_said(g):
    """A library rule's value in a few words: the part of its text before the details ('auto: 100,000 bp …')."""
    text = re.sub(r'^\S+ = auto:\s*', '', g.get('text') or '')
    text = re.split(r'\.\s|; give ', text)[0].strip()
    return numbers_in(re.sub(r'\s+in every one of .*$', '', text))


def care(calls):
    """The problems of the calls, once each (result.page_key): the same problem raised by several calls is one entry
    that names them. Entries keep the order of problems_page: kind, then count."""
    groups = {}
    for call in calls:
        for p in _problems(call):
            groups.setdefault(result.page_key(p), []).append({'call': call['number'], 'p': p})
    order = {k: i for i, k in enumerate(result.KINDS)}
    out = []
    for hits in groups.values():
        p = hits[0]['p']
        own = [h for h in hits if not h['p'].get('carried')] or hits
        out.append({'kind': p['kind'], 'title': problem_title(p), 'text': problem_said(p),
                    'action': (p.get('action') or '').strip(), 'calls': [h['call'] for h in own],
                    'carried': sorted({h['call'] for h in hits} - {h['call'] for h in own}),
                    'facts': result.page_section(hits) != result.PAGE_SECTIONS[0],
                    'rank': (order.get(p['kind'], 99), -max(h['p'].get('n') or 0 for h in hits),
                             min(h['call'] for h in hits))})
    return sorted(out, key=lambda e: (e['facts'], e['rank']))


def forks(calls):
    """The open forks of the calls, once per (call name, by): readings an asset declared as ways to read one thing,
    whose conclusions differ."""
    groups = {}
    for call in calls:
        for f in (call.get('detail') or {}).get('forks') or []:
            groups.setdefault((call['name'], f.get('by')), []).append((call['number'], f))
    out = []
    for (name, by), hits in groups.items():
        out.append({'name': name, 'by': by, 'calls': [n for n, _ in hits],
                    'readings': [{'call': n, 'branches': [(b.get('name'), b.get('value')) for b in f.get('branches') or []]}
                                 for n, f in hits]})
    return out


# ---- the run as a whole ------------------------------------------------------------------------------------------

def set_by_agent(calls):
    """What the agent set, grouped by value: ['500 kb (3)', 'chr21 (4, 5, 13)', …]."""
    groups = {}
    for call in calls:
        record = call.get('record') or {}
        params = record.get('params') or {}
        changed = dict(record.get('changed') or {})
        if all(k in changed for k in ('chrom', 'start', 'end')):
            changed = {k: v for k, v in changed.items() if k not in ('chrom', 'start', 'end')}
            changed['region'] = {'value': f'{params.get("chrom")}:{params.get("start")}-{params.get("end")}'}
        for key, entry in changed.items():
            if key in DISPLAY:
                continue
            value = entry.get('value') if isinstance(entry, dict) else entry
            groups.setdefault(plain(key, value), []).append(call['number'])
    return [f'{said} ({span_text(numbers)})' for said, numbers in groups.items()]


def summary(session, calls, on_records=False):
    """The run in a few lines, each one fact a person reads: the calls and their end, what the agent set, the library's
    rules, what to keep in mind, the readings beside one another. `on_records`: the page shows the caveats and what to
    keep in mind on the calls' records already, so they are left out here."""
    if not calls:
        return ['No call was recorded.']
    total, keep, failed, again = counts(calls)
    redo = retries(calls)
    datasets = sorted({str((c.get('record') or {}).get('dataset')) for c in calls if (c.get('record') or {}).get('dataset')})
    lines = [f'{total} call{"" if total == 1 else "s"}' + (f' on {", ".join(datasets)}' if datasets else '') + ': '
             + (f'{total - sum(c.get("status") == "failed" for c in calls)} finished'
                + (f'; {again} failed on the first try and {"was" if again == 1 else "were"} run again ('
                   + ', '.join(f'{a} → {b}' for a, b in redo.items()) + ')' if again else '')
                + (f'; {failed} failed and {"was" if failed == 1 else "were"} not run again' if failed else '')) + '.']
    agent = set_by_agent(calls)
    if agent:
        lines.append('Set by the agent: ' + '; '.join(agent) + '.')
    ds = decisions(calls, session)
    rules = [g for g in ds if g['who'] == 'rule']
    if rules:
        lines.append('Library rules: ' + '; '.join(f'{g["param"]} {rule_said(g)} ({span_text(g["calls"])})'
                                                  for g in rules) + '.')
    defaults = sum(g['who'] == 'default' for g in ds)
    if defaults:
        lines.append(f'{defaults} more choice{"" if defaults == 1 else "s"} at the library\'s default, each on its '
                     'call\'s record with its reason.')
    for c in [] if on_records else caveats(calls):
        lines.append(f'Holds for {calls_word(c["calls"])}: {c["title"].lower()}. {c["said"]}'.strip())
    kept = [] if on_records else [e for e in care(calls) if e['kind'] not in CAVEATS and e['kind'] != 'failed jobs']
    for e in kept:
        lines.append(f'To keep in mind ({calls_text(e["calls"])}): {e["title"]}. {e["text"]}'.strip())
    open_forks = forks(calls)
    lines.append('Readings given side by side disagree: ' + '; '.join(f'{f["by"]} ({f["name"]}, '
                                                                      f'{calls_text(f["calls"])})' for f in open_forks)
                 if open_forks else 'Every reading the library gives beside a main one agreed with it.')
    return lines
