"""The folder of a session, <work>/sessions/<id>/: one layout, kept by the code that writes a session and read by what
shows one (its README, the Files view of the pages, the zip and `hic export`, hic_job).

  README.md      what is where: made by hic from the record when the session ends (no text a model wrote)
  answer.md      the answer
  scripts/       code the agent wrote
  figures/       pictures it made
  tables/        tables it made
  report/        the session's report (hic report)
  log/           prompt.md, transcript.jsonl, hic-ask.log, agent.stderr; runs/ (the calls of an MCP session)
  session.json   the record

hic's own results stay in the work folder (queries/, measures/, compare/ ...): the README names each call's folder there.
The prompt of `hic ask` gives the agent the layout; a script, picture or table it leaves at the top is moved into its
kind's folder when the session ends (tidy), and the README says what was moved. A session written before this layout,
with its log files at the top, is read as it is (found())."""
import json
import re
import shlex
from pathlib import Path

SCRIPTS = {'.py', '.r', '.sh', '.jl', '.ipynb'}
IMAGES = {'.png', '.jpeg', '.jpg', '.webp', '.svg', '.gif'}
TABLES = {'.tsv', '.csv'}
KINDS = {'scripts': SCRIPTS, 'figures': IMAGES | {'.pdf'}, 'tables': TABLES | {'.xlsx', '.parquet', '.bed', '.bedpe'}}
LOG = 'log'
LOG_FILES = ('prompt.md', 'transcript.jsonl', 'hic-ask.log', 'agent.stderr', 'runs')
AGENTS = {'claude': 'Claude Code', 'codex': 'Codex', 'agy': 'Antigravity'}
ORDER = ('README.md', 'answer.md', 'scripts', 'figures', 'tables', 'report', LOG)
OWN_CODE = {'sandbox': 'in a sandbox', 'host': 'on the host (no sandbox)', 'off': "off (hic's analyses only)"}


def kind(path):
    """'scripts', 'figures', 'tables' or None: the folder of the layout a file of this kind goes in."""
    suffix = Path(path).suffix.lower()
    return next((name for name, suffixes in KINDS.items() if suffix in suffixes), None)


def log(folder, name):
    """Where hic writes the log file (or folder) `name` of a session: log/<name>."""
    (Path(folder) / LOG).mkdir(exist_ok=True)
    return Path(folder) / LOG / name


def is_log(name):
    """True for a name of files() that is a log: under log/, or one of its files at the top of an older session."""
    return name.split('/')[0] in (LOG,) + LOG_FILES


def found(folder, name):
    """Where the log file `name` of a session is: log/<name>, or at the top in a session from before the layout."""
    folder = Path(folder)
    return folder / name if not (folder / LOG / name).exists() and (folder / name).exists() else folder / LOG / name


def tidy(folder):
    """Move each script, picture and table left at the top of the folder into its kind's folder (a name already there
    gets -1, -2 ...); [(old name, new name)]. Other files and the agent's own folders stay where they are."""
    moved = []
    for path in sorted(Path(folder).iterdir()):
        where = kind(path)
        if where is None or not path.is_file() or path.is_symlink() or path.name.startswith('.'):
            continue
        target, n = path.parent / where / path.name, 0
        while target.exists():
            n += 1
            target = path.parent / where / f'{path.stem}-{n}{path.suffix}'
        target.parent.mkdir(exist_ok=True)
        path.rename(target)
        moved.append((path.name, target.relative_to(folder).as_posix()))
    return moved


def files(folder):
    """{name under the folder: path} of every file of the session, in the layout's order (README.md, answer.md,
    scripts/, figures/, tables/, report/, log/, then the rest). Hidden files, temporary ones and links that lead out
    of the folder are left out. The one listing the README, the Files view, the zip and hic_job read."""
    folder = Path(folder)
    root = folder.resolve()
    listed = []
    for path in folder.rglob('*') if folder.is_dir() else []:
        parts = path.relative_to(folder).parts
        if (path.is_file() and not any(p.startswith('.') for p in parts) and not path.name.endswith('.tmp')
                and path.resolve().is_relative_to(root)):
            listed.append((ORDER.index(parts[0]) if parts[0] in ORDER else len(ORDER), '/'.join(parts), path))
    return {name: path for _, name, path in sorted(listed)}


