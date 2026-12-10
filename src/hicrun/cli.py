"""The `hic` command: the same calls as the Python API, for the shell.

  hic list [keyword]                          every composite analysis, analysis and method note, one line each, by
                                              keyword (an analysis area such as compartments, or a narrower one)
  hic describe <name> [<name> ...]            for choosing: what each answers, what not, a composite analysis's steps
  hic describe <name> --detail                for running one, before you write its call: parameters, choices,
                                              readings, limits, the call, outputs, sources (not what the first part gives)
  hic describe --api                          the call contract of import hicrun (signatures, argument values, result
                                              fields and methods), generated from the code
  hic datasets                                registered datasets
  hic samples <dataset> [--depth]             samples with condition, unit, cohort, pairs, resolutions (--depth: contacts, map resolution)
  hic query <name> <dataset> key=value ...    run a composite analysis (several analyses answering one kind of question)
  hic measure <name> <dataset> [--samples a,b] [input=path ...] key=value ...   run one analysis
  hic compare <table.tsv> <dataset> --value <column> --reference <condition> [--conditions a,b] [--strata auto|none|<field>] [--units registry|pooled|samples|<field>]
                                              compare one value between conditions with the dataset's design
  hic ledger [kind] [--json]                  what was computed in this work folder (a table on a terminal; JSON lines
                                              of the raw rows when piped or with --json)
  hic problems                                every problem of this run's calls, once (<work>/PROBLEMS.md)
  hic wait [<call id>|<number> ...] [--max 9m]   wait for calls running elsewhere: a line a minute, then its RESULT.md
  hic history [-n 20]                         one line per session and call, in local time, newest last
  hic python <script> [args]                  run your script with the Python and `import hicrun` hic uses
  hic methods [<session>|<number>] [--bib]    a methods section from the ledger of that run (commits, images, sources)
  hic setup images [names...|--all] [--dry-run]   fetch the compute images now (else each is fetched when first needed)
  hic setup references <assembly> [--gc 100000,...]   prepare an assembly's references now (hg38, hg19, mm10, mm39)

hic query, hic measure and hic compare print their result page (RESULT.md in the call's folder) when they end and add
one line to the run log, <work>/RUNLOG.md, and rewrite <work>/PROBLEMS.md. Values are read as YAML: resolution=100000, chroms=[chr1,chr6], qrange=[0,1].

Setting up and starting (hicrun.setup; each takes --help):
  hic clean [--dry-run]                       reclaim disk space from regenerable downloads
  hic doctor [--disk]                         is everything ready: one line per item, with the command that fixes it
  hic guide                                   the full usage for agents and people (USAGE.md)
  hic ask "<question>" [--data files|dataset] [--agent auto|claude|codex]   answer with your coding agent, headless
  hic session start "<question>" | ask "<follow-up>" | answer [--file F]   in an agent's own chat: record the
                                              question, the calls and the answer as a session (hic ui, hic export)
  hic demo [--ask]                            download a small public dataset, register it, run one composite analysis
  hic setup config | agents [--remove]        write ~/.hicagent/config.yaml; link the skill into your agents

Settings and agents (each takes --help):
  hic settings [parameters [<name>] | set <key> <value> --reason ... | unset <key> --reason ... | history [<key>]]
                                              runtime settings (prefer_light_images: the light or full edition) and
                                              laboratory defaults of convention parameters, with
                                              where each value comes from and who changed it (also on hic ui)
  hic serve [--bind ADDR] [--auth USER:PASSWORD]   HiCAgent as a service: a Submit page, a queue of headless agents,
                                              an MCP endpoint, the history pages (for the machine with the data)
  hic report <session> [--public]             the report of a finished session as one page (hic serve and hic ask
                                              make it when a session ends)
  hic figure list | render <name> <job folder>...   the figures a report draws from the tables of a session's jobs"""
import argparse
import json
import sys
import threading

import yaml

def _kv(items):
    out = {}
    for item in items:
        if '=' not in item:
            raise SystemExit(f'expected key=value, got {item!r}')
        key, value = item.split('=', 1)
        out[key] = yaml.safe_load(value) if value else ''
    return out


