"""List figure assets or redraw them from existing call or job tables."""
import argparse
import sys
from pathlib import Path

from hicrun import config
from hicrun.figures import (_figure_groups, _tracks_for, catalog, job_of_folder, jobs_of, measures_of, reads_of, render)


def _given_jobs(keys, work, figure):
    """({measure: [Job]}, the calls, the jobs given as folders) of what `hic figure render` was given: job
    folders (job.json in them) as they are, and calls (a run log number, a call id or the start of it, a call's folder
    or a file in it) with their jobs as a report finds them (a query's: every step's, of which the figure reads its
    own measures')."""
    from hicrun import calls as records
    from hicrun.ui.history import History
    history, found, chosen, folders = None, {}, [], []
    for key in keys:
        path = Path(key).expanduser()
        if path.is_dir() and (path / 'job.json').is_file():
            job = job_of_folder(path)
            found.setdefault(job.measure, []).append(job)
            folders.append(job)
            continue
        history = history or History(work)
        number = int(key) if str(key).isdigit() else (records.call_of(key, work) or {}).get('number')
        call = next((c for c in history.calls if c['number'] == number), None) if number else None
        if call is None:
            raise SystemExit(f'hic figure: {key!r} is no call or job folder here (hic history lists the calls)')
        chosen.append(call)
    if chosen:
        for measure, jobs in jobs_of(history, chosen, work).items():
            found.setdefault(measure, []).extend(jobs)
        if figure.get('track_scope') == 'session':
            # Explicit track calls take precedence. Only borrow from a session shared by all selected calls.
            numbers = {c['number'] for c in chosen}
            sessions = [s for s in history.sessions if numbers <= {c['number'] for c in s['items']}]
            if len(sessions) == 1:
                for measure, jobs in jobs_of(history, sessions[0]['items'], work).items():
                    if measure in figure['tracks']:
                        found.setdefault(measure, jobs)
    return found, chosen, folders


def _figure_help(figures):
    lines = ['Figures (NAME: draws from; what it shows):']
    for name, figure in figures.items():
        tracks = f', tracks from {", ".join(figure["tracks"])}' if figure.get('tracks') else ''
        across = f'; one panel each {", ".join(figure["across"])}' if figure.get('across') else ''
        params = ', '.join(f'{k}={v.get("default")}' for k, v in (figure.get('parameters') or {}).items())
        lines.append(f'  {name}: {", ".join(measures_of(figure))}{tracks}{across}. {figure["title"]}'
                     + (f' (--param {params})' if params else ''))
    return '\n'.join(lines)


def main(argv=None):
    try:
        figures = catalog()
    except OSError:
        figures = {}
    p = argparse.ArgumentParser(prog='hic figure', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest='command', required=True)
    sub.add_parser('list', help='the figures the asset set offers, with the measures each draws from')
    r = sub.add_parser('render', help='draw one figure from calls or job folders',
                       formatter_class=argparse.RawDescriptionHelpFormatter,
                       description='Draw one of the library\'s figures from the tables of the calls given (their jobs), '
                                   'with matching tracks from those calls or, when the figure allows it, their shared '
                                   'session. Several calls with the same settings are one '
                                   'figure: region_tracks draws each call\'s region as a column (six loci: six '
                                   'contact_map_ratio calls, one region each, then one render).\n\n' + _figure_help(figures))
    r.add_argument('name')
    r.add_argument('calls', nargs='+', metavar='CALL',
                   help='a call (run log number, call id, its folder or RESULT.md) or a job folder (job.json in it)')
    r.add_argument('--out', help='folder to write the figure into (default: the session\'s figures/ in a session, else .)')
    r.add_argument('--file', help='output filename (.png, .svg or .pdf). Defaults to NAME[-call<N>...].png')
    r.add_argument('--param', action='append', default=[], metavar='KEY=VALUE')
    args = p.parse_args(argv)
    if args.command == 'list':
        print(_figure_help(figures))
        return 0
    if args.name not in figures:
        raise SystemExit(f'hic figure: no figure {args.name!r}; hic figure list names them')
    figure = figures[args.name]
    given = dict(item.partition('=')[::2] for item in args.param)
    work = Path(config.work()).expanduser().resolve()
    found, chosen, folders = _given_jobs(args.calls, work, figure)
    own = {m: jobs for m, jobs in found.items() if m in measures_of(figure) or m is None}
    # a job folder given of a measure the figure does not read is refused; a call's other jobs (a query's other
    # steps) are left out
    other = [job.label for job in folders if job.measure not in own and job.measure not in (figure.get('tracks') or {})]
    if other or not any(own.values()):
        raise SystemExit(f'hic figure: {args.name} draws {", ".join(measures_of(figure))}'
                         + (f' with tracks of {", ".join(figure["tracks"])}' if figure.get('tracks') else '')
                         + (f'; not these: {", ".join(other)}' if other else '; give one of its calls or job folders'))
    jobs = [job for m in measures_of(figure) + [None] for job in own.get(m, [])]
    jobs = [job for job in jobs if all((job.out / f).is_file() for f in reads_of(figure, job.measure)[:1])] or jobs
    groups = _figure_groups(figure, jobs)
    if len(groups) > 1:
        print(f'hic figure: these jobs differ in settings or repeat a map, so {len(groups)} figures', file=sys.stderr)
    from hicrun import runlog
    sid = runlog.session_id()          # hic ask's, hic serve's or the chat session hic session start opened
    out = Path(args.out) if args.out else (work / 'sessions' / sid / 'figures' if sid and (work / 'sessions' / sid).is_dir()
                                           else Path('.'))
    suffix = (Path(args.file).suffix.lower() if args.file else '') or '.png'
    if suffix not in ('.png', '.pdf', '.svg'):
        raise SystemExit('hic figure: --file must end in .png, .svg or .pdf')
    stem = (Path(args.file).stem if args.file else
            args.name + ('-call' + '-'.join(str(c['number']) for c in chosen) if chosen else ''))
    for k, group in enumerate(groups, 1):
        tracks = _tracks_for(figure, group, found)
        entry = render(figure, group, out / f'{stem}{f"-{k}" if len(groups) > 1 else ""}{suffix}', given, tracks)
        print(out / entry['file'])
    return 0


if __name__ == '__main__':
    sys.exit(main())
