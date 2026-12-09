"""The MCP endpoint of `hic serve` (POST /mcp, JSON in and out): the read-only tools of `hic mcp` and five more:

  hic_profiles   the agent profiles, the registered datasets
  hic_submit     put a question in the queue; returns the job id
  hic_job        a job's state; with wait, waits (at most 50 s) for it to end; at its end the answer, what it rests on
                 and the links to its page and report
  hic_jobs       the latest jobs
  hic_cancel     stop a job

The analysis itself is always run by the headless agent on the server; no tool here runs a measure. Nothing says how
long a job will take. A remote agent that submitted a job waits with hic_job(wait=50), not with a loop of its own."""
import json
import time

from hicrun import config, data, mcp, settings
from hicrun.serve import jobs, profiles

PORT = {'value': 8765}
ANSWER_LIMIT = 3000
_STR = {'type': 'string'}

TOOLS = [
    {'name': 'hic_profiles', 'title': 'agent profiles and datasets',
     'description': 'The agent profiles a job can run under (headless Claude Code, Codex, ... with their models) and '
                    'the registered datasets. Look here before hic_submit.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'hic_submit', 'title': 'submit a question',
     'description': 'Put a question about Hi-C data in the queue; a headless agent on the server answers it with '
                    'HiCAgent. Returns the job id at once; read the result with hic_job. Give the question in the '
                    "user's words.",
     'inputSchema': {'type': 'object', 'properties': {
         'question': _STR, 'data': {'type': ['string', 'array'], 'items': _STR,
                                    'description': 'a registered dataset name, or files on the server'},
         'profile': {**_STR, 'description': 'a profile name from hic_profiles; default the first'},
         'assets': {**_STR, 'description': 'an asset version offered by hic_profiles; default the one the server runs with'},
         'parameters': {'type': 'array', 'items': _STR, 'description': 'parameters to fix for this run, each '
                        '"<measure or query>.<parameter>=<value>"; leave out to keep every definition default'}},
         'required': ['question']}},
    {'name': 'hic_job', 'title': 'a job',
     'description': "A job's state, the calls made so far, and when it has ended its answer, what the answer rests on "
                    '(choices, problems, open forks) and the links to its page and report. wait=50 waits up to 50 '
                    'seconds for it to end: use that instead of polling.',
     'inputSchema': {'type': 'object', 'properties': {'id': _STR, 'wait': {'type': 'integer', 'default': 0}},
                     'required': ['id']}},
    {'name': 'hic_jobs', 'title': 'latest jobs', 'description': 'The latest jobs, newest first, one line each.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'hic_cancel', 'title': 'cancel a job',
     'description': 'Cancel a queued job, or stop a running one.',
     'inputSchema': {'type': 'object', 'properties': {'id': _STR}, 'required': ['id']}},
]
INSTRUCTIONS = ('HiCAgent as a service: submit a question about Hi-C data with hic_submit and read the answer with '
                'hic_job (wait=50). A headless agent on the server runs the analysis with verified, registered '
                'analyses; the answer comes back with what it rests on. The read-only tools (hic_list, '
                'hic_describe, hic_datasets, ...) show what the library can do.')


def base_url():
    return (settings.get('serve_public_url') or f'http://127.0.0.1:{PORT["value"]}').rstrip('/')


def _page_links(sid):
    from hicrun.ui import history
    base = base_url()
    session = next((s for s in history.History(config.work().expanduser().resolve()).sessions if s['id'] == sid), None)
    links = [f'Page: {base}/session-{sid}.html']
    if session and (session['directory'] / 'report' / 'report.html').is_file():
        links.append(f'Report: {base}/report-{sid}/report.html')
    return session, links


def job_text(sid, wait=0):
    deadline = time.time() + min(max(int(wait or 0), 0), 50)
    record = jobs.status(sid)
    while record['status'] in jobs.ACTIVE and time.time() < deadline:
        time.sleep(1.5)
        record = jobs.status(sid)
    spec = record.get('spec') or {}
    lines = [f'Job {sid}: {record["status"]}', f'Question: {record.get("question")}',
             f'Agent: {(spec.get("profile") or {}).get("name") or record.get("agent")}']
    calls = record.get('calls_so_far') or []
    if calls:
        lines.append('Calls so far: ' + '; '.join(f'{c["number"]} {c["name"]} ({c["status"]})' for c in calls))
    if record['status'] in jobs.ACTIVE:
        lines.append('Not finished: call hic_job again with wait=50.')
        return '\n'.join(lines)
    if record.get('error'):
        lines.append(f'Error: {record["error"]}')
    folder = jobs.sessions_dir() / sid
    answer = (folder / (record.get('answer') or 'answer.md'))
    if answer.is_file() and answer.read_text().strip():
        text = answer.read_text().strip()
        lines += ['', 'Answer:', text[:ANSWER_LIMIT] + (' …(cut; the page has all of it)' if len(text) > ANSWER_LIMIT else '')]
    session, links = _page_links(sid)
    if session:
        from hicrun.ui import blocks
        lines += ['', 'What it rests on:'] + [f'- {line}' for line in blocks.summary(session, session['items'])]
    lines += [''] + links
    return '\n'.join(lines)


def call(name, args):
    """(text, is_error) of one tool; a refusal is said to the agent, not raised."""
    try:
        if name == 'hic_profiles':
            lines = ['Profiles:'] + [f'- {p["name"]} ({p["harness"]}{", " + p["model"] if p["model"] else ""})'
                                     + (f': {p["note"]}' if p['note'] else '')
                                     for p in map(profiles.public, profiles.load())]
            from hicrun.serve import assets as asset_versions
            offered = asset_versions.refs()
            lines += ['', 'Asset versions: the version this server runs with' + ''.join(
                f'; {v["ref"]} ({v["sha"][:7]}, {v["date"]})' for v in offered)]
            lines += ['', 'Datasets: ' + (', '.join(data.datasets()) or 'none registered')]
            return '\n'.join(lines), False
        if name == 'hic_submit':
            items = args.get('data') or []
            items = [items] if isinstance(items, str) else list(items)
            sid = jobs.submit(args.get('question') or '', items, args.get('profile'), via='mcp', user='mcp',
                              assets=args.get('assets') or None, parameters=args.get('parameters') or [])
            return (f'Job {sid} queued. Read it with hic_job(id="{sid}", wait=50); the page will be at '
                    f'{base_url()}/session-{sid}.html'), False
        if name == 'hic_job':
            return job_text(str(args.get('id') or ''), args.get('wait') or 0), False
        if name == 'hic_jobs':
            rows = jobs.listing(20)
            return ('\n'.join(f'{r["id"]}  {r["status"]:<9} {r["profile"]}  {r["question"][:80]}' for r in rows)
                    or 'No jobs yet.'), False
        if name == 'hic_cancel':
            return f'Job {args.get("id")}: {jobs.cancel(str(args.get("id") or ""))}', False
    except (ValueError, OSError) as exc:
        return str(exc), True
    return f'no tool {name!r}', True


class Backend:
    TOOLS = TOOLS
    INSTRUCTIONS = INSTRUCTIONS
    call = staticmethod(call)


def handle_body(body, via='mcp'):
    """The JSON reply to the body of a POST /mcp (None for a notification)."""
    try:
        message = json.loads(body)
    except ValueError:
        return mcp._error(None, -32700, 'parse error')
    if isinstance(message, list):
        replies = [r for r in (mcp.handle(m, Backend) for m in message) if r]
        return replies or None
    return mcp.handle(message, Backend)
