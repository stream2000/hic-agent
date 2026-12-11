"""The MCP endpoint of `hic serve` (POST /mcp, JSON in and out): the read-only tools of hicrun.mcp and five more:

  hic_run        run hic query, measure, compare or register on the server as an agent with a shell would
                 (hicrun.serve.remote); argv=["guide"] returns the guide

  hic_profiles   the agent profiles a handed-over question runs under, and the library versions offered
  hic_submit     put a question in the queue; returns the job id
  hic_job        a job's state; with wait, waits (at most 50 s) for it to end; at its end the answer, what it rests on
                 and the links to its page and report
  hic_cancel     stop a job

A question put to hic_submit is answered by an agent on the server; with hic_run the remote agent answers it
itself. Nothing says how long a job will take. A remote agent that submitted a job waits with hic_job(wait=50), not with
a loop of its own. `hic_history` lists the jobs with the other sessions, so there is no list of jobs of its own.

The address of the endpoint is all a remote agent is given (no skill, no document on its machine), and it is laid
out as the local skill is, read as it is needed: the `initialize` instructions (in every conversation, as short as the
skill's description: what HiCAgent is, that the agent is not on the server, to read the guide before the first
analysis, the page link), one or two sentences a tool, the guide (`hic_run argv=["guide"]`: USAGE.md, which the local
skill reads too, after a preface that maps its commands to these tools), and the next step in each reply. The pages and the endpoint are one server on one port, so the tunnel that
reaches the endpoint opens the pages in the user's browser; every finished job or call gives its page's link for the
agent to hand on."""
import json

from hicrun import config, mcp, session_folder
from hicrun.serve import base_url
from hicrun.serve import jobs, profiles, remote

_STR = {'type': 'string'}

TOOLS = [
    {'name': 'hic_profiles', 'title': 'agent profiles',
     'description': 'The agent profiles a handed-over question can run under (an agent and its model each, set by the '
                    'server\'s administrator, and whether it runs code of its own here) and the library versions '
                    'offered.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'hic_submit', 'title': 'submit a question',
     'description': 'Hand a whole question over, in the user\'s words: an agent on the server answers it with '
                    'HiCAgent, with full access there, as the server account\'s own agent. Leave model out unless '
                    'the user asks for one. Returns a job id at once; follow it with hic_job wait=50.',
     'inputSchema': {'type': 'object', 'properties': {
         'question': _STR, 'data': {'type': ['string', 'array'], 'items': _STR,
                                    'description': 'a registered dataset, or files on the server: contact maps, and '
                                                   'other files or folders (a sample sheet, a gene table) the agent '
                                                   'reads as they are'},
         'profile': {**_STR, 'description': 'from hic_profiles; default the first'},
         'assets': {**_STR, 'description': 'a library version hic_profiles offers; default the running one'},
         'parameters': {'type': 'array', 'items': _STR, 'description': '"<measure or query>.<parameter>=<value>" to fix'},
         'model': {**_STR, 'description': "the agent's own model name; default the profile's"},
         'cores': {'type': 'integer', 'description': "cores the agent's calls and its own code may use; default the "
                                                     "server's"},
         'run': {'type': 'string', 'enum': ['interactive', 'headless'],
                 'description': 'interactive (default): the agent may stop with a question for the user and draws '
                                'figures for a reader; headless: it runs to the end with no questions, and its page puts '
                                'the analysis process first'},
         'session': {**_STR, 'description': 'a finished job\'s id: the question is a follow-up to it, answered by the same '
                                            'agent conversation and shown on its page (its data and profile are kept)'}},
         'required': ['question']}},
    {'name': 'hic_run', 'title': 'run hic on the server',
     'description': 'Run hic on the server as an agent with a shell would: query, measure, compare, register or figure (argv '
                    'is what follows hic), or argv=["guide"]: how to use HiCAgent through these tools, to read once '
                    'before the first analysis. Returns the printed page and the session\'s page link.',
     'inputSchema': {'type': 'object', 'properties': {
         'argv': {'type': 'array', 'items': _STR, 'description': 'e.g. ["query", "<name>", "<dataset>", "key=value"]'},
         'question': {**_STR, 'description': "the user's words: names the session a first call opens"},
         'session': {**_STR, 'description': 'the session id a first call returned'},
         'answer': {**_STR, 'description': 'with session: your answer to the user, recorded'},
         'run': {'type': 'integer', 'description': 'with session: a run to wait for'},
         'wait': {'type': 'integer', 'description': 'seconds, at most 50 (default)'}}}},
    {'name': 'hic_job', 'title': 'a job',
     'description': 'A handed-over job: its state and calls so far; at its end the answer, what it rests on and the '
                    'page link. wait=50 waits up to 50 s: call again until it ends. from= reads a long answer on; '
                    'figure=N returns one of its figures.',
     'inputSchema': {'type': 'object', 'properties': {
         'session': {**_STR, 'description': 'the job id hic_submit gave'}, 'id': {**_STR, 'description': 'the same, as '
                                                                                   'the replies write it'},
         'wait': {'type': 'integer', 'default': 0}, 'from': {'type': 'integer'}, 'figure': {'type': 'integer'}}}},
    {'name': 'hic_cancel', 'title': 'cancel a job or a call',
     'description': 'Cancel a queued job or stop a running one; with a hic_run session id, stop its running calls (run=N: '
                    'that run\'s call). A rerun reuses the finished jobs.',
     'inputSchema': {'type': 'object', 'properties': {'session': {**_STR, 'description': 'a job id or a hic_run session id'},
                                                      'id': {**_STR, 'description': 'the same'},
                                                      'run': {'type': 'integer'}}}},
]
INSTRUCTIONS = (
    'HiCAgent: verified Hi-C and Micro-C analyses (A/B compartments, TADs and boundaries, loops, contact decay P(s), '
    'differential contacts, replicate reproducibility, comparing conditions) on contact maps registered on this '
    'server. You are not on the server: everything goes through these tools. Before the first analysis, read the guide '
    'once: hic_run argv=["guide"] (registering the user\'s maps, finding an analysis, waiting, reading a result page, '
    'handing a whole question to the agent on the server). Each finished run gives a link to its result page: give it '
    'to the user to open in their browser.')


