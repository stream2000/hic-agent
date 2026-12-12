"""Summarize problems and decisions across calls for the run log, session page and PROBLEMS.md."""
from hicrun.problems import GENERIC, KINDS


RUNLOG_PROBLEMS = 240          # characters of the problems on a run log line before +N more


def runlog_problems(problems, width=RUNLOG_PROBLEMS):
    """The problems on the call's run log line, in the order RESULT.md lists them (a line cut at `width` keeps
    the problem RESULT.md puts first): kind and object of each (with its count); one carried from an input marked with
    the call it comes from (its run log line) or the input's name; cut at `width` with +N more."""
    parts = []
    for p in problems:
        n = f' {p["n"]}/{p["of"]} {p["unit"]}'.rstrip() if p.get('n') is not None and p.get('of') else ''
        text = f'{p["kind"]}: {p["object"]}{n}'
        if p.get('via') and '' not in (p.get('from') or []):
            entries = list(dict.fromkeys(v['entry'] for v in p['via'] if v.get('entry')))
            text += (', from call ' + ', '.join(map(str, entries[:3])) if entries else
                     ', from ' + ', '.join(s.split(' (')[0] for s in p['from'][:2] if s))
        parts.append(' '.join(text.replace('—', '-').split()))
    out, used = [], 0
    for i, part in enumerate(parts):
        if out and used + len(part) + 2 > width:
            return '; '.join(out) + f'; +{len(parts) - i} more'
        out.append(part)
        used += len(part) + 2
    return '; '.join(out)

PAGE_SECTIONS = ('To handle', 'Holds for the maps, whatever reads them', 'Decisions your claims rest on')
PAGE_SAID = {
    'To handle': 'Each says what in this run\'s data changes how a reading is read, for which objects, with the numbers, '
                 'and what can be done.',
    'Holds for the maps, whatever reads them': 'Facts of the maps (resolution, balancing, maps left out), the same '
                                               'for every measure that reads them.',
    'Decisions your claims rest on': 'The parameters marked as decisions that the calls used (at their default or '
                                     'as you set them) and the rules the library applied, with the calls; hic '
                                     'describe <name> --detail gives each in full.'}


def page_key(p):
    """Two problems of the run are one when they agree on kind, object and measure."""
    return (p['kind'], p['object'], p.get('measure') or '')


def page_section(hits):
    """The section of one problem of the run: a fact of the maps (GENERIC kinds), else one to handle."""
    return PAGE_SECTIONS[1] if hits[0]['p']['kind'] in GENERIC else PAGE_SECTIONS[0]


def _calls_text(numbers):
    numbers = sorted(dict.fromkeys(numbers))
    return ('call ' if len(numbers) == 1 else 'calls ') + ', '.join(map(str, numbers))


def _page_count(hits):
    """The largest count of the copies (n of of unit), and the objects of every copy, none left out."""
    ns = [h['p'] for h in hits if h['p'].get('n') is not None and h['p'].get('of')]
    best = max(ns, key=lambda p: (p['n'], p['of'])) if ns else None
    count = f', {best["n"]} of {best["of"]} {best.get("unit") or ""}'.rstrip() if best else ''
    items = list(dict.fromkeys(str(x) for h in hits for x in h['p'].get('items') or []))
    sep = '; ' if any(', ' in x for x in items) else ', '      # pairs of rows are named 'a, b'
    return count + (': ' + sep.join(items) if items else '')


def _said(p):
    """A problem's text, what it means and what can be done, as one paragraph."""
    out = p.get('text') or ''
    if p.get('means'):
        out += f' {p["means"][0].upper()}{p["means"][1:]}' + ('' if p['means'].endswith('.') else '.')
    if p.get('action'):
        out += f' -> {p["action"]}'
    return out.strip()


def _page_entry(hits, number=None):
    """One problem of the run: head (kind, object, measure, count and objects, the calls), then what it says. Copies
    that say the same (a carried one points to the input's result, which says it in full) are one paragraph naming
    their calls; copies that say it with other rows or numbers are one line each, with their calls."""
    p = hits[0]['p']
    measure = f' in {p["measure"]}' if p.get('measure') else ''
    own = [h for h in hits if not h['p'].get('carried')] or hits
    carried = sorted({h['call'] for h in hits if h['p'].get('carried')} - {h['call'] for h in own})
    calls = _calls_text(h['call'] for h in own) + (f' (carried to {_calls_text(carried)})' if carried else '')
    head = f'{p["kind"].capitalize()} ({p["object"]}{measure}{_page_count(hits)}; {calls}).'
    variants = {}
    for h in own:
        variants.setdefault(_said(h['p']), []).append(h)
    lead = f'{number}. ' if number is not None else '- '
    if len(variants) == 1:
        (said, hs), = variants.items()
        return [f'{lead}{head} {said}', f'   Full text: call {hs[0]["call"]}, {hs[0]["result"]}.']
    # what it means and what can be done, when every call says the same, is printed once after the calls' own lines
    tails = {_said({'means': h['p'].get('means'), 'action': h['p'].get('action')}) for h in own}
    tail = next(iter(tails)) if len(tails) == 1 and all(h['p'].get('text') for h in own) else ''
    out = [f'{lead}{head} The calls say it with their own rows and numbers'
           + ('; what it means and what can be done is the same for each, after them:' if tail else ':')]
    for said, hs in variants.items():
        own_text = hs[0]['p']['text'].strip() if tail else said
        out.append(f'   - {_calls_text(h["call"] for h in hs)}: {own_text} (full text: {hs[0]["result"]})')
    if tail:
        out.append(f'   For each: {tail}')
    return out


