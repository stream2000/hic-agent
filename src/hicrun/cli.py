"""The `hic` command: the same calls as the Python API, for the shell. The commands by who types them.

The analysis (what an agent runs):
  hic guide                                   the full usage for agents and people (USAGE.md)
  hic version (or --version)                  hicrun's version and commit, as hic doctor's first line
  hic list [keyword]                          every composite analysis, analysis and method note, one line each, by
                                              keyword (an analysis area such as compartments, or a narrower one)
  hic describe <name> [<name> ...]            for choosing: what each answers, what not, a composite analysis's steps
  hic describe --detail <name> [<name> ...]   before writing calls, give all names in one command, most needed first.
                                              Parallel commands can overflow a single reply. Run the suggested
                                              follow-up separately for remaining pages (parameters, readings, outputs).
  hic describe --api                          the call contract of import hicrun (signatures, argument values, result
                                              fields and methods), generated from the code
  hic datasets                                registered datasets
  hic samples <dataset> [--depth] [--detail]  samples with condition, unit, cohort, pairs, resolutions (--depth: contacts, map
                                              resolution; --detail: each feature file's path)
  hic register <name> <files or URLs>         maps as a dataset, from where they are (--help: conditions, replicates)
  hic query <name> <dataset> key=value ... [cores=<n>]   run a composite analysis (several analyses answering one kind of question)
  hic measure <name> <dataset> [--samples a,b] [input=path ...] key=value ... [cores=<n>]   run one analysis
  hic compare <table.tsv|measure call> <dataset> --value <column> --reference <condition> [--conditions a,b] [--strata auto|none|<field>] [--units registry|pooled|samples|<field>]
                                              compare one value between conditions with the dataset's design; a
                                              measure's call (its folder, run log number or call id) gives its readings too
  hic wait [<call id>|<number> ...] [--max 9m]   wait for calls running elsewhere: a line when one moves on, then its RESULT.md
  hic problems [--session ID | --all]       every problem of your session's calls, once (<work>/PROBLEMS.md: --all)
  hic session start "<question>" | ask "<follow-up>" | answer [--file F]   in an agent's own chat: record the
                                              question, the calls and the answer as a session (hic ui, hic export)
  hic python <script> [args]                  run a script that does `import hicrun` with the Python hic uses
                                              (hicrun and PyYAML; not necessarily numpy or pandas)

hic query, hic measure and hic compare print their result page (RESULT.md in the call's folder) when they end and add
one line to the run log, <work>/RUNLOG.md, and rewrite <work>/PROBLEMS.md. Values are read as YAML: resolution=100000,
chroms=[chr1,chr6], qrange=[0,1]. A query, measure or compare runs in a process of its own: a closed terminal or a stopped agent
ends the waiting, not the call (`hic wait <call id>` picks it up); Ctrl-C stops it. cores=<n> caps the cores its jobs use.

Looking at the results:
  hic history [-n 20] [--session ID | --all] your session and its calls; --all: every session and call, newest last
  hic ui [--port N] [--build DIR]             the run history, pages and figures in the browser
  hic figure list | render <name> <call>...   the library's figures: which measure each draws from; draw one from
                                              calls (several calls of one measure in one figure: loci side by side)
  hic ledger [kind] [--json]                  what was computed in this work folder (a table on a terminal; JSON lines
                                              of the raw rows when piped or with --json)
  hic methods [<session>|<number>] [--bib]    a methods section from the ledger of that run (commits, images, sources)
  hic export <session|work folder> <folder> [--zip]   a bundle to rerun and check

Setting up and serving (each takes --help):
  hic doctor [--disk] [--settings]            is everything ready: one line per item, with the command that fixes it
  hic setup images [names...|--all] [--dry-run]   fetch the compute images now (else each is fetched when first needed)
  hic setup references <assembly> [--gc 100000,...]   prepare an assembly's references now (hg38, hg19, mm10, mm39)
  hic setup config | agents [--remove]        write ~/.hicagent/config.yaml; link the skill into your agents
  hic clean [--dry-run]                       reclaim disk space from regenerable downloads
  hic settings [parameters [<name>] | set <key> <value> --reason ... | unset <key> --reason ... | history [<key>]]
                                              runtime settings and laboratory defaults of convention parameters, with
                                              where each value comes from and who changed it (also on hic ui)
  hic ask "<question>" [--data files|dataset] [--agent auto|claude|codex]   answer with a coding agent, headless
  hic serve [--bind ADDR] [--auth USER:PASSWORD]   HiCAgent as a service: a Submit page, a queue of headless agents,
                                              an MCP endpoint, the history pages (for the machine with the data)

Used by hic serve and hic ask themselves: hic report <session> (a finished session's report)."""
import argparse
import json
import sys
import threading
from pathlib import Path

import yaml

