"""The `hic` command: the same calls as the Python API, for the shell.

  hic find "<analysis words>"                 verified queries first, then measures, then method notes; then the
                                              sub-question table of each analysis family a result belongs to
  hic catalog [family]                        the analysis families: their sub-questions and which query or measure
                                              answers each (alternatives vs complements)
  hic describe <name>                         a query's, measure's or method note's page: parameters with sources, limits
  hic datasets                                registered datasets
  hic samples <dataset> [--depth]             samples with condition, unit, cohort, pairs, resolutions (--depth: contacts, map resolution)
  hic query <name> <dataset> key=value ...    run a verified query
  hic measure <name> <dataset> [--samples a,b] [input=path ...] key=value ...   run one measure
  hic compare <table.tsv> <dataset> --value <column> --reference <condition> [--conditions a,b] [--strata auto|none|<field>] [--units registry|pooled|samples|<field>]
  hic ledger [kind]                           what was computed in this work folder
  hic wait [--timeout SECONDS]                for a background hic call: blocks until a call ends (a new run log
                                              entry) or a job fails (at most 540 s), then lists running jobs with
                                              their last log line; exit 0 (also when it ran out: "still running")

query, measure and compare append one entry to the run log, <work>/RUNLOG.md, when they end, and print one line
naming it. Values are read as YAML: resolution=100000, chroms=[chr1,chr6], qrange=[0,1]."""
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
    lines = ['  '.join(str(k).ljust(widths[k]) for k in keys)]
    lines += ['  '.join(str(r.get(k, '')).ljust(widths[k]) for k in keys) for r in rows]
    return '\n'.join(lines)


def main(argv=None):
    import hicrun as hic
    parser = argparse.ArgumentParser(prog='hic', description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = parser.add_subparsers(dest='cmd', required=True)
    p = sub.add_parser('find'); p.add_argument('text', nargs='+')
    p = sub.add_parser('catalog'); p.add_argument('family', nargs='?')
    p = sub.add_parser('describe'); p.add_argument('name')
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
    p = sub.add_parser('wait'); p.add_argument('--timeout', type=float, default=None)
    argv = list(sys.argv[1:] if argv is None else argv)
    pairs = [a for a in argv if '=' in a and not a.startswith('-')]
    args = parser.parse_args([a for a in argv if a not in pairs])
    args.kv = pairs
    try:
        if args.cmd == 'find':
            from hicrun import catalog
            print(catalog.find_text(' '.join(args.text)), end='')
        elif args.cmd == 'catalog':
            from hicrun import catalog
            print(catalog.catalog_text(args.family))
        elif args.cmd == 'describe':
            print(hic.describe(args.name))
        elif args.cmd == 'datasets':
            for name, path in hic.datasets().items():
                print(f'{name}\t{path}')
        elif args.cmd == 'samples':
            ds = hic.dataset(args.dataset)
            print(ds, '\n')
            rows = ds.table()
            if args.depth:
                from hicrun import runlog
                with runlog.call():          # part of this listing, not a call of its own: no run log entry
                    got = {r['sample']: r for r in hic.measure('map_depth', ds).values()}
                for row in rows:
                    d = got.get(row['sample'], {})
                    row.update({k: d.get(k, '') for k in ('total_contacts', 'cis_contacts', 'map_resolution_bp')})
            print(_table(rows))
        elif args.cmd == 'query':
            hic.query(args.name, args.dataset, **_kv(args.kv))       # prints the run log line
        elif args.cmd == 'measure':
            samples = args.samples.split(',') if args.samples else None
            hic.measure(args.name, args.dataset, samples=samples, **_kv(args.kv))
        elif args.cmd == 'compare':
            strata = None if args.strata == 'none' else args.strata
            hic.compare(args.table, args.dataset, value=args.value, reference=args.reference,
                        conditions=args.conditions.split(',') if args.conditions else None, strata=strata,
                        effect_kind=args.effect, units=args.units)
        elif args.cmd == 'wait':
            from hicrun import run
            return run.wait(run.WAIT_SECONDS if args.timeout is None else args.timeout)
        elif args.cmd == 'ledger':
            for row in hic.ledger.read(args.kind):
                print(json.dumps(row, default=str))
    except (hic.MeasureError, KeyError, FileNotFoundError, ValueError) as exc:
        print(f'hic {args.cmd}: {exc}', file=sys.stderr)
        return 2
    return 0


if __name__ == '__main__':
    sys.exit(main())
