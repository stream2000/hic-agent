"""Finished step outputs kept by content for other workspaces (`step_store` / HICAGENT_STEP_STORE; unset = off).

Inside one workspace a step is reused by its reuse key (compiler.reuse_key: operator and version, execution identity,
input content, read facts, parameters, reference content). A new workspace starts empty, so a rerun of the same plan
there would compute every step again. With a step store configured, a registered operator's finished job is also kept
here, and a job in another workspace whose key matches copies the files instead of running:
- key: the reuse key plus the sample labels of the job's inputs (an output inherits them; the same bytes registered
  under other labels must not carry these labels across). Any change to code, image, input bytes, parameters or
  reference content gives another key, so nothing is ever invalidated by hand; old entries are only pruned by age.
- entry: <root>/<k[:2]>/<k>/{entry.json, data/}: the job's staging tree, its output file paths, the operator's facts
  and stats and the producing environment. Written aside and renamed, never changed; a reader checks every hash.
- a hit is handed to the executor as the job's result (executor._restore_stored), so the object is hashed, registered
  and given this workspace's inherited facts exactly as for a job that ran; its object ids are the same.
Not stored: caller script steps (their code is the caller's), and `.hic` conversions (conversion.py keeps those by a
key without the dataset). Keep it off for evaluation runs and for the second run of a reproducibility pair: those must
compute what they deliver.
"""
from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

from .schema import sha256_file, sha256_json

# What an output inherits from its inputs besides content (executor._prepare: sample facts of the parent), plus what a
# dataset says of a map's origin. Two registrations of the same bytes can differ here.
LABELS = ('sample', 'condition', 'replicate', 'condition_annotated', 'paired_control', 'map_kind', 'merged_from')


class ContentStore:
    """<root>/<key[:2]>/<key>/{entry.json, data/}: written aside and renamed, never changed; a reader checks every hash."""

    def __init__(self, root):
        self.root = Path(root)

    def entry(self, key):
        digest = key.split(":")[-1]
        return self.root / digest[:2] / digest

    def has(self, key):
        """Whether an entry is kept under `key`, without reading or hashing its files (a plan's prediction; find checks
        every hash when the job runs, so a changed file is still a miss then)."""
        return (self.entry(key) / "entry.json").is_file()

    def find(self, key):
        """(record, {relative path: stored file}) or None. A missing or changed file is a miss."""
        entry = self.entry(key)
        path = entry / "entry.json"
        if not path.is_file():
            return None
        record = json.loads(path.read_text())
        files = {rel: entry / "data" / rel for rel in record["hashes"]}
        if any(not p.is_file() or sha256_file(p) != record["hashes"][rel] for rel, p in files.items()):
            return None
        try:
            path.touch()   # pruning goes by age since the last use
        except OSError:
            pass
        return record, files

    def put(self, key, data_dir, record):
        """Keep the files under `data_dir` with `record` under `key`; an existing entry holds the same bytes."""
        entry = self.entry(key)
        if (entry / "entry.json").is_file():
            return entry
        entry.parent.mkdir(parents=True, exist_ok=True)
        aside = entry.with_name(entry.name + ".tmp-" + uuid.uuid4().hex[:8])
        try:
            hashes = {}
            for path in sorted(p for p in Path(data_dir).rglob("*") if p.is_file()):
                rel = path.relative_to(data_dir).as_posix()
                (aside / "data" / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(path, aside / "data" / rel)
                hashes[rel] = sha256_file(aside / "data" / rel)
            (aside / "entry.json").write_text(json.dumps(dict(record, hashes=hashes), sort_keys=True, indent=1, default=str))
            try:
                aside.rename(entry)
            except OSError:
                if not (entry / "entry.json").is_file():   # another workspace stored the same key first: same bytes
                    raise
        finally:
            shutil.rmtree(aside, ignore_errors=True)
        return entry


def store_root(config):
    return config.path("step_store")


def storable(step, conversion_operator):
    """Registered operators only: not a caller's script, not a .hic conversion (conversion.py stores those)."""
    return "operator" in step and step["operator"] != conversion_operator


def store_key(store, reuse_key, bound):
    """The reuse key plus the labels each input object carries (in slot order, as bound)."""
    labels = {slot: [{name: store.get(oid)["facts"].get(name, {}).get("value") for name in LABELS} for oid in ids]
              for slot, ids in sorted(bound.items())}
    return sha256_json({"reuse_key": reuse_key, "labels": labels})


def record_of(output, staging, environment):
    """What a finished job's entry keeps, or None when an output file lies outside its staging tree."""
    files = {}
    for name, path in output.files.items():
        path = Path(path)
        if not path.is_relative_to(staging):
            return None
        files[name] = path.relative_to(staging).as_posix()
    return {"files": files, "facts": output.facts, "stats": output.stats, "environment": environment}
