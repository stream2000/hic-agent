"""The `hic` command: the same calls as the Python API, for the shell.

  hic list [keyword]                          every query, measure and method note, one line each, by analysis keyword
  hic describe <name> [<name> ...]            for choosing the assets: what each answers, what not, a query's steps
  hic describe <name> --detail                for running one, before you write its call: parameters, decisions,
                                              readings, limits, the call, outputs, sources (not what the first part gives)
  hic describe --api                          the call contract of import hicrun (signatures, argument values, result
                                              fields and methods), generated from the code
  hic datasets                                registered datasets
  hic samples <dataset> [--depth]             samples with condition, unit, cohort, pairs, resolutions (--depth: contacts, map resolution)
  hic query <name> <dataset> key=value ...    run a verified query
  hic measure <name> <dataset> [--samples a,b] [input=path ...] key=value ...   run one measure
  hic compare <table.tsv> <dataset> --value <column> --reference <condition> [--conditions a,b] [--strata auto|none|<field>] [--units registry|pooled|samples|<field>]
  hic ledger [kind]                           what was computed in this work folder
  hic problems                                every problem of this run's calls, once (<work>/PROBLEMS.md)

query, measure and compare print their result (RESULT.md in the call's folder) when they end and add one line to the
run log, <work>/RUNLOG.md, and rewrite <work>/PROBLEMS.md. Values are read as YAML: resolution=100000, chroms=[chr1,chr6], qrange=[0,1]."""
import argparse
import json
import sys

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
        out += [f'{key} (registered files; a measure takes the path, not the name):', _table(rows), '']
    if other:
        out.append(f'Also in the registration ({ds.path}): {", ".join(other)}')
    return '\n'.join(out).rstrip()


def main(argv=None):
    import hicrun as hic
    parser = argparse.ArgumentParser(prog='hic', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('list'); p.add_argument('keyword', nargs='?')
    p = sub.add_parser('describe'); p.add_argument('names', nargs='*'); p.add_argument('--detail', action='store_true')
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
    p = sub.add_parser('ledger'); p.add_argument('kind', nargs='?')
    sub.add_parser('problems')
    argv = list(sys.argv[1:] if argv is None else argv)
    pairs = [a for a in argv if '=' in a and not a.startswith('-')]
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
            else:
                print(hic.describe(*args.names, detail=args.detail))
        elif args.cmd == 'datasets':
            for name, path in hic.datasets().items():
                print(f'{name}\t{path}')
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
                print('\nRegistered feature files (results of another run; give one to a measure whose input takes '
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
        elif args.cmd == 'problems':
            from hicrun import runlog
            print(runlog.problems_text(), end='')
        elif args.cmd == 'ledger':
            for row in hic.ledger.read(args.kind):
                print(json.dumps(row, default=str))
    except (hic.MeasureError, KeyError, FileNotFoundError, ValueError) as exc:
        print(f'hic {args.cmd}: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