FIGURE = re.compile(r'(!?)\[([^\]\n]*)\]\(([^)\s]+)\)|(?<![\w(])((?:/|\.{0,2}/)?[\w@+.-]+(?:/[\w@+.-]+)*\.(?:png|jpe?g|svg))\b')


def answer_figures(folder):
    """[(title, path)] of the pictures the session's answer names, in the order it names them: an image or a link
    (title its text), or a bare path (title its name); looked for as given, under the session folder, the work folder
    and the project folder that holds ./hic (where the agent draws). Pictures that are not there are left out."""
    from hicrun.ui.history import local, read_text
    folder = Path(folder)
    try:
        record = json.loads((folder / 'session.json').read_text())
    except (OSError, ValueError):
        record = {}
    text = read_text(folder / (record.get('answer') or 'answer.md'))
    work = folder.parent.parent
    roots = [folder, work] + ([work.parent] if work.name == 'hic' else [])
    out = {}
    for match in FIGURE.finditer(text):
        target, title = (match[3], match[2]) if match[3] else (match[4], '')
        raw = Path(target.split('#')[0])
        if raw.suffix.lower() not in IMAGES:
            continue
        for root in roots:
            path = local(root, raw if raw.is_absolute() else root / raw, moved=raw.is_absolute())
            if path and path.is_file():
                out.setdefault(path.resolve(), (title.strip() or path.name, path))
                break
    return list(out.values())


def figures(folder):
    """[(title, path)] of the pictures of a session, numbered in this order wherever they are numbered (hic_job's list
    and figure=N, the session page, the report): the pictures its answer names, in its order; then the figures its
    report drew (their titles); then the other pictures in its folder outside report/ and log/ (figures/ first)."""
    from hicrun import figures as drawn
    listed = files(folder)
    shown = Path(folder) / 'report' / 'figures'
    named = answer_figures(folder)
    out = named + [(e.get('title') or e['file'], shown / e['file']) for e in drawn.read_entries(shown)
                   if not e.get('error') and f'report/figures/{e.get("file")}' in listed]
    out += [(name, path) for name, path in listed.items()
            if path.suffix.lower() in IMAGES and name.split('/')[0] != 'report' and not is_log(name)]
    seen, unique = set(), []
    for title, path in out:
        key = Path(path).resolve()
        if key not in seen:
            seen.add(key)
            unique.append((title, path))
    return unique


# ---- what a session is: the attribute line of its page, its report and its README ---------------------------------

def date(value):
    """The date and time in the local time zone of whoever reads it (named, e.g. JST)."""
    from hicrun.ui.history import when
    moment = when(value)
    return moment.astimezone().strftime('%d %b %Y, %H:%M %Z') if moment else ''


def duration(session):
    from hicrun.ui.history import when
    start, end = when(session.get('started')), when(session.get('ended'))
    if not start or not end or end < start:
        return ''
    hours, remainder = divmod(int((end - start).total_seconds()), 3600)
    minutes, seconds = divmod(remainder, 60)
    return f'{hours}h {minutes}m' if hours else f'{minutes}m {seconds}s' if minutes else f'{seconds}s'


def cost(session):
    value = session.get('cost_usd')
    return f'${value:.2f}' if isinstance(value, (int, float)) else ''


def own_code(session):
    """The own-code mode the session ran with (hic ask records it), or the one asked for while it waits; ''."""
    mode = session.get('own_code') or (session.get('spec') or {}).get('own_code')
    return OWN_CODE.get(mode, mode or '')