_SAID = {}         # job id -> (calls so far, the running call and its progress) of the last reply: hic wait's rule


def _running(sid):
    """The call of job `sid` running now (its call record), or None."""
    from hicrun import calls
    return next((r for r in reversed(calls.records()) if r.get('session_id') == sid and calls.state(r) == 'running'),
                None)


def job_text(sid, wait=0, start=0):
    found = [jobs.status(sid)]

    def ended():
        found[0] = jobs.status(sid)
        return found[0]['status'] not in jobs.ACTIVE
    remote.waited(wait, ended, 1.5)
    record = found[0]
    calls_so_far = record.get('calls_so_far') or []
    if record['status'] in jobs.ACTIVE:
        from hicrun import calls
        now = _running(sid)
        moved = (len(calls_so_far), now and now['id'], now and (now.get('step'), now.get('jobs_done'), now.get('jobs_total')))
        if wait and _SAID.get(sid) == moved:           # nothing moved since the last reply: one short line
            return (f'Job {sid}: {record["status"]}, ' + (calls.heartbeat(now)[len('hic wait: '):] if now else
                    f'{session_folder.duration({**record, "ended": jobs.now()})} so far') + '. hic_job wait=50 again.')
        _SAID[sid] = moved
    facts = session_folder.about(record)
    lines = [f'Job {sid}: {record["status"]}', f'Question: {record.get("question")}',
             '; '.join(f'{k}: {v}' for k, v in facts.items() if k in ('agent', 'profile', 'data', 'cores', 'took'))]
    if record['status'] == 'asking':        # the agent waits for the person's answer
        return '\n'.join(lines + (['Finished calls:'] + [f'  {line}' for line in jobs.finished(sid)] if calls_so_far
                                   else []) + jobs.asks_text(record))
    if calls_so_far and record['status'] in jobs.ACTIVE:      # while it runs: what each finished call found
        lines += ['Finished calls:'] + [f'  {line}' for line in jobs.finished(sid)]
    elif calls_so_far:
        lines.append('Calls so far: ' + '; '.join(f'{c["number"]} {c["name"]} ({c["status"]})' for c in calls_so_far))
    if record['status'] in jobs.ACTIVE:
        if record['status'] == 'paused':
            lines.append(jobs.paused_text(record))
        if now:
            lines.append(remote.running(now))
        place = jobs.waiting(sid)
        if place:
            lines.append(jobs.waiting_text(place))
        lines.append('Not finished: call hic_job again with wait=50.')
        return '\n'.join(lines)
    _SAID.pop(sid, None)
    if record.get('needs_action'):          # it could not start: what the user does (hicrun.setup.start)
        from hicrun.setup import start as starting
        lines.append(f'Needs action: {starting.said(record["needs_action"], starting.THEN_SUBMIT)} {starting.RELAY}')
    elif record.get('error'):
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
    from hicrun.ui import history
    session = next((x for x in history.History(config.work().expanduser().resolve()).sessions if x['id'] == sid), None)
    if session:
        from hicrun.ui import blocks
        lines += ['', 'What it rests on:'] + [f'- {line}' for line in blocks.summary(session, session['items'])]
    pictures = session_folder.figures(folder)
    if pictures:
        lines += ['', f'Figures (hic_job id={sid} figure=N returns one as an image):'] + [
            f'  {n}. {title}' for n, (title, _) in enumerate(pictures, 1)]
    if (folder / 'report' / 'report.html').is_file():
        lines += ['', f'Report: {base_url()}/report-{sid}/report.html']
    lines += ['', remote.links(sid)]
    return '\n'.join(lines)


