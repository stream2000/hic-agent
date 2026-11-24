"""Execute a compiled, flat query and publish immutable objects."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait, FIRST_COMPLETED
from contextlib import ExitStack
import hashlib
import inspect
import json
import logging
import os
from pathlib import Path
import re
import shutil
import tempfile
import threading
import time
from typing import NamedTuple

from hicagent import conversion, readers, reference_gc, step_store
from hicagent import memory as job_memory
from hicagent.library.load import operator_of
from hicagent.failure import call_without, describe, failure_banner, measures_hit
from hicagent.runners import (configured_memory_limit, environment, initial_paths, job_paths, make_runner,
                              verify_compiled_environment)
from hicagent.schema.file_facts import file_record, is_file_fact
from hicagent.step import StepSpec, _load_run, error_text, now as _now
from hicagent_config import Config


class _JobAllocation(NamedTuple):
    run_id: str
    memory_gb: float
    cores: int


# The workspace and reuse key identify one admitted job, including while its result is being registered.
_jobs_changed = threading.Condition()
_running_jobs: dict[tuple[Path, str], _JobAllocation] = {}
_job_releases = 0
log = logging.getLogger(__name__)


class _StepError(RuntimeError):
    """A worker error whose text already includes its location."""
    def __init__(self, text, fault=None, input_file=False):
        super().__init__(text)
        self.fault = fault
        self.input_file = input_file


def caller_view(step, items=None):
    """What a failed step means to the caller: the item it computes (compile's items: its result_key, else the
    delivered measure of its include, else its id) and the query parameters its values came from, by the name the
    caller gives them."""
    params = step.get("params") or {}
    given = sorted({origin[1:] for origin in (step.get("param_refs") or {}).values()
                    if isinstance(origin, str) and origin.startswith("$")})
    return {"item": (items or {}).get(step["id"]) or params.get("result_key") or step["id"], "params": given}


class _Unavailable(RuntimeError):
    skipped_chroms = None
    """A job raised an exception marked data_unavailable: a limit of the data, not a fault (its text is the reason)."""


def _error(exc):
    return exc.args[0] if isinstance(exc, _StepError) else error_text(exc)


def _hash(value):
    encoded = json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return "sha256:" + hashlib.sha256(encoded.encode()).hexdigest()


def _file_hash(path):
    with path.open("rb") as handle:
        return "sha256:" + hashlib.file_digest(handle, "sha256").hexdigest()


def _write(path, value):
    path.parent.mkdir(parents=True, exist_ok=True)
    pending = path.with_suffix(path.suffix + ".tmp")
    pending.write_text(json.dumps(value, ensure_ascii=False, indent=2) + "\n")
    pending.replace(path)


def check_key(name, objects, requirement=None):
    """Compiler and executor use this same key, including static results. A quality requirement's id is part of it (two
    requirements over the same objects are two rows)."""
    return _hash({"check": name, **({"requirement": requirement} if requirement else {}),
                  "objects": {s: sorted(ids) for s, ids in objects.items()}})


def _run_check(library, name, objects, params, store):
    from hicagent.checks import run_check
    return run_check(library, name, objects, params, store)


def _compute_seconds(intervals):
    end, total = 0.0, 0.0
    for start, stop in sorted(intervals):
        total += max(0.0, stop - max(start, end))
        end = max(end, stop)
    return total


_OBJECT_ID = re.compile(r"[a-z][a-z0-9]*-[0-9a-f]{12}")


def same_data_ids(store, inputs):
    """The inputs of a step with every object id in their facts that names the data of another input spelled as that input.
    An id carries the reuse key of the step that made the object, so a step recomputed under a new version can make an object
    of identical content under a new id while a table reused by content (an expected table, a call set, a draw's sampling)
    keeps naming the old one. An operator that looks a table up by the matrix's id, or compares a fact with it, then finds
    nothing. The same rule as FactView.same_object (equal content hash), applied where the operator receives its facts; the
    reuse key reads the stored facts and does not move. An id that is itself one of the inputs, is not in the store or names
    data that two inputs hold is left as it is."""
    from dataclasses import replace
    held = {}
    for objects in inputs.values():
        for obj in objects:
            try:
                held.setdefault(store.get(obj.object_id)["content"]["hash"], set()).add(obj.object_id)
            except Exception:       # not readable: nothing to match it with
                continue
    bound = {obj.object_id for objects in inputs.values() for obj in objects}
    single = {digest: next(iter(ids)) for digest, ids in held.items() if len(ids) == 1}
    seen = {}

    def spelled(oid):
        if oid in bound:
            return oid
        if oid not in seen:
            try:
                seen[oid] = single.get(store.get(oid)["content"]["hash"], oid)
            except Exception:
                seen[oid] = oid
        return seen[oid]

    def walk(value):
        if isinstance(value, str):
            return spelled(value) if _OBJECT_ID.fullmatch(value) else value
        if isinstance(value, dict):
            return {k: walk(v) for k, v in value.items()}
        if isinstance(value, list):
            return [walk(v) for v in value]
        return value
    if not single:
        return inputs
    return {slot: [replace(obj, facts=walk(dict(obj.facts))) for obj in objects] for slot, objects in inputs.items()}


def _inputs(library, store, step, bound):
    from hicagent.schema import StepInput
    reads = step["spec"].get("reads_facts", {})
    inputs, references = {}, {}
    file_records = {}
    for name in step.get("file_parameters", []):
        file_record(step["params"][name])
    for slot, ids in bound.items():
        inputs[slot] = []
        for oid in ids:
            obj = store.resolve(oid)
            # Named measures see the same facts that identify their computation.
            facts = (dict(obj.facts) if "script" in step and not step.get("defines") and not reads else
                     {name: obj.facts[name] for name in reads.get(slot, []) if name in obj.facts})
            # a fact that names a file is verified again at dispatch: a file changed since the plan is refused
            for fact in [f for f in reads.get(slot, ()) if f in facts and is_file_fact(f, facts[f])]:
                planned = step.get("input_file_records", {}).get(oid, {})
                record = file_record(planned.get(fact, facts[fact]))
                facts[fact] = record
                file_records.setdefault(oid, {})[fact] = record
            if "content_hash" in reads.get(slot, []):
                # the content hash of the object itself (a converted .hic records it as converted_from.sha256)
                facts["content_hash"] = store.get(oid)["content"]["hash"]
            if "external_set" in reads.get(slot, []):
                # the name the object was declared or registered under (importing: provenance.external_set); an
                # operator that names its inputs can fall back to it when their own facts do not tell them apart
                facts["external_set"] = store.get(oid).get("provenance", {}).get("external_set")
            if "quality" in reads.get(slot, []):
                # what the step's quality requirements say of this object's units (hicagent.quality.object_record; the key hashes the same)
                from hicagent.quality import object_record
                facts["quality"] = object_record(library, store, oid, step["params"].get("requirements") or [])
            if "computation" in reads.get(slot, []):
                provenance = store.get(oid).get("provenance", {})
                if provenance.get("operator"):
                    facts["computation"] = {key: provenance[key] for key in ("operator", "params", "inputs")}
                    producer = library.operators.get(provenance["operator"])
                    facts["computation"]["current"] = (producer is not None and
                        provenance.get("operator_version") == producer.for_params(provenance.get("params")).version)
            inputs[slot].append(StepInput(oid, obj.type, obj.path, obj.internal, facts))
            assembly = facts.get("reference", {}).get("assembly")
            if assembly in library.references:
                references[assembly] = library.references[assembly]
            if files := step.get("reference_files", {}).get(assembly):
                references[assembly] = {**references.get(assembly, {}), "registered_files": files}
    from hicagent.compiler import reuse_key_parts
    key_step = {**step, "input_file_records": file_records} if file_records else step
    key, parts = reuse_key_parts(library, store, key_step, bound)
    return same_data_ids(store, inputs), references, key, parts


def job_params(library, store, step, bound):
    """The step's params as this job's inputs spell the chromosomes. The compile spells chroms, exclude_chroms, the
    other <x>_chroms and a region's chromosome once per step (as its first input matrix does) and checks each matrix by
    chromnames.key, so a panel whose maps spell chr1 and 1 compiles with either list; here each job gets the names its
    own inputs carry (their reference fact). A job whose inputs spell them differently keeps the step's names."""
    from hicagent import chromnames, contract
    from hicagent.compiler import REGION_FORMS, region_parts
    axes, lengths = contract.job_axes(store, bound, library.references)
    params = step["params"]
    out = dict(params)
    if cw := step.get("converted_weights"):
        wparam = step.get("converted_weight_param", "weight")
        for ids in bound.values():
            for oid in ids:
                try:
                    identity = store.get(oid)
                except (KeyError, FileNotFoundError):
                    continue
                src = ((identity.get("facts") or {}).get("converted_from") or {}).get("value") or {}
                col = cw.get(oid) or cw.get(src.get("object_id"))
                if col:
                    out[wparam] = col
                    break
            else:
                continue
            break
    if not axes:
        return out if out != params else params

    source_lengths = lengths | step.get("mitochondrial_lengths", {})

    def respelled(names):
        out_names = {tuple(chromnames.spell(names, axis, source_lengths)) for axis in axes}
        return list(out_names.pop()) if len(out_names) == 1 else names

    declared = step["spec"].get("params", {})
    for name, value in params.items():
        kind = (declared.get(name) or {}).get("type")
        if name.endswith("chroms") and isinstance(value, list) and value and all(isinstance(c, str) for c in value):
            out[name] = respelled(value)
        elif isinstance(kind, str) and kind in REGION_FORMS and (parts := region_parts(value, kind)):
            text = value.strip()
            out[name] = respelled([parts[0]])[0] + text[len(parts[0]):]
    return out if out != params else params


def _check_label(checks):
    if not checks:
        return "none_recorded"
    if any(row.get("accepted") for row in checks):
        return "some_accepted"
    if any(row.get("withheld_detail") for row in checks):
        return "some_withheld"   # the step left some units' results out (checks.withheld_lines)
    if any(row["result"] == "unchecked" or row.get("unchecked_units", 0) for row in checks):
        return "some_unchecked"
    return "all_passed"


def _origin(query, identities, script):
    origin = ("no_query" if query is None else
              "reviewed_query" if query["status"] == "reviewed" else
              "shipped_query" if query["status"] == "shipped" else
              "ran_query" if query["status"] == "ran" else "candidate_query")
    ranks = {"no_query": 0, "candidate_query": 1, "ran_query": 2, "shipped_query": 3, "reviewed_query": 4, "dataset": 5}
    origins = [origin] + [obj["label"]["origin"] for obj in identities]
    if script:
        origins.append("candidate_query")
    return min(origins, key=ranks.__getitem__)


def _prepare(library, store, step, bound, each, context, output, key, receipt, receipt_step):
    """Materialize and hash each source bundle once; leave publication to Store."""
    metrics = receipt_step["materialization"]
    identities = {oid: store.get(oid) for ids in bound.values() for oid in ids}
    parent = identities.get(each) if each else (
        next(iter(identities.values())) if len(identities) == 1 else None)
    prepared, bundles, links = [], {}, []

    for index, (name, spec) in enumerate(step["spec"]["outputs"].items()):
        primary = Path(output.files[name])
        directory = (context.staging if len(output.files) == 1 or
                     primary.is_relative_to(context.staging / 'result') else primary.parent)
        main = primary.relative_to(directory).as_posix()
        source = directory.resolve()
        bundle = bundles.get(source)
        # Each object keeps the complete bundle: link the staged source (immutable once the
        # operator returned) into every output's own tree below, all at once.
        published = directory
        if len(output.files) > 1:
            published = context.staging.with_name(context.staging.name + f"-output-{index}")
            links.append((directory, published))
        if bundle is None:
            hashes, digests = {}, {}
            for path in sorted(p for p in directory.rglob("*") if p.is_file()):
                relative = path.relative_to(directory).as_posix()
                hashes[relative] = _file_hash(path)
                metrics["hashed_bytes"] += path.stat().st_size
                # A file whose format has a content digest (a cooler or mcool: every dataset and attribute, not the write
                # times the writers stamp) is identified by it, so a run that writes the same content gives the same
                # object id. The record keeps the byte hash too: the files' integrity check and the delivery compare bytes.
                if canonical := readers.content_digest(path):
                    digests[relative] = canonical
            content_hash = _hash(sorted((name, digests.get(name, each)) for name, each in hashes.items()))
            bundle = bundles[source] = hashes, content_hash, digests
        else:
            hashes, content_hash, digests = bundle
        facts = {}
        if parent:
            # a per-sample output (a downsampled, rebalanced map) keeps what the dataset said of its sample: with
            # condition_annotated (no condition named) and paired_control dropped, the equal-depth branch read each
            # sample as its own condition and lost the registered pairing
            for fact in ("sample", "condition", "replicate", "condition_annotated", "paired_control"):
                if fact in parent["facts"]:
                    facts[fact] = parent["facts"][fact]
        ancestor = parent or next(iter(identities.values()), None)
        if ancestor:
            for fact in ("reference", "binning"):
                if spec.get("identity", {}).get(fact) == "inherit" and fact in ancestor["facts"]:
                    value = ancestor["facts"][fact]["value"]
                    if fact == "binning":
                        value = {"bin_size": value["bin_size"]}
                    facts[fact] = {"value": value, "source": "engine"}
        if "script" in step:
            facts.update({k: {"value": v, "source": "declared"}
                          for k, v in (spec.get("identity") or {}).items() if v != "inherit"})
        facts.update({k: {"value": v, "source": "engine"}
                      for k, v in output.facts.get(name, {}).items()})
        columns = library.types[spec['type']].get('coordinate_columns')
        if columns:
            import pandas as pd
            from hicagent.schema import sha256_bytes
            coords = pd.read_parquet(primary, columns=columns)
            chrom, start, end = columns
            reference = facts.get('reference', {}).get('value')
            lengths = dict(reference.get('chroms', [])) if reference and reference.get('lengths') != 'lower_bound' else {}
            if lengths:
                for c, group in coords.groupby(chrom, observed=True):
                    if c in lengths and int(group[end].max()) > lengths[c]:
                        raise ValueError(f'{name}: measured endpoint exceeds inherited {c} length')
            if 'binning' in facts:
                size = facts['binning']['value']['bin_size']
                nonterminal = coords[end] != coords[chrom].map(lengths)
                widths = (coords[end] - coords[start])[nonterminal]
                if len(widths) and not widths.eq(size).all():
                    unknown_end = coords[chrom].map(lengths).isna() & coords[end].eq(
                        coords.groupby(chrom, observed=True)[end].transform('max'))
                    wrong = nonterminal & (coords[end] - coords[start]).ne(size)
                    if (unknown_end & (coords[end] - coords[start]).lt(size))[wrong].all():
                        chroms = ", ".join(map(str, coords.loc[wrong, chrom].unique()))
                        raise ValueError(f"{name}: short terminal bins at bin_size={size} on {chroms}; "
                                         "supply chromosome lengths in reference.chroms to verify those endpoints")
                    raise ValueError(f'{name}: measured bin widths disagree with inherited bin_size={size}: an '
                                     'output inherits binning only when each row is one bin; for rows that span '
                                     'several bins (domains, segments) declare identity: {reference: inherit}')
                digest = sha256_bytes(pd.util.hash_pandas_object(coords, index=False).values.tobytes())
                facts['binning'] = {'value': {'bin_size': size, 'digest': digest}, 'source': 'data'}
        stable = {"reuse_key": key, "output": name}
        digest = _hash({"type": spec["type"], "content": content_hash, "provenance": stable})
        oid = library.types[spec["type"]]["prefix"] + "-" + digest.split(":")[1][:12]
        provenance = {"kind": "query" if receipt["query"] else "call",
                      "step": step["id"], "operator": step.get("operator", step.get("script")),
                      "operator_version": step["version"], "run": receipt["run_id"],
                      "inputs": bound, "params": step["params"], "reuse_key": key,
                      "library": library.version, "output": name, "stats": output.stats}
        if "environment" in receipt_step:
            provenance["environment"] = receipt_step["environment"]
            provenance["worker_host"] = receipt_step.get("host")
        if receipt["query"]:
            provenance.update(query=receipt["query"]["name"],
                              query_version=receipt["query"].get("version"))
        identity = {"format": 1, "object_id": oid, "type": spec["type"],
                    "content": {"hash": content_hash, "files": [
                        {"path": "data/" + p, "hash": hashes[p], **({"content": digests[p]} if p in digests else {})}
                        for p in [main, *[p for p in hashes if p != main]]]},
                    "facts": facts,
                    "unknown": {k: "not available" for k in
                                ("sample", "condition", "replicate", "reference", "binning")
                                if k not in facts},
                    "provenance": provenance,
                    "label": {"origin": _origin(receipt["query"], identities.values(),
                                                "script" in step or step["spec"].get("candidate", False)),
                              "checks": _check_label(receipt["checks"])}}
        prepared.append((identity, published))
    if links:
        # Each link tree is a few dozen NFS metadata round trips; one at a time they cost
        # 7 s for a 39-output deliver step (Nora replay), concurrently under 1 s.
        with ThreadPoolExecutor(min(16, len(links))) as pool:
            list(pool.map(lambda pair: shutil.copytree(*pair, copy_function=os.link), links))
    return prepared


def _restore_conversion(found, directory, job, run_id):
    """A conversion another workspace stored: its files copied into this job's staging directory and handed to the
    engine as the step's output, so the object is registered, hashed and linked to this workspace's .hic matrix as for
    a step that ran. Returns the result tuple `finish` takes."""
    from hicagent.schema import StepContext, StepOutput
    main, facts, stats, files = found
    for rel, path in files.items():
        (directory / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, directory / rel)
    job["context"] = StepContext(directory, directory, 1, job["references"], run_id, None)
    job["restored"] = True
    job["row"]["conversion_store"] = job["conversion_key"]
    now = time.monotonic()
    return StepOutput(files={"matrix": directory / main}, facts={"matrix": facts}, stats=stats), None, now, now, {}


def _restore_stored(found, directory, job, run_id):
    """A job another workspace finished (step_store): its staging tree copied into this job's staging directory and
    handed to the engine as the job's result, so its objects are hashed, registered and given this workspace's
    inherited facts as for a job that ran. Returns the result tuple `finish` takes."""
    from hicagent.schema import StepContext, StepOutput
    record, files = found
    for rel, path in files.items():
        (directory / rel).parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, directory / rel)
    job["context"] = StepContext(directory, directory, 1, job["references"], run_id, None)
    job["restored"] = True
    job["row"]["step_store"] = job["store_key"]
    now = time.monotonic()
    output = StepOutput(files={name: directory / rel for name, rel in record["files"].items()},
                        facts=record["facts"], stats=record["stats"])
    return output, None, now, now, dict(record["environment"])