from hicrun.setup import EXAMPLE, EXAMPLE_DATA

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


def features_text(ds, detail=False, depth=None):
    """What lies registered beside the maps, below `hic samples`' table: the feature files and the pipeline's own
    results (folders), one line a kind (how many samples have one, the algorithm), or with `detail` each sample's path;
    with `depth` ({sample: map_depth row}, hic samples --depth), the depth ratio of the maps the calls were made on
    when it is not 1 (counts of calls set side by side follow it); '' when there is none."""
    every, out = len(ds.samples()), []

    def listed(head, found):
        if not found:
            return
        if detail:
            out.append(head + ':\n' + '\n'.join(f'  {name} {role}: {path}' + (f' ({about})' if about else '')
                                                for name, role, path, about in found))
            return
        kinds = {}
        for name, role, path, about in found:
            kinds.setdefault(role, [0, about])[0] += 1
        out.append(head + f'; hic samples {ds.name} --detail gives each path:\n' + '\n'.join(
            f'  {role}: {n} of {every} samples' + (f' ({about})' if about else '') for role, (n, about) in kinds.items()))

    listed('\nRegistered feature files (results of another run; give one to an analysis whose input takes such a file, '
           'by its path; hic describe <name> --detail lists its inputs)',
           [(s.name, role, rec['path'], rec.get('algorithm') or '') for s in ds.samples()
            for role, rec in ds.features(s).items()])
    from hicrun import maps
    called = {s.name: list(ds.features(s)) for s in ds.samples() if ds.features(s)}
    ratio = maps.depth_status(depth, None, list(called))[1] if depth and len(called) >= 2 else None
    if ratio:
        from hicrun.register import feature_kind
        again = list(dict.fromkeys(a for roles in called.values() for r in roles for a in [feature_kind(r)[1]] if a))
        out.append(f'These calls were made on maps that differ in depth ({maps.ratio_text(ratio)}): the number of '
                   'calls grows with the depth of the map, so counts set side by side differ by depth too'
                   + (f'; the library calls them at equal depth on these samples with {", ".join(again)}' if again else '')
                   + '.')
    listed('\nThe pipeline\'s own results beside the maps (folders; read them as files to set the lab\'s results beside '
           'the library\'s)', [(s.name, f'{key}/', path, '') for s in ds.samples()
                                for key, path in ds.pipeline_outputs(s).items()])
    return '\n'.join(out)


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


def _measure_words(words):
    """(name, dataset, samples, parameters) of the words after `hic measure`: the one reading the command and the
    rebinding of a measure's call (hic compare) share."""
    pairs = [a for a in words if '=' in a and not a.startswith('-')]
    p = argparse.ArgumentParser(prog='hic measure')
    p.add_argument('name'); p.add_argument('dataset'); p.add_argument('--samples')
    bound = p.parse_args([a for a in words if a not in pairs])
    return bound.name, bound.dataset, bound.samples.split(',') if bound.samples else None, _kv(pairs)


def _compared(table):
    """What `hic compare` compares: the result of a measure's call when `table` names one (its folder, the values.tsv
    in it, its run log number or its call id) and its record keeps the command that made it, bound again from that
    command (its jobs are reused; no run log line of its own), so the comparison reads the call's readings as
    `hic.compare(result, ...)` does in Python; else `table` as given (a TSV with a sample column)."""
    from hicrun import calls, runlog
    rec = calls.call_of(table)
    words = list((rec or {}).get('argv') or [])
    if not (rec and rec.get('kind') == 'measure' and words[:1] == ['measure']):
        if Path(table).is_file() or not (rec or Path(table).is_dir()):
            return table
        raise ValueError(f'{table} is a call folder (or names a call) that hic compare cannot bind again: it binds a '
                         'call made with `hic measure` (its folder, run log number or call id). Give a table instead: '
                         'its values.tsv, or a TSV of your own with a sample column')
    name, dataset, samples, given = _measure_words(words[1:])
    given.pop('cores', None)
    import hicrun as hic
    with runlog.call():          # part of this comparison, not a call of its own
        out = hic.measure(name, dataset, samples=samples, **given)
    named = Path(str(rec.get('result') or '')).parent
    if not rec.get('result') or Path(out.folder).resolve() != named.resolve():
        # the library, the settings or the data changed since: binding the command again made another call
        raise ValueError(f'call {rec.get("number")} ({rec["id"]}) cannot be bound again as it was: its command now '
                         f'gives another call (the library, a setting or the data changed since). Compare its table '
                         f'instead: {named / "values.tsv"}')
    print(f'hic compare: the readings of call {rec.get("number")} ({rec["id"]}, {" ".join(words)})', file=sys.stderr)
    out.entry = rec.get('number')        # its problems are carried `from call <n>`, as from the call itself
    return out


