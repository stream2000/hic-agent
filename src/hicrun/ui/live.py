"""The live page of a session that is still going (`queued`, `running`, `paused`, `asking`), laid out like a coding
agent's thread (T3 Code, Claude Code), ordered by what the person watching wants to know:

- the dock, fixed at the bottom of the thread where the eye lands: whether the agent is alive, what it does now, the
  hic calls it waits on with their progress, its place in the queue, or its question with the reply box;
- the thread: the question as the person's bubble, the agent's own words as the body text, each stretch of tool work
  between them folded into one line ("Ran 4 commands, read 1 file · 2 calls") that opens to every step and its
  output (the stretch going on now is open), turn ends and resumes as thin dividers;
- the line under the title: who runs it on what data since when, and its folder; the left list: the sections and
  the calls made so far.

The page pulls itself again every 2 s and morphs into the new copy (console.js), like every page that changes."""
import json
import re
from html import escape
from pathlib import Path

from hicrun import calls as running_calls
from hicrun import session_folder
from hicrun.serve import jobs
from hicrun.ui import blocks, links, markdown
from hicrun.ui.history import local, read_text

ACTIVE = ('queued', 'running', 'paused', 'asking')
ASK_PREFIX = 'Question for you:'
HIC_CALL = re.compile(r'\bhic\s+(?:measure|query|compare|run)\s+([A-Za-z0-9_.-]+)')
OUTPUT_LIMIT = 4000


def is_active(session):
    """True when a session is still in flight or waiting for the user's reply."""
    return str(session.get('status') or '') in ACTIVE


def _unwrapped(command):
    match = re.fullmatch(r"/bin/(?:ba)?sh -lc '(.*)'", (command or '').strip(), re.S)
    return match[1].replace("'\\''", "'") if match else (command or '')


def _text_of(content):
    if isinstance(content, list):
        parts = []
        for c in content:
            if not isinstance(c, dict):
                parts.append(str(c))
            elif c.get('type') == 'image':
                parts.append('[image]')
            elif c.get('text'):
                parts.append(str(c['text']))
        return '\n'.join(parts)
    return str(content or '')


def _short_path(path_text):
    text = str(path_text or '')
    if text.startswith(('…/', '[')):
        return text
    parts = [p for p in text.split('/') if p]
    return '/'.join(parts[-2:]) if len(parts) > 2 else text


def _scrub_value(value, scrub):
    if isinstance(value, str):
        return scrub(value)
    if isinstance(value, list):
        return [_scrub_value(v, scrub) for v in value]
    if isinstance(value, dict):
        return {k: _scrub_value(v, scrub) for k, v in value.items()}
    return value


def _tool_summary(name, inp):
    if not isinstance(inp, dict):
        return str(inp or '')[:120]
    if name in ('Read', 'Write', 'Edit', 'MultiEdit', 'NotebookEdit'):
        return _short_path(inp.get('file_path') or inp.get('notebook_path') or inp.get('path') or '')
    if name in ('Glob', 'Grep'):
        pat = inp.get('pattern') or ''
        where = _short_path(inp.get('path') or '')
        return f'{pat} in {where}' if where else str(pat)
    if name in ('WebFetch', 'WebSearch'):
        return str(inp.get('url') or inp.get('query') or '')[:120]
    for key in ('description', 'command', 'path', 'query', 'prompt'):
        if inp.get(key):
            return str(inp[key]).splitlines()[0][:120]
    return ', '.join(f'{k}={str(v)[:30]}' for k, v in list(inp.items())[:3])


def _tool_detail(name, inp):
    if not isinstance(inp, dict):
        return str(inp or '')
    if name in ('Read', 'Write', 'Edit') and inp.get('file_path'):
        lines = [f'path: {inp["file_path"]}']
        if inp.get('old_string') is not None:
            lines.append(f'replace:\n{str(inp["old_string"])[:600]}')
        if inp.get('new_string') is not None:
            lines.append(f'with:\n{str(inp["new_string"])[:600]}')
        return '\n'.join(lines)
    return json.dumps(inp, indent=2, ensure_ascii=False)[:2000]


def _is_wait_exit(command, exit_code):
    return exit_code == 3 and 'hic wait' in (command or '')


