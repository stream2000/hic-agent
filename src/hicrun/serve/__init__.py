"""`hic serve`: HiCAgent as a service on the machine that has the data and the compute.

  hic serve [--port 8765] [--bind 127.0.0.1] [--auth user:password] [--max-jobs N]
  hic serve --print-mcp-config

One process: the history pages of `hic ui`, a Submit page, a queue that runs each question as a headless agent on this
machine (Claude Code, Codex, Agy, with the model a profile names: hicrun.serve.profiles), and an MCP endpoint
(POST /mcp) through which an agent on another machine (an app on a laptop, through an SSH tunnel: laptop_text) finds,
runs and reads analyses or hands a whole question over. A job is a session
(hicrun.serve.jobs); when it ends it has a report (hicrun.report). It is for one lab's own machine, reached with
`ssh -L`: it listens on 127.0.0.1 and has no password; --bind and --auth open it to a network, with HTTP basic
authentication with a user and password of your own (basic authentication only keeps out an accidental visitor, and
a handed-over question runs the agents with the operator's logins). There is no account system.

Batch runs (the evaluation launchers) do not use it."""
import argparse
import contextlib
import contextvars
import json
import re
import sys
from pathlib import Path

from hicrun import config, settings


LOOPBACK = ('127.0.0.1', 'localhost', '::1', '0.0.0.0', '::')
PORT = {'value': 8765}          # the port the server bound (ui.serve sets it)


# the address the request being answered was sent to (its Host header), set while an MCP request is answered: a client
# behind an ssh tunnel on another local port reached the server there, and so will its user's browser
REQUEST_HOST = contextvars.ContextVar('hicrun_serve_request_host', default='')
HOST = re.compile(r'(?:[A-Za-z0-9.-]+|\[[0-9A-Fa-f:.]+\])(?::\d{1,5})?')


def base_url():
    """The address put in the links the tools return: serve_public_url, else the address the request came to (its
    Host header: the port of the caller's tunnel), else this server on 127.0.0.1."""
    host = REQUEST_HOST.get()
    return (settings.get('serve_public_url') or (f'http://{host}' if host else f'http://127.0.0.1:{PORT["value"]}')
            ).rstrip('/')


@contextlib.contextmanager
def request_host(value):
    """Within it, base_url() builds links on `value` (a request's Host header; one that is no host[:port] is ignored)."""
    token = REQUEST_HOST.set(value if value and HOST.fullmatch(value) else '')
    try:
        yield
    finally:
        REQUEST_HOST.reset(token)


DOCS = 'https://hicagent.japaneast.cloudapp.azure.com/docs/serve.html#from-your-laptops-app'


def start_text(port, bind='127.0.0.1'):
    """The two lines `hic serve` prints when it starts, for the person who started it at the server's terminal: where
    the pages and the endpoint are, and where the laptop route is written. The tunnel and registration lines are not
    printed here (the person on the laptop never sees this terminal): --print-mcp-config prints them to pass on."""
    flag = '' if port == settings.get('ui_port') else f' --port {port}'
    host = '127.0.0.1' if bind in LOOPBACK else bind
    return (f'HiCAgent server at http://{host}:{port}/  (pages /, submit /submit, agents /mcp)\n'
            f'From a laptop: {DOCS}; hic serve --print-mcp-config{flag} prints the lines for this machine\n')


def laptop_text(port, bind='127.0.0.1'):
    """How the user reaches this server from a laptop: one tunnel (this machine's own name and user) that serves both
    the pages, in the browser, and /mcp, for the agent; the lines that register the endpoint in Claude Code, Codex
    and the Claude desktop app; what to ask first. The endpoint's instructions tell that agent the rest. Printed by
    --print-mcp-config, for the administrator to pass on to whoever works from a laptop."""
    import getpass
    import socket
    url = f'http://127.0.0.1:{port}/mcp'
    pages = (settings.get('serve_public_url') or f'http://127.0.0.1:{port}').rstrip('/') + '/'
    target = '127.0.0.1' if bind in LOOPBACK else bind
    host = f'{getpass.getuser()}@{socket.gethostname()}'
    desktop = json.dumps({'mcpServers': {'hicagent': {'command': 'npx', 'args': ['-y', 'mcp-remote', url]}}})
    lines = [
        'From your laptop: one tunnel serves both the pages, in your browser, and /mcp, for your agent.',
        '  1. Open it and keep it open while you work (the name you ssh to, if it is another):',
        f'       ssh -N -L {port}:{target}:{port} {host}',
        f'     The pages are then at {pages} (Submit, and every result page your agent links to).',
        '  2. Register the endpoint in your agent, once:',
        f'       Claude Code:  claude mcp add --transport http --scope user hicagent {url}',
        f'       Codex:        codex mcp add hicagent --url {url}',
        f'       Claude app:   claude_desktop_config.json (needs Node):  {desktop}',
        '  3. Ask it: "What can I do with this?", or a question about your maps on the server, with their paths there.']
    if bind not in LOOPBACK[:3]:
        lines.append(f'  (It also listens on {bind}: on that network, {url.replace("127.0.0.1", socket.gethostname())} '
                     'without the tunnel.)')
    return '\n'.join(lines) + '\n'


def main(argv=None):
    p = argparse.ArgumentParser(prog='hic serve', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--port', type=int, help='port (default the ui_port setting, 8765)')
    p.add_argument('--bind', default='127.0.0.1', help='address to listen on (default 127.0.0.1: this machine only)')
    p.add_argument('--auth', metavar='USER:PASSWORD', help='ask for HTTP basic authentication')
    p.add_argument('--max-jobs', type=int, help='questions run at the same time (default the serve_max_jobs setting; unset: no limit)')
    p.add_argument('--work', help='the work folder (default: the configured one)')
    p.add_argument('--print-mcp-config', action='store_true', help='print how an agent on your laptop reaches the server '
                   '(the tunnel, the lines that register the MCP endpoint), and exit')
    args = p.parse_args(argv)
    port = settings.get('ui_port') if args.port is None else args.port
    if args.print_mcp_config:
        print(laptop_text(port, args.bind), end='')
        return 0
    if args.auth and ':' not in args.auth:
        p.error('--auth is USER:PASSWORD')
    import os
    if args.work:
        os.environ['HICRUN_WORK'] = str(Path(args.work).expanduser().resolve())
        config.config.cache_clear()
    if args.max_jobs:
        os.environ['HICRUN_SERVE_MAX_JOBS'] = str(args.max_jobs)
    work = config.work().expanduser().resolve()
    work.mkdir(parents=True, exist_ok=True)
    from hicrun import ui
    from hicrun.serve import jobs
    queue = jobs.Queue()
    queue.start()
    try:
        ui.serve(work, port, work, serving=True, bind=args.bind, auth=args.auth)
    finally:
        queue.stop_flag.set()
    return 0


if __name__ == '__main__':
    sys.exit(main())