PYTHON_ONLY = ('It has hicrun and PyYAML and need not have numpy, pandas or matplotlib: run a script that needs '
               'those with your own Python environment.')
# `hic python <script>`: the script as `python <script>` runs it, and a missing module says which Python this is
PYTHON_RUNNER = ('import os, runpy, sys\n'
                 'sys.argv = sys.argv[1:]\n'
                 'sys.path[0] = os.path.dirname(os.path.abspath(sys.argv[0]))\n'
                 'def hook(kind, exc, tb, default=sys.excepthook):\n'
                 '    default(kind, exc, tb)\n'
                 '    if issubclass(kind, ModuleNotFoundError):\n'
                 f'        print({("hic python: this is the Python hic uses. " + PYTHON_ONLY)!r}, '
                 'file=sys.stderr)\n'
                 'sys.excepthook = hook\n'
                 "runpy.run_path(sys.argv[0], run_name='__main__')\n")


def _said(text, first):
    """`text` in quotes, wrapped under the screen's second column (its first line after `first`)."""
    import textwrap
    pad = ' ' * 30
    return textwrap.fill(f'"{text}"', 118, initial_indent=pad + first, subsequent_indent=pad, break_long_words=False,
                         break_on_hyphens=False)


START = f"""HiCAgent: Hi-C analyses that your coding agent runs. You say what you want; the agent types the commands.
  cd <project>; claude        start your agent (or codex) in your project folder, then say what you want, e.g.
{_said(EXAMPLE, '')}
{_said(EXAMPLE_DATA, 'No maps at hand: ')}
  hic ui                      the folder's questions, answers, calls and figures in the browser
  hic doctor                  what is ready on this machine, and the command that fixes the rest
What your agent runs: hic --help"""

