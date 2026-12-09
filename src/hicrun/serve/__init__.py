"""`hic serve`: HiCAgent as a service on the machine that has the data and the compute.

  hic serve [--port 8765] [--bind 127.0.0.1] [--auth user:password] [--max-jobs N]
  hic serve --print-mcp-config

One process: the history pages of `hic ui`, a Submit page, a queue that runs each question as a headless agent on this
machine (Claude Code, Codex, Agy, with the model a profile names: hicrun.serve.profiles), and an MCP endpoint
(POST /mcp) through which another agent can submit questions and read the answers. A job is a session
(hicrun.serve.jobs); when it ends it has a report (hicrun.report). It is for one lab's own machine, reached with
`ssh -L`: it listens on 127.0.0.1 and has no password; --bind and --auth open it to a network, with HTTP basic
authentication (admin:admin is the usual choice, and only keeps out an accidental visitor). There is no account
system.

Batch runs (the evaluation launchers) do not use it."""
import argparse
import sys
from pathlib import Path

from hicrun import config, settings


def mcp_config_text(port, bind='127.0.0.1'):
    host = '127.0.0.1' if bind in ('0.0.0.0', '::') else bind
    url = f'http://{host}:{port}/mcp'
    return f"""Register the HiCAgent service as an MCP server (it runs on {url}; from another machine, forward the port
first: ssh -L {port}:127.0.0.1:{port} <server>).

Claude Code:
  claude mcp add --transport http --scope user hicagent {url}

Codex (~/.codex/config.toml):
  [mcp_servers.hicagent]
  url = "{url}"
"""


def main(argv=None):
    p = argparse.ArgumentParser(prog='hic serve', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('--port', type=int, help='port (default the ui_port setting, 8765)')
    p.add_argument('--bind', default='127.0.0.1', help='address to listen on (default 127.0.0.1: this machine only)')
    p.add_argument('--auth', metavar='USER:PASSWORD', help='ask for HTTP basic authentication')
    p.add_argument('--max-jobs', type=int, help='questions run at the same time (default the serve_max_jobs setting, 2)')
    p.add_argument('--work', help='the work folder (default: the configured one)')
    p.add_argument('--print-mcp-config', action='store_true', help='print how to register the MCP endpoint, and exit')
    args = p.parse_args(argv)
    port = settings.get('ui_port') if args.port is None else args.port
    if args.print_mcp_config:
        print(mcp_config_text(port, args.bind), end='')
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