def figure_image(sid, number):
    """Figure `number` of hic_job's list (session_folder.figures) as an image content block."""
    pictures = session_folder.figures(jobs.sessions_dir() / sid)
    try:
        if int(number) < 1:
            raise IndexError
        title, path = pictures[int(number) - 1]
    except (IndexError, ValueError, TypeError):
        raise ValueError(f'job {sid} has {len(pictures)} figure(s); figure is a number from 1 to {len(pictures)}') from None
    if path.suffix.lower() not in mcp.IMAGE_TYPES or path.stat().st_size > mcp.IMAGE_LIMIT:
        raise ValueError(f'figure {number} ({title}) is not a PNG or JPEG under {mcp.IMAGE_LIMIT} bytes: its page shows it')
    return mcp.image_content(path)


def call(name, args):
    """(text, is_error) of one tool; a refusal is said to the agent, not raised."""
    try:
        if name == 'hic_profiles':
            from hicrun.setup import start
            lines = ['Profiles:']
            for p in profiles.load():
                head = (f'- {p["name"]} ({p["harness"]}{", " + p["model"] if p["model"] else ""})'
                        + (f': {p["note"]}' if p['note'] else ''))
                found = jobs.blockers(p)
                if found:                # cannot start here: why and the fix, for the user
                    lines.append(f'{head}; unavailable: {" ".join(b.say() for b in found)}')
                    continue
                listed = start.models(p['harness'], p, max_age=300)
                lines.append(f'{head}; full access, runs its own code there when it needs to'
                             + (f'; models: {", ".join(listed[:12])}' + (f' (and {len(listed) - 12} more)'
                                                                         if len(listed) > 12 else '') if listed else ''))
            from hicrun.serve import assets as asset_versions
            offered = asset_versions.refs()
            lines += ['hic_submit model= takes one of these, or any full model id the agent\'s login or gateway serves.', '',
                      'Asset versions: the version this server runs with' + ''.join(
                f'; {v["ref"]} ({v["sha"][:7]}, {v["date"]})' for v in offered)]
            return '\n'.join(lines), False
        if name == 'hic_submit':
            items = args.get('data') or []
            items = [items] if isinstance(items, str) else list(items)
            try:
                sid = jobs.submit(args.get('question') or '', items, args.get('profile'), via='mcp', user='mcp',
                                  assets=args.get('assets') or None, parameters=args.get('parameters') or [],
                                  model=args.get('model'), cores=args.get('cores'),
                                  session=args.get('session') or None, run=args.get('run') or None)
            except jobs.Refused as exc:          # the reason and the fix, for the user; the agent relays it
                from hicrun.setup import start
                return f'Not submitted: {exc} {start.RELAY}', True
            place = jobs.waiting(sid)
            return (f'Job {sid} queued.' + (f' {jobs.waiting_text(place)}' if place else '')
                    + f' Read it with hic_job(id="{sid}", wait=50); the page will be at '
                    f'{base_url()}/session-{sid}.html'), False
        if name == 'hic_run':
            return remote.run(args), False
        if name in ('hic_job', 'hic_cancel') and not (args.get('session') or args.get('id')):
            return f'{name}: give session=<the job id hic_submit gave, or a hic_run session id>', True
        sid = str(args.get('session') or args.get('id') or '')
        if name == 'hic_job' and args.get('figure'):
            return figure_image(sid, args['figure']), False
        if name == 'hic_job':
            return job_text(sid, args.get('wait') or 0, args.get('from') or 0), False
        if name == 'hic_cancel':
            record = jobs._read(jobs.sessions_dir() / sid)
            if record and (record.get('spec') or {}).get('via') == 'mcp-run':      # a session of hic_run calls
                return remote.stop(sid, args.get('run')), False
            return f'Job {sid}: {jobs.cancel(sid)}', False
    except (ValueError, OSError) as exc:
        return str(exc), True
    return f'no tool {name!r}', True


def handle_body(body):
    """The JSON reply to the body of a POST /mcp (None for a notification)."""
    try:
        message = json.loads(body)
    except ValueError:
        return mcp._error(None, -32700, 'parse error')
    if isinstance(message, list):
        replies = [r for r in (mcp.handle(m, TOOLS, call, INSTRUCTIONS) for m in message) if r]
        return replies or None
    return mcp.handle(message, TOOLS, call, INSTRUCTIONS)