def events(session, *, transform=None, public=False):
    """Parse the full `transcript.jsonl` (Codex, Claude Code, or generic JSONL) into chronological stream items.
    When `transform` is given, raw paths, commands, tool inputs and outputs are transformed before `_short_path` or
    truncation so local prefixes cannot be stripped into unredacted fragments. When `public` is True, internal
    `thought` blocks (`reasoning` / `thinking`) are omitted."""
    path = local(session['directory'], session.get('transcript') or 'transcript.jsonl')
    running_now = session.get('status') == 'running'
    scrub = transform or (lambda value: value)
    out, by_id, tasks = [], {}, {}
    idx = 0
    turn_starts = 0

    def next_key(prefix):
        nonlocal idx
        idx += 1
        return f'{prefix}-{idx}'

    for line in read_text(path).splitlines():
        if not line.strip():
            continue
        try:
            ev = json.loads(line)
        except json.JSONDecodeError:
            continue
        if not isinstance(ev, dict):
            continue
        kind = ev.get('type')
        item = ev.get('item') if isinstance(ev.get('item'), dict) else {}

        # ---- Turn / resume boundaries & turn summaries
        if kind == 'turn.started' or (kind == 'system' and ev.get('subtype') == 'init'):
            turn_starts += 1
            if turn_starts > 1 and not (out and out[-1]['kind'] == 'divider'):
                out.append({'kind': 'divider', 'key': next_key('turn'), 'text': 'Resumed'})
            continue

        if kind == 'turn.completed':        # the turn's end: the next turn's start says Resumed
            continue

        if kind == 'turn.failed' or (kind == 'error' and ev.get('message')):
            msg = scrub(str(ev.get('message') or (ev.get('error') or {}).get('message') or 'Turn failed'))
            out.append({'kind': 'error', 'key': next_key('err'), 'text': msg})
            continue

        if kind == 'result':
            if ev.get('is_error'):
                out.append({'kind': 'error', 'key': next_key('err'), 'text': scrub(str(ev.get('result') or 'Run failed'))})
            continue

        # ---- Claude Code runtime system events (background tasks, permissions, etc.)
        if kind == 'system':
            sub = ev.get('subtype') or ''
            if sub == 'task_started' and ev.get('tool_use_id') in by_id:     # a command sent to the background:
                entry = by_id[ev['tool_use_id']]                             # its row carries the task's state
                entry['background'] = True
                if running_now and entry['state'] != 'failed':
                    entry['state'] = 'running'
                tasks[ev.get('task_id')] = entry
            elif sub == 'task_started':
                tid = ev.get('task_id') or next_key('task')
                desc = scrub(str(ev.get('description') or ev.get('task_type') or 'Background task'))
                entry = {'kind': 'event', 'key': f'task-{tid}', 'badge': 'Task',
                         'text': desc, 'state': 'running' if running_now else 'ok'}
                tasks[tid] = entry
                out.append(entry)
            elif sub == 'task_updated':
                tid = ev.get('task_id')
                patch = ev.get('patch') if isinstance(ev.get('patch'), dict) else {}
                if tid in tasks and patch.get('status'):
                    st = str(patch['status'])
                    if st in ('failed', 'completed', 'done', 'killed', 'stopped'):
                        tasks[tid]['background'] = False
                    tasks[tid]['state'] = 'failed' if st == 'failed' else (
                        'ok' if st in ('completed', 'done', 'killed', 'stopped') else tasks[tid]['state'])
            elif sub == 'task_notification':
                tid = ev.get('task_id')
                st = str(ev.get('status') or '')
                summary = scrub(str(ev.get('summary') or ''))
                dur = f' ({ev["duration_ms"] / 1000:.0f}s)' if ev.get('duration_ms') else ''
                if tid in tasks:
                    tasks[tid]['state'] = 'failed' if st == 'failed' else 'ok'
                    tasks[tid]['background'] = False
                    if summary and tasks[tid]['kind'] == 'event':
                        tasks[tid]['text'] = f'{summary}{dur}'
                elif summary:
                    out.append({'kind': 'event', 'key': next_key('task'), 'badge': 'Task',
                                'text': f'{summary}{dur}', 'state': 'failed' if st == 'failed' else 'ok'})
            elif sub == 'permission_denied':
                tool = ev.get('tool_name') or 'Tool'
                reason = scrub(str(ev.get('decision_reason') or ev.get('message') or 'Permission denied'))
                out.append({'kind': 'event', 'key': next_key('perm'), 'badge': f'Denied · {tool}',
                            'text': reason[:160], 'state': 'failed'})
            continue

        # ---- Codex stream items
        if kind in {'item.started', 'item.completed'} and item:
            itype = item.get('type')
            raw_id = item.get('id')
            if itype == 'command_execution':
                entry = by_id.get(raw_id) if raw_id else None
                cmd = scrub(_unwrapped(item.get('command') or ''))
                if entry is None:
                    entry = {
                        'kind': 'command',
                        'key': str(raw_id or next_key('cmd')),
                        'command': cmd,
                        'summary': cmd.splitlines()[0] if cmd else '',
                        'output': '',
                        'state': 'running' if (kind == 'item.started' and running_now) else 'ok',
                        'exit_code': None,
                    }
                    if raw_id:
                        by_id[raw_id] = entry
                    out.append(entry)
                if kind == 'item.completed':
                    code = item.get('exit_code')
                    entry['command'] = cmd or entry['command']
                    entry['summary'] = entry['command'].splitlines()[0] if entry['command'] else entry['summary']
                    entry['output'] = scrub(item.get('aggregated_output') or '')
                    entry['exit_code'] = code
                    entry['state'] = 'failed' if (code not in (0, None) and not _is_wait_exit(entry['command'], code)) else 'ok'
            elif itype == 'file_change':
                entry = by_id.get(raw_id) if raw_id else None
                changes = _scrub_value(item.get('changes') or [], scrub)
                labels = [f'{c.get("kind", "edit")} {_short_path(c.get("path", ""))}' for c in changes[:3]]
                more = f' (+{len(changes) - 3})' if len(changes) > 3 else ''
                detail = '\n'.join(f'{c.get("kind", "edit")}: {c.get("path", "")}' for c in changes)
                if entry is None:
                    entry = {
                        'kind': 'tool',
                        'key': str(raw_id or next_key('file')),
                        'tool': 'Edit',
                        'summary': (', '.join(labels) + more) or 'file change',
                        'detail': detail,
                        'output': '',
                        'state': 'running' if (kind == 'item.started' and running_now) else 'ok',
                    }
                    if raw_id:
                        by_id[raw_id] = entry
                    out.append(entry)
                if kind == 'item.completed':
                    entry['state'] = 'failed' if item.get('status') == 'failed' else 'ok'
            elif itype == 'mcp_tool_call':
                entry = by_id.get(raw_id) if raw_id else None
                tool_name = f'{item.get("server") or "MCP"} · {item.get("tool") or ""}'.strip(' ·')
                if entry is None:
                    args_clean = _scrub_value(item.get('arguments') or {}, scrub)
                    entry = {
                        'kind': 'tool',
                        'key': str(raw_id or next_key('mcp')),
                        'tool': 'MCP',
                        'summary': tool_name,
                        'detail': json.dumps(args_clean, indent=2, ensure_ascii=False)[:1500],
                        'output': '',
                        'state': 'running' if (kind == 'item.started' and running_now) else 'ok',
                    }
                    if raw_id:
                        by_id[raw_id] = entry
                    out.append(entry)
                if kind == 'item.completed':
                    entry['state'] = 'failed' if item.get('status') == 'failed' or item.get('error') else 'ok'
                    if item.get('result') is not None:
                        result_clean = _scrub_value(item['result'], scrub)
                        entry['output'] = json.dumps(result_clean, indent=2, ensure_ascii=False)[:OUTPUT_LIMIT]
            elif itype == 'web_search':
                entry = by_id.get(raw_id) if raw_id else None
                query_text = scrub(str(item.get('query') or ''))
                if entry is None:
                    entry = {
                        'kind': 'tool',
                        'key': str(raw_id or next_key('web')),
                        'tool': 'Web',
                        'summary': query_text,
                        'detail': query_text,
                        'output': '',
                        'state': 'running' if (kind == 'item.started' and running_now) else 'ok',
                    }
                    if raw_id:
                        by_id[raw_id] = entry
                    out.append(entry)
                if kind == 'item.completed':
                    entry['state'] = 'ok'
            elif itype == 'todo_list':
                items = [(scrub(str(t.get('text') or '')), bool(t.get('completed'))) for t in (item.get('items') or [])
                         if isinstance(t, dict) and t.get('text')]
                if items:
                    entry = by_id.get(raw_id) if raw_id else None
                    if entry is None:
                        entry = {'kind': 'plan', 'key': str(raw_id or next_key('plan')), 'items': items}
                        if raw_id:
                            by_id[raw_id] = entry
                        out.append(entry)
                    else:
                        entry['items'] = items
            elif kind == 'item.completed' and itype == 'reasoning':
                if not public:
                    text = (item.get('text') or '').strip()
                    if not text and isinstance(item.get('summary'), list):
                        text = '\n'.join(str(s) for s in item['summary'] if s).strip()
                    if text:
                        out.append({'kind': 'thought', 'key': str(raw_id or next_key('thought')), 'text': scrub(text)})
            elif kind == 'item.completed' and itype == 'agent_message':
                text = (item.get('text') or '').strip()
                if text:
                    is_ask = text.startswith(ASK_PREFIX)
                    body = text[len(ASK_PREFIX):].strip() if is_ask else text
                    out.append({
                        'kind': 'ask' if is_ask else 'agent',
                        'key': str(raw_id or next_key('msg')),
                        'text': scrub(body),
                    })
            elif kind == 'item.completed' and itype == 'error' and item.get('message'):
                out.append({'kind': 'error', 'key': str(raw_id or next_key('err')), 'text': scrub(str(item['message']))})
            elif itype:
                # Generic fallback: keep any other harness item type visible rather than silently dropping it
                clean_item = _scrub_value(item, scrub)
                entry = by_id.get(raw_id) if raw_id else None
                if entry is None:
                    entry = {
                        'kind': 'tool',
                        'key': str(raw_id or next_key('item')),
                        'tool': str(itype),
                        'summary': str(clean_item.get('text') or clean_item.get('name') or clean_item.get('status') or itype)[:120],
                        'detail': json.dumps(clean_item, indent=2, ensure_ascii=False)[:2000],
                        'output': '',
                        'state': 'running' if (kind == 'item.started' and running_now) else 'ok',
                    }
                    if raw_id:
                        by_id[raw_id] = entry
                    out.append(entry)
                if kind == 'item.completed':
                    entry['detail'] = json.dumps(clean_item, indent=2, ensure_ascii=False)[:2000]
                    entry['state'] = 'failed' if item.get('status') == 'failed' else 'ok'
            continue

        # ---- Claude Code assistant & user blocks
        if kind in {'assistant', 'user'}:
            message = ev.get('message')
            if not isinstance(message, dict):
                continue
            for block in message.get('content') or []:
                if not isinstance(block, dict):
                    continue
                btype = block.get('type')
                if kind == 'assistant' and btype == 'thinking':
                    if not public:
                        text = (block.get('thinking') or '').strip()
                        if text:
                            out.append({'kind': 'thought', 'key': next_key('thought'), 'text': scrub(text)})
                elif kind == 'assistant' and btype == 'text':
                    text = (block.get('text') or '').strip()
                    if text:
                        is_ask = text.startswith(ASK_PREFIX)
                        body = text[len(ASK_PREFIX):].strip() if is_ask else text
                        out.append({
                            'kind': 'ask' if is_ask else 'agent',
                            'key': next_key('msg'),
                            'text': scrub(body),
                        })
                elif kind == 'assistant' and btype == 'tool_use':
                    bid = block.get('id')
                    name = block.get('name') or 'Tool'
                    inp = block.get('input') or {}
                    if name == 'Bash':
                        cmd = scrub(_unwrapped(inp.get('command') or ''))
                        desc = scrub((inp.get('description') or '').strip())
                        entry = {
                            'kind': 'command',
                            'key': str(bid or next_key('cmd')),
                            'command': cmd,
                            'summary': desc or (cmd.splitlines()[0] if cmd else ''),
                            'output': '',
                            'state': 'running' if running_now else 'ok',
                            'exit_code': None,
                        }
                        if bid:
                            by_id[bid] = entry
                        out.append(entry)
                    elif name == 'TodoWrite':
                        items = [(scrub(str(t.get('content') or '')), t.get('status') == 'completed')
                                 for t in (inp.get('todos') or []) if isinstance(t, dict) and t.get('content')]
                        if items:
                            out.append({'kind': 'plan', 'key': str(bid or next_key('plan')), 'items': items})
                    else:
                        clean_inp = _scrub_value(inp, scrub)
                        entry = {
                            'kind': 'tool',
                            'key': str(bid or next_key('tool')),
                            'tool': name,
                            'summary': _tool_summary(name, clean_inp),
                            'detail': _tool_detail(name, clean_inp),
                            'output': '',
                            'state': 'running' if running_now else 'ok',
                        }
                        if bid:
                            by_id[bid] = entry
                        out.append(entry)
                elif kind == 'user' and btype == 'tool_result':
                    bid = block.get('tool_use_id')
                    if bid in by_id:
                        entry = by_id[bid]
                        entry['output'] = scrub(_text_of(block.get('content')))
                        is_err = bool(block.get('is_error'))
                        if entry['kind'] == 'command' and is_err and 'hic wait' in entry.get('command', ''):
                            is_err = False
                        entry['state'] = 'failed' if is_err else (
                            'running' if entry.get('background') and running_now else 'ok')
    return out


