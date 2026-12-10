"""`hic report <session>`: the report of a finished session as one standalone page, <session folder>/report/report.html.

  hic report SESSION [--public] [--out DIR]

The report is made from the run's records (the run log, the ledger, .problems.json, the answer): the answer, what it
rests on (what ran, the choices and who set each, what to be careful about, the forks left open), the pictures, and how
to reproduce it. It is made after the agent has finished and read by people; no agent sees it, and none of its text is
written by a model: the same records give the same page.

A session gets its report when an interactive run ends it (`hic serve`, `hic ask`) and each time an agent records
its answer in its own chat (`hic session answer`). A batch run (HICRUN_MODE unset or `batch`, which is every
evaluation) makes none. `--public` leaves out what only the lab needs: the agent's steps, the cost, the paths, which
it cuts to their file names in the question, the answer and the problems."""
import argparse
import shutil
import sys
from pathlib import Path

from hicrun import config

MODES = ('batch', 'interactive')


def mode():
    """The run mode: HICRUN_MODE, `batch` when unset. Batch is the way the library has always worked."""
    import os
    value = os.environ.get('HICRUN_MODE', '') or 'batch'
    if value not in MODES:
        raise ValueError(f'HICRUN_MODE is {value!r}: one of {", ".join(MODES)}')
    return value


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
    p.add_argument('session', help='a session id (hic history lists them) or `last`')
    p.add_argument('--public', action='store_true', help='leave out the agent\'s steps, the cost and the paths')
    p.add_argument('--out', metavar='DIR', help='write the report here instead of <session folder>/report')
    p.add_argument('--work', help='the work folder (default: the configured one)')
    args = p.parse_args(argv)
    work = Path(args.work or config.work()).expanduser().resolve()
    sid = args.session
    if sid == 'last':
        from hicrun.ui.history import History
        sessions = History(work).sessions
        if not sessions:
            raise SystemExit(f'hic report: no session in {work}')
        sid = sessions[0]['id']
    print(build(work, sid, 'public' if args.public else 'internal', args.out))
    return 0


if __name__ == '__main__':
    sys.exit(main())
