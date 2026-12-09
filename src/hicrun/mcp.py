"""`hic mcp`: a Model Context Protocol server over stdio with the read-only commands of hic, for an agent that takes
tools from MCP rather than from a shell. It runs nothing: no query, measure, compare, ask, and no setting change.

  hic mcp                   serve on stdin/stdout (the agent starts it; see --print-config)
  hic mcp --print-config    the lines that register it with Claude Code and with Codex

Each tool returns the text the command prints (`hic list`, `hic describe [--detail]`, `hic datasets`, `hic samples`,
`hic history`, `hic problems`, `hic methods`, `hic settings`): the tool runs the command's own code in this process
and returns what it wrote, so an agent reads the same page either way. `hic_result` returns a call's result file
(RESULT.md, or the CARD.md or REPORT.md beside it) as the run log names it.

The protocol is written here with the standard library (JSON-RPC 2.0, one message a line on stdin and stdout,
`initialize`, `ping`, `tools/list`, `tools/call`), so hic needs no MCP package. Protocol versions: SUPPORTED; a client
that asks for another gets the newest of them. Work folder, asset set and settings are read as by every hic command
(the config file, the environment the agent gives the server); the catalog and settings are read again at each call."""
import contextlib
import io
import json
import shlex
import sys
from pathlib import Path

SUPPORTED = ('2025-11-25', '2025-06-18', '2025-03-26', '2024-11-05')
NAME = 'hicagent'

_STRING = {'type': 'string'}
TOOLS = [
    {'name': 'hic_list', 'title': 'hic list',
     'description': 'Every verified query, measure and method note, one line each, grouped by analysis keyword (hic '
                    'list [keyword]). Start here to find an analysis.',
     'inputSchema': {'type': 'object', 'properties': {'keyword': {**_STRING, 'description': 'an analysis keyword or a '
                                                                  'word such as TAD, loop, compartment'}}}},
    {'name': 'hic_describe', 'title': 'hic describe',
     'description': 'For choosing: what each named asset answers and what not (hic describe a b). With detail=true, '
                    'for running one: parameters, decisions, readings, limits, the call, outputs and sources (hic '
                    'describe <name> --detail). With code=true (one name), the code behind it, numbered, for an agent that cannot '
                    'open the file: a measure\'s recipe or a query\'s script; from_line continues a long file. With '
                    'api=true, the call contract of import hicrun.',
     'inputSchema': {'type': 'object', 'properties': {
         'names': {'type': 'array', 'items': _STRING, 'description': 'query, measure or method-note names'},
         'detail': {'type': 'boolean', 'default': False}, 'api': {'type': 'boolean', 'default': False},
         'code': {'type': 'boolean', 'default': False}, 'from_line': {'type': 'integer', 'default': 1}}}},
    {'name': 'hic_datasets', 'title': 'hic datasets', 'description': 'The registered datasets: name and registration.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'hic_samples', 'title': 'hic samples',
     'description': 'The samples of a dataset with condition, unit, cohort, pairs and resolutions, its registered '
                    'feature files, notes and defaults (hic samples <dataset>; the depth columns, which run a job, are '
                    'left to the command line).',
     'inputSchema': {'type': 'object', 'properties': {'dataset': _STRING}, 'required': ['dataset']}},
    {'name': 'hic_history', 'title': 'hic history',
     'description': 'One line per session and call of the work folder, in local time, newest last (hic history -n N).',
     'inputSchema': {'type': 'object', 'properties': {'n': {'type': 'integer', 'description': 'the last N; 0: all; '
                                                                     'default the history_lines setting'}}}},
    {'name': 'hic_result', 'title': "a call's result page",
     'description': "A call's result file as the run log names it: RESULT.md (what the call printed), or the card "
                    '(CARD.md, for people) or the full report (REPORT.md) beside it. hic_history numbers the calls.',
     'inputSchema': {'type': 'object', 'properties': {
         'call': {'type': ['integer', 'string'], 'description': 'the run log number, or "last"'},
         'page': {'type': 'string', 'enum': ['result', 'card', 'report'], 'default': 'result'}},
         'required': ['call']}},
    {'name': 'hic_problems', 'title': 'hic problems',
     'description': "Every problem of this work folder's calls, once (PROBLEMS.md), with the open forks and the "
                    'decisions the calls used.',
     'inputSchema': {'type': 'object', 'properties': {}}},
    {'name': 'hic_methods', 'title': 'hic methods',
     'description': 'A methods section from the ledger of a run: commits, images, parameters and sources (hic methods '
                    '[<session>|<number>] [--bib]).',
     'inputSchema': {'type': 'object', 'properties': {'run': {**_STRING, 'description': 'a session id or run log '
                                                              'number; default the last'},
                                                      'bib': {'type': 'boolean', 'default': False}}}},
    {'name': 'hic_settings', 'title': 'hic settings (read only)',
     'description': 'The runtime settings with where each value comes from and the laboratory defaults in force (hic '
                    'settings); what='
                    'parameters lists the parameters a laboratory may set (name= one measure or query); what=history '
                    'the changes. Changing a setting is left to hic settings set and the hic ui page.',
     'inputSchema': {'type': 'object', 'properties': {
         'what': {'type': 'string', 'enum': ['show', 'parameters', 'history'], 'default': 'show'},
         'name': {**_STRING, 'description': 'parameters: a measure or query; history: a setting key'}}}},
]