def _tie_calls(items, calls):
    """Attach recorded calls to the commands that ran `hic measure/query/compare/run` (a small link at the row's end)."""
    names = {}
    for call in calls:
        names.setdefault(call['name'], []).append(call)
    for item in items:
        if item['kind'] != 'command':
            continue
        matched = []
        for name in HIC_CALL.findall(item.get('command') or ''):
            if names.get(name):
                matched.append(names[name].pop(0))
        if matched:
            item['calls'] = matched


def _active_calls(work, session_id, waiting_on=()):
    records = running_calls.records(work)
    by_id = {r.get('id'): r for r in records if r.get('id')}
    out, seen = [], set()
    for cid in waiting_on:
        rec = by_id.get(cid)
        if rec:
            out.append(rec)
            seen.add(cid)
    for rec in records:
        if rec.get('session_id') == session_id and running_calls.state(rec) == 'running' and rec.get('id') not in seen:
            out.append(rec)
            seen.add(rec.get('id'))
    return out


# ---- the line under the title ----------------------------------------------------------------------------------

def head_attrs(session, calls, *, public=False):
    """Who runs it on what data since when, and what it has made so far: one muted line under the title."""
    facts = session_folder.about(session, public=public)
    total, _, failed, _ = blocks.counts(calls)
    problems = len(blocks.keep_in_mind(calls))
    spec = session.get('spec') or {}
    out = [f'<b>{escape(facts[k])}</b>' for k in ('agent', 'data') if facts.get(k)]
    if facts.get('when'):
        out.append(f'started {escape(facts["when"])}')
    out.append(f'{total} call{"" if total == 1 else "s"}')
    if problems:
        out.append(f'<span class="warn">{problems} problem{"" if problems == 1 else "s"}</span>')
    if failed:
        out.append(f'<span class="fail">{failed} failed</span>')
    if not public and facts.get('cores'):
        out.append(f'{escape(facts["cores"])} cores')
    if not public and spec.get('submitted_by'):
        out.append('by ' + escape(str(spec['submitted_by'])))
    return tuple(out)


