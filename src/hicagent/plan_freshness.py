"""Fingerprint the filesystem dependencies exposed by a compiled plan."""
from functools import lru_cache
import hashlib
import os
from pathlib import Path
import re
import stat as filemode

from .compiler import input_refs
from .runners import reference_paths
from .schema import sha256_json


class InputChanged(ValueError):
    """A dependency changed while being read or disagrees with its registration."""


def _stat_key(stat):
    return (stat.st_size, stat.st_mtime_ns, stat.st_ctime_ns,
            stat.st_dev, stat.st_ino, stat.st_mode)


@lru_cache(maxsize=8192)
def _digest(path, key):
    with path.open('rb') as stream:
        if _stat_key(os.fstat(stream.fileno())) != key:
            raise InputChanged(f'File changed before hashing: {path}')
        digest = hashlib.file_digest(stream, 'sha256').hexdigest()
        if _stat_key(os.fstat(stream.fileno())) != key or _stat_key(path.stat()) != key:
            raise InputChanged(f'File changed while hashing: {path}')
    return digest


def _expected(record):
    digest = str(record.get('sha256', '')).removeprefix('sha256:')
    return digest if re.fullmatch(r'[0-9a-f]{64}', digest) else None


def _registered_key(record):
    # Legacy size/mtime records cannot attest to a replacement or a restored mtime.
    return (record.get('size', record.get('size_bytes')), record.get('mtime_ns'),
            record.get('ctime_ns'), record.get('dev'), record.get('ino'))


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
    if record and (digest := _expected(record)) and _registered_key(record) == key[:5]:
        return {'sha256': digest}
    return {'sha256': _digest(path, key)}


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
        if path != base and (path.is_file() or (path.is_absolute() and '::' in value)):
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


def _object_reads(identity, live_store, facts, registry_records, paths, base):
    obj = identity['content']
    external = obj.get('external')
    if external:
        records = (list(external['files'].values()) if external.get('files')
                   else [{**external, 'sha256': obj['hash']}])
        for path, record in _records(records, base):
            paths[path] = registry_records.get(path, record)
    else:
        oid = identity['object_id']
        # Preview-created imports are reconstructed from the source records below.
        try:
            live_store.get(oid)
        except FileNotFoundError:
            pass
        else:
            # The object directory includes any companion files used via the primary path.
            paths.setdefault(live_store.root.absolute() / 'objects' / oid, {})
    for path, record in _records(identity.get('provenance', {}).get('source_files', []), base):
        paths[path] = registry_records.get(path, record)
    for path, record in _records(facts, base):
        paths[path] = registry_records.get(path, record)


def compiled_inputs(plan, dataset, library, store, live_store, provide, *, imported=()):
    """Read selected input identities while the disposable compiler store is still live."""
    base = Path.cwd()
    by_slot = plan.get('inputs', {})
    provided = {oid for ids in (provide or {}).values()
                for oid in ([ids] if isinstance(ids, str) else ids)}
    declared = {item['object_id'] for item in imported}
    identities = {oid: store.get(oid) for oid in
                  provided | declared | {oid for ids in by_slot.values() for oid in ids}}
    paths, assemblies = {}, set()
    derived_reference = False
    # Initial objects may be selected by several steps with different visible facts.
    read_facts = {oid: set() for oid in identities}
    for step in plan.get('steps', []):
        for slot, binding in step['in'].items():
            reads = step['spec'].get('reads_facts', {}).get(slot, ())
            for ref in input_refs(binding):
                if ref not in by_slot and ('operator' not in step or 'reference' in reads):
                    derived_reference = True
                for oid in by_slot.get(ref, ()):
                    fields = reads if 'operator' in step else identities[oid]['facts']
                    read_facts[oid].update(fields)
        for path in _file_values(step['params'], base):
            paths.setdefault(path, {})
    for oid, identity in identities.items():
        facts = identity.get('facts', {})
        sample = facts.get('sample', {}).get('value')
        records = dict(_records(dataset.samples.get(sample, {}), base)) if isinstance(sample, str) else {}
        if derived_reference or 'reference' in read_facts[oid]:
            if assembly := (facts.get('reference', {}).get('value') or {}).get('assembly'):
                assemblies.add(assembly)
        fields = facts if oid in provided else {key: facts[key] for key in read_facts[oid] if key in facts}
        _object_reads(identity, live_store, fields, records, paths, base)
    selected = {name: library.references[name] for name in assemblies if name in library.references}
    for path in reference_paths(selected):
        paths.setdefault(base / path, {})

    # Save complete attestations only. Incomplete records still verify the
    # actual digest at capture, but cannot shortcut later stat checks.
    files = {}
    registered = {}
    for path, record in sorted(paths.items()):
        result = content(path, record=record)
        if (expected := _expected(record)) and result != {'sha256': expected}:
            raise InputChanged(f'File does not match its registered SHA-256: {path}')
        files[str(path)] = result
        if expected and None not in _registered_key(record):
            registered[str(path)] = {**dict(zip(('size', 'mtime_ns', 'ctime_ns', 'dev', 'ino'),
                                                _registered_key(record))), 'sha256': expected}
    return {'inputs': sha256_json(identities),
            'files': files, 'registered': registered}
