"""The read-only MCP tools of hic, which the MCP endpoint of `hic serve` (hicrun.serve.mcp_http) gives beside its own
(12-10: the stdio server `hic mcp` was removed; an agent on the same machine has the shell and the skill, a remote one
the service). They run nothing: no query, measure, compare, ask, and no setting change.

Each tool returns the text the command prints (`hic list`, `hic describe [--detail]`, `hic datasets`, `hic samples`,
`hic history`, `hic problems`, `hic methods`; not `hic settings`: a remote agent changes none, and the pages it reads
say the values a call used): the tool runs the command's own code in this process
and returns what it wrote, so an agent reads the same page either way. `hic_result` returns a call's result file
(RESULT.md, or the CARD.md or REPORT.md beside it) as the run log names it.

The protocol is written here with the standard library (JSON-RPC 2.0: `initialize`, `ping`, `tools/list`,
`tools/call`; `handle` answers one message), so hic needs no MCP package. Protocol versions: SUPPORTED; a client
that asks for another gets the newest of them. Work folder, asset set and settings are read as by every hic command
(the config file, the environment the agent gives the server); the catalog and settings are read again at each call."""
import contextlib
import io
import json
import threading
from pathlib import Path

SUPPORTED = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
NAME = 'hicagent'

_STRING = {'type': 'string'}
_SESSION = {'type': 'string', 'description': 'the session id hic_run or hic_submit gave'}
TOOLS = [
    {'name': 'hic_list', 'title': 'hic list',
     'description': 'Every verified query, measure and method note, one line each, grouped by analysis (hic list '
                    '[keyword]): what the library answers. Start here to find an analysis.',
     'inputSchema': {'type': 'object', 'properties': {'keyword': {**_STRING, 'description': 'e.g. TAD, loop, '
                                                                  'compartment'}}}},
    {'name': 'hic_describe', 'title': 'hic describe',
     'description': 'What each named analysis answers and what not. detail=true: its parameters, decisions, readings '
                    'and the call, to read before running it; code=true (one name): the code behind it, from_line= '
                    'goes on; api=true: the import hicrun contract.',
     'inputSchema': {'type': 'object', 'properties': {
         'names': {'type': 'array', 'items': _STRING, 'description': 'query, measure or method-note names'},
         'detail': {'type': 'boolean', 'default': False}, 'api': {'type': 'boolean', 'default': False},
         'code': {'type': 'boolean', 'default': False}, 'from_line': {'type': 'integer', 'default': 1}}}},
    {'name': 'hic_datasets', 'title': 'hic datasets', 'description': 'The registered datasets: name and registration.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'hic_samples', 'title': 'hic samples',
     'description': 'A dataset\'s samples: condition, unit, cohort, pairs, resolutions, registered feature files and the '
                    'pipeline\'s own results (one line a kind; detail=true: each path), notes and defaults (hic samples '
                    '<dataset>); depth=true adds each map\'s contacts and resolution (hic samples --depth).',
     'inputSchema': {'type': 'object', 'properties': {'dataset': _STRING, 'detail': {'type': 'boolean', 'default': False},
                                                      'depth': {'type': 'boolean', 'default': False}},
                     'required': ['dataset']}},
    {'name': 'hic_history', 'title': 'hic history',
     'description': 'The sessions and one line per call: the call numbers hic_result takes. session=<the id hic_run '
                    'or hic_submit gave> shows that one.',
     'inputSchema': {'type': 'object', 'properties': {'session': _SESSION, 'all': {'type': 'boolean', 'default': False},
                                                      'n': {'type': 'integer', 'description': 'with all: the last N; 0: all'}}}},
    {'name': 'hic_result', 'title': "a call's result page",
     'description': "A call's result page (RESULT.md; page=card or report beside it). page=files lists what the call "
                    "wrote, its jobs' tables and figures included; file=<name> reads a table a page of rows at a time "
                    '(from_row= goes on) or returns a figure. Contact matrices are not read this way.',
     'inputSchema': {'type': 'object', 'properties': {
         'call': {'type': ['integer', 'string'], 'description': 'the number hic_history gives, or "last"'},
         'page': {'type': 'string', 'enum': ['result', 'card', 'report', 'files'], 'default': 'result'},
         'file': {'type': 'string', 'description': 'a name page=files lists'},
         'from_row': {'type': 'integer', 'default': 1}},
         'required': ['call']}},
    {'name': 'hic_problems', 'title': 'hic problems',
     'description': "Every problem of your session's calls, once, with the open forks and the decisions the calls "
                    'used (PROBLEMS.md): read it before answering. session=<the id hic_run or hic_submit gave> '
                    'keeps to that session.',
     'inputSchema': {'type': 'object', 'properties': {'session': _SESSION, 'all': {'type': 'boolean', 'default': False}}}},
    {'name': 'hic_methods', 'title': 'hic methods',
     'description': 'A methods section drafted from a session\'s ledger: commits, images, parameters and sources (hic '
                    'methods [<session>|<number>] [--bib]). session= (or call=, one call) picks it; default the last.',
     'inputSchema': {'type': 'object', 'properties': {'session': _SESSION,
                                                      'call': {'type': 'integer', 'description': 'one call\'s number'},
                                                      'bib': {'type': 'boolean', 'default': False}}}},
]