class _StagedStore:
    """Expose completed outputs to after-checks before immutable publication."""
    def __init__(self, store, prepared):
        self.store = store
        self.pending = {identity["object_id"]: (identity, directory) for identity, directory in prepared}

    def get(self, oid):
        return self.pending[oid][0] if oid in self.pending else self.store.get(oid)

    def resolve(self, oid):
        from hicagent.schema import StepInput
        if oid not in self.pending:
            return self.store.resolve(oid)
        identity, directory = self.pending[oid]
        path = directory / Path(identity["content"]["files"][0]["path"]).relative_to("data")
        return StepInput(oid, identity["type"], path, None,
                         {k: v["value"] for k, v in identity["facts"].items()})


def _input_path_hint(missing, inputs):
    """Explain the observed mistake of treating an input file as a bundle root."""
    for slot, objects in inputs.items():
        for obj in objects:
            if missing.is_relative_to(obj.path.parent):
                relative = missing.relative_to(obj.path.parent)
                repeated = (relative.parts and obj.path.parent.parts[-len(relative.parts):] == relative.parts)
                return (f"inputs.{slot}: obj.path={obj.path} is the main file; read companion files in the same directory from obj.path.parent. "
                        + (f"The path appends {relative.as_posix()} twice; use obj.path.parent={obj.path.parent} directly. " if repeated else "")
                        + "Write output files to ctx.staging.")
    return "Write output files to ctx.staging."