class ToolError(ValueError):
    pass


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
        return ['samples', str(args['dataset'])]
    if name == 'hic_history':
        return ['history'] + (['-n', str(int(args['n']))] if args.get('n') is not None else [])
    if name == 'hic_problems':
        return ['problems']
    if name == 'hic_methods':
        return ['methods'] + ([str(args['run'])] if args.get('run') else []) + (['--bib'] if args.get('bib') else [])
    if name == 'hic_settings':
        what = args.get('what') or 'show'
        if what not in ('show', 'parameters', 'history'):
            raise ToolError('what is show, parameters or history (changes are made with hic settings set or hic ui)')
        return ['settings', what] + ([str(args['name'])] if args.get('name') and what != 'show' else [])
    raise ToolError(f'no tool {name!r}; tools: {", ".join(t["name"] for t in TOOLS)}')


def _fresh():
    """Read the asset set, the config and the settings again (the server lives as long as the agent's session)."""
    from hicrun import catalog, config
    config.config.cache_clear()
    for f in (catalog.measures, catalog.queries, catalog.methods, catalog.keywords, catalog.shared_parameters,
              catalog.images):
        f.cache_clear()


def run_command(argv):
    """(exit code, text) of `hic <argv>` run in this process, its stdout and stderr captured."""
    from hicrun import cli
    out, err = io.StringIO(), io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
        try:
            code = cli.main(argv)
        except SystemExit as stop:          # argparse refusing an argument
            code = stop.code if isinstance(stop.code, int) else 2
    text = out.getvalue() + err.getvalue()
    return int(code or 0), text


def result_text(call, page='result'):
    """A call's result file (or its CARD.md, REPORT.md) as the run log line `call` (a number or 'last') names it."""
    from hicrun import config, runlog
    entries = runlog.entries()
    if not entries:
        raise ToolError(f'no call recorded in {config.work()} (no RUNLOG.md)')
    if str(call).strip().lower() == 'last':
        entry = entries[-1]
    else:
        try:
            number = int(call)
        except (TypeError, ValueError):
            raise ToolError(f'call is a run log number or "last", not {call!r}') from None
        entry = next((e for e in entries if e['number'] == number), None)
        if entry is None:
            raise ToolError(f'no call {number} in the run log (1 to {entries[-1]["number"]}; hic_history lists them)')
    where = Path(str(entry.get('result') or ''))
    if where.name != 'RESULT.md' or not where.is_file():
        raise ToolError(f'call {entry["number"]} ({entry["kind"]} {entry["name"]}: {entry["status"]}) has no result '
                        f'file: {entry.get("result")}')
    target = where.with_name({'result': 'RESULT.md', 'card': 'CARD.md', 'report': 'REPORT.md'}[page or 'result'])
    if not target.is_file():
        raise ToolError(f'call {entry["number"]} has no {target.name} (its result: {where})')
    return target.read_text()


def call_tool(name, args):
    """(text, is_error) of one tool."""
    _fresh()
    try:
        if name == 'hic_result':
            return result_text(args.get('call'), args.get('page') or 'result'), False
        code, text = run_command(_argv(name, args or {}))
    except ToolError as exc:
        return str(exc), True
    except Exception as exc:          # a broken registration or asset file: said to the agent, the server goes on
        return f'{type(exc).__name__}: {exc}', True
    return text or '(no output)', code != 0


def _version():
    from hicrun.setup.doctor import version
    return version().split(' ')[1] if ' ' in version() else '0'