class ToolError(ValueError):
    pass


def _session(given):
    """The session hic_history and hic_problems read: the one given, else None (every call of the server)."""
    return str(given) if given else None


def _argv(name, args):
    """The hic command line a tool stands for."""
    if name == 'hic_list':
        return ['list'] + ([str(args['keyword'])] if args.get('keyword') else [])
    if name == 'hic_describe':
        if args.get('api'):
            return ['describe', '--api']
        names = [str(n) for n in args.get('names') or []]
        if not names:
            raise ToolError('give names (from hic_list), or api=true')
        if args.get('code'):
            return ['describe', *names, '--code'] + (['--from-line', str(int(args['from_line']))] if args.get('from_line') else [])
        return ['describe', *names] + (['--detail'] if args.get('detail') else [])
    if name == 'hic_datasets':
        return ['datasets']
    if name == 'hic_samples':
        if not args.get('dataset'):
            raise ToolError('give dataset (hic_datasets lists them)')
        return ['samples', str(args['dataset'])] + (['--detail'] if args.get('detail') else []) + (
            ['--depth'] if args.get('depth') else [])
    if name in ('hic_history', 'hic_problems'):
        one = None if args.get('all') else _session(args.get('session'))
        scope = ['--session', one] if one else ['--all']
        return (['history'] + (['-n', str(int(args['n']))] if args.get('n') is not None else []) + scope
                if name == 'hic_history' else ['problems'] + scope)
    if name == 'hic_methods':
        which = _session(args.get('session')) if args.get('session') else args.get('call')
        return ['methods'] + ([str(which)] if which else []) + (['--bib'] if args.get('bib') else [])
    raise ToolError(f'no tool {name!r}; tools: {", ".join(t["name"] for t in TOOLS)}')


def _fresh():
    """Read the asset set, the config and the settings again (the server lives as long as the agent's session)."""
    from hicrun import catalog, config
    config.config.cache_clear()
    for f in (catalog.measures, catalog.queries, catalog.methods, catalog.keywords, catalog.shared_parameters,
              catalog.images):
        f.cache_clear()


_CAPTURE = threading.Lock()      # redirecting stdout is for the whole process: one command at a time (hic serve is threaded)


def run_command(argv):
    """(exit code, text) of `hic <argv>` run in this process, its stdout and stderr captured."""
    from hicrun import cli
    out, err = io.StringIO(), io.StringIO()
    with _CAPTURE, contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as stop:          # argparse refusing an argument
            code = stop.code if isinstance(stop.code, int) else 2
    text = out.getvalue() + err.getvalue()
    return int(code or 0), text


