"""Report and remove files that hic can recreate from its registered sources, and only files hic made: images with
fetch's receipt, partial downloads and layer caches of fetch, references with hic's reference.yaml. Anything else in
those folders is listed as not made by hic and kept."""
import fcntl
import os
import re
import shutil
from contextlib import nullcontext
from itertools import chain
from pathlib import Path

import yaml

from hicrun import catalog, config, data, fetch


def disk_size(path, *, reclaimable=False):
    """Allocated bytes under a folder. Do not follow links inside it."""
    path = Path(path)
    if not reclaimable:
        path = path.resolve()
    seen = set()
    total = 0
    children = path.rglob('*') if path.is_dir() and not path.is_symlink() else ()
    for p in chain((path,), children):
        try:
            st = p.lstat()
        except OSError:
            continue
        inode = (st.st_dev, st.st_ino)
        if inode in seen or reclaimable and st.st_nlink > 1 and not p.is_dir():
            continue
        seen.add(inode)
        total += st.st_blocks * 512
    return total


def _registered_paths():
    def paths(value, base):
        if isinstance(value, dict):
            for child in value.values():
                yield from paths(child, base)
        elif isinstance(value, list):
            for child in value:
                yield from paths(child, base)
        elif isinstance(value, str):
            raw = value.split('::', 1)[0]
            if '/' in raw or '.' in Path(raw).name:
                yield base / Path(raw).expanduser()

    protected = [config.work(), config.assets(), config.cache(), config.heavy_store(), *config.registry_roots()]
    for file in data._registry_files():
        protected.append(file)
        protected.extend(paths(yaml.safe_load(file.read_text()), file.parent))
    return {variant for path in protected if path is not None
            for variant in (Path(os.path.abspath(path)), path.resolve())}


def _maintenance_lock(path, dry_run):
    if dry_run:
        try:
            return path.open('r')
        except FileNotFoundError:
            return nullcontext()
    return path.open('a')


def clean(dry_run=False):
    protected = _registered_paths()
    total = 0

    def remove(path):
        nonlocal total
        if not (path.exists() or path.is_symlink()):
            return
        variants = (Path(os.path.abspath(path)), path.resolve())
        if any(q == p or q in p.parents or p in q.parents for q in variants for p in protected):
            return
        size = disk_size(path, reclaimable=True)
        if not dry_run:
            if not path.is_symlink() and path.is_dir():
                shutil.rmtree(path)
            else:
                path.unlink()
        total += size
        print(f'{"Would remove" if dry_run else "Removed"} {path} ({fetch._gb(size)})')

    images = config.images()
    if images.is_dir():
        # Only what fetch made goes: a SIF with fetch's receipt beside it (<local>.origin.json) that the catalog no
        # longer names, a partial download of a catalog image, fetch's OCI archives and its layer caches
        # (.tmp/<image>.cache). An images folder can be shared with other projects: anything else is listed and kept.
        registered = catalog.images()
        current = {record['local'] for record in registered.values()}
        foreign = []
        with _maintenance_lock(images / '.clean.lock', dry_run) as lock:
            try:
                if lock is not None:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print(f'Skipped {images}: a fetch is in progress')
            else:
                tmp, caches = images / '.tmp', {f'{name}.cache' for name in registered}
                for name in caches:
                    remove(tmp / name)
                if tmp.is_dir() and not tmp.is_symlink():
                    foreign += sorted(p for p in tmp.iterdir() if p.name not in caches)
                    if not dry_run and not any(tmp.iterdir()):
                        tmp.rmdir()
                for path in sorted(images.iterdir()):
                    if path.is_dir() and not path.is_symlink():
                        continue
                    name = path.name
                    if name.endswith('.origin.json'):
                        if name.removesuffix('.origin.json') not in current:
                            remove(path.with_name(name.removesuffix('.origin.json')))
                            remove(path)
                    elif (name.endswith('.part') and name.removesuffix('.part') in current
                          or re.fullmatch(r'\..+\.[0-9a-f]{64}\.oci\.tar\.gz(?:\.part)?', name)):
                        remove(path)
                    elif not (name in current or name.startswith('.') or Path(f'{path}.origin.json').exists()):
                        foreign.append(path)
        for path in foreign:
            print(f'Not made by hic, kept: {path} ({fetch._gb(disk_size(path, reclaimable=True))})')

    for assembly in fetch.REFERENCE_SOURCES:
        root = config.references() / assembly
        if not root.is_dir() or root.is_symlink():
            continue
        with _maintenance_lock(root / '.lock', dry_run) as lock:
            try:
                if lock is not None:
                    fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                print(f'Skipped {root}: a fetch or GC table job is in progress')
                continue
            for name in ('.source.fa.gz.part', '.source.fa.gz', 'genome.fa.part'):
                remove(root / name)
            for path in root.glob('*.parquet.part'):
                if re.fullmatch(r'(gc|bins)\.\d+\.parquet\.part', path.name):
                    remove(path)
            marker = root / 'reference.yaml'
            if (all((root / name).is_file() for name in fetch.REFERENCE_TABLES)
                    and fetch.MADE_BY in marker.read_text()
                    and any((root / f'bins.{n}.parquet').is_file() for n in fetch.references_status(assembly)['gc'])):
                remove(root / 'genome.fa')
    print(f'{"Would free" if dry_run else "Freed"} {fetch._gb(total)}')
    return total