def _decision_lines(calls):
    """One line per decision the calls used: the measure or query, the choice as the call wrote it, its calls, and the
    first sentence of the decision."""
    groups = {}
    for c in calls:
        for d in c.get('decisions') or []:
            key = (d.get('of'), d.get('param'), repr(d.get('value')), d.get('how'),
                   d.get('text') if d.get('how') == 'rule' else '')
            groups.setdefault(key, {'d': d, 'calls': []})['calls'].append(c['call'])
    out = []
    for g in groups.values():
        d = g['d']
        out.append(f'- {d.get("of")}: {d.get("text")}; {_calls_text(g["calls"])}.'
                   + (f' Decision: {d["decision"]}' if d.get('decision') else ''))
    return out


def _strata_section(calls):
    """Count contrasts by the size of their changes, independently of the problems they raised."""
    lines = []
    all_strata = some = none = older = 0
    for c in calls:
        for row in c.get('strata', []):
            if isinstance(row, str):  # earlier run records kept only the sentence
                older += 1
                text = row
            else:
                text = row['text']
                if row['larger'] == row['of']:
                    all_strata += 1
                elif row['larger']:
                    some += 1
                else:
                    none += 1
            label = f' ({c["label"]})' if c.get('label') else ''
            lines.append(f'- Call {c["call"]} {c["name"]}{label}: {text}')
    if not lines:
        return []
    counts = (f'Changes larger than the reference spread in all strata: {all_strata}, '
              f'in some: {some}, in none: {none}.')
    if older:
        counts += f' Earlier contrasts without recorded counts: {older}.'
    return ['', f'## Changes within strata and differences at the reference ({len(lines)})', counts, '', *lines]


def problems_page(calls):
    """PROBLEMS.md of a run from the calls .problems.json holds (hicrun.runlog): every problem the calls raised once,
    keyed by page_key, in three sections (PAGE_SECTIONS): to handle; facts of the maps; the decisions the calls used;
    then the open forks of calls given as records (hicrun.page). Within a section in kind order (KINDS), then by count;
    nothing is cut. Each problem names the calls that raised it (run log numbers; a carried copy is named as carried)
    and the result file that holds it in full."""
    groups = {}
    for c in calls:
        for p in c.get('problems') or []:
            groups.setdefault(page_key(p), []).append({'call': c['call'], 'result': c['result'], 'p': p})
    order = {k: i for i, k in enumerate(KINDS)}

    def rank(hits):
        p = hits[0]['p']
        most = max(h['p'].get('n') or 0 for h in hits)
        return order.get(p['kind'], 99), -most, min(h['call'] for h in hits)
    sections = {s: [] for s in PAGE_SECTIONS}
    for hits in sorted(groups.values(), key=rank):
        sections[page_section(hits)].append(hits)
    decisions = _decision_lines(calls)
    last = calls[-1]['call'] if calls else 0
    n = sum(len(v) for v in sections.values())
    out = [f'# Problems of this run ({n}; updated after call {last})',
           'Every problem the calls of this run raised, once, and the library\'s decisions they used. Each names the '
           'calls that raised it (the run log numbers in RUNLOG.md) and the result file that holds it in full. This '
           'file is written again when each call ends; `hic problems` prints it.', '']
    for s in PAGE_SECTIONS[:2]:
        out += [f'## {s} ({len(sections[s])})', PAGE_SAID[s]]
        for i, hits in enumerate(sections[s], 1):
            out += _page_entry(hits, i if s == PAGE_SECTIONS[0] else None)
        if not sections[s]:
            out.append('(none)')
        out.append('')
    s = PAGE_SECTIONS[2]
    out += [f'## {s} ({len(decisions)})', PAGE_SAID[s], *(decisions or ['(none)'])]
    out += _strata_section(calls)
    if any(c.get('forks') for c in calls):      # the open forks of calls given as records (hicrun.page)
        from hicrun import page
        out += ['', *page.forks_section(calls)]
    return '\n'.join(out).rstrip() + '\n'