def _entry(call):
    from hicrun import config, runlog
    entries = runlog.entries()
    if not entries:
        raise ToolError(f'no call recorded in {config.work()} (no RUNLOG.md)')
    if str(call).strip().lower() == 'last':
        return entries[-1]
    try:
        number = int(call)
    except (TypeError, ValueError):
        raise ToolError(f'call is a run log number or "last", not {call!r}') from None
    entry = next((e for e in entries if e['number'] == number), None)
    if entry is None:
        raise ToolError(f'no call {number} in the run log (1 to {entries[-1]["number"]}; hic_history lists them)')
    return entry


def _result_file(entry):
    where = Path(str(entry.get('result') or ''))
    if where.name != 'RESULT.md' or not where.is_file():
        raise ToolError(f'call {entry["number"]} ({entry["kind"]} {entry["name"]}: {entry["status"]}) has no result '
                        f'file: {entry.get("result")}')
    return where


PAGE_CHARS = 24000                      # one page of a table or text file
TEXT_SUFFIXES = {'.tsv', '.csv', '.txt', '.md', '.json', '.log', '.yaml', '.yml', '.bed', '.bedpe'}
IMAGE_TYPES = {'.png': 'image/png', '.jpg': 'image/jpeg', '.jpeg': 'image/jpeg'}
IMAGE_LIMIT = 4_000_000
COUNT_LIMIT = 50_000_000                # a table larger than this is listed without its row count


def _work():
    from hicrun import config
    return config.work().expanduser().resolve()


def _rows(table):
    import csv
    try:
        with open(table, newline='') as handle:
            return list(csv.DictReader(handle, delimiter='\t'))
    except OSError:
        return []


def _store():
    from hicrun import config
    store = config.heavy_store()
    return store.expanduser().resolve() if store else None


def _folders(folder, work):
    """(the step folders of a query's call, the out/ folders of the jobs of the call and of its steps), inside the
    work folder or the heavy-job store (a job reused from the store is answered in its folder there): what jobs.tsv
    and steps.tsv name."""
    steps, outs, todo = [], [], [folder]
    store = _store()
    while todo:
        here = todo.pop(0)
        for row in _rows(here / 'jobs.tsv'):
            out = Path(row.get('folder') or '').resolve() / 'out'
            if (row.get('folder') and out.is_dir() and out not in outs
                    and (out.is_relative_to(work) or store and out.is_relative_to(store))):
                outs.append(out)
        for row in _rows(here / 'steps.tsv'):
            step = Path(row.get('result') or '').resolve().parent
            if row.get('result') and step.is_dir() and step.is_relative_to(work) and step not in steps + [folder]:
                steps.append(step)
                todo.append(step)
    return steps, outs


def call_files(entry, work=None):
    """{name: path} of everything a call wrote that hic_result reads: the files of its folder by their names there,
    and the files of its steps' folders and of its jobs' out/ folders (where the tables and figures its page names
    are) by their paths under the work folder."""
    folder, work = _result_file(entry).parent, Path(work) if work else _work()
    found = {}
    for path in sorted(p for p in folder.rglob('*') if p.is_file() and not p.name.startswith('.')):
        found[path.relative_to(folder).as_posix()] = path
    steps, outs = _folders(folder, work)
    store = _store()
    for place in steps + outs:
        for path in sorted(p for p in place.rglob('*') if p.is_file() and not p.name.startswith('.')):
            real = path.resolve()
            if real.is_relative_to(work):
                found.setdefault(real.relative_to(work).as_posix(), path)
            elif store and real.is_relative_to(store):          # named in the store, never by its server path
                found.setdefault('heavy_store/' + real.relative_to(store).as_posix(), path)
    return found


def files_text(entry):
    found = call_files(entry)
    lines = [f'Call {entry["number"]} ({entry["kind"]} {entry["name"]}) wrote (names in its folder; the tables and '
             'figures of its jobs and steps by their path in the work folder):']
    for name, path in found.items():
        size = path.stat().st_size
        extra = ''
        if path.suffix.lower() in {'.tsv', '.csv'} and size <= COUNT_LIMIT:
            with path.open('rb') as handle:
                extra = f', {max(sum(1 for _ in handle) - 1, 0)} rows'
        lines.append(f'- {name} ({size} bytes{extra})')
    lines.append('Read one with file=<name as listed> (a file name alone when only one has it); from_row goes on in a '
                 'long table.')
    return '\n'.join(lines)


