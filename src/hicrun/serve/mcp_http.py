"""The MCP endpoint of `hic serve` (POST /mcp, JSON in and out): the read-only tools of hicrun.mcp and six more:

  hic_run        run hic query, measure or compare on the server as an agent with a shell would (hicrun.serve.remote)

  hic_profiles   the agent profiles, the registered datasets
  hic_submit     put a question in the queue; returns the job id
  hic_job        a job's state; with wait, waits (at most 50 s) for it to end; at its end the answer, what it rests on
                 and the links to its page and report
  hic_jobs       the latest jobs
  hic_cancel     stop a job

A question put to hic_submit is answered by the headless agent on the server; with hic_run the remote agent answers it
itself. Nothing says how long a job will take. A remote agent that submitted a job waits with hic_job(wait=50), not with a loop of its own."""
import json
import time

from hicrun import config, data, mcp, settings
from hicrun.serve import jobs, profiles, remote

PORT = {'value': 8765}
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
    {'name': 'hic_run', 'title': 'run hic on the server',
     'description': 'Run hic query, measure or compare on the server, as an agent with a shell would, and get what it '
                    'printed (its result page: problems, choices, readings; the step lines it printed on the way are left out). A call opens a session '
                    "(give question, the user's words, to name it) and returns its id; give that session with the next "
                    'calls to keep them together. A call that is '
                    'still running says so: ask again with session and run (wait=50). When you have answered the user, record the '
                    'answer with session and answer: the session page shows it beside the calls, with its report. Read a whole result with '
                    'hic_result, the problems with hic_problems; find and read analyses with hic_list and hic_describe.',
     'inputSchema': {'type': 'object', 'properties': {
         'argv': {'type': 'array', 'items': _STR, 'description': 'the arguments after hic: the name, the dataset, then parameters as key=value, e.g. '
                  '["query", "<name>", "<dataset>", "reference=UT", "condition=IAA"]; hic describe <name> --detail gives the call'},
         'question': {**_STR, 'description': "the user's question itself, word for word (not instructions about the tools), to name the session a call without session opens; optional"},
         'session': {**_STR, 'description': 'the session id the first call returned'},
         'answer': {**_STR, 'description': 'the answer you gave the user, with session: recorded as the session\'s answer'},
         'run': {'type': 'integer', 'description': 'a run number of that session, to wait for it instead of starting one'},
         'wait': {'type': 'integer', 'description': 'seconds to wait for the call to end, at most 50; default 50'}}}},
    {'name': 'hic_job', 'title': 'a job',
     'description': "A job's state, the calls made so far, and when it has ended its answer, what the answer rests on "
                    '(choices, problems, open forks) and the links to its page and report. wait=50 waits up to 50 '
                    'seconds for it to end: use that instead of polling. The result carries a link to download the run '
                    '(results, scripts, recorded inputs) as a zip.',
     'inputSchema': {'type': 'object', 'properties': {
         'id': _STR, 'wait': {'type': 'integer', 'default': 0},
         'from': {'type': 'integer', 'description': 'a long answer comes in parts: the character to go on from, as '
                                                   'the cut says'},
         'figure': {'type': 'integer', 'description': 'the number of a figure the job drew (the answer lists them): '
                                                      'returned as an image'}},
                     'required': ['id']}},
    {'name': 'hic_jobs', 'title': 'latest jobs', 'description': 'The latest jobs, newest first, one line each.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'hic_cancel', 'title': 'cancel a job',
     'description': 'Cancel a queued job, or stop a running one.',
     'inputSchema': {'type': 'object', 'properties': {'id': _STR}, 'required': ['id']}},
]
INSTRUCTIONS = (
    'HiCAgent as a service. Two ways. (1) Hand the question over: hic_submit with the user\'s question as they asked it '
    '(only the question, no instructions about tools), then hic_job with wait=50, again and again until it ends: a '
    'headless agent on the server answers. A first run on large maps can take an hour or more; the job goes on whether '
    'you wait or not, so tell the user it is still running and call hic_job again later instead of answering without it. '
    'The answer comes with what it rests on, the figures '
    '(hic_job figure=N returns one as an image) and a download link for the whole run; a long answer is read in parts '
    'with hic_job from=. One question may ask for several analyses. (2) Run single calls yourself: find an analysis with '
    'hic_list and hic_describe, run it with hic_run (argv such as ["query", "<name>", "<dataset>", "key=value"]; '
    'give the user\'s question to name the session; a call that is still running is waited for with session, run and '
    'wait=50), and read the result with hic_result (page=files lists the tables a call wrote, file=<name> reads one a page '
    'at a time) and hic_problems. Use (1) for a whole analysis and (2) to check a number. Links in the replies are the '
    'server\'s addresses: read results with the tools. A call whose inputs and parameters were run before in this work '
    'folder is reused, so a follow-up question on the same data is quick.')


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


def job_text(sid, wait=0, start=0):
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
        start = max(int(start or 0), 0)
        chunk, more = remote.part(text, start)
        lines += ['', 'Answer:' if not start else f'Answer, from character {start}:', chunk]
        if more is not None:
            lines.append(f'…(the answer goes on: hic_job id={sid} from={more}; {len(text)} characters in all)')
    session, links = _page_links(sid)
    if session:
        from hicrun.ui import blocks
        lines += ['', 'What it rests on:'] + [f'- {line}' for line in blocks.summary(session, session['items'])]
    lines += [''] + links
    if session:
        lines.append(f'Download the run (tables, scripts, inputs, replay recipe) as a zip: {base_url()}/export-{sid}.zip')
        drawn = figure_list(sid)
        if drawn:
            lines += ['Figures (hic_job id=%s figure=N returns one as an image):' % sid] + [
                f'  {n}. {entry.get("title") or entry.get("name")}' for n, entry in enumerate(drawn, 1)]
    return '\n'.join(lines)


def figure_list(sid):
    """The figures a session's report drew: the entries of figures.json that have a picture."""
    from hicrun import figures
    folder = jobs.sessions_dir() / sid / 'report' / 'figures'
    return [e for e in figures.read_entries(folder) if not e.get('error') and (folder / e.get('file', '')).is_file()]


def figure_image(sid, number):
    folder = jobs.sessions_dir() / sid / 'report' / 'figures'
    drawn = figure_list(sid)
    try:
        entry = drawn[int(number) - 1]
        if int(number) < 1:
            raise IndexError
    except (IndexError, ValueError, TypeError):
        raise ValueError(f'job {sid} has {len(drawn)} figure(s); figure is a number from 1 to {len(drawn)}') from None
    return mcp.image_content(folder / entry['file'])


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
        if name == 'hic_run':
            return remote.run(args), False
        if name == 'hic_job' and args.get('figure'):
            return figure_image(str(args.get('id') or ''), args['figure']), False
        if name == 'hic_job':
            return job_text(str(args.get('id') or ''), args.get('wait') or 0, args.get('from') or 0), False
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