def about(session, public=False):
    """{agent (and model), profile, own code, data, cores (given at submit), when, took, cost} of a session, as run: the line under its title on
    the pages, the first lines of its README, hic_job's reply. Empty values are left out; `public` leaves out the cost."""
    spec = session.get('spec') or {}
    profile = str((spec.get('profile') or {}).get('name') or '')
    agent = str(session.get('agent') or '')
    model = session.get('model') or (spec.get('profile') or {}).get('model') or (
        'its default model' if agent in AGENTS else '')
    data = [str(x) for x in (spec.get('data') or session.get('data') or []) if not (public and str(x).startswith('/'))]
    return {k: v for k, v in {
        'agent': ', '.join(filter(None, [AGENTS.get(agent, agent), str(model)])),
        'profile': '' if profile in ('', agent, AGENTS.get(agent)) else profile,
        'own code': own_code(session), 'data': ', '.join(data),
        'cores': str(spec.get('cores') or ''),
        'when': date(session.get('started') or session.get('queued_at')),
        'took': duration(session), 'cost': '' if public else cost(session)}.items() if v}


# ---- the README ----------------------------------------------------------------------------------------------------

DATA_FILE = re.compile(r'''["']([^"'\n]{1,300}\.(?:tsv|csv|png|pdf|svg|jpe?g|bed|bedpe|txt|json|parquet|xlsx|npz|md|'''
                       r'''mcool|cool|hic))["']''', re.I)


RUNNERS = {'python', 'Rscript', 'bash', 'sh', 'julia'}
SHELL = {'&&', '||', ';', '|', '>', '>>', '2>', '2>&1', '<'}


def script_io(path, folder, work, listed, commands=()):
    """(reads, writes) of a script, as the record shows them: the files its text names and the paths given to it on
    the commands of the transcript that ran it. A name in figures/ or tables/ of the session is written; an existing
    file or folder elsewhere is read. Nothing is said of a path the script builds."""
    from hicrun.ui.history import read_text
    made = {Path(name).name: name for name in listed if name.split('/')[0] in ('figures', 'tables')}
    named = DATA_FILE.findall(read_text(path))
    for line in (line for command in commands for line in command.splitlines() if path.name in line):
        try:
            words = shlex.split(line)
        except ValueError:
            continue
        for i, word in enumerate(words):        # the script run by an interpreter (its options skipped), or itself
            runner = next((w for w in reversed(words[:i]) if not w.startswith('-')), '')
            if word.endswith(path.name) and (i == 0 or Path(runner).name.rstrip('0123456789.') in RUNNERS):
                given = words[i + 1:]
                stop = next((j for j, w in enumerate(given) if w in SHELL), len(given))
                named += [w for w in given[:stop] if not w.startswith('-')]
    reads, writes = [], []
    for given in dict.fromkeys(named):
        if Path(given).name in made:
            writes.append(made[Path(given).name])
            continue
        for base in (folder, work):
            candidate = (base / given).resolve()
            if candidate.exists() and candidate != folder.resolve() and (candidate.is_file() or candidate.is_relative_to(work)):
                shown = candidate.relative_to(work).as_posix() if candidate.is_relative_to(work) else given
                reads.append(shown + ('/' if candidate.is_dir() else ''))
                break
    return list(dict.fromkeys(reads)), list(dict.fromkeys(writes))


def _rerun(work, sid):
    from hicrun import calls
    return [shlex.join(['hic', *map(str, r['argv'])]) for r in calls.records(work)
            if r.get('session_id') == sid and r.get('argv')]


def _cell(text):
    return str(text).replace('|', '\\|').replace('\n', ' ')


