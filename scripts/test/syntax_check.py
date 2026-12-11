"""Compile every .py file under a directory and name each one that does not parse.

tier.sh runs this before any test: a syntax error written while resolving a merge (find_short.py once did not parse
in the middle of a merged batch) stops the run at once with the file and line, instead of surfacing as an import
error deep in some test. It only compiles in memory (no __pycache__ is written, so a frozen snapshot stays as it
is) and takes a few seconds. Run it with the hicagent environment's Python (3.12) on the whole checkout; tier.sh runs
it again on src/ and assets/ with the Python bin/hic runs (/usr/bin/python3 unless HICRUN_PYTHON), which may be
older: the runtime has to parse there too.

    python scripts/test/syntax_check.py <directory>     exit 0 when every file parses, 1 otherwise
"""
import sys
from pathlib import Path

SKIP = {'.git', '__pycache__', '.pytest_cache', 'scratch', 'node_modules'}


def broken(root):
    """[(path relative to root, line, message)] for every .py file under root that does not compile."""
    root = Path(root)
    found = []
    for path in sorted(root.rglob('*.py')):
        if SKIP & set(path.relative_to(root).parts[:-1]):
            continue
        try:
            compile(path.read_bytes(), str(path), 'exec', dont_inherit=True)
        except (SyntaxError, ValueError) as error:  # ValueError: null bytes in the source
            found.append((path.relative_to(root).as_posix(), getattr(error, 'lineno', None), str(error)))
    return found


if __name__ == '__main__':
    root = Path(sys.argv[1] if len(sys.argv) > 1 else '.')
    errors = broken(root)
    for path, line, message in errors:
        print(f'does not compile: {path}:{line}: {message}')
    if errors:
        print(f'{len(errors)} file(s) under {root} do not compile; no test was run')
    sys.exit(1 if errors else 0)