def pick(found, name, whose, base=None):
    """The file of a listing ({name: path}) that `name` names: a name as listed, its path under `base`, or a file name
    that only one of them has. Nothing outside the listing is opened: the one rule for what hic_result and the Files
    view of the pages read (a call's files, call_files; a session's, session_folder.files)."""
    name = str(name)
    if name in found:
        return found[name]
    paths = {p.resolve(): p for p in found.values()}
    given = Path(name) if Path(name).is_absolute() or base is None else Path(base) / name
    if given.resolve() in paths:
        return paths[given.resolve()]
    same = [k for k in found if k == name or k.endswith('/' + name)]
    if len(same) == 1:
        return found[same[0]]
    if same:
        raise ToolError(f'{len(same)} files of {whose} end in {name!r}: ' + ', '.join(same) + '; give one of these')
    raise ToolError(f'no file {name!r} among what {whose} wrote')


def _named(entry, name, work=None):
    """The file of the call that `name` names (pick over call_files): no other call's or session's files."""
    try:
        return pick(call_files(entry, work), name, f'call {entry["number"]}', Path(work) if work else _work())
    except ToolError as exc:
        raise ToolError(f'{exc}; page=files lists them' if str(exc).startswith('no file') else str(exc)) from None


def read_file(entry, name, from_row=1):
    """A page of a text file or table the call wrote (the header comes with every page), or a figure as an image
    content block. Only the files call_files lists are read."""
    path = _named(entry, name)
    suffix = path.suffix.lower()
    if suffix in IMAGE_TYPES:
        if path.stat().st_size > IMAGE_LIMIT:
            raise ToolError(f'{path.name} is {path.stat().st_size} bytes, over {IMAGE_LIMIT}; the page of the run has it')
        return image_content(path)
    if suffix not in TEXT_SUFFIXES:
        raise ToolError(f'{path.name}: only tables, text and figures are read here (a contact matrix or a Cooler stays '
                        'on the server: hic_run a measure to get numbers from it)')
    try:
        first = max(int(from_row or 1), 1)
    except (TypeError, ValueError):
        raise ToolError(f'from_row is a row number, not {from_row!r}') from None
    table = suffix in {'.tsv', '.csv'}
    out, size, last, total = [], 0, 0, 0
    with path.open(errors='replace') as handle:
        if table:
            header = handle.readline().rstrip('\n')
            out.append(header)
            size = len(header)
        for number, line in enumerate(handle, 1):
            total = number
            if number < first or size >= PAGE_CHARS:
                continue
            line = line.rstrip('\n')
            if len(line) > PAGE_CHARS:
                line = line[:PAGE_CHARS] + ' ...'
            if size + len(line) > PAGE_CHARS and last >= first:
                size = PAGE_CHARS            # the page is full
                continue
            out.append(line)
            size += len(line) + 1
            last = number
    unit = 'row' if table else 'line'
    if total < first:
        return f'{path.name} has {total} {unit}(s); from_row {first} is past the end.'
    where = f'{unit}s {first} to {last} of {total}'
    return '\n'.join(out) + f'\n[{path.name}: {where}; ' + (f'from_row={last + 1} reads on]' if last < total else 'the end]')


def image_content(path):
    import base64
    return [{'type': 'image', 'data': base64.b64encode(Path(path).read_bytes()).decode(),
             'mimeType': IMAGE_TYPES[Path(path).suffix.lower()]}]


def result_text(call, page='result', file=None, from_row=1):
    """A call's result file (or its CARD.md, REPORT.md) as the run log line `call` (a number or 'last') names it; with
    page='files' what the call wrote; with `file` a page of one of its files (or a figure: a list of content blocks)."""
    entry = _entry(call)
    if file:
        return read_file(entry, file, from_row)
    if page == 'files':
        return files_text(entry)
    where = _result_file(entry)
    target = where.with_name({'result': 'RESULT.md', 'card': 'CARD.md', 'report': 'REPORT.md'}[page or 'result'])
    if not target.is_file():
        raise ToolError(f'call {entry["number"]} has no {target.name} (its result: {where})')
    return target.read_text()