SETUP = {'doctor': 'doctor', 'ask': 'ask', 'session': 'session', 'setup config': 'defaults',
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
    from hicrun import definitions, engine, fetch, settings
    return (fetch.FetchError, engine.EngineError, definitions.MeasureError, definitions.AssetError, settings.SettingError,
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
    import os
    if not argv:
        from hicrun import calls
        last = calls.last_text()
        print(START + (f'\n\n{last}' if last else ''))
        return 0
    if argv[0] == 'python':
        # the user's script with this Python and its import path (the launcher's PYTHONPATH holds hicrun)
        if len(argv) < 2 or argv[1] in ('-h', '--help'):
            print(f'hic python <script.py> [args]: run a script that does `import hicrun` with the Python hic uses. '
                  f'{PYTHON_ONLY}')
            return 0 if len(argv) > 1 else 2
        os.execv(sys.executable, [sys.executable, '-c', PYTHON_RUNNER, *argv[1:]])
    if argv[0] == 'methods':
        from hicrun import methods
        return methods.main(argv[1:])
    if argv[0] in ('settings', 'report', 'serve'):    # their own arguments
        import importlib
        return importlib.import_module(f'hicrun.{argv[0]}').main(argv[1:])
    if argv[0] == 'figure':
        from hicrun import figure_cli
        return figure_cli.main(argv[1:])
    if argv[0] in ('history', 'ledger') and threading.current_thread() is threading.main_thread():
        import signal      # a listing read through `| head` ends quietly (not in hic serve's request threads)
        signal.signal(signal.SIGPIPE, signal.SIG_DFL)
    if argv[0] in ('wait', 'history'):
        from hicrun import calls
        return calls.main(argv)
    if argv[:1] in (['--version'], ['version']):      # the same line as hic doctor's first
        from hicrun.setup.doctor import version
        print(version())
        return 0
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
    p = sub.add_parser('describe', description=(
        'Choose with hic describe a b c. Before writing calls, run hic describe --detail a b c once, most needed '
        'first. Parallel commands can overflow a single reply. Run the suggested follow-up separately for '
        'remaining pages.'))
    p.add_argument('names', nargs='*', help='one or more measures, queries or method notes')
    p.add_argument('--detail', action='store_true', help='show whole definition pages within one shared output budget')
    p.add_argument('--code', action='store_true', help='with --detail: print the code behind the one analysis named, numbered')
    p.add_argument('--from-line', type=int, default=1, help='with --code: start at this line (a long file comes in parts)')
    p.add_argument('--api', action='store_true')
    sub.add_parser('datasets')
    p = sub.add_parser('samples'); p.add_argument('dataset'); p.add_argument('--depth', action='store_true')
    p.add_argument('--detail', action='store_true', help='each registered feature file of each sample, with its path')
    p = sub.add_parser('query'); p.add_argument('name'); p.add_argument('dataset'); pass
    p = sub.add_parser('measure'); p.add_argument('name'); p.add_argument('dataset')
    p.add_argument('--samples'); pass
    p = sub.add_parser('compare'); p.add_argument('table'); p.add_argument('dataset')
    p.add_argument('--value'); p.add_argument('--reference', required=True); p.add_argument('--conditions')
    p.add_argument('--strata', default='auto'); p.add_argument('--effect', default='difference')
    p.add_argument('--units', default='registry')
    p = sub.add_parser('ledger'); p.add_argument('kind', nargs='?'); p.add_argument('--json', action='store_true')
    p = sub.add_parser('problems')
    p.add_argument('--session', help='this session\'s calls only (default: your own session, when you are in one)')
    p.add_argument('--all', action='store_true', help='every call of the work folder')
    p = sub.add_parser('ui', help='browse the work folder’s run history')
    p.add_argument('--work', help='the work folder to show (default: the configured one, `hic doctor` names it)')
    p.add_argument('--port', type=int, help='local port of the page (default the ui_port setting, 8765 unless hic '
                   'settings changed it; when it is in use, the next free one, said on the first line); on a remote '
                   'machine forward it: ssh -L 8765:localhost:8765 <host>')
    p.add_argument('--build', metavar='DIRECTORY', help='write a static site to DIRECTORY instead of serving it')
    p.add_argument('--public', action='store_true', help='with --build: strip local paths, server commands, '
                   'credentials, cost, profile/submitter metadata, log file listings, internal thoughts and '
                   'unreferenced datasets for public hosting')
    p.add_argument('--session', action='append', default=[], metavar='ID',
                   help='with --build: include only this session (repeatable; full ID or unique suffix/prefix), its '
                   'calls and its datasets')
    p.add_argument('--max-asset-kb', type=int, default=None, metavar='KB',
                   help='with --build: skip copying non-figure assets larger than KB kilobytes (preview tables stay; '
                   '0 = unlimited; default 512 with --public)')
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
    p.add_argument('name', help='the dataset name to give (letters, digits, _ . -); under a registered name, the same '
                   'files or none update its registration: only what is given changes')
    p.add_argument('files', nargs='*', help='.mcool, .cool or .hic files, folders of them (the maps under a folder, one '
                   'a sample: .mcool, else .cool, else .hic; it says which it took and left), or public http(s) URLs of '
                   'them (downloaded once into the hicagent folder, data/<name>/, and the URL recorded), one sample '
                   'each, named by the file stem; files that share a name (one folder a sample) are named by the '
                   'folders that tell them apart. Names that read <condition>_rep<N> give the condition and the '
                   'replicate')
    p.add_argument('--assembly', help='hg38, mm10, ... (default: read from the files; when they do not say it, the '
                   'last line says so with the command that gives it); refused when the maps\' chromosome sizes '
                   'contradict it')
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
    p.add_argument('--paired-control', action='append', default=[], metavar='FILE=CONTROL',
                   help='the control sample a file was paired with in the experiment (a knockdown and the control '
                   'grown beside it), once per paired file: per-sample changes then use the pair')
    p.add_argument('--batch', action='append', default=[], metavar='FILE=BATCH',
                   help='the sequencing or library batch of a file, once per file: a batch that holds both compared '
                   'conditions is a block the comparison tests inside')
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
            print(_table(rows if args.detail else [{**r, 'features': len(r['features'].split(',')) if r.get('features')
                                                    else ''} for r in rows]))
            features = features_text(ds, args.detail, depth=got if args.depth else None)
            if features:
                print(features)
            extra = registration_text(ds)
            if extra:
                print('\n' + extra)
        elif args.cmd in ('query', 'measure'):
            given = _kv(args.kv)
            from hicrun import config, runlog
            if 'cores' in given:
                config.check_cores(given['cores'])      # refused here, before the call starts on its own
            if not os.environ.get(runlog.CALL_ENV):      # typed in a shell: the call runs on its own (hicrun.detach)
                from hicrun import detach
                if _debug:
                    os.environ[DEBUG_ENV] = '1'
                return detach.run(argv)
            if args.cmd == 'query':
                hic.query(args.name, args.dataset, **given)       # prints its result
            else:
                name, dataset, samples, _ = _measure_words(argv[1:])
                hic.measure(name, dataset, samples=samples, **given)
        elif args.cmd == 'compare':
            from hicrun import runlog
            if not os.environ.get(runlog.CALL_ENV):      # as query and measure: the call runs on its own (12-11: a
                from hicrun import detach                # compare in the agent's process kept hic serve from taking
                if _debug:                               # the wait over)
                    os.environ[DEBUG_ENV] = '1'
                return detach.run(argv)
            strata = None if args.strata == 'none' else args.strata
            hic.compare(_compared(args.table), args.dataset, value=args.value, reference=args.reference,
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
            from hicrun import calls, runlog
            print(runlog.problems_text(session=calls.scope(args.session, args.all)), end='')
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