def readme(work, session, calls, call_place=None):
    """README.md of a session: who answered it and how, then what is where (the answer, each hic call with its folder
    under the work folder and its run log result, each script with what it reads and writes, each figure and table,
    the report, the logs), then the two ways to run it again. Made from the record, the run log and the folder; no
    text a model wrote. `call_place(call)` is where a call's result is said to be (default its folder under the work
    folder; the zip names its page)."""
    work, folder = Path(work), Path(session['directory'])
    listed = files(folder)
    facts = about(session)
    out = [f'# {session.get("question") or "Session " + session["id"]}', '',
           f'Session {session["id"]}, {session.get("status") or "?"}. ' + '; '.join(f'{k}: {v}' for k, v in facts.items())
           + '.', '', '| What | Where |', '|---|---|']
    from hicrun.ui.history import trajectory
    commands = [value for what, value in trajectory(session, '') if what == 'command']
    rows = []
    if 'answer.md' in listed:
        rows.append(('The answer', 'answer.md'))

    def place(call):
        path = Path(str(call.get('result') or ''))
        if call_place:
            return call_place(call)
        return path.parent.relative_to(work).as_posix() + '/' if path.name == 'RESULT.md' and path.is_relative_to(work) \
            else ''
    for call in calls:
        said = call['status'] + (f' ({call["problems"]})' if call.get('problems') else '')
        if call['status'] == 'failed' and Path(str(call.get('result') or '')).name != 'RESULT.md':
            said += f': {call.get("result")}'
        rows.append((f'Call {call["number"]}: {call["kind"]} {call["name"]}, {said}', place(call) or '(no folder)'))
    for name, path in listed.items():
        top = name.split('/')[0]
        if top == 'scripts' or (kind(path) == 'scripts' and top != 'report' and not is_log(name)):
            reads, writes = script_io(path, folder, work, listed, commands)
            io = '; '.join(filter(None, ['reads ' + ', '.join(reads) if reads else '',
                                         'writes ' + ', '.join(writes) if writes else '']))
            rows.append(('Script' + (f' ({io})' if io else ''), name))
        elif top not in ('report', 'README.md', 'answer.md', 'session.json') and not is_log(name) \
                and kind(path) in ('figures', 'tables'):
            rows.append(('Figure' if kind(path) == 'figures' else 'Table', name))
    if 'report/report.html' in listed:
        rows.append(('The report (one page, for people)', 'report/report.html'))
    logs = sorted({name.split('/')[1] if name.startswith(LOG + '/') else name.split('/')[0]
                   for name in listed if is_log(name)})
    if logs:
        rows.append(('What the agent was told and did: ' + ', '.join(logs),
                     LOG + '/' if any(n.startswith(LOG + '/') for n in listed) else '(at the top)'))
    rows.append(('The record (question, agent, model, data, calls)', 'session.json'))
    out += [f'| {_cell(what)} | ' + (where if where.startswith('(') else f'`{_cell(where)}`') + ' |' for what, where in rows]
    moved = session.get('moved') or []
    if moved:
        out += ['', 'Moved into place when the session ended: ' + ', '.join(f'{a} → {b}' for a, b in moved) + '.']
    rerun = _rerun(work, session['id'])
    out += ['', 'To run it again: `' + shlex.join(['hic', 'export', session['id'], './run-bundle', '--zip']) + '` (every '
            'call, replayed with digest checks), or the calls themselves' + (' in the work folder:' if rerun else '.')]
    if rerun:
        out += ['', '```', *rerun, '```']
    return '\n'.join(out) + '\n'


def finish(work, sid, *, tidy_up=False, report=False, out=None):
    """When a session ends: tidy its folder (`tidy_up`: hic ask's, where the agent worked), make its report (`report`;
    a failure is recorded and the session stands), write its README. Returns the record as written."""
    from hicrun.setup import ask
    from hicrun.ui.history import History
    work = Path(work)
    folder = work / 'sessions' / sid
    record = json.loads((folder / 'session.json').read_text())
    if tidy_up:
        record['moved'] = [list(pair) for pair in tidy(folder)] + list(record.get('moved') or [])
    if report:
        from hicrun import report as reports
        ask.write_session(folder, record)
        try:
            record['report'] = str(reports.build(work, sid).relative_to(folder))
            record.pop('report_error', None)
        except Exception as exc:
            record['report_error'] = f'{type(exc).__name__}: {exc}'
            if out:
                out(f'  no report: {record["report_error"]}')
    ask.write_session(folder, record)
    session = next((s for s in History(work).sessions if s['id'] == sid), None)
    if session:
        (folder / 'README.md').write_text(readme(work, session, session['items']))
    return record
