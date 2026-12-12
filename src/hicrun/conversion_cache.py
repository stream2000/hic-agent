"""Cross-work-folder cache for completed .hic conversions."""
import fcntl
import hashlib
import json
import os
import shutil
from contextlib import contextmanager
from functools import lru_cache
from pathlib import Path
from tempfile import TemporaryDirectory
from time import time_ns

from hicrun import config, fetch


def _stamp(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def _digest(path, stamp):
    with open(path, 'rb') as handle:
        if _stamp(os.fstat(handle.fileno())) != stamp:
            return None
        digest = fetch.stream_digest(handle, 'sha256')
        return digest if _stamp(os.fstat(handle.fileno())) == stamp else None


_cached_digest = lru_cache(maxsize=256)(_digest)


def entry(recipe, identity):
    """Path of the reusable conversion. Ordinary job keys continue to describe the original input paths."""
    if recipe.name != 'hic_to_cool.py' or not (root := config.conversion_cache()):
        return None
    if not (hic := identity['inputs'].get('hic')):
        return None
    try:
        st = os.stat(hic)
        # Even a nanosecond ctime can repeat within one filesystem clock tick. Don't
        # memoize a fresh file until its whole timestamp second has passed.
        lookup = _digest if time_ns() - st.st_ctime_ns < 1_000_000_000 else _cached_digest
        digest = lookup(hic, _stamp(st))
    except OSError:
        return None
    if digest is None:
        return None
    content = {**identity, 'inputs': {**identity['inputs'], 'hic': digest},
               'files': [f for f in identity['files'] if f[0] != hic]}
    key = hashlib.sha256(json.dumps(content, sort_keys=True, default=str).encode()).hexdigest()
    return root / key


@contextmanager
def locked(path):
    """Let one producer compute a conversion. An unwritable cache falls back to the work folder."""
    if path is None:
        yield None
        return
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        handle = path.with_suffix('.lock').open('a')
        try:
            fcntl.flock(handle, fcntl.LOCK_EX)
        except BaseException:
            handle.close()
            raise
    except OSError:
        yield None
        return
    with handle:
        yield path


def hit(path):
    return path is not None and (path / 'result.json').is_file()


def matches(path, folder):
    """Older jobs have no content receipt. New jobs must also match the digest."""
    if path is None:
        return True
    try:
        receipt = json.loads((folder / 'job.json').read_text())
    except (OSError, ValueError):
        return True
    return receipt.get('conversion_cache', path.name) == path.name


def publish(path, folder):
    """Publish a complete conversion. Times travel with the output files for downstream job keys."""
    if path is None or hit(path):
        return
    try:
        with TemporaryDirectory(prefix='.conversion-', dir=path.parent) as temp:
            stage = Path(temp) / 'entry'
            shutil.copytree(folder / 'out', stage / 'out')
            for name in ('job.json', 'result.json'):
                shutil.copy2(folder / name, stage / name)
            stage.rename(path)
    except OSError:
        # The successful conversion is already in the work folder.
        return