def _table(rows):
    if not rows:
        return '(none)'
    keys = []
    for row in rows:
        keys += [k for k in row if k not in keys]
    widths = {k: max(len(str(k)), *(len(str(r.get(k, ''))) for r in rows)) for k in keys}
    lines = ['  '.join(str(k).ljust(widths[k]) for k in keys).rstrip()]
    lines += ['  '.join(str(r.get(k, '')).ljust(widths[k]) for k in keys).rstrip() for r in rows]
    return '\n'.join(lines)


SHOWN = {'samples', 'schema_version', 'assembly', 'species', 'coordinate_system', 'conditions', 'notes', 'defaults'}


def _file_path(entry):
    return entry.get('path') or (entry.get('file') or {}).get('path') if isinstance(entry, dict) else None


def registration_text(ds):
    """What `hic samples` prints after the table: the registration's notes and defaults, then each group of registered
    files (external_sets, published_rna_files, ...) by name with its type or condition and its path (no digests or
    times), and the names of any other top-level fields."""
    rec, out = ds.record, []
    notes = rec.get('notes') or []
    if notes:
        out += ['Notes:', *[f'- {" ".join(str(n).split())}' for n in ([notes] if isinstance(notes, str) else notes)], '']
    if rec.get('defaults'):
        out += ['Defaults: ' + '; '.join(f'{k}: {v}' for k, v in rec['defaults'].items()), '']
    other = []
    for key, group in rec.items():
        if key in SHOWN:
            continue
        if not (isinstance(group, dict) and group and all(_file_path(e) for e in group.values())):
            other.append(key)
            continue
        rows = []
        for name, e in group.items():
            row = {'name': name}
            for k in ('type', 'condition'):
                if e.get(k) not in (None, ''):
                    row[k] = e[k]
            row['path'] = _file_path(e)
            rows.append(row)
        out += [f'{key} (registered files; an analysis takes the path, not the name):', _table(rows), '']
    if other:
        out.append(f'Also in the registration ({ds.path}): {", ".join(other)}')
    return '\n'.join(out).rstrip()


START = """HiCAgent: Hi-C analyses for AI agents. Start here:
  hic register <name> <files or URLs>       your maps as a dataset, from where they are (it prints what it read)
  then open your coding agent (Claude Code, Codex) in your project folder and ask; it calls hic, and the results go
  to ./hic there (or from the terminal: hic ask "<question>" --data <name>)
  hic ui; hic history; hic export <session> <folder>   the results in the browser, one line each, a bundle to rerun
  hic list [keyword] -> hic describe <name> -> hic describe <name> --detail   what the library can answer
  hic demo                                  no maps at hand: a public example end to end (also checks the install)
  hic doctor                                what is ready; hic --help lists every command"""

SETUP = {'doctor': 'doctor', 'ask': 'ask', 'demo': 'demo', 'session': 'session', 'setup config': 'defaults',
         'setup agents': 'agents'}


def setup_command(argv):
    """The setup commands (hicrun.setup) take their own arguments: (module, rest of argv) or None."""
    for words, module in SETUP.items():
        n = len(words.split())
        if argv[:n] == words.split():
            return module, argv[n:]
    return None


DEBUG_ENV = 'HICRUN_DEBUG'
_debug = False     # set by main: --debug or HICRUN_DEBUG; the commands' own handlers then let the error through


def known_errors():
    """The failures that say what happened and what to do in their message (an image or a download that could not be
    made ready, no usable engine, a call refused, a lost connection): printed as one line, not a traceback."""
    import urllib.error
    from hicrun import engine, fetch, result, settings
    return (fetch.FetchError, engine.EngineError, result.MeasureError, result.AssetError, settings.SettingError,
            urllib.error.URLError, ConnectionError, TimeoutError)


