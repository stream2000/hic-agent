"""`hic report <session>`: the report of a finished session as one standalone page, <session folder>/report/report.html.

  hic report SESSION [--public] [--out DIR]

The report is two parts on one page (hicrun.ui.reading): the answer the agent wrote, one section per question (the
conclusion first, the figure it rests on, what was done, what it depends on; `hic session answer --help` is what the
agent is told), and the run's records joined to it: each call the answer cites opens its record in place (what it
read and how, the choices, what to keep in mind, its main reading), each figure and table says what its calls computed
on, and what no answer uses (other calls, other figures, the run as a whole) is folded at the end. The records part is
made from the records only: the same records give the same lines. Its figures are the library's (hicrun.figures), the
ones the calls drew when they ended taken as they are. To include tracks computed after a map call, rerender
the map with `hic figure render region_tracks CALL` in the session.

A session gets its report when a headless run ends it (`hic serve`, `hic ask`) and each time an agent records
its answer in its own chat (`hic session answer`). `--public` leaves out what only the lab needs: the agent's steps, the cost, the paths, which
it cuts to their file names in the question, the answer and the problems."""
import argparse
import shutil
import sys
from pathlib import Path

from hicrun import config

def build(work, session_id, audience='internal', out=None):
    """Write the report of a session; returns the path of report.html. `out` is the folder to write (default
    <session folder>/report)."""
    from hicrun.ui import Pages
    from hicrun.ui.history import History
    history = History(Path(work))
    sessions = [s for s in history.sessions if s['id'] == session_id or s['id'].startswith(session_id)]
    if not sessions:
        raise ValueError(f'no session {session_id!r} in {work}: hic history lists them')
    session = sessions[0]
    target = Path(out) if out else session['directory'] / 'report'
    if target.exists():
        shutil.rmtree(target)
    target.mkdir(parents=True)
    Pages(history, target, export_instructions=False).report(session, session['items'], audience)
    return target / 'report.html'


def main(argv=None):
    p = argparse.ArgumentParser(prog='hic report', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument('session', nargs='?', default='last', help='a session id (hic history lists them) or `last`')
    p.add_argument('--public', action='store_true', help='leave out the agent\'s steps, the cost and the paths')
    p.add_argument('--out', metavar='DIR', help='write the report here instead of <session folder>/report')
    p.add_argument('--work', help='the work folder (default: the configured one)')
    args = p.parse_args(argv)
    work = Path(args.work or config.work()).expanduser().resolve()
    sid = args.session
    if sid == 'last':
        from hicrun.ui.history import History
        sid = History(work).latest()
        if not sid:
            raise SystemExit(f'hic report: no finished session in {work}')
    print(build(work, sid, 'public' if args.public else 'internal', args.out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
