"""Fingerprint the filesystem dependencies exposed by a compiled plan."""
from functools import lru_cache
import hashlib
import json
import os
from pathlib import Path
import re
import stat as filemode

from hicagent_config import Config

from .runners import reference_paths
from .schema import recorded_size, sha256_json


class InputChanged(ValueError):
    """A dependency changed while being read or disagrees with its registration."""


def _stat_key(stat):
    return (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns,
            stat.st_dev, stat.st_ino, stat.st_mode)


# Files at least this large keep their digest across processes (a plan of eight 2.4 GB .hic files otherwise
# hashed 19 GB on every compile, B2). Smaller files are cheaper to hash than to look up.
KEEP_DIGEST_BYTES = 1 << 20


def input_stats(files):
    """File versions for compilation checks that also use size or modification time."""
    versions = {}
    for name in files:
        try:
            stat = Path(name).stat()
        except FileNotFoundError:
            continue
        if filemode.S_ISREG(stat.st_mode):
            versions[name] = list(_stat_key(stat))
    return versions


def _kept(path, key):
    """Where a digest of this exact file version is kept: the user cache of this machine, keyed by the path and the
    full stat key, so a hit attests no less than the in-process cache (a replaced or rewritten file has a new key)."""
    name = hashlib.sha256(json.dumps([str(path.absolute()), *key]).encode()).hexdigest()
    return Config().cache / 'file-digests' / name[:2] / name


def _remembered(path, key):
    try:
        digest = _kept(path, key).read_text().strip()
    except OSError:
        return None
    return digest if re.fullmatch(r'[0-9a-f]{64}', digest) else None


def _remember(path, key, digest):
    target = _kept(path, key)
    try:
        target.parent.mkdir(parents=True, exist_ok=True)
        partial = target.with_name(f'{target.name}.{os.getpid()}.partial')
        partial.write_text(digest)
        partial.replace(target)
    except OSError:
        pass  # a read-only cache only costs the next process a rehash


@lru_cache(maxsize=8192)
def _digest(path, key):
    keep = key[0] >= KEEP_DIGEST_BYTES
    if keep and (digest := _remembered(path, key)):
        return digest
    with path.open('rb') as stream:
        if _stat_key(os.fstat(stream.fileno())) != key:
            raise InputChanged(f'File changed before hashing: {path}')
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if _stat_key(os.fstat(stream.fileno())) != key or _stat_key(path.stat()) != key:
            raise InputChanged(f'File changed while hashing: {path}')
    if keep:
        _remember(path, key, digest)
    return digest


def file_digest(path, stat):
    """Hash a regular file, sharing the same cache as the plan's freshness guard."""
    if not filemode.S_ISREG(stat.st_mode):
        raise OSError(f'Expected a regular file: {path}')
    return _digest(path, _stat_key(stat))


def _expected(record):
    digest = str(record.get('sha256', '')).removeprefix('sha256:')
    return digest if re.fullmatch(r'[0-9a-f]{64}', digest) else None


# D115: what a registered record attests. A registered sha256 stands for the file at its registered path while its size,
# mtime, ctime and inode all equal the record. st_dev is left out: one NFS file has a different st_dev on each host
# (git's core.checkStat=minimal idea). A replacement, a rewrite or a restored mtime changes the ctime or the inode.
REGISTERED_STAT = ('size', 'mtime_ns', 'ctime_ns', 'ino')
STAT_MATCH = 'stat match at registered path (size, mtime_ns, ctime_ns, ino)'
RECOMPUTED = 'sha256 recomputed'


def _registered_key(record):
    # Records without ctime_ns or ino (registered before D115) cannot attest to a replacement or a restored mtime.
    return (recorded_size(record), record.get('mtime_ns'),
            record.get('ctime_ns'), record.get('ino'))


def _attested_key(stat_key):
    size, mtime_ns, ctime_ns, _dev, ino, _mode = stat_key
    return (size, mtime_ns, ctime_ns, ino)


def stat_matches(record, stat_key):
    return None not in _registered_key(record) and _registered_key(record) == _attested_key(stat_key)


def attestation(path, record):
    """How the content of a registered file is attested now: STAT_MATCH or RECOMPUTED (hashed in this process, or a
    digest this machine kept by the full stat key)."""
    try:
        stat = Path(path).stat()
    except FileNotFoundError:
        return None
    return STAT_MATCH if record and _expected(record) and stat_matches(record, _stat_key(stat)) else RECOMPUTED


def content(path, *, record=None, exclude=None):
    """Read each stable file version once and stat it again at every guard."""
    path = Path(path)
    try:
        stat = path.stat()
    except FileNotFoundError:
        return {'missing': True}
    if filemode.S_ISDIR(stat.st_mode):
        return {str(child.relative_to(path)): content(child) for child in sorted(path.rglob('*'))
                if not {'.git', '__pycache__'} & set(child.parts)
                and not (exclude and exclude(child)) and child.is_file()}
    if not filemode.S_ISREG(stat.st_mode):
        raise OSError(f'Expected a regular file: {path}')
    key = _stat_key(stat)
    if record and (digest := _expected(record)) and stat_matches(record, key):
        return {'sha256': digest}
    return {'sha256': file_digest(path, stat)}


def _path(value, base):
    path = Path(value.split('::', 1)[0]).expanduser()
    return base / path


def _file_values(value, base):
    """Explicit path records and existing paths passed as compiled step parameters."""
    if isinstance(value, dict):
        for key, item in value.items():
            if key in ('path', 'uri') and isinstance(item, str) and item and '://' not in item:
                yield _path(item, base)
            else:
                yield from _file_values(item, base)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _file_values(item, base)
    elif isinstance(value, str) and value and len(value) < 4096 and '\n' not in value and '://' not in value:
        path = _path(value, base)
        try:
            is_file = path != base and path.is_file()
        except OSError:      # a free-text value longer than a file name allows (255) is words, not a path
            return
        if is_file or (path != base and path.is_absolute() and '::' in value):
            yield path