def main(argv=None):
    """`hic ...`. A known failure (known_errors) prints `hic <command>: <message>` and exits 1; `--debug` anywhere in
    the arguments, or HICRUN_DEBUG=1, shows the whole traceback instead."""
    import os
    argv = list(sys.argv[1:] if argv is None else argv)
    debug = os.environ.get(DEBUG_ENV, '') not in ('', '0')
    cut = argv.index('python') if 'python' in argv else len(argv)     # the user's script keeps its own arguments
    if '--debug' in argv[:cut]:
        argv, debug = [a for a in argv[:cut] if a != '--debug'] + argv[cut:], True
    global _debug
    _debug = debug
    if debug:
        return _main(argv)
    try:
        return _main(argv)
    except known_errors() as exc:
        command = ' '.join(argv[:2] if argv[:1] == ['setup'] else argv[:1])
        print(f'hic {command}: {exc}\n(--debug or {DEBUG_ENV}=1 shows where it failed)', file=sys.stderr)
        return 1


def _main(argv):
    if not argv:
        from hicrun import calls
        last = calls.last_text()
        print(START + (f'\n\n{last}' if last else ''))
        return 0
    if argv[0] == 'python':
        # the user's script with this Python and its import path (the launcher's PYTHONPATH holds hicrun)
        import os
        if len(argv) < 2 or argv[1] in ('-h', '--help'):
            print('hic python <script.py> [args]: run your script with the Python hic uses; `import hicrun` works')
            return 0 if len(argv) > 1 else 2
        os.execv(sys.executable, [sys.executable, *argv[1:]])
    if argv[0] == 'methods':
        from hicrun import methods
        return methods.main(argv[1:])
    if argv[0] in ('settings', 'report', 'serve'):    # their own arguments
        import importlib
        return importlib.import_module(f'hicrun.{argv[0]}').main(argv[1:])
    if argv[0] == 'figure':
        from hicrun import figures
        return figures.main(argv[1:])
    if argv[0] in ('history', 'ledger') and threading.current_thread() is threading.main_thread():
        import signal      # a listing read through `| head` ends quietly (not in hic serve's request threads)
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    if argv[0] in ('wait', 'history'):
        from hicrun import calls
        return calls.main(argv)
    if argv[:1] == ['guide']:
        from hicrun.setup import usage_path
        print(usage_path().read_text(), end='')
        return 0
    found = setup_command(argv)
    if found:
        import importlib
        return importlib.import_module(f'hicrun.setup.{found[0]}').main(found[1])
    import hicrun as hic
    parser = argparse.ArgumentParser(prog='hic', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('list'); p.add_argument('keyword', nargs='?')
    p = sub.add_parser('describe'); p.add_argument('names', nargs='*'); p.add_argument('--detail', action='store_true')
    p.add_argument('--code', action='store_true', help='with --detail: print the code behind the one analysis named, numbered')
    p.add_argument('--from-line', type=int, default=1, help='with --code: start at this line (a long file comes in parts)')
    p.add_argument('--api', action='store_true')
    sub.add_parser('datasets')
    p = sub.add_parser('samples'); p.add_argument('dataset'); p.add_argument('--depth', action='store_true')
    p = sub.add_parser('query'); p.add_argument('name'); p.add_argument('dataset'); pass
    p = sub.add_parser('measure'); p.add_argument('name'); p.add_argument('dataset')
    p.add_argument('--samples'); pass
    p = sub.add_parser('compare'); p.add_argument('table'); p.add_argument('dataset')
    p.add_argument('--value'); p.add_argument('--reference', required=True); p.add_argument('--conditions')
    p.add_argument('--strata', default='auto'); p.add_argument('--effect', default='difference')
    p.add_argument('--units', default='registry')
    p = sub.add_parser('ledger'); p.add_argument('kind', nargs='?'); p.add_argument('--json', action='store_true')
    sub.add_parser('problems')
    p = sub.add_parser('ui', help='browse the work folder’s run history')
    p.add_argument('--work', help='the work folder to show (default: the configured one, `hic doctor` names it)')
    p.add_argument('--port', type=int, help='local port of the page (default the ui_port setting, 8765 unless hic '
                   'settings changed it; when it is in use, the next free one, said on the first line); on a remote '
                   'machine forward it: ssh -L 8765:localhost:8765 <host>')
    p.add_argument('--build', metavar='DIRECTORY', help='write a static site to DIRECTORY instead of serving it')
    p = sub.add_parser('export', help='bundle a session or work folder for checked replay')
    p.add_argument('source', metavar='SESSION_OR_WORK', help='a session id (hic history lists them) or a work folder')
    p.add_argument('output', metavar='DIRECTORY', help='a new folder for the bundle (reproduce.sh, verify.sh, ...)')
    p.add_argument('--zip', action='store_true', help='also write DIRECTORY.zip')
    p.add_argument('--replay', choices=('prepare', 'run', 'job', 'verify'), help=argparse.SUPPRESS)
    p.add_argument('--job', type=int, help=argparse.SUPPRESS)
    p.add_argument('--job-cores', type=int, help=argparse.SUPPRESS)
    p.add_argument('--inputs', help=argparse.SUPPRESS)
    p = sub.add_parser('clean', help='remove regenerable downloads and unused images that hic fetched')
    p.add_argument('--dry-run', action='store_true', help='show how much space would be freed')
    p = sub.add_parser('register', help='register contact maps or check a dataset')
    p.add_argument('name', help='the dataset name to give (letters, digits, _ . -)')
    p.add_argument('files', nargs='*', help='.mcool, .cool or .hic files, or public http(s) URLs of them (downloaded once '
                   'into the hicagent folder, data/<name>/, and the URL recorded), one sample each, named by the file '
                   'stem; files that share a name (one folder a sample) are named by the folders that tell them apart. '
                   'Names that read <condition>_rep<N> give the condition and the replicate')
    p.add_argument('--assembly', help='hg38, mm10, ... (default: read from the files)')
    p.add_argument('--condition', action='append', default=[], metavar='FILE=LABEL',
                   help='the condition of a file (its path or sample name), once per file (default: read from a '
                   '<condition>_rep<N> name, else the sample name)')
    p.add_argument('--replicate', action='append', default=[], metavar='FILE=NUMBER',
                   help='the replicate number of a file (its path or sample name), once per file (default: read from a '
                   '<condition>_rep<N> name)')
    p.add_argument('--replicates', choices=('biological', 'technical'),
                   help='what the numbered replicates are: biological (independent: each is one unit a comparison '
                   'counts) or technical (repeats of one source: a condition\'s replicates are one unit). Not given: a '
                   'comparison counts each library and says the units are unknown')
    p.add_argument('--url', action='append', default=[], metavar='FILE=URL',
                   help='the public download URL of a file, recorded so an export can fetch it again')
    p.add_argument('--check', action='store_true', help='check the registered dataset NAME and its files')
    # setup: images and references (fetch.py); agents and the rest of the setup add their own subcommands here
    setup = sub.add_parser('setup').add_subparsers(dest='setup_cmd', required=True)
    p = setup.add_parser('images', help='fetch compute images now (default: each when a job first needs it)')
    p.add_argument('names', nargs='*'); p.add_argument('--all', action='store_true')
    p.add_argument('--dry-run', action='store_true', help='list sizes, sources and state; fetch nothing')
    p = setup.add_parser('references', help="prepare an assembly's references now (default: on first use)")
    p.add_argument('assembly'); p.add_argument('--gc', default='', help='bin sizes of GC tables to compute, e.g. 100000')
    pairs = [a for a in argv if '=' in a and not a.startswith('-')] if argv and argv[0] in {'measure', 'query', 'compare'} else []
    args = parser.parse_args([a for a in argv if a not in pairs])
    args.kv = pairs
    try:
        if args.cmd == 'list':
            from hicrun import catalog
            print(catalog.list_text(args.keyword), end='')
        elif args.cmd == 'describe':
            if args.api or not args.names:
                from hicrun.describe import api_text
                print(api_text() if args.api else 'hic describe: give one or more names, or --api (the call contract '
                      'of import hicrun)')
            elif args.code:
                from hicrun.describe import code_text
                if len(args.names) != 1:
                    raise SystemExit('hic describe --code: name one measure or query')
                print(code_text(args.names[0], args.from_line))
            else:
                print(hic.describe(*args.names, detail=args.detail))
        elif args.cmd == 'datasets':
            found = hic.datasets()
            for name, path in found.items():
                print(f'{name}\t{path}')
            if not found:
                print('No dataset is registered on this machine. Register one: hic register <name> <files> '
                      '--condition <file>=<label>')
        elif args.cmd == 'samples':
            ds = hic.dataset(args.dataset)
            print(ds, '\n')
            rows = ds.table()
            if args.depth:
                from hicrun import runlog
                from hicrun.run import PlanOnly
                try:
                    with runlog.call():      # part of this listing, not a call of its own: no run log entry
                        got = {r['sample']: r for r in hic.measure('map_depth', ds).values()}
                except PlanOnly:
                    got = {}
                    print('(plan-only session: map_depth would have to run, so the contact columns are empty)\n')
                for row in rows:
                    d = got.get(row['sample'], {})
                    row.update({k: d.get(k, '') for k in ('total_contacts', 'cis_contacts', 'map_resolution_bp')})
            print(_table(rows))
            files = [f'  {s.name} {role}: {rec["path"]}' + (f' ({rec["algorithm"]})' if rec.get('algorithm') else '')
                     for s in ds.samples() for role, rec in ds.features(s).items()]
            if files:
                print('\nRegistered feature files (results of another run; give one to an analysis whose input takes '
                      'such a file; hic describe <name> --detail lists its inputs):\n' + '\n'.join(files))
            extra = registration_text(ds)
            if extra:
                print('\n' + extra)
        elif args.cmd == 'query':
            hic.query(args.name, args.dataset, **_kv(args.kv))       # prints its result
        elif args.cmd == 'measure':
            samples = args.samples.split(',') if args.samples else None
            hic.measure(args.name, args.dataset, samples=samples, **_kv(args.kv))
        elif args.cmd == 'compare':
            strata = None if args.strata == 'none' else args.strata
            hic.compare(args.table, args.dataset, value=args.value, reference=args.reference,
                        conditions=args.conditions.split(',') if args.conditions else None, strata=strata,
                        effect_kind=args.effect, units=args.units)
        elif args.cmd == 'ui':
            from hicrun import ui
            ui.command(args)
        elif args.cmd == 'export':
            from hicrun import export
            return export.command(args)
        elif args.cmd == 'clean':
            from hicrun import clean
            clean.clean(args.dry_run)
        elif args.cmd == 'register':
            from hicrun import register
            register.command(args)
        elif args.cmd == 'setup' and args.setup_cmd in ('images', 'references'):
            from hicrun import fetch
            if args.setup_cmd == 'images':
                if not (args.names or args.all or args.dry_run):
                    raise ValueError('name the images, or --all (--dry-run lists them)')
                print(fetch.setup_images(args.names or None, dry_run=args.dry_run), end='')
            else:
                root = fetch.ensure_references(args.assembly)
                for size in filter(None, args.gc.split(',')):
                    fetch.ensure_gc(args.assembly, int(size))
                st = fetch.references_status(args.assembly)
                print(f'{args.assembly}: {root} ({", ".join(st["files"])})')
        elif args.cmd == 'problems':
            from hicrun import runlog
            print(runlog.problems_text(), end='')
        elif args.cmd == 'ledger':
            if args.json or not sys.stdout.isatty():      # piped or redirected: JSON lines, as before the table
                for row in hic.ledger.read(args.kind):
                    print(json.dumps(row, default=str))
            else:
                from hicrun import calls
                print(_table(calls.ledger_rows(args.kind)))
    except (hic.MeasureError, KeyError, OSError, ValueError, RuntimeError, yaml.YAMLError) as exc:
        if _debug:
            raise
        print(f'hic {args.cmd}: {exc}\n(--debug or {DEBUG_ENV}=1 shows where it failed)', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