def _about_input_file(exc, inputs):
    """Whether a step's failure is about a file it was given: the operator's exception is marked `input_file`, or the file
    it did not find is the path of one of its inputs."""
    if getattr(exc, "input_file", False):
        return True
    if isinstance(exc, FileNotFoundError) and exc.filename:
        return str(exc.filename) in {str(obj.path) for objects in inputs.values() for obj in objects}
    return False


def input_file_routes():
    """What a failure about an input file says after the reason: nobody supplies a new file, then the routes."""
    from hicagent.compiler import INPUT_FILE_ROUTES, NO_NEW_FILES
    return NO_NEW_FILES + "\n" + INPUT_FILE_ROUTES


def _inputs_seen(inputs, most=3, width=30):
    """What a caller's script received, for its failure page: per slot the objects' types and, where cheap to read,
    a map's bins columns (its balancing weights) or a table's columns (gap-fill 11-21: a script balancing with a column
    the converted map did not have failed with KeyError and the page did not say which columns there were)."""
    parts = []
    for slot, objects in inputs.items():
        for obj in list(objects)[:most]:
            columns = None
            try:
                if obj.type == 'matrix' and obj.facts.get('matrix_format', 'cooler') == 'cooler':
                    import cooler
                    columns = [c for c in cooler.Cooler(obj.uri).bins().columns if c not in ('chrom', 'start', 'end')]
                    what = 'bins columns (balancing weights)'
                elif obj.path.suffix == '.parquet':
                    import pyarrow.parquet as pq
                    columns, what = pq.read_schema(obj.path).names, 'columns'
            except Exception:
                columns = None
            sample = obj.facts.get('sample')
            label = f"inputs.{slot}: {obj.type}" + (f" ({sample})" if sample else '')
            if columns is not None:
                shown = ', '.join(map(str, columns[:width])) + (' …' if len(columns) > width else '')
                label += f", {what}: {shown or 'none'}"
            parts.append(label)
        if len(objects) > most:
            parts.append(f"inputs.{slot}: {len(objects) - most} more")
    return '; '.join(parts)


def _outputs(library, store, compiled, bindings, run_dir, receipt):
    from hicagent.result_rows import attach_rows, table_rows
    tables = []
    for name, spec in compiled["outputs"].items():
        rows = []
        for oid in bindings.get(spec["from"], []):
            identity = store.get(oid)
            if identity["type"] != spec["type"]:
                continue
            root = store.root / "objects" / oid
            paths = {Path(f["path"]).relative_to("data").as_posix(): str(root / f["path"])
                     for f in identity["content"]["files"]}
            if len(paths) > 6:
                manifest = run_dir / "outputs" / f"{name}-files.json"
                _write(manifest, paths)
                primary = Path(identity["content"]["files"][0]["path"]).relative_to("data").as_posix()
                paths = {key: paths[key] for key in (primary, "summary.json", "conclusions.tsv", "conclusions.json")
                         if key in paths} | {"manifest": str(manifest)}
            rows.append({"name": name, "object_id": oid, "paths": paths, "label": identity["label"]})
        if not rows:
            continue
        storage = library.types[spec["type"]]["storage"]
        tabular = any(kind in storage for kind in ('parquet', 'tsv', 'json'))
        if len(rows) == 1:
            if tabular:
                identity = store.get(rows[0]['object_id'])
                path = store.root / 'objects' / rows[0]['object_id'] / identity['content']['files'][0]['path']
                table = table_rows(path)
                if table is not None:
                    tables.append((rows[0], table, path))
            receipt["outputs"].extend(rows)
        else:
            manifest = run_dir / "outputs" / f"{name}.json"
            _write(manifest, rows)
            result = {"name": name, "count": len(rows), "manifest": str(manifest)}
            receipt["outputs"].append(result)
            if tabular:
                counts = []
                for row in rows:
                    identity = store.get(row['object_id'])
                    path = store.root / 'objects' / row['object_id'] / identity['content']['files'][0]['path']
                    table = table_rows(path)
                    if table is not None:
                        counts.append([row['object_id'], table[2], str(path)])
                if counts:
                    tables.append((result, (['object_id', 'rows', 'path'], counts, len(counts)), manifest))
    attach_rows(tables)


def memory_limit():
    """What this run's jobs may use together, in GB, and where it comes from: the smallest cgroup v2 memory.max on this
    process's path (a systemd unit's MemoryMax; also visible inside the apptainer sandbox), else the machine's MemTotal."""
    with open("/proc/meminfo") as handle:
        total = next(int(line.split()[1]) for line in handle if line.startswith("MemTotal:")) / 2 ** 20
    limit, source = total, "MemTotal"
    path = Path("/sys/fs/cgroup") / open("/proc/self/cgroup").read().strip().split("::", 1)[-1].lstrip("/")
    for directory in [path, *path.parents]:
        value = (directory / "memory.max").read_text().strip() if (directory / "memory.max").is_file() else "max"
        if value != "max" and int(value) / 2 ** 30 < limit:
            limit, source = int(value) / 2 ** 30, f"cgroup {directory}/memory.max"
        if directory == Path("/sys/fs/cgroup"):
            break
    return round(limit, 1), source


def execution_memory_limit(config):
    """(GB, source) the run's jobs may use together: the cgroup or machine limit where the jobs run on this host (image,
    host runner), else the plugin's runner_options.memory_limit_gb (None when it gives none)."""
    if config.get("runner", "image") in {"image", "host"}:
        return memory_limit()
    limit = configured_memory_limit(config.get("runner_options", {}))
    return limit, "runner_options.memory_limit_gb" if limit is not None else "runner budget unspecified"


def memory_admission():
    """Whether to use memory for admission and where the setting comes from."""
    setting = os.environ.get("HICAGENT_MEMORY_ADMISSION")
    return setting == "1", "default" if setting is None else "HICAGENT_MEMORY_ADMISSION"


def _own_rss_gb():
    """This process's resident size (the engine itself counts against the same limit as its jobs)."""
    try:
        with open("/proc/self/status") as handle:
            return next(int(line.split()[1]) for line in handle if line.startswith("VmRSS:")) / 2 ** 20
    except (OSError, StopIteration):
        return 0.0


def process_budget():
    return max(1, int(os.environ.get("HICAGENT_MAX_PROCS", max(1, (os.cpu_count() or 1) - 4))))


def declared_cores(step):
    """An integer cap, all cores, or the default fair share for the resolved step."""
    execution = step["spec"].get("execution", {})
    if step.get("execution", {}).get("accelerator") == "cuda":
        return 4
    if all(step["params"].get(key) == value for key, value in execution.get("when", {}).items()):
        return execution.get("cores")


def job_core_overrides(setting, nproc, steps):
    """Resolve explicit grants and admission needs by compiled step ID."""
    requested = {}
    for item in setting.split(","):
        selector, _, value = (part.strip() for part in item.partition("="))
        if (not all(selector.split(".")) or selector in requested
                or not value.isdecimal() or not 1 <= int(value) <= nproc):
            raise ValueError(f"HICAGENT_JOB_CORES expects unique step_id=N or operator[.method]=N entries "
                             f"with 1 <= N <= {nproc}: {item!r}")
        requested[selector] = int(value)

    resolved, needs = {}, {}
    for step in steps:
        name = step["id"]
        count = requested.get(name)
        if count is None and (operator := step.get("operator")):
            method = step.get("method_route") or step["params"].get("method")
            count = requested.get(f"{operator}.{method}", requested.get(operator)) if method else requested.get(operator)
        cap = declared_cores(step)
        if cap == "all":
            needs[name] = "all"
        elif count is not None:
            resolved[name] = needs[name] = min(count, cap) if isinstance(cap, int) else count
        elif isinstance(cap, int):
            needs[name] = min(cap, nproc)
        else:
            needs[name] = 1 if "script" in step else "elastic"
    return dict(requested=requested, resolved=resolved, needs=needs, source="HICAGENT_JOB_CORES")


def _declared_memory(library, step):
    """A fixed per-job peak the operator registers (peak_gb without a per-bin part), checked against the limit before
    any job starts; a declaration that scales with the inputs is evaluated per job (hicagent.memory)."""
    memory = job_memory.declaration(operator_of(library, step)) if "operator" in step else None
    return memory.get("peak_gb") if memory and not (job_memory.SCALING & memory.keys()) else None