# ---- the thread ------------------------------------------------------------------------------------------------

def _group_label(group, running):
    """One line for a stretch of tool work: 'Ran 4 commands, read 1 file', or what it does now while it runs."""
    count = lambda pred: sum(1 for i in group if pred(i))
    tools = lambda names: count(lambda i: i['kind'] == 'tool' and i.get('tool') in names)
    reads, edits = tools(('Read', 'Glob', 'Grep')), tools(('Edit', 'Write', 'MultiEdit', 'NotebookEdit'))
    parts = [(count(lambda i: i['kind'] == 'thought'), 'thought', 'thoughts'),
             (reads, 'read {} file', 'read {} files'),
             (edits, 'edited {} file', 'edited {} files'),
             (count(lambda i: i['kind'] == 'command'), 'ran {} command', 'ran {} commands'),
             (count(lambda i: i['kind'] == 'tool') - reads - edits, 'used {} tool', 'used {} tools'),
             (count(lambda i: i['kind'] == 'event'), '{} background event', '{} background events')]
    words = [(one if n == 1 else many).format(n) for n, one, many in parts if n]
    text = ', '.join(words) or 'Worked'
    text = text[0].upper() + text[1:]
    if running:
        now = next((i for i in reversed(group) if i.get('state') == 'running'), None)
        text = (now.get('summary') or now.get('tool') or text) if now else text
    calls_n = sum(len(i.get('calls') or []) for i in group)
    failed = count(lambda i: i.get('state') == 'failed')
    tail = ([f'{calls_n} call{"" if calls_n == 1 else "s"}'] if calls_n else []) + (
        [f'<span class="fail">{failed} failed</span>'] if failed else [])
    return escape(text[:140]) + (f'<span class="wg-meta"> · {" · ".join(tail)}</span>' if tail else '')


