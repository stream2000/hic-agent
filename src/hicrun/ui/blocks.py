"""What a session's answer rests on, read from the run's records (the run log, the ledger and `.problems.json`):
what was run, the choices it depended on and who set each, what to be careful about, and the forks the data left open.

Nothing here is written by the agent or by a language model, and nothing reads the agent's answer: the same records
give the same blocks. The blocks come in the session page and in the report (hicrun.report). They add nothing to what
an agent sees: they only read what `hic problems` and the call pages already hold."""
import re
from html import escape
from urllib.parse import quote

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


def calls_text(numbers):
    numbers = sorted(dict.fromkeys(numbers))
    return ('call ' if len(numbers) == 1 else 'calls ') + ', '.join(map(str, numbers))


def _chip(kind):
    label, css = WHO[kind]
    return f'<span class="chip{" " + css if css else ""}">{escape(label)}</span>'


def _value(value):
    if isinstance(value, str):
        return value
    return str(value)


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


def ran(calls):
    """One row per call: the analysis, its samples and the settings that differ from the default."""
    rows = []
    for call in calls:
        record = call.get('record') or {}
        changed = []
        for key, value in (record.get('changed') or {}).items():
            changed.append(f'{key}={value.get("value") if isinstance(value, dict) else value}')
        if not changed:
            changed = [f'{d["param"]}={d["value"]}' for d in (call.get('detail') or {}).get('decisions', [])
                       if d.get('how') == 'changed']
        dataset = record.get('dataset') or ''
        problems = call.get('problems') or ''
        rows.append({'number': call['number'], 'name': call['name'], 'kind': call['kind'], 'dataset': dataset,
                     'label': call.get('label') or '', 'changed': changed, 'status': call['status'],
                     'problems': problems})
    return rows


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