def execute(library, store, compiled, receipt, accept=None, on_update=None, on_failure=None):
    """Run the compiler's ordered steps; persist after each job and check. `on_failure` is called once, the receipt written,
    when a job fails and the run is failed: the caller can answer at once while jobs already running finish."""
    from hicagent.schema import StepContext
    run_id = receipt["run_id"]
    store_root = store.root.resolve()
    run_dir = store.root.absolute() / "runs" / run_id
    bindings = dict(compiled["inputs"])
    intervals, details, done = [], [], set()
    accepted = set(accept or [])
    receipt.update(status="running", query=receipt.get("query", compiled["query"]),
                   how=compiled["how"], summary={}, outputs=[], checks=[], values=[], errors=[], needs=[],
                   hint="", saved_as=None, steps=[], expanded=compiled["steps"], unavailable=[], failed_steps=[],
                   started=receipt.get("started") or _now(), finished=None, compute_seconds=0.0,
                   progress={"steps_done": 0, "steps_total": len(compiled["steps"])})
    receipt["how"]["steps"] = dict(receipt["how"].get("steps", {}), reused=0)

    from hicagent.result_rows import METHOD_BUDGET, method_cards, method_summaries

    # Job, check and step events mark the receipt stale; it is written once
    # before the executor blocks on running work and when execution ends.
    # Writing it per event cost one full receipt dump per reused job (run 153415).
    dirty = False

    def persist():
        nonlocal dirty
        dirty = True

    def flush():
        nonlocal dirty
        if not dirty:
            return
        dirty = False
        cards = method_cards(compiled["steps"], receipt["steps"])
        _write(run_dir / "methods.json", cards)
        hint = 'full methods: describe(names=[operator name])'
        shown = []
        for line in method_summaries(compiled["steps"], receipt["steps"]):
            # Include JSON quoting, separators, and the lookup hint in the budget.
            size = len(json.dumps(shown + [line], ensure_ascii=False, separators=(',', ':'))) + len(shown) + len(hint)
            if size > METHOD_BUDGET:
                break
            shown.append(line)
        receipt["how"]["methods"] = shown
        receipt["how"]["methods_detail"] = {"path": str(run_dir / "methods.json"),
                                                "total": len(cards), "shown": len(shown),
                                                "truncated": len(shown) < len(cards),
                                                "hint": hint}
        if receipt["status"] != "running":
            _write(run_dir / "checks.json", details)
        receipt["compute_seconds"] = _compute_seconds(intervals)
        if on_update:
            on_update(receipt)
        else:
            store.write_receipt(receipt)

    def measures_of(steps):
        """The measures of the template that read any of these steps (a quality row names them for the card's line)."""
        from hicagent.failure import measures_hit
        return sorted({m for sid in steps for m in measures_hit(compiled, sid, None)})

    def note_step(key, step):
        """A row already run (or given by the compiler) also guards this step: said on the row, so every measure that reads
        either step finds the line."""
        for rows in (details, receipt["checks"]):
            for row in rows:
                quality = row.get("quality")
                if row["key"] == key and quality is not None and step["id"] not in quality.setdefault("steps", []):
                    quality["steps"].append(step["id"])
                    if "measures" in quality:
                        quality["measures"] = measures_of(quality["steps"])

    def record(row):
        row = dict(row)
        row["accepted"] = row["result"] == "mismatch" and row["check"] in accepted
        done.add(row["key"])
        details.append(row)
        public = {k: v for k, v in row.items() if k != "verdicts"}
        public["unchecked_units"] = sum(v["result"] == "unchecked" for v in row.get("verdicts", []))
        if row.get("quality"):
            steps = list(row["quality"].get("steps") or [])
            public["quality"] = dict(row["quality"], steps=steps, measures=measures_of(steps))
        from hicagent.checks import withheld_detail
        withheld = withheld_detail(row, getattr((getattr(library, "checks", None) or {}).get(row["check"]), "manifest", None) or {})
        if withheld:
            public["withheld_detail"] = withheld
        if row["accepted"]:
            # said on top of the answer (cards page, the reply without cards): which units, what was measured
            from hicagent.checks import accepted_detail
            loaded = (getattr(library, "checks", None) or {}).get(row["check"])
            public["accepted_detail"] = accepted_detail(row, getattr(loaded, "manifest", None) or {})
            if row["check"] in (receipt.get("default_accept") or {}):
                public["accepted_detail"]["default_from"] = receipt["default_accept"][row["check"]]
        public["detail"] = str(run_dir / "checks.json")
        receipt["checks"].append(public)
        if row["result"] == "mismatch" and not row["accepted"] and receipt["status"] != "failed":
            receipt.update(status="stopped", hint=row.get("hint", ""))
        persist()

    def checks(rows, objects, current_store=store, step=None):
        """Run the checks and return the keys of the rows that cover these objects (run now or earlier). step: the
        step they guard, named on the row (with the quantity it computes and the check's title) for the stop page."""
        keys = []
        for spec in rows:
            selected = {slot: objects[slot] for slot in spec["on"]}
            key = check_key(spec["check"], selected, spec.get("requirement"))
            keys.append(key)
            if key in done:
                if spec.get("requirement") and step is not None:
                    note_step(key, step)
                continue
            # An unknown check is a caller error, not an unchecked scientific premise.
            library.checks[spec["check"]]
            try:
                check_params = spec["params"]
                if step is not None and step.get("converted_weights"):
                    jp = job_params(library, current_store, step, selected)
                    wparam = step.get("converted_weight_param", "weight")
                    if wparam in check_params and wparam in jp:
                        check_params = {**check_params, wparam: jp[wparam]}
                row = _run_check(library, spec["check"], selected, check_params, current_store)
            except Exception as exc:
                reason = _error(exc)
                row = {"check": spec["check"], "result": "unchecked", "line": reason,
                       "verdicts": [], "hint": ""}
            if row.get("hint"):
                row["hint"] = row["hint"].format_map(spec.get("hint_bindings", {}))
            if spec.get("requirement"):
                from hicagent.quality import row_record
                row["quality"] = dict(row_record(spec, row), steps=[] if step is None else [step["id"]])
            where = {} if step is None else dict(step=step["id"], item=(compiled.get("items") or {}).get(step["id"]),
                                                   title=(getattr((getattr(library, "checks", None) or {}).get(spec["check"]),
                                                                  "manifest", None) or {}).get("title"))
            record(dict(row, key=key, **{k: v for k, v in where.items() if v}))
            if receipt["status"] == "stopped":
                break
        return keys

    def refused_reason(keys):
        """The remedy of the first check row among `keys` that judged `unavailable` (None when no row did)."""
        wanted = set(keys)
        for row in details:
            if row["key"] in wanted and row["result"] == "unavailable":
                return next((v["reason"] for v in row.get("verdicts") or [] if v["result"] == "unavailable"),
                            row.get("line") or "unavailable")
        return None

    def job_label(keys):
        # An object's label covers the run-level checks and the checks of its own job, not whatever other
        # steps happened to have checked by the time it was published (that depended on job order).
        rows = receipt["checks"][:run_level] + [row for row in receipt["checks"] if row["key"] in set(keys)]
        return _check_label(rows)

    persist()
    flush()
    for row in compiled.get("checks", []):
        if row["key"] not in done:
            record(row)
    run_level = len(receipt["checks"])
    if receipt["status"] == "stopped":
        receipt["finished"] = _now()
        persist()
        flush()
        return receipt

    nproc = process_budget()
    job_override = os.environ.get("HICAGENT_MAX_JOBS")
    max_jobs = max(1, nproc // 2 if job_override is None else int(job_override))
    core_override = os.environ.get("HICAGENT_JOB_CORES")
    config = Config()
    reference_tracks = reference_gc.ReferenceTracks(config.cache)
    used_tracks = {}
    scratch = config.scratch
    conversions = conversion.store_root(config)
    conversions = conversion.ConversionStore(conversions) if conversions else None
    stored = step_store.store_root(config)
    stored = step_store.ContentStore(stored) if stored else None
    asset_root = Path(library.root).absolute() if getattr(library, "manifest", None) is not None else None
    database = getattr(store, "database", None)

    def check_payload_mounts(paths):
        if database is not None:
            for path in paths:
                if Path(database).resolve().is_relative_to(path.resolve()):
                    raise ValueError(f"A worker payload mount includes the workspace database: {path}")

    def dependencies(ref):
        if isinstance(ref, list):
            return set().union(*(dependencies(item) for item in ref))
        # {from: [refs], match}: a list there too (a for_each walking several references, compiler._expand)
        return dependencies(ref["from"]) if isinstance(ref, dict) else {ref}

    waiting = list(compiled["steps"])
    # Give scarce cores to producers on the longest remaining dependency chains.
    # Otherwise an unrelated ready step can permanently shrink a running pool.
    owners = {ref: step["id"] for step in waiting
              for ref in [step["id"]] + [step["id"] + "." + slot for slot in step["spec"]["outputs"]]}
    successors = {step["id"]: set() for step in waiting}
    for step in waiting:
        refs = list(step["in"].values()) + ([step["for_each"]] if step.get("for_each") else [])
        for ref in dependencies(refs):
            if ref in owners:
                successors[owners[ref]].add(step["id"])
    depths = {}

    def depth(name):
        if name not in depths:
            depths[name] = max((1 + depth(child) for child in successors[name]), default=0)
        return depths[name]

    for step in waiting:
        depth(step["id"])
    # A check on a step's results that can stop the run (pc1_orientation after compartment_call) is reached as early
    # as the plan allows (K7: a whole compartment run was computed before the orientation check stopped it): of the
    # ready steps that carry one, the one with the fewest jobs left gets a core per job first, and the steps the
    # checked ones wait on go before the rest. Only the order and the cores change, never what a job computes.
    # Only per-job checks (checks_after): a step-level check (checks_after_step, e.g. a depth draw's) fires after every
    # job of its step, so putting that step first reaches no stop sooner and would only take the cores of the rest.
    checked = {step["id"] for step in waiting
               if any(c["check"] not in accepted for c in step.get("checks_after", []))}
    predecessors = {step["id"]: set() for step in waiting}
    for parent, children in successors.items():
        for child in children:
            predecessors[child].add(parent)
    early, todo = set(), list(checked)
    while todo:
        name = todo.pop()
        if name not in early:
            early.add(name)
            todo.extend(predecessors[name])
    active, pending, elsewhere, futures = [], [], [], {}
    unsubmitted = set()
    released_here = 0
    # A job whose reuse key is already being computed in this run waits for it and reuses its objects.
    inflight = {}
    current_step = None

    try:
        limit, limit_source = execution_memory_limit(config)
        admit_by_memory, admission_source = memory_admission()
        admission_limit = limit if admit_by_memory else None
        receipt["memory_limit"] = dict(gb=limit, source=limit_source)
        receipt["max_jobs"] = dict(count=max_jobs, source="default nproc//2" if job_override is None else "HICAGENT_MAX_JOBS")
        fixed_cores, core_needs = {}, {}
        if core_override:
            receipt["job_cores"] = job_core_overrides(core_override, nproc, compiled["steps"])
            fixed_cores = receipt["job_cores"]["resolved"]
            core_needs = receipt["job_cores"]["needs"]
        receipt["memory_admission"] = "on" if admit_by_memory else "off"
        receipt["memory_admission_source"] = admission_source
        # what this run measured of each operator's jobs, per unit of what they read (hicagent.memory)
        learned = job_memory.Learned()
        def declared_need(step):
            # a fixed registered peak, or the compile's estimate for the step's largest job by the operator's own
            # declaration (a default or measured estimate is not refused: such a job runs alone)
            compiled_need = step.get("memory") or {}
            return max(_declared_memory(library, step) or 0,
                       compiled_need.get("gb", 0) if compiled_need.get("source") == "declared" else 0)

        too_big = ([step for step in compiled["steps"] if declared_need(step) > admission_limit]
                   if admission_limit is not None else [])
        if too_big:
            receipt["status"], receipt["finished"] = "failed", _now()
            for step in too_big:
                receipt["errors"].append({"where": f"steps.{step['id']}", "what": "declared memory exceeds the limit",
                                          "peak_gb": declared_need(step),
                                          "limit_gb": limit, "limit_source": limit_source})
            step_ids = ", ".join(step["id"] for step in too_big)
            peak = max(row["peak_gb"] for row in receipt["errors"])
            receipt["hint"] = (f"step {step_ids} registers {peak} GB of memory per job. "
                               f"The execution budget is {limit} GB ({limit_source}).")
            persist()
            flush()
            return receipt

        def complete(state, job, result=None):
            step, reports = state["step"], state["reports"]
            row = job["row"]
            if result is None:
                row["outputs"] = job["reuse"]["objects"]
                after_store, prepared = store, []
                receipt["how"]["steps"]["reused"] += 1
            else:
                output, error, start, stop, trace = result
                intervals.append((start, stop))
                row["elapsed_seconds"] = stop - start
                row.update(trace)
                if error:
                    if isinstance(error, dict) and "unavailable" in error:
                        limit = _Unavailable(error["unavailable"])
                        limit.skipped_chroms = error.get("skipped_chroms")
                        raise limit
                    if isinstance(error, dict):
                        raise FileNotFoundError(error["errno"], error["strerror"], error["filename"])
                    raise _StepError(error, fault=trace.get("fault"), input_file=bool(trace.get("input_file")))
                for field in ("gc_tracks", "composition_tracks"):
                    if field in job:
                        output.stats[field] = job[field]
                started = time.monotonic()
                try:
                    prepared = _prepare(library, store, step, row["inputs"], job["each"],
                                        job["context"], output, row["reuse_key"], receipt, row)
                finally:
                    row["materialization"]["prepare_seconds"] = time.monotonic() - started
                row["outputs"] = [identity["object_id"] for identity, _ in prepared]
                after_store = _StagedStore(store, prepared)
            output_slots = {name: [oid] for name, oid in zip(step["spec"]["outputs"], row["outputs"])}
            keys = job["check_keys"] + checks(step.get("checks_after", []), dict(row["inputs"], **output_slots),
                                              after_store, step)
            row["status"] = "stopped" if receipt["status"] == "stopped" else "completed"
            if row["status"] == "completed":
                if prepared:
                    started = time.monotonic()
                    try:
                        if stored and result is not None and job.get("store_key") and not job.get("restored"):
                            # kept for other workspaces by content (step_store), before registration moves the files
                            record = step_store.record_of(result[0], job["context"].staging,
                                                          {k: row[k] for k in ("environment", "container") if k in row})
                            if record is not None:
                                stored.put(job["store_key"], job["context"].staging, record)
                        for identity, directory in prepared:
                            identity["label"]["checks"] = job_label(keys)
                            store.register(identity, directory)
                        store.record_reuse(row["reuse_key"], row["outputs"], receipt["run_id"])
                        if conversions and result is not None and job.get("conversion_key") and not job.get("restored"):
                            # a finished conversion is also kept for other workspaces, by content (conversion_store)
                            data = store.root / "objects" / row["outputs"][0] / "data"
                            conversions.put(job["conversion_key"], data, Path(result[0].files["matrix"]).name,
                                            result[0].facts["matrix"], result[0].stats)
                    finally:
                        row["materialization"]["publish_seconds"] = time.monotonic() - started
                report = step["spec"].get("report", [])
                stats = (result[0].stats if result else
                         store.get(row["outputs"][0])["provenance"]["stats"]) if row["outputs"] else {}
                for field in ("gc_tracks", "composition_tracks"):
                    for track in stats.get(field, []):
                        key = (track.get("track", "gc"), track["assembly"], track["bin_size"])
                        used_tracks.setdefault(key, dict(track, status="reused"))
                if stats.get("settings") or step["spec"].get("settings"):
                    # Library-call values the operator actually passed and values it computed
                    # (method notes and the delivered parameters table print them).
                    row["settings"] = stats.get("settings", {})
                # Parameters the operator replaced (e.g. balance settings inherited from `like`) or that had
                # no effect in this job: the delivered parameter rows give the value that took effect. `filtered`:
                # how many of the given positions each parameter left out (before, by, after), said on the first screen.
                # read_bin_size records the matrix layers actually used by the job.
                for key in ("effective_params", "unused_params", "filtered", "read_bin_size", "skipped_chroms"):
                    if stats.get(key):
                        row[key] = stats[key]
                # what a job found about its input data that the run goes on with (rebalance_matrix: a balance
                # that did not converge, D114): the reply's Data: lines
                for note in stats.get("data_notes") or []:
                    if note not in receipt.setdefault("dataset_notes", []):
                        receipt["dataset_notes"].append(note)
                if conversion.is_rebalance(step["id"]) and row["outputs"]:
                    # the caller's rebalance_samples: what was rebalanced and whether it converged, said either way
                    note = conversion.rebalance_note(store.get(row["outputs"][0]))
                    if note not in receipt.setdefault("dataset_notes", []):
                        receipt["dataset_notes"].append(note)
                if report:
                    reports.append({"job": row["job"],
                                    "stats": {k: stats[k] for k in report if k in stats}})

        def finish(state, job, result=None):
            step = state["step"]
            failure = None
            row = job["row"]
            try:
                complete(state, job, result)
            except _Unavailable as exc:
                job["row"]["status"] = "unavailable"
                job["row"]["unavailable"] = str(exc)
                if exc.skipped_chroms:
                    job["row"]["skipped_chroms"] = exc.skipped_chroms
            except Exception as exc:
                job["row"]["status"] = "failed"
                error = {"where": f"steps.{step['id']}", "what": _error(exc), **caller_view(step, compiled.get("items"))}
                given = ", ".join(error.get("params") or {}) or "none"
                fault = getattr(exc, "fault", None)
                if fault and "script" in step:
                    # the caller's own script (a flow's or a composition's step with `script:`), not a registered
                    # operator or fragment: the error is in their code, the run stops, and it is not an engine fault
                    receipt["status"] = "failed"
                    error.update(error_type=fault, source="caller_script")
                    if step.get("script_origin"):   # a confirmed run executes a frozen copy: name the caller's file
                        error["what"] = error["what"].replace(step["script"], step["script_origin"])
                    seen = _inputs_seen(job["inputs"])
                    receipt["hint"] = (f"{error['item']} failed (step {step['id']}) in your own script, not in the engine: "
                                       f"{error['what']}. "
                                       + (f"What the script received: {seen}. " if seen else "")
                                       + f"Fix the script and run again; detail(run_id={receipt['run_id']!r}) "
                                       "has the errors and the step's parameters.")
                elif (row.get("operator_error") or fault) and "script" not in step:
                    # an error inside a registered operator, or an internal fault the worker reports for it
                    # (also at dispatch): only this branch fails; the run goes on with the steps that do not need it
                    if fault:
                        error.update(fault="internal", error_type=fault)
                        error.pop("params", None)
                    state.setdefault("failure", error)
                    job["failure"] = error
                else:
                    receipt["status"] = "failed"
                    receipt["hint"] = (f"{error['item']} failed (step {step['id']}); parameters you can give for it: {given}; "
                                       f"detail(run_id={receipt['run_id']!r}) has the errors and the step's parameters.")
                if isinstance(exc, FileNotFoundError) and exc.filename and "script" in step:
                    error["hint"] = _input_path_hint(Path(exc.filename), job["inputs"])
                    receipt["hint"] = error["hint"]
                elif "script" not in step and _about_input_file(exc, job["inputs"]):
                    # the structured signal: the exception the operator raised says so (`input_file`), or the file it
                    # could not open is one of the step's inputs; the text of the message is not read
                    error["input_file"] = True
                    error["hint"] = input_file_routes()
                receipt["errors"].append(error)
                failure = error
            else:
                if row["status"] == "completed" and (tmp := job.get("scratch")) is not None:
                    # The runner and after-checks have returned and the outputs live in the store.
                    try:
                        shutil.rmtree(tmp)
                    except OSError:
                        log.warning("Could not remove completed job scratch %s", tmp, exc_info=True)
            state["remaining"] -= 1
            receipt["steps"].append(job["row"])
            persist()
            if failure is not None and receipt["status"] == "failed":
                early_failure(step, failure)

        def early_failure(step, error):
            """A job failed and the run is failed: say so now, with what was cancelled and what still runs, instead of
            when the last running job ends (a run showed 1/11 for 26 minutes after an IsADirectoryError in its first
            seconds). Nothing new starts; the steps that need the failed one are cancelled; jobs already running cannot
            be stopped, finish on their own and are kept for the rerun."""
            progress = receipt["progress"]
            if "failed" in progress:
                return
            blocked, frontier = set(), [step["id"]]
            while frontier:
                for child in successors.get(frontier.pop(), ()):
                    if child not in blocked:
                        blocked.add(child)
                        frontier.append(child)
            started = {state["step"]["id"] for state, _, _ in futures.values()}
            queued = {state["step"]["id"] for state, _ in pending + elsewhere} | {s["id"] for s in waiting}
            order = {s["id"]: i for i, s in enumerate(compiled["steps"])}
            by_order = lambda ids: sorted(ids, key=order.get)
            cancelled = by_order(blocked - started)
            not_started = by_order(queued - blocked - {step["id"]} - started)
            running = [f"{state['step']['id']} ({job['row']['operator']})" for state, job, _ in futures.values()]
            progress["failed"] = {"step": step["id"], "item": error.get("item", step["id"]), "error": error.get("what", "")}
            progress["cancelled"] = cancelled
            progress["not_started"] = not_started
            note = (f" Cancelled, because they need {step['id']}: {', '.join(cancelled) or 'none'}."
                    + (f" Not started, because the run failed: {', '.join(not_started)}." if not_started else "")
                    + (f" The jobs still running in the background ({', '.join(running)}) cannot be stopped and count "
                       "against the memory and cores of any run started meanwhile, and a rerun started now waits for "
                       "their results and reuses them." if running else ""))
            receipt["hint"] = (receipt.get("hint") or "") + note
            flush()
            if on_failure:
                on_failure()

        def publish(state):
            step, reports = state["step"], sorted(state["reports"], key=lambda row: row["job"])
            if step.get("checks_after_step"):
                # One check over every job of the step (e.g. did any job of a depth draw thin a matrix):
                # each slot holds the objects of all jobs; an output slot wins over an input of the same name.
                slots = {}
                for job in state["jobs"]:
                    outputs = {name: [oid] for name, oid in zip(step["spec"]["outputs"], job["row"]["outputs"])}
                    for slot, ids in dict(job["row"]["inputs"], **outputs).items():
                        slots.setdefault(slot, {}).update(dict.fromkeys(ids))
                checks(step["checks_after_step"], {slot: list(ids) for slot, ids in slots.items()}, step=step)
            if reports:
                if len(reports) == 1:
                    receipt["values"].append(dict(step=step["id"], **reports[0]))
                else:
                    manifest = run_dir / "reports" / f"{step['id']}.json"
                    _write(manifest, reports)
                    receipt["values"].append({"step": step["id"], "count": len(reports),
                                              "manifest": str(manifest)})
            bindings[step["id"]] = [oid for job in state["jobs"] for oid in job["row"]["outputs"]]
            for index, slot in enumerate(step["spec"]["outputs"]):
                bindings[step["id"] + "." + slot] = [job["row"]["outputs"][index] for job in state["jobs"]]
            receipt["progress"]["steps_done"] += 1
            persist()

        gone = {}
        # An empty binding can mean either a data limitation or a failed step. Failures propagate their original
        # causes through every skipped step, while DataUnavailable keeps its existing list-input behaviour.
        failed_roots = {}
        failed_steps = {}

        def unavailable(step, reason, cause=None, roots=()):
            sid = step["id"]
            refs = [sid, *(f"{sid}.{slot}" for slot in step["spec"]["outputs"])]
            for ref in refs:
                gone[ref] = reason
                bindings[ref] = []
                if roots:
                    failed_roots[ref] = roots
            if not roots:
                receipt["unavailable"].append({"step": sid, "reason": reason, **({"because": cause} if cause else {})})
            receipt["progress"]["steps_done"] += 1
            persist()

        def mark_running():
            """What is computing now, for the progress line of a long call: a job of an image step can take minutes,
            and the steps-done count alone says nothing while it runs (a run of 26 minutes showed 1/11 throughout)."""
            running = [{"step": state["step"]["id"], "job": job["row"]["job"], "operator": job["row"]["operator"],
                        "since": job["since"]} for state, job, _ in futures.values()]
            if running != receipt["progress"].get("running", []):
                if running:
                    receipt["progress"]["running"] = running
                else:
                    receipt["progress"].pop("running", None)
                persist()

        def failed_step(state):
            step, error = state["step"], state["failure"]
            sid = step["id"]
            reason = (
                f"{error['item']} failed by an internal fault ({error['error_type']})"
                if error.get("fault") else error["what"].split(" | ", 1)[0]
            )
            row = dict(step=sid, item=error["item"], reason=reason, error=error["what"] + (f"\n{error['hint']}" if error.get("input_file") else ""),
                       left_out=[], fault=error.get("fault"))
            failed_steps[sid] = row
            receipt["failed_steps"].append(row)
            unavailable(step, reason, roots=(sid,))

        from hicagent.compiler import bind_inputs, input_refs

        def blocked(step):
            """Return the failed roots or the unavailable reference preventing this step from running."""
            if not gone:
                return (), None
            slots = []
            roots = {}
            for slot, binding in step["in"].items():
                if slot in step["spec"].get("reuse_inputs", {}):
                    continue
                refs = input_refs(binding)
                missing = [ref for ref in refs if ref in failed_roots]
                allow_empty_match = isinstance(binding, dict) and binding.get("optional")
                if missing and (allow_empty_match or
                                slot in (step.get("without") or {}) and any(bindings[ref] for ref in refs)):
                    continue
                slots.append(refs)
            if step.get("for_each"):
                slots.append([step["for_each"]])
            for refs in slots:
                for ref in refs:
                    roots.update(dict.fromkeys(failed_roots.get(ref, ())))
            if roots:
                return tuple(roots), None
            return (), next((refs[0] for refs in slots if refs and all(ref in gone for ref in refs)), None)

        def publish_finished():
            for state in list(active):
                if state["remaining"] == 0:
                    if all(job["row"]["status"] == "completed" for job in state["jobs"]):
                        publish(state)
                    elif all(job["row"]["status"] in ("completed", "unavailable") for job in state["jobs"]):
                        reasons = dict.fromkeys(job["row"]["unavailable"] for job in state["jobs"]
                                                if job["row"]["status"] == "unavailable")
                        unavailable(state["step"], "; ".join(reasons))
                    elif receipt["status"] == "running" and "failure" in state:
                        failed_step(state)
                    active.remove(state)

        def release_job(key):
            global _job_releases
            nonlocal released_here
            with _jobs_changed:
                del _running_jobs[store_root, key]
                _job_releases += 1
                released_here += 1
                _jobs_changed.notify_all()

        def release_abandoned_jobs():
            # Called before the runner waits for its pool on exit. Release submitted jobs as each one ends.
            for key in unsubmitted:
                release_job(key)
            for future, (_, job, _) in futures.items():
                future.add_done_callback(lambda _, key=job["row"]["reuse_key"]: release_job(key))

        def collect_reuses():
            """With the ledger locked, move pending jobs to and from the other runs' jobs."""
            ready = []
            candidates = pending + elsewhere
            pending.clear()
            elsewhere.clear()
            revision = _job_releases - released_here
            for entry in candidates:
                _, job = entry
                key = job["row"]["reuse_key"]
                if (store_root, key) in _running_jobs:
                    elsewhere.append(entry)
                    continue
                # A different run may have published the result since our first lookup, even if we never saw it run.
                if job["reuse_revision"] != revision:
                    job["reuse_revision"] = revision
                    if reuse := store.reuse(key):
                        job["reuse"] = reuse
                        job["row"]["reused_from"] = reuse["run_id"]
                        ready.append(entry)
                        continue
                pending.append(entry)
            return ready

        def admit(runner):
            """Assign and reserve jobs under the same lock as the resource and reuse checks."""
            job_slots = max_jobs - len(futures)
            if not pending or job_slots <= 0:
                return [], bool(elsewhere)
            others = [entry for (root, _), entry in _running_jobs.items()
                      if root != store_root or entry.run_id != run_id]
            other_jobs = bool(others)
            other_memory = sum(entry.memory_gb for entry in others)
            other_cores = sum(entry.cores for entry in others)
            free = max(0, nproc - sum(cores for _, _, cores in futures.values()) - other_cores)
            cuda_busy = any(state["step"].get("execution", {}).get("accelerator") == "cuda"
                            for state, _, _ in futures.values())
            ready = []
            for entry in pending:
                if not core_override and entry[0]["step"].get("execution", {}).get("accelerator") == "cuda":
                    if cuda_busy:
                        continue
                    cuda_busy = True
                ready.append(entry)
            steps = list({id(state): state for state, _ in ready}.values())
            steps.sort(key=lambda state: (state["step"]["id"] not in early, -depths[state["step"]["id"]]))
            # Drain other work before dispatching a compound operator that needs its full core allocation.
            exclusive = [state for state in steps if declared_cores(state["step"]) == "all"]
            if exclusive:
                steps = [] if futures or other_jobs else [exclusive[0]]
            admitted = None   # None: every queued job; else the ids admitted by the job and memory limits
            queued = lambda state: [entry for entry in ready if entry[0] is state
                                    and (admitted is None or id(entry) in admitted)]

            def shares(states, cores):
                # Fair share per step in priority order; a step that declares `cores: N` takes at most N for
                # each of its jobs, and what it leaves goes to the steps after it in this pass.
                plan = []
                remaining = cores
                for rank, state in enumerate(states):
                    if remaining <= 0:
                        break
                    share = -(-remaining // (len(states) - rank))
                    cap = declared_cores(state["step"])
                    if isinstance(cap, int):
                        share = min(share, cap * len(queued(state)))
                    jobs = queued(state)[:1 if exclusive else share]
                    each = [share // len(jobs) + (i < share % len(jobs)) for i in range(len(jobs))]
                    if isinstance(cap, int):
                        each = [min(n, cap) for n in each]
                    plan += list(zip(jobs, each))
                    remaining -= sum(each)
                return plan

            def first_checked(steps):
                return None if exclusive else min(
                    (state for state in steps if state["step"]["id"] in checked),
                    key=lambda state: (len(queued(state)), -depths[state["step"]["id"]]), default=None)

            def assign(steps):
                first = first_checked(steps)
                if first is None:
                    return shares(steps, free)
                # at least its fair share, as before, and one core for each of its jobs while cores are free
                cores = min(free, max(free // max(1, min(free, len(steps))), len(queued(first))))
                plan = shares([first], cores)
                return plan + shares([state for state in steps if state is not first],
                                     free - sum(n for _, n in plan))

            if core_override:
                if (first := first_checked(steps)) is not None:
                    steps = [first, *(state for state in steps if state is not first)]
                # Try every eligible job against the remaining budget. An elastic job reserves one core for now.
                plan = []
                for state in steps:
                    need = core_needs[state["step"]["id"]]
                    cores = nproc if need == "all" else 1 if need == "elastic" else need
                    jobs = queued(state)
                    plan.extend((entry, cores) for entry in (jobs[:1] if exclusive else jobs))
            else:
                plan = assign(steps)
            # Memory: each job's need from what it reads (its operator's declaration, what this run measured of
            # the operator, else the undeclared default; never 0), beside the engine's own resident memory and
            # the idle workers'. A job that fits nothing runs alone; none is dropped.
            used = outside = held = 0.0
            if admit_by_memory:
                used = other_memory + sum(job["row"].get("memory_gb") or 0 for _, job, _ in futures.values())
                # Charged to the same cgroup outside the jobs: tmpfs files and the unit's other processes.
                if admission_limit is not None and limit_source.startswith("cgroup"):
                    outside = job_memory.outside_gb()
                held = _own_rss_gb() + outside
                if admission_limit is not None and hasattr(runner, "idle_rss_gb"):
                    held += runner.idle_rss_gb()
            fitting, remaining = [], free
            for entry, cores in plan:
                if len(fitting) == job_slots:
                    break
                state, job = entry
                if core_override:
                    if not remaining:
                        break
                    cuda = state["step"].get("execution", {}).get("accelerator") == "cuda"
                    if cores > remaining or (cuda and cuda_busy):
                        continue
                job["memory"] = job_memory.job_gb(operator_of(library, state["step"]) if "operator" in state["step"]
                                                  else None, state["step"], job["units"], learned)
                need = job["memory"][0]
                if admission_limit is not None and used + held + need > admission_limit and (futures or fitting or other_jobs):
                    if used + need + _own_rss_gb() + outside <= admission_limit and hasattr(runner, "release_idle"):
                        # it fits once the idle workers are closed (they keep what their last job left resident)
                        runner.release_idle()
                        held = _own_rss_gb() + outside
                    else:
                        continue
                used += need
                fitting.append((entry, cores))
                if core_override:
                    remaining -= cores
                    cuda_busy |= cuda
            if core_override:
                plan = fitting
                if remaining:
                    # Divide leftover cores among the admitted elastic jobs, retaining the step-first fair share.
                    # only the admitted elastic jobs grow; a named or capped job keeps its need
                    elastic = [entry for entry, _ in fitting if core_needs[entry[0]["step"]["id"]] == "elastic"]
                    groups = [jobs for state in steps if (jobs := [entry for entry in elastic if entry[0] is state])]
                    grants = {}
                    for rank, jobs in enumerate(groups):
                        extra, remainder = divmod(remaining, len(groups) - rank)
                        extra += bool(remainder)
                        each, remainder = divmod(extra, len(jobs))
                        grants.update((id(entry), 1 + each + (i < remainder)) for i, entry in enumerate(jobs))
                        remaining -= extra
                    plan = [(entry, grants.get(id(entry), cores)) for entry, cores in fitting]
            elif len(fitting) < len(plan):
                # Share the free cores again among jobs admitted by both limits. Each step's
                # `cores:` cap still holds.
                admitted = {id(entry) for entry, _ in fitting}
                plan = assign([state for state in steps if queued(state)])
            else:
                plan = fitting
            chosen = {id(entry) for entry, _ in plan}
            pending[:] = [entry for entry in pending if id(entry) not in chosen]
            for (_, job), cores in plan:
                row = job["row"]
                row["nproc"] = cores
                row["memory_gb"] = round(job["memory"][0], 2)
                row["memory_source"] = job["memory"][1]
                row["memory_units"] = job["units"]
                if admit_by_memory:
                    row["memory_beside_gb"] = round(held, 2)   # engine, idle workers, outside, when admitted
                row["memory_other_runs_gb"] = round(other_memory, 2)
                key = row["reuse_key"]
                _running_jobs[store_root, key] = _JobAllocation(run_id, job["memory"][0], cores)
                unsubmitted.add(key)
            return plan, bool(elsewhere or (pending and other_jobs))

        def finish_waiters(job):
            for waiter_state, waiter in inflight.pop(job["row"]["reuse_key"], []):
                if job["row"]["status"] == "unavailable":   # the same job: the same limit, nothing to reuse
                    waiter["row"].update(status="unavailable", unavailable=job["row"]["unavailable"])
                    waiter_state["remaining"] -= 1
                    receipt["steps"].append(waiter["row"])
                    continue
                waiter["reuse"] = store.reuse(waiter["row"]["reuse_key"])
                if waiter["reuse"] is None:
                    # the job it waited on did not complete (failed, or stopped by a check): this one did
                    # not run either; it says so instead of failing on a missing result
                    waiter["row"]["status"] = "failed" if job["row"]["status"] == "failed" else "stopped"
                    if error := job.get("failure"):
                        step = waiter_state["step"]
                        shared = {**error, **caller_view(step, compiled.get("items")), "where": f"steps.{step['id']}"}
                        if shared.get("fault"):
                            shared.pop("params", None)
                        waiter_state.setdefault("failure", shared)
                        receipt["errors"].append(shared)
                    waiter_state["remaining"] -= 1
                    receipt["steps"].append(waiter["row"])
                    continue
                waiter["row"]["reused_from"] = job["row"]["reused_from"] or run_id
                finish(waiter_state, waiter)

        scratch.mkdir(parents=True, exist_ok=True)
        (run_dir / "staging").mkdir(parents=True, exist_ok=True)
        read = set()
        if config.get("runner", "image") != "host":
            read.update(initial_paths(store, library, [oid for ids in compiled["inputs"].values() for oid in ids]))
            read.add(store.root / "objects")
            if asset_root:
                read.add(asset_root)
            # Mount payloads, never the workspace or metadata root.
            read = {path.absolute() for path in read if path.exists()}
            check_payload_mounts({*read, run_dir / "staging"})
        # The run's scratch is removed when execution ends, whatever the status (a failed job's diagnostics are in the
        # receipt and staging); a completed job's own scratch is removed as soon as its outputs are stored (finish()).
        with tempfile.TemporaryDirectory(prefix=receipt["run_id"] + "-", dir=scratch) as local, \
                make_runner(config, max_workers=nproc, read=read,
                            write={run_dir / "staging", Path(local)}, scratch=Path(local)) as runner, \
                ExitStack() as drain:
            local_dir = Path(local)
            drain.callback(release_abandoned_jobs)
            while waiting or active or futures:
                waits_for_ledger = False
                if receipt["status"] == "running":
                    with _jobs_changed:
                        reuse_revision = _job_releases - released_here
                    for step in list(waiting):
                        current_step = step
                        refs = list(step["in"].values()) + ([step["for_each"]] if step.get("for_each") else [])
                        if not dependencies(refs) <= bindings.keys():
                            continue
                        waiting.remove(step)
                        roots, cause = blocked(step)
                        if roots:
                            for root in roots:
                                failed_steps[root]["left_out"].append(step["id"])
                            unavailable(step, failed_steps[roots[0]]["reason"], roots=roots)
                            continue
                        if cause is not None:
                            unavailable(step, gone[cause], owners.get(cause, cause))
                            continue
                        each_ids = bindings[step["for_each"]] if step.get("for_each") else [None]
                        state = {"step": step, "jobs": [], "reports": [], "remaining": len(each_ids)}
                        active.append(state)
                        for index, each in enumerate(each_ids):
                            bound = bind_inputs(step, bindings, store, each)
                            if each is not None and conversion.CONVERTED in step["in"]:
                                # the job walks a .hic matrix that bind_inputs swapped for its converted cooler: that cooler
                                # is the sample this job's outputs belong to (_prepare finds its facts in the bound inputs)
                                each = conversion.swaps(step, bindings, store).get(each, each)
                            check_keys = checks(step.get("checks_before", []), bound, step=step)
                            if receipt["status"] != "running":
                                break
                            inputs, references, key, key_parts = _inputs(library, store, step, bound)
                            reuse = store.reuse(key)
                            effective_params = job_params(library, store, step, bound)
                            row_params = effective_params if step.get("converted_weights") else step["params"]
                            row = {"id": step["id"], "job": index, "operator": step.get("operator", step.get("script")),
                                   "inputs": bound, "params": row_params, "reuse_key": key, "key_parts": key_parts,
                                   "elapsed_seconds": 0.0,
                                   "materialization": {"prepare_seconds": 0.0, "publish_seconds": 0.0,
                                                       "copied_bytes": 0, "hashed_bytes": 0},
                                   "reused_from": reuse["run_id"] if reuse else None, "outputs": [], "status": "running"}
                            if refused := refused_reason(check_keys):
                                # a check row judged the objects this job reads unavailable (quality.yaml requires: refuse):
                                # this job's branch is not available, with the check's remedy; the other branches run on
                                row = {"id": step["id"], "job": index, "operator": step.get("operator", step.get("script")),
                                       "inputs": bound, "params": row_params, "reuse_key": key, "key_parts": key_parts,
                                       "elapsed_seconds": 0.0,
                                       "outputs": [], "status": "unavailable", "unavailable": refused}
                                state["jobs"].append({"row": row, "check_keys": check_keys})
                                state["remaining"] -= 1
                                receipt["steps"].append(row)
                                persist()
                                continue
                            if records := {obj.object_id: named for slot, objects in inputs.items() for obj in objects
                                           if (named := {f: obj.facts[f] for f in step["spec"].get("reads_facts", {}).get(slot, ())
                                                         if f in obj.facts and is_file_fact(f, obj.facts[f])})}:
                                row["input_file_records"] = records
                            job = {"row": row, "each": each, "inputs": inputs, "references": references, "reuse": reuse,
                                   "reuse_revision": reuse_revision,
                                   "units": job_memory.units(store, step, bound, operator_of(library, step) if "operator" in step else None),
                                   "check_keys": check_keys, "params": effective_params}
                            state["jobs"].append(job)
                            restored = None
                            if conversions and step.get("operator") == conversion.OPERATOR:
                                (hic,) = bound["matrix"]
                                job["conversion_key"] = conversion.key_of(store, step, hic)
                                found = None if reuse else conversions.find(job["conversion_key"], hic, store.get(hic))
                                if found:
                                    restored = _restore_conversion(found, run_dir / "staging" / f"{step['id']}-{index}", job,
                                                                   receipt["run_id"])
                            if stored and not reuse and not restored and step_store.storable(step, conversion.OPERATOR):
                                job["store_key"] = step_store.store_key(store, key, bound)
                                found = stored.find(job["store_key"])
                                if found:
                                    restored = _restore_stored(found, run_dir / "staging" / f"{step['id']}-{index}", job,
                                                               receipt["run_id"])
                            if reuse:
                                finish(state, job)
                            elif restored:
                                # copied from another workspace's store: not computed here, said beside reused (B1)
                                steps_how = receipt["how"]["steps"]
                                steps_how["restored_from_store"] = steps_how.get("restored_from_store", 0) + 1
                                finish(state, job, restored)
                            elif key in inflight:
                                inflight[key].append((state, job))
                            else:
                                inflight[key] = []
                                pending.append((state, job))
                        if receipt["status"] != "running":
                            break
                    publish_finished()
                    if receipt["status"] != "running":
                        continue
                    # Publish cached dependencies before assigning cores to new work.
                    if any(dependencies(list(step["in"].values()) +
                           ([step["for_each"]] if step.get("for_each") else [])) <= bindings.keys()
                           for step in waiting):
                        continue
                    with _jobs_changed:
                        reused = collect_reuses()
                        if not reused:
                            plan, waits_for_ledger = admit(runner)
                            releases = _job_releases
                    if reused:
                        for state, job in reused:
                            finish(state, job)
                            finish_waiters(job)
                            if receipt["status"] != "running":
                                break
                        publish_finished()
                        continue
                    for (state, job), cores in plan:
                        step = state["step"]
                        current_step = step
                        directory = run_dir / "staging" / f"{step['id']}-{job['row']['job']}"
                        directory.mkdir(parents=True, exist_ok=True)
                        tmp = local_dir / directory.name
                        tmp.mkdir()
                        job["scratch"] = tmp
                        image = operator_of(library, step).container if "operator" in step else None
                        if image:
                            job["row"]["container"] = image.provenance()
                        try:
                            references = job["references"]
                            axes = ((item.facts.get("reference", {}).get("assembly"),
                                     item.facts.get("binning", {}).get("bin_size"))
                                    for items in job["inputs"].values() for item in items)
                            requested = reference_gc.requested(step["spec"], step["params"], references, axes)
                            for kind, assembly, size in requested:
                                reference = references[assembly]
                                path, track = reference_tracks.get(reference, size, kind)
                                track = dict(track, assembly=assembly)
                                used_tracks.setdefault((kind, assembly, size), track)
                                field = "gc_tracks" if kind == "gc" else "composition_tracks"
                                job.setdefault(field, []).append(track)
                                methods = f"computed_{kind}"
                                references[assembly] = {
                                    **reference,
                                    kind: {**reference.get(kind, {}), size: str(path)},
                                    methods: {**reference.get(methods, {}), size: track["method"]},
                                }
                            job["context"] = StepContext(directory, tmp, cores, references, receipt["run_id"],
                                                         image.bind(directory, tmp) if image else None,
                                                         job_cores=fixed_cores.get(step["id"]))
                            execution = environment(config, library, step)
                            verify_compiled_environment(step, execution)
                            interpreter = None
                            if "operator" in step and operator_of(library, step).script:
                                entry = operator_of(library, step).script
                                source, symbol, package = Path(entry["path"]).absolute(), "", None
                                interpreter = entry["interpreter"]
                            elif "operator" in step:
                                run = operator_of(library, step).run
                                source, symbol = Path(inspect.getfile(run)).absolute(), run.__name__
                                package = run.__globals__.get("__package__") or None
                            else:
                                source, symbol, package = Path(step["script"]).absolute(), "run", None
                            spec = StepSpec.create(source, symbol, package, asset_root, job["context"],
                                                   job["inputs"], job.get("params", step["params"]), execution, interpreter)
                            if execution["mode"] == "image":
                                check_payload_mounts([local_dir, *job_paths(spec)])
                            future = runner.submit(spec)
                        except Exception as exc:
                            future = Future()
                            at = time.monotonic()
                            future.set_result((None, error_text(exc), at, at, {}))
                        job["since"] = _now()
                        futures[future] = state, job, cores
                        unsubmitted.remove(job["row"]["reuse_key"])
                if not futures:
                    if not waits_for_ledger:
                        break
                    mark_running()
                    flush()
                    with _jobs_changed:
                        if releases == _job_releases:
                            _jobs_changed.wait(timeout=1.0)
                    continue
                mark_running()
                flush()
                completed, _ = wait(futures, timeout=1.0 if waits_for_ledger else None, return_when=FIRST_COMPLETED)
                for future in completed:
                    state, job, _ = futures.pop(future)
                    current_step = state["step"]
                    try:
                        # Publish reuse before another run can claim the same key.
                        finish(state, job, future.result())
                    finally:
                        release_job(job["row"]["reuse_key"])
                    if (measured := job_memory.measured_gb(job["row"])) is not None:
                        job["row"]["measured_gb"] = round(measured, 2)
                        learned.observe(state["step"], job["units"], measured)
                    finish_waiters(job)
                publish_finished()
                mark_running()
            if receipt["status"] in ('running', 'stopped'):
                current_step = None
                _outputs(library, store, compiled, bindings, run_dir, receipt)
                from hicagent.measure_evidence import trace_outputs
                trace_outputs(receipt, compiled, bindings, store)
                if receipt["status"] == "running":
                    failed = receipt["failed_steps"]
                    if failed:
                        step_order = {step["id"]: i for i, step in enumerate(compiled["steps"])}
                        failed.sort(key=lambda row: step_order[row["step"]])
                        errors_by_step = {}
                        for error in receipt["errors"]:
                            errors_by_step.setdefault(error["where"], []).append(error)
                        for row in failed:
                            sid = row["step"]
                            affected = {sid, *row["left_out"]}
                            row["measures"] = measures_hit(compiled, sid, row["item"], affected=affected)
                            row["without"] = call_without(compiled, set(row["measures"]))
                            for error in errors_by_step.get(f"steps.{sid}", []):
                                if error.get("fault"):
                                    error.update(describe(compiled, compiled["steps"][step_order[sid]], error["item"], error["what"],
                                                          affected=affected))
                                else:
                                    error.update(measures=row["measures"], without=row["without"])
                        receipt["status"] = "partial" if receipt["outputs"] else "failed"
                        receipt["hint"] = failure_banner(receipt) + " See failed_steps and errors for the full record."
                    else:
                        receipt["status"] = "completed"
    except Exception as exc:
        receipt["status"] = "failed"
        where = f"steps.{current_step['id']}" if current_step else "execution"
        error = {"where": where, "what": _error(exc), **(caller_view(current_step, compiled.get("items")) if current_step else {})}
        receipt["errors"].append(error)
        if current_step:
            given = ", ".join(error["params"]) or "none"
            receipt["hint"] = (f"{error['item']} failed (step {current_step['id']}); parameters you can give for it: "
                               f"{given}; detail(run_id={receipt['run_id']!r}) has the errors and the step's parameters.")
    # Jobs and checks were appended as they finished (parallel, so in varying order); list them
    # in a fixed order so the receipt, and the parameter tables and engine notes the delivery
    # writes from it, are stable. Checks carry no step: order them by name and content key.
    order = {step["id"]: index for index, step in enumerate(compiled["steps"])}
    receipt["steps"].sort(key=lambda row: (order[row["id"]], row["job"]))
    for key, track in sorted(used_tracks.items()):
        field = "gc_tracks" if key[0] == "gc" else "composition_tracks"
        receipt.setdefault(field, []).append(track)
    if converted := conversion.receipt_rows(store, receipt["steps"], compiled.get("steps")):
        receipt["conversions"] = converted
    for note in compiled.get("conversion_notes") or []:
        if note not in receipt.setdefault("dataset_notes", []):
            receipt["dataset_notes"].append(note)
    if compiled.get("vector_choices") and not receipt.get("vector_choices"):
        receipt["vector_choices"] = compiled["vector_choices"]
    receipt["checks"].sort(key=lambda row: (row["check"], row["key"]))
    from hicagent.planner import coverage
    coverage.after_run(receipt, compiled)
    receipt["finished"] = _now()
    persist()
    flush()
    return receipt