def _step(item):
    """One step of a stretch of work: a mark, its kind, what it did; it opens to the command and its output."""
    key = escape(item['key'])
    state = item.get('state', 'ok')
    mark = ('<span class="dot run pulse"></span>' if state == 'running' else
            '<span class="mk fail">×</span>' if state == 'failed' else '<span class="mk">✓</span>')
    css = ' is-running' if state == 'running' else ' is-failed' if state == 'failed' else ''
    if item['kind'] == 'thought':
        return (f'<details class="step" data-key="{key}"><summary><span class="mk">◦</span>'
                f'<span class="verb">Thought</span><span class="desc soft">{escape(item["text"].splitlines()[0][:140])}'
                f'</span></summary><div class="step-body"><div class="thought">{escape(item["text"][:OUTPUT_LIMIT])}'
                '</div></div></details>')
    if item['kind'] == 'event':
        return (f'<div class="step{css}" data-key="{key}"><span class="row">{mark}'
                f'<span class="verb">{escape(item.get("badge") or "Event")}</span>'
                f'<span class="desc soft">{escape(item.get("text") or "")}</span></span></div>')
    output = item.get('output') or ''
    cut = len(output) - OUTPUT_LIMIT
    out_html = (f'<pre class="out">{escape(output[:OUTPUT_LIMIT])}</pre>'
                + (f'<p class="meta">{cut:,} more characters.</p>' if cut > 0 else '')) if output.strip() else (
        '<p class="meta">Running…</p>' if state == 'running' else '')
    if item['kind'] == 'command':
        verb = 'Shell'
        first = (item.get('command') or '').splitlines()[0] if item.get('command') else ''
        summary = item.get('summary') or first
        mono = summary == first
        chips = ''.join(f'<a class="call-chip" href="{links.call_page(c["number"])}"><span class="dot '
                        f'{"fail" if c["status"] == "failed" else "warn" if c.get("problems") else "ok"}"></span>'
                        f'Call {c["number"]}</a>' for c in item.get('calls') or [])
        body = f'<pre class="cmd"><code>{escape(item["command"])}</code></pre>{out_html}'
    else:
        verb = item.get('tool') or 'Tool'
        summary = item.get('summary') or ''
        mono = verb in ('Read', 'Write', 'Edit', 'MultiEdit', 'Glob', 'Grep')
        chips = ''
        detail = item.get('detail') or ''
        body = (f'<pre class="cmd"><code>{escape(detail)}</code></pre>' if detail else '') + out_html
    return (f'<details class="step{css}" data-key="{key}"><summary>{mark}<span class="verb">{escape(verb)}</span>'
            f'<span class="desc{" mono" if mono else ""}">{escape(summary)}</span>{chips}</summary>'
            f'<div class="step-body">{body}</div></details>')