def call_tool(name, args):
    """(text, is_error) of one tool."""
    _fresh()
    try:
        if name == 'hic_result':
            return result_text(args.get('call'), args.get('page') or 'result', args.get('file'), args.get('from_row') or 1), False
        code, text = run_command(_argv(name, args or {}))
    except ToolError as exc:
        return str(exc), True
    except Exception as exc:          # a broken registration or asset file: said to the agent, the server goes on
        return f'{type(exc).__name__}: {exc}', True
    return text or '(no output)', code != 0


FOLDER = 'Folder on the server (for the user, over ssh): '


def relative(text):
    """`text` with the work folder's paths written relative to it: a remote agent reads results with the tools, not
    with the server's paths (which also name the account and the folders of the server). The line that gives the user
    the session's folder (FOLDER, hicrun.serve.remote.links) keeps its whole path: the user works there over ssh."""
    from hicrun import config
    roots = sorted({str(p) for p in (config.work().expanduser(), _work()) if p.is_absolute() and len(p.parts) > 1},
                   key=len, reverse=True)
    lines = text.split('\n')
    for i, line in enumerate(lines):
        if not line.startswith(FOLDER):
            for root in roots:
                line = line.replace(root.rstrip('/') + '/', '').replace(root, '.')
            lines[i] = line
    return '\n'.join(lines)


def _version():
    from hicrun.setup.doctor import version
    return version().split(' ')[1] if ' ' in version() else '0'


def handle(message, tools, call, instructions):
    """The response to one JSON-RPC message (None for a notification). `tools` are the service's own tool definitions,
    beside the read-only TOOLS, and `call(name, arguments) -> (text, is_error)` runs them (hicrun.serve.mcp_http)."""
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or 'method' not in message:
        return _error(message.get('id') if isinstance(message, dict) else None, -32600, 'invalid request')
    method, mid, params = message['method'], message.get('id'), message.get('params') or {}
    if 'id' not in message:            # notifications: initialized, cancelled; nothing to answer
        return None
    if method == 'initialize':
        asked = params.get('protocolVersion')
        return _ok(mid, {'protocolVersion': asked if asked in SUPPORTED else SUPPORTED[0],
                         'capabilities': {'tools': {'listChanged': False}},
                         'serverInfo': {'name': NAME, 'title': 'HiCAgent', 'version': _version()},
                         'instructions': instructions})
    if method == 'ping':
        return _ok(mid, {})
    if method == 'tools/list':
        return _ok(mid, {'tools': TOOLS + list(tools)})
    if method == 'tools/call':
        name = params.get('name')
        own = {t['name'] for t in tools}
        if name not in own | {t['name'] for t in TOOLS}:
            return _error(mid, -32602, f'unknown tool {name!r}')
        args = params.get('arguments') or {}
        known = next(t for t in TOOLS + list(tools) if t['name'] == name)['inputSchema'].get('properties') or {}
        unknown = sorted(set(args) - set(known)) if isinstance(args, dict) else []
        if unknown:             # never ignored: a wrong name would answer about something else (12-11 re-check)
            text = (f'{name}: unknown parameter{"s" if len(unknown) > 1 else ""} {", ".join(unknown)}; it takes '
                    + (', '.join(known) or 'none'))
            return _ok(mid, {'content': [{'type': 'text', 'text': text}], 'isError': True})
        text, failed = (call if name in own else call_tool)(name, args)
        content = text if isinstance(text, list) else [{'type': 'text', 'text': relative(text)}]
        return _ok(mid, {'content': content, 'isError': failed})
    return _error(mid, -32601, f'method not found: {method}')


def _ok(mid, result):
    return {'jsonrpc': '2.0', 'id': mid, 'result': result}


def _error(mid, code, text):
    return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': code, 'message': text}}