def handle(message, backend=None):
    """The response to one JSON-RPC message (None for a notification). `backend` (hic serve over HTTP) adds its own
    tools: `backend.TOOLS` (definitions) and `backend.call(name, arguments) -> (text, is_error)`; the stdio server has
    none and stays read-only."""
    if not isinstance(message, dict) or message.get('jsonrpc') != '2.0' or 'method' not in message:
        return _error(message.get('id') if isinstance(message, dict) else None, -32600, 'invalid request')
    method, mid, params = message['method'], message.get('id'), message.get('params') or {}
    if 'id' not in message:            # notifications: initialized, cancelled; nothing to answer
        return None
    if method == 'initialize':
        asked = params.get('protocolVersion')
        return _ok(mid, {'protocolVersion': asked if asked in SUPPORTED else SUPPORTED[0],
                         'capabilities': {'tools': {'listChanged': False}},
                         'serverInfo': {'name': NAME, 'title': 'HiCAgent' if backend else 'HiCAgent (read only)',
                                        'version': _version()},
                         'instructions': backend.INSTRUCTIONS if backend else
                         'Read-only tools of the hic command: find an analysis (hic_list, '
                         'hic_describe), see the data (hic_datasets, hic_samples), the run history '
                         'and result pages (hic_history, hic_result, hic_problems, hic_methods) and '
                         'the settings. Running an analysis is done with the hic command line.'})
    if method == 'ping':
        return _ok(mid, {})
    extra = list(backend.TOOLS) if backend else []
    if method == 'tools/list':
        return _ok(mid, {'tools': TOOLS + extra})
    if method == 'tools/call':
        name = params.get('name')
        if name not in {t['name'] for t in TOOLS + extra}:
            return _error(mid, -32602, f'unknown tool {name!r}')
        if backend and name in {t['name'] for t in extra}:
            text, failed = backend.call(name, params.get('arguments') or {})
        else:
            text, failed = call_tool(name, params.get('arguments') or {})
        return _ok(mid, {'content': [{'type': 'text', 'text': text}], 'isError': failed})
    return _error(mid, -32601, f'method not found: {method}')


def _ok(mid, result):
    return {'jsonrpc': '2.0', 'id': mid, 'result': result}


def _error(mid, code, text):
    return {'jsonrpc': '2.0', 'id': mid, 'error': {'code': code, 'message': text}}


def serve(stdin=None, stdout=None):
    """Read one JSON-RPC message a line from stdin, write each response as one line to stdout, until stdin ends.
    Nothing else is written to stdout (a command's own output is captured into its tool result)."""
    stdin = stdin or sys.stdin
    stdout = stdout or sys.stdout
    for line in stdin:
        if not line.strip():
            continue
        try:
            message = json.loads(line)
        except ValueError:
            reply = _error(None, -32700, 'parse error')
        else:
            reply = [r for r in map(handle, message) if r] if isinstance(message, list) else handle(message)
        if reply:
            stdout.write(json.dumps(reply, ensure_ascii=False) + '\n')
            stdout.flush()
    return 0


def config_text():
    """The lines that register this server with Claude Code and Codex, for the hic on PATH (else this checkout's)."""
    import shutil
    from hicrun.setup import repo
    hic = shutil.which('hic') or str(repo() / 'bin' / 'hic')
    command = shlex.join([hic, 'mcp'])
    toml = json.dumps(hic)
    return f"""Register the read-only HiCAgent MCP server (it runs nothing; analyses stay on the hic command line).

Claude Code (this user, every project; --scope project writes .mcp.json in the current project instead):
  claude mcp add --scope user {NAME} -- {command}

Codex:
  codex mcp add {NAME} -- {command}
or in ~/.codex/config.toml:
  [mcp_servers.{NAME}]
  command = {toml}
  args = ["mcp"]

The server reads the work folder, asset set and settings as every hic command does (the config file, or HICRUN_*
variables given to the server: claude mcp add ... -e HICRUN_WORK=/path, codex mcp add ... --env HICRUN_WORK=/path).
"""


def main(argv=None):
    import argparse
    p = argparse.ArgumentParser(prog='hic mcp', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--print-config', action='store_true', help='print the lines that register the server with Claude '
                   'Code and Codex, and exit')
    args = p.parse_args(argv)
    if args.print_config:
        print(config_text(), end='')
        return 0
    return serve()