def _workgroup(group, n):
    """A stretch of tool work between two things the agent said: one line, open while it is going on."""
    running = any(i.get('state') == 'running' for i in group)
    pulse = '<span class="dot run pulse"></span>' if running else ''
    return (f'<details class="work{" is-running" if running else ""}" data-key="wg-{n}"{" open" if running else ""}>'
            f'<summary>{pulse}'
            f'<span class="work-label">{_group_label(group, running)}</span></summary>'
            f'<div class="work-body">{"".join(_step(i) for i in group)}</div></details>')


def _plan(item):
    done = sum(1 for _, ok in item['items'] if ok)
    rows = ''.join(f'<li class="{"done" if ok else ""}"><span>{"✓" if ok else "○"}</span>{escape(text)}</li>'
                   for text, ok in item['items'])
    return (f'<div class="plan" data-key="{escape(item["key"])}"><div class="plan-head">Plan · {done}/'
            f'{len(item["items"])} done</div><ul>{rows}</ul></div>')


def _user(text, *, label='', chips=()):
    chip_html = ('<div class="msg-chips">' + ''.join(f'<span class="chip">{escape(c)}</span>' for c in chips)
                 + '</div>') if chips else ''
    return ('<div class="msg msg-user">' + (f'<div class="msg-label">{escape(label)}</div>' if label else '')
            + f'<div class="bubble"><p>{escape(text)}</p>{chip_html}</div></div>')