def care(calls):
    """The problems of the calls, once each (result.page_key): the same problem raised by several calls is one entry
    that names them. Entries keep the order of problems_page: kind, then count."""
    groups = {}
    for call in calls:
        detail = call.get('detail') or {}
        for p in detail.get('problems') or []:
            groups.setdefault(result.page_key(p), []).append({'call': call['number'], 'p': p})
    order = {k: i for i, k in enumerate(result.KINDS)}
    out = []
    for hits in groups.values():
        p = hits[0]['p']
        own = [h for h in hits if not h['p'].get('carried')] or hits
        measure = f' in {p["measure"]}' if p.get('measure') else ''
        ns = [h['p'] for h in hits if h['p'].get('n') is not None and h['p'].get('of')]
        best = max(ns, key=lambda q: (q['n'], q['of'])) if ns else None
        count = f', {best["n"]} of {best["of"]} {best.get("unit") or ""}'.rstrip() if best else ''
        out.append({'kind': p['kind'], 'title': f'{p["kind"].capitalize()}: {p["object"]}{measure}{count}',
                    'text': (p.get('text') or '').strip(), 'means': (p.get('means') or '').strip(),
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


def summary(session, calls):
    """Three to five lines for the top of the block: the counts, and what a person most wants to know (what the agent
    set itself, what was left open)."""
    ds = decisions(calls, session)
    problems = care(calls)
    open_forks = forks(calls)
    lines = [f'{len(calls)} call{"" if len(calls) == 1 else "s"} ran: ' + ', '.join(dict.fromkeys(c['name'] for c in calls))
             if calls else 'No call was recorded.']
    set_by_hand = [g for g in ds if g['who'] in ('agent', 'call')]
    pinned = [g for g in ds if g['who'] in ('job', 'lab')]
    parts = [f'{len(ds)} decision{"" if len(ds) == 1 else "s"} used']
    if set_by_hand:
        parts.append(('set by the agent: ' if set_by_hand[0]['who'] == 'agent' else 'set on the call: ') + ', '.join(f'{g["param"]}={_value(g["value"])}' for g in set_by_hand[:4])
                     + (' …' if len(set_by_hand) > 4 else ''))
    if pinned:
        parts.append('fixed beforehand: ' + ', '.join(f'{g["param"]}={_value(g["value"])}' for g in pinned[:4]))
    lines.append('; '.join(parts) if ds else 'No decision parameter was recorded.')
    handle = [p for p in problems if not p['facts']]
    facts = [p for p in problems if p['facts']]
    if problems:
        lines.append(f'{len(handle)} thing{"" if len(handle) == 1 else "s"} to handle'
                     + (f' ({"; ".join(p["title"] for p in handle[:3])}{" …" if len(handle) > 3 else ""})' if handle else '')
                     + (f' and {len(facts)} fact{"" if len(facts) == 1 else "s"} about the maps' if facts else ''))
    else:
        lines.append('No problem was raised.')
    lines.append(f'{len(open_forks)} open fork{"" if len(open_forks) == 1 else "s"}: '
                 + '; '.join(f'{f["by"]} ({f["name"]})' for f in open_forks[:3])
                 if open_forks else 'No open fork: the readings the assets declare as alternatives agree.')
    return lines


# ------------------------------------------------------------------------------------------------------- html

def _call_link(number, text=None, link=True):
    if not link:
        return escape(text or str(number))
    return f'<a href="call-{number}.html">{escape(text or str(number))}</a>'


def ran_html(rows, link=True):
    if not rows:
        return '<p class="meta">No calls recorded.</p>'
    body = ''.join(
        f'<tr><td>{_call_link(r["number"], link=link)}</td><td>{escape(r["name"])} <span class="meta">{escape(r["kind"])}'
        f'{" · " + escape(r["label"]) if r["label"] else ""}</span></td><td>{escape(r["dataset"])}</td>'
        f'<td>{"<code>" + escape(", ".join(r["changed"])) + "</code>" if r["changed"] else "—"}</td>'
        f'<td>{escape(str(r["problems"] or r["status"]))}</td></tr>' for r in rows)
    return ('<div class="table-scroll"><table><thead><tr><th>#</th><th>Analysis</th><th>Data</th>'
            '<th>Setting that differs</th><th>Result</th></tr></thead><tbody>' + body + '</tbody></table></div>')


def decisions_html(groups, asset_link=None):
    if not groups:
        return '<p class="meta">The calls recorded no parameter marked as a decision.</p>'
    legend = ('<p class="meta">Parameters the assets mark as decisions. <b>Who set it</b> says where the value '
              'came from; a value set on the call is the one that differs from the definition\'s default.</p>')
    rows = []
    for g in groups:
        name = escape(str(g['param']))
        of = escape(str(g['of'] or ''))
        link = asset_link(g['of']) if asset_link and g['of'] else None
        of_html = f'<a href="{link}">{of}</a>' if link else of
        default = f'<br><span class="meta">default {escape(g["default"])}</span>' if g['default'] and g['who'] in (
            'agent', 'call', 'job', 'lab') else ''
        rule = f'<br><span class="meta">{escape(g["text"])}</span>' if g['who'] == 'rule' and g['text'] else ''
        rows.append(f'<tr><td><code>{name}</code><br><span class="meta">{of_html} · {escape(calls_text(g["calls"]))}'
                    f'</span></td><td>{escape(_value(g["value"]))}{default}</td><td>{_chip(g["who"])}{rule}</td>'
                    f'<td>{escape(g["decision"])}</td></tr>')
    return (legend + '<div class="table-scroll"><table><thead><tr><th>Choice</th><th>Value</th><th>Who set it</th>'
            '<th>What the other value does</th></tr></thead><tbody>' + ''.join(rows) + '</tbody></table></div>')


def care_html(entries, link=True):
    if not entries:
        return '<p class="meta">No problem was raised by any call.</p>'
    rows = []
    for e in entries:
        calls_ = calls_text(e['calls']) + (f' (carried to {calls_text(e["carried"]).split(" ", 1)[1]})' if e['carried'] else '')
        said = escape(e['text'])
        means = f'<br><span class="meta">{escape(e["means"][:1].upper() + e["means"][1:])}</span>' if e['means'] else ''
        action = f'<br><span class="meta">→ {escape(e["action"])}</span>' if e['action'] else ''
        tag = '<span class="chip">fact about the maps</span> ' if e['facts'] else ''
        rows.append(f'<tr><td>{tag}{escape(e["title"])}</td><td>{said}{means}{action}</td>'
                    f'<td>{_call_link(e["calls"][0], calls_, link)}</td></tr>')
    return ('<p class="meta">The same problem raised by several calls is listed once.</p>'
            '<div class="table-scroll"><table><thead><tr><th>Problem</th><th>What it says</th><th>Where</th></tr></thead>'
            '<tbody>' + ''.join(rows) + '</tbody></table></div>')


def forks_html(entries):
    if not entries:
        return '<p>No open fork in this run: the readings the assets declare as alternatives agree in their conclusions.</p>'
    out = []
    for f in entries:
        out.append(f'<h4>{escape(str(f["by"]))} <span class="meta">{escape(f["name"])} · {escape(calls_text(f["calls"]))}'
                   '</span></h4><ul>')
        for reading in f['readings']:
            out.append(f'<li>call {reading["call"]}: ' + '; '.join(
                f'{escape(str(n))} <b>{escape(str(v))}</b>' for n, v in reading['branches']) + '</li>')
        out.append('</ul>')
    return ''.join(out)


def section(session, calls, asset_link=None, link=True):
    """The 'What this answer rests on' block: three to five summary lines, then each part folded."""
    if not calls:
        return '<section><p class="meta">No analysis call was recorded in this run, so there is nothing an answer rests on.</p></section>'
    lines = ''.join(f'<li>{escape(line)}</li>' for line in summary(session, calls))
    ds = decisions(calls, session)
    problems = care(calls)
    open_forks = forks(calls)
    parts = [
        f'<details><summary>What was run ({len(calls)})</summary>{ran_html(ran(calls), link)}</details>',
        f'<details><summary>Choices the answer depends on ({len(ds)})</summary>{decisions_html(ds, asset_link)}</details>',
        f'<details><summary>What to be careful about ({len(problems)})</summary>{care_html(problems, link)}</details>',
        f'<details><summary>Where the data did not settle it ({len(open_forks)})</summary>{forks_html(open_forks)}'
        '</details>',
    ]
    return ('<section><h2>What this answer rests on</h2><p class="meta">Read from the run\'s records; nothing here is '
            'written by the agent.</p><div class="panel"><ul class="rests">' + lines + '</ul>' + ''.join(parts)
            + '</div></section>')


def figures_html(entries, src, link=True):
    """'Figures worth looking at': each drawn figure with what to look for, from figures.json (hicrun.figures).
    `src` maps a figure's file name to the address of its picture. Placed last on the page: it is what a reader
    reaches for after the answer and what it rests on."""
    drawn = [e for e in entries if not e.get('error')]
    if not entries:
        return ''
    out = ['<section><h2>Figures worth looking at</h2><p class="meta">Drawn after the run from the same tables the result was '
           'read from. The agent did not see them.</p>']
    for e in drawn:
        calls = calls_text(e['calls']) if e.get('calls') else ''
        facts = ' · '.join(filter(None, [calls, f'{len(e["samples"])} sample{"s" if len(e["samples"]) != 1 else ""}',
                                         f'{e["left_out"]} left out to keep it readable' if e.get('left_out') else '']))
        out.append(f'<figure class="seen"><img loading="lazy" src="{escape(src(e["file"]))}" alt="{escape(e["title"])}">'
                   f'<figcaption><strong>{escape(e["title"])}</strong> <span class="meta">{escape(facts)}</span>'
                   f'<br>Look for: {escape(e["look_for"])}</figcaption></figure>')
    for e in entries:
        if e.get('error'):
            out.append(f'<p class="meta">{escape(e["title"])} was not drawn: {escape(e["error"])}</p>')
    out.append('</section>')
    return ''.join(out)


def merged_problems(calls):
    """The problems of a set of calls, once each, as (title, call numbers): for the run history card."""
    return [(e['title'], e['calls'] + e['carried']) for e in care(calls) if not e['facts']]


def asset_page(name):
    return 'asset-' + quote(name, safe='') + '.html'