def _records(value, base):
    """Structured records only. Registry labels and other strings are metadata."""
    if isinstance(value, dict):
        if isinstance(value.get('path'), str):
            yield _path(value['path'], base), value
        for item in value.values():
            yield from _records(item, base)
    elif isinstance(value, (list, tuple)):
        for item in value:
            yield from _records(item, base)


def _object_reads(identity, store, live_store, facts, registry_records, paths, object_files, base):
    obj = identity['content']
    external = obj.get('external')
    if external:
        records = (list(external['files'].values()) if external.get('files')
                   else [{**external, 'sha256': obj['hash']}])
        for path, record in _records(records, base):
            paths[path] = registry_records.get(path, record)
    elif obj.get('files'):
        oid = identity['object_id']
        relative = Path('objects') / oid
        live = live_store.root.absolute() / relative
        # A registered annotation can move from the preview to the live store between
        # explain and dispatch. Fingerprint the bytes under the same logical path.
        owner = store.root.absolute() if store.resolve(oid).path.absolute().is_relative_to(
            store.root.absolute() / relative) else live_store.root.absolute()
        object_files[str(live / 'data')] = _reading(f'reading object {oid}', content, owner / relative / 'data')
    for path, record in _records(identity.get('provenance', {}).get('source_files', []), base):
        paths[path] = registry_records.get(path, record)
    for path, record in _records(facts, base):
        paths[path] = registry_records.get(path, record)


def provided_object_ids(provide):
    """The object ids a call's `provide` names: a string, a list of them, or an earlier-object reference ({'object': id}).
    Any other value (a dict a caller wrote for a slot, {'external_set': name}; a number) names no object here: the compile
    reports it, and this read must not fail on it (R2 Q14 r1: `TypeError: unhashable type: 'dict'` from a set of dicts)."""
    found = {}
    for value in (provide or {}).values():
        for item in value if isinstance(value, (list, tuple, set)) else [value]:
            if isinstance(item, dict) and isinstance(item.get('object'), str):
                item = item['object']
            if isinstance(item, str):
                found[item] = None
    return list(found)


def _reading(what, action, *args, **kwargs):
    """action(*args, **kwargs); an OSError that carries no text (a bare OSError() reached the caller as an empty message)
    says what was being read."""
    try:
        return action(*args, **kwargs)
    except OSError as exc:
        if str(exc).strip():
            raise
        raise type(exc)(f'{what}: {type(exc).__name__} with no message') from exc


def compiled_inputs(plan, dataset, library, store, live_store, provide, *, imported=()):
    """Read selected input identities while the disposable compiler store is still live."""
    from .compiler import input_refs

    base = Path.cwd()
    by_slot = plan.get('inputs', {})
    provided = set(provided_object_ids(provide))
    declared = {item['object_id'] for item in imported}
    identities = {oid: _reading(f'reading object {oid}', store.get, oid) for oid in
                  provided | declared | {oid for ids in by_slot.values() for oid in ids}}
    paths, object_files, assemblies = {}, {}, set()
    derived_reference = False
    # Initial objects may be selected by several steps with different visible facts.
    read_facts = {oid: set() for oid in identities}
    file_records = {}
    for step in plan.get('steps', []):
        for slot, binding in step['in'].items():
            reads = step['spec'].get('reads_facts', {}).get(slot, ())
            for ref in input_refs(binding):
                if ref not in by_slot and ('operator' not in step or 'reference' in reads):
                    derived_reference = True
                for oid in by_slot.get(ref, ()):
                    fields = reads if 'operator' in step else identities[oid]['facts']
                    read_facts[oid].update(fields)
        for records in step.get('reference_files', {}).values():
            for record in records:
                paths[Path(record['path'])] = record
        for path in _file_values(step['params'], base):
            paths.setdefault(path, {})
        declarations = [step['params'][name] for name in step.get('file_parameters', [])]
        declarations.extend(step.get('input_file_records', {}).values())
        file_records.update(_records(declarations, base))
    for oid, identity in identities.items():
        facts = identity.get('facts', {})
        sample = facts.get('sample', {}).get('value')
        records = dict(_records(dataset.samples.get(sample, {}), base)) if isinstance(sample, str) else {}
        if derived_reference or 'reference' in read_facts[oid]:
            if assembly := (facts.get('reference', {}).get('value') or {}).get('assembly'):
                assemblies.add(assembly)
        fields = facts if oid in provided else {key: facts[key] for key in read_facts[oid] if key in facts}
        _object_reads(identity, store, live_store, fields, records, paths, object_files, base)
    paths.update(file_records)
    selected = {name: library.references[name] for name in assemblies if name in library.references}
    for path in reference_paths(selected):
        paths.setdefault(base / path, {})

    # Save complete attestations only. Incomplete records still verify the
    # actual digest at capture, but cannot shortcut later stat checks.
    files = {}
    registered = {}
    attested = {}
    for path, record in sorted(paths.items()):
        result = _reading(f'reading {path}', content, path, record=record)
        if (expected := _expected(record)) and result != {'sha256': expected}:
            raise InputChanged(f'File does not match its registered SHA-256: {path}')
        files[str(path)] = result
        if expected:
            attested[str(path)] = attestation(path, record)
        if expected and None not in _registered_key(record):
            registered[str(path)] = {**dict(zip(REGISTERED_STAT, _registered_key(record))), 'sha256': expected}
    return {'inputs': sha256_json(identities),
            'files': files, 'registered': registered, 'attested': attested,
            **({'object_files': object_files} if object_files else {})}