def _agent(pages, session, transcript_path, text, *, asks=False):
    if transcript_path and transcript_path.is_file():
        body = pages.prose(transcript_path, text, paths=True, session=session if pages.live else None)
    else:
        body = '<div class="prose">' + markdown.render(text) + '</div>'
    if asks:
        return f'<div class="msg msg-agent msg-asks"><div class="msg-label">The agent asked</div>{body}</div>'
    return f'<div class="msg msg-agent">{body}</div>'


def stream_html(pages, session, calls, *, transform=None, public=None):
    """The thread, in the order it happened. A message that is the session's answer is one line that links to the
    overview, where the answer is read (the Log of a finished session)."""
    public = getattr(pages, 'public', False) if public is None else bool(public)
    if transform is None and getattr(pages, 'has_transform', False):
        transform = pages.transform
    scrub = transform or (lambda value: value)
    transcript_path = session_folder.found(session['directory'], 'transcript.jsonl')
    items = events(session, transform=transform, public=public)
    _tie_calls(items, calls)
    from hicrun.ui.history import answer_body
    answer_text = ' '.join(answer_body(scrub(session_folder.read_answer(session['directory']))).split())

    out = []
    chips = [scrub(str(d)) for d in (session.get('data') or (session.get('spec') or {}).get('data') or [])]
    turns = session.get('turns') or []
    if len(turns) > 1:
        for n, turn in enumerate(turns[:-1], 1):
            out.append(_user(scrub(str(turn.get('question') or '')), label=f'Turn {n}', chips=chips if n == 1 else ()))
            turn_answer = Path(session['directory']) / str(turn.get('answer') or f'answer-{n}.md')
            if turn_answer.is_file() and read_text(turn_answer).strip():
                out.append(_agent(pages, session, turn_answer, read_text(turn_answer)))
        out.append(_user(scrub(str(turns[-1].get('question') or '')), label=f'Follow-up {len(turns) - 1}'))
    else:
        question = str((turns[0].get('question') if turns else None) or session.get('question') or '')
        if question:
            out.append(_user(scrub(question), chips=chips))

    exchanges = list(session.get('exchanges') or [])
    asked = 0
    open_ask = scrub((session.get('asks') or '').strip()) if session.get('status') == 'asking' else ''
    group, groups = [], 0

    def flush():
        nonlocal groups
        if group:
            groups += 1
            out.append(_workgroup(group, groups))
            group.clear()

    for i, item in enumerate(items):
        kind = item['kind']
        if kind in ('command', 'tool', 'thought', 'event'):
            group.append(item)
            continue
        flush()
        if kind == 'plan':
            out.append(_plan(item))
        elif kind == 'divider':
            out.append(f'<div class="divider"><span>{escape(item["text"])}</span></div>')
        elif kind == 'error':
            out.append(f'<div class="msg msg-error">{escape(item["text"])}</div>')
        elif kind == 'ask':
            if not (open_ask and i == len(items) - 1 and item['text'].strip() == open_ask):   # the dock shows it
                out.append(_agent(pages, session, transcript_path, item['text'], asks=True))
            if asked < len(exchanges):
                out.append(_user(scrub(str(exchanges[asked].get('reply') or '')), label='Your reply'))
                asked += 1
        elif answer_text and ' '.join(answer_body(item['text']).split()) == answer_text:
            out.append(f'<div class="msg msg-agent"><p class="meta">The agent wrote its answer: <a href="'
                       f'{links.session_page(session)}">read it on the overview</a>.</p></div>')
        else:
            out.append(_agent(pages, session, transcript_path, item['text']))
    flush()
    for ex in exchanges[asked:]:
        if ex.get('asks'):
            out.append(_agent(pages, session, transcript_path, scrub(str(ex['asks'])), asks=True))
        if ex.get('reply'):
            out.append(_user(scrub(str(ex['reply'])), label='Your reply'))
    return ''.join(out)


