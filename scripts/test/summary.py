"""Helpers for scripts/test/tier.sh (see docs/TESTING.md).

  summary.py preflight                      is this host's environment complete? (exit 1 with the reason if not)
  summary.py summarize <out dir> --tier ... write SUMMARY.md from junit.xml and print it
"""
import argparse
import importlib
import sys
import xml.etree.ElementTree as ET
from pathlib import Path

NEEDED = ['pandas', 'numpy', 'cooler', 'cooltools', 'bioframe', 'pyarrow', 'mcp', 'hicreppy', 'yaml',
          'pytest', 'pytest_timeout', 'xdist']


def preflight():
    problems = []
    if sys.version_info[:2] != (3, 12):
        problems.append(f'Python {sys.version.split()[0]} (the env is built with 3.12; rebuild it from environment.yml)')
    for name in NEEDED:
        try:
            importlib.import_module(name)
        except Exception as error:  # noqa: BLE001 - any import failure means the env is incomplete
            problems.append(f'cannot import {name}: {type(error).__name__}: {error}')
    try:
        import tests  # hicreppy's wheel ships a stray top-level "tests" that shadows this repo's
        if 'site-packages' in (getattr(tests, '__file__', None) or ''):
            problems.append(f'stray package {Path(tests.__file__).parent} shadows the repo tests/ (move it out)')
    except ImportError:
        pass
    print(f'python {sys.version.split()[0]} at {sys.prefix}')
    for p in problems:
        print('MISSING:', p)
    return 1 if problems else 0


def kind(message):
    """Where a failure most likely comes from; the reader still decides (docs/TESTING.md)."""
    m = message or ''
    if 'Timeout' in m or 'timed out' in m:
        return 'slow host or hang (rerun on an idle host before reading it as code)'
    if any(s in m for s in ('ModuleNotFoundError', 'No module named', 'uid map', 'Permission denied',
                            'No space left', 'Cannot allocate memory')):
        return 'host or environment'
    return 'code or expectation'


SLOW_SECONDS = 20  # a single core test over this is named in the summary (the whole core tier takes about 2-5 min)


def summarize(a):
    out = Path(a.out)
    junit = out / 'junit.xml'
    lines = [f'# Test run {out.name}', '',
             f'- host {a.host} (load {a.load} at the end), tier **{a.tier}**, code {a.commit} from `{a.source}`',
             f'- {a.seconds} s wall clock, pytest exit {a.exit}; log `pytest.log`, junit `junit.xml`']
    if not junit.exists():
        lines += ['', f'**pytest did not run through** (exit {a.exit}); read the end of pytest.log.']
    else:
        root = ET.parse(junit).getroot()
        cases = list(root.iter('testcase'))
        failed = [(c, c.find('failure') if c.find('failure') is not None else c.find('error')) for c in cases]
        failed = [(c, f) for c, f in failed if f is not None]
        skipped = sum(1 for c in cases if c.find('skipped') is not None)
        passed = len(cases) - len(failed) - skipped
        verdict = 'PASS (all green)' if not failed and a.exit == 0 else f'FAIL ({len(failed)})'
        lines += [f'- **{verdict}**: {passed} passed, {len(failed)} failed, {skipped} skipped', '']
        if failed:
            lines += ['| test | likely | first line |', '|---|---|---|']
            for c, f in failed:
                message = (f.get('message') or f.text or '').strip().splitlines()
                first = (message[0] if message else '')[:160].replace('|', '/')
                node = f"{c.get('classname', '').replace('.', '/')}.py::{c.get('name')}"
                lines.append(f'| `{node}` | {kind(f.get("message") or f.text)} | {first} |')
        slow = sorted(((float(c.get('time') or 0), c) for c in cases), key=lambda x: -x[0])
        over_limit = sum(t > SLOW_SECONDS for t, _ in slow) if a.tier == 'core' else 0
        if slow:
            if over_limit:
                lines += ['', f'**{over_limit} test(s) over {SLOW_SECONDS} s in core**. Make them smaller or move them to e2e.']
            lines += ['', '**Slowest tests (including setup and teardown)**', '', '| seconds | test |', '|---:|---|']
            for t, c in slow[:max(10, over_limit)]:
                node = f"{c.get('classname', '').replace('.', '/')}.py::{c.get('name')}"
                lines.append(f'| {t:.2f} | `{node}` |')
    text = '\n'.join(lines) + '\n'
    (out / 'SUMMARY.md').write_text(text)
    print(text, end='')
    print(f'(written to {out}/SUMMARY.md)')


def main():
    p = argparse.ArgumentParser()
    sub = p.add_subparsers(dest='cmd', required=True)
    sub.add_parser('preflight')
    s = sub.add_parser('summarize')
    s.add_argument('out')
    for name in ('tier', 'host', 'source', 'commit', 'seconds', 'load'):
        s.add_argument('--' + name, default='?')
    s.add_argument('--exit', type=int, default=-1)
    a = p.parse_args()
    if a.cmd == 'preflight':
        sys.exit(preflight())
    summarize(a)


if __name__ == '__main__':
    main()