# ---- the dock --------------------------------------------------------------------------------------------------

def _call_row(rec):
    running = running_calls.state(rec) == 'running'
    total, done = int(rec.get('jobs_total') or 0), int(rec.get('jobs_done') or 0)
    pct = min(100, max(0, round(done * 100 / total))) if total else 0
    bar = (f'<span class="bar"><span style="width:{pct}%"></span></span><span class="jobs">{done}/{total} jobs</span>'
           if total else '<span class="jobs"></span>')
    when = running_calls._span(running_calls._elapsed(rec)) if running else 'ended'
    return (f'<div class="dock-call"><span class="dot {"run pulse" if running else "ok"}"></span>'
            f'<code>{escape(str(rec.get("name") or rec.get("id") or "call"))}</code>'
            f'<span class="meta">{escape(str(rec.get("kind") or ""))} · {escape(when)}</span>{bar}</div>')


def dock(pages, session, items=None):
    """What the agent does now, at the bottom of the thread: its question with the reply box, or its state with the
    hic calls it runs or waits on."""
    state = str(session.get('status') or '')
    work = pages.work
    if state == 'asking':
        question = markdown.render(session.get('asks') or '')
        if not pages.submit:
            form = '<p class="meta">Reply through hic serve or its MCP tools; the same agent goes on from it.</p>'
        else:
            form = (f'<form method="post" action="/submit" class="reply" data-ask-form>'
                    f'<input type="hidden" name="session" value="{escape(session["id"])}">'
                    '<textarea name="question" required rows="3" placeholder="Reply to the agent"></textarea>'
                    '<div class="reply-row"><span class="meta">The same agent goes on from your reply · '
                    'Ctrl+Enter sends</span><button type="submit" class="primary">Reply</button></div></form>')
        return (f'<div class="dock dock-ask"><div class="dock-head"><span class="dot warn"></span>'
                f'<b>The agent asks</b></div><div class="prose ask-q">{question}</div>{form}</div>')
    if state == 'queued':
        try:
            place = jobs.waiting(session['id'], Path(session['directory']).parent)
        except (KeyError, OSError, ValueError):
            place = None
        text = jobs.waiting_text(place) if place else 'Waiting to start the agent.'
        return (f'<div class="dock"><div class="dock-head"><span class="dot run pulse"></span><b>Queued</b>'
                f'<span class="meta">{escape(text)}</span></div></div>')
    if state == 'paused':
        recs = _active_calls(work, session['id'], session.get('waiting_on') or ())
        many = len(session.get('waiting_on') or ()) > 1
        return ('<div class="dock"><div class="dock-head"><span class="dot run pulse"></span><b>Paused</b>'
                f'<span class="meta">hic serve resumes the agent when {"the first of these calls" if many else "this call"}'
                ' ends</span></div>' + ''.join(_call_row(r) for r in recs) + '</div>')
    if state == 'running':
        items = events(session, transform=pages.transform if getattr(pages, 'has_transform', False) else None,
                       public=getattr(pages, 'public', False)) if items is None else items
        now = next((i for i in reversed(items) if i.get('state') == 'running'), None)
        doing = (now.get('summary') or now.get('tool') or '') if now else ''
        recs = _active_calls(work, session['id'])
        return ('<div class="dock"><div class="dock-head"><span class="dot run pulse"></span><b>Working</b>'
                f'<span class="meta doing">{escape(doing[:160]) if doing else "reading or writing"}</span></div>'
                + ''.join(_call_row(r) for r in recs) + '</div>')
    return ''


def view(pages, session, calls):
    """The live page's contents: the thread, then the dock."""
    stream = stream_html(pages, session, calls)
    bottom = dock(pages, session)
    return (f'<section class="live" data-live-session="{escape(session["id"])}" '
            f'data-live-state="{escape(str(session.get("status") or ""))}">'
            f'<div class="thread" id="live-stream">{stream}</div>'
            f'<div class="dock-slot" id="live-dock">{bottom}</div>'
            '</section>')
