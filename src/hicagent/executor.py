"""Execute a compiled, flat query and publish immutable objects."""
from __future__ import annotations

from concurrent.futures import Future, ThreadPoolExecutor, wait, FIRST_COMPLETED
import hashlib
import inspect
import json
import os
from pathlib import Path
import shutil
import tempfile
import time

from hicagent import conversion, reference_gc, step_store
from hicagent.library.load import operator_of
from hicagent.failure import call_without, describe, nothing_left
from hicagent.runners import (configured_memory_limit, environment, initial_paths, job_paths, make_runner,
                              verify_compiled_environment)
from hicagent.step import StepSpec, _load_run, error_text, now as _now
from hicagent_config import Config


class _StepError(RuntimeError):
    """A job's own error text, already located; reported as is. fault: the exception type of an internal fault."""
    def __init__(self, text, fault=None):
        super().__init__(text)
        self.fault = fault


def caller_view(step, items=None):
    """What a failed step means to the caller: the item it computes (compile's items: its result_key, else the
    delivered measure of its include, else its id) and the query parameters its values came from, by the name the
    caller gives them."""
    params = step.get("params") or {}
    given = sorted({origin[1:] for origin in (step.get("param_refs") or {}).values()
                    if isinstance(origin, str) and origin.startswith("$")})
    return {"item": (items or {}).get(step["id"]) or params.get("result_key") or step["id"], "params": given}


class _Unavailable(RuntimeError):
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


def check_key(name, objects):
    """Compiler and executor use this same key, including static results."""
    return _hash({"check": name, "objects": {s: sorted(ids) for s, ids in objects.items()}})


def _run_check(library, name, objects, params, store):
    from hicagent.checks import run_check
    return run_check(library, name, objects, params, store)


def _compute_seconds(intervals):
    end, total = 0.0, 0.0
    for start, stop in sorted(intervals):
        total += max(0.0, stop - max(start, end))
        end = max(end, stop)
    return total


def _inputs(library, store, step, bound):
    from hicagent.schema import StepInput
    reads = step["spec"].get("reads_facts", {})
    inputs, references = {}, {}
    for slot, ids in bound.items():
        inputs[slot] = []
        for oid in ids:
            obj = store.resolve(oid)
            # Named measures see the same facts that identify their computation.
            facts = (dict(obj.facts) if "script" in step and not step.get("defines") and not reads else
                     {name: obj.facts[name] for name in reads.get(slot, []) if name in obj.facts})
            if "content_hash" in reads.get(slot, []):
                # the content hash of the object itself (a converted .hic records it as converted_from.sha256)
                facts["content_hash"] = store.get(oid)["content"]["hash"]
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
    from hicagent.compiler import reuse_key
    key = reuse_key(library, store, step, bound)
    return inputs, references, key


def _check_label(checks):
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
            hashes = {}
            for path in sorted(p for p in directory.rglob("*") if p.is_file()):
                hashes[path.relative_to(directory).as_posix()] = _file_hash(path)
                metrics["hashed_bytes"] += path.stat().st_size
            content_hash = _hash(sorted(hashes.items()))
            bundles[source] = hashes, content_hash
        else:
            hashes, content_hash = bundle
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
        facts.update({k: {"value": v, "source": "engine"}
                      for k, v in output.facts.get(name, {}).items()})
        columns = library.types[spec['type']].get('coordinate_columns')
        if columns:
            import pandas as pd
            from hicagent.schema import sha256_bytes
            coords = pd.read_parquet(primary, columns=columns)
            chrom, start, end = columns
            reference = facts.get('reference', {}).get('value')
            if reference:
                lengths = dict(reference['chroms'])
                for c, group in coords.groupby(chrom, observed=True):
                    if c in lengths and int(group[end].max()) > lengths[c]:
                        raise ValueError(f'{name}: measured endpoint exceeds inherited {c} length')
            if 'binning' in facts:
                size = facts['binning']['value']['bin_size']
                lengths = dict(reference['chroms']) if reference else {}
                nonterminal = coords[end] != coords[chrom].map(lengths)
                widths = (coords[end] - coords[start])[nonterminal]
                if len(widths) and not widths.eq(size).all():
                    raise ValueError(f'{name}: measured bin widths disagree with inherited bin_size={size}')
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
                        {"path": "data/" + p, "hash": hashes[p]}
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


def declared_cores(spec):
    """The integer N of an operator's `execution: {cores: N}`: at most N cores for each of its jobs. None when the
    operator declares nothing or `all` (which the scheduler handles by running it alone with every core)."""
    cores = (spec.get("execution") or {}).get("cores")
    return cores if isinstance(cores, int) and not isinstance(cores, bool) else None


def _declared_memory(library, step):
    container = operator_of(library, step).container if "operator" in step else None
    return container.peak_gb if container else None


def execute(library, store, compiled, receipt, accept=None, on_update=None, on_failure=None):
    """Run the compiler's ordered steps; persist after each job and check. `on_failure` is called once, the receipt written,
    when a job fails and the run is failed: the caller can answer at once while jobs already running finish."""
    from hicagent.schema import StepContext
    run_dir = store.root.absolute() / "runs" / receipt["run_id"]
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

    def record(row):
        row = dict(row)
        row["accepted"] = row["result"] == "mismatch" and row["check"] in accepted
        done.add(row["key"])
        details.append(row)
        public = {k: v for k, v in row.items() if k != "verdicts"}
        public["unchecked_units"] = sum(v["result"] == "unchecked" for v in row.get("verdicts", []))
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
            key = check_key(spec["check"], selected)
            keys.append(key)
            if key in done:
                continue
            # An unknown check is a caller error, not an unchecked scientific premise.
            library.checks[spec["check"]]
            try:
                row = _run_check(library, spec["check"], selected, spec["params"], current_store)
            except Exception as exc:
                reason = _error(exc)
                row = {"check": spec["check"], "result": "unchecked", "line": reason,
                       "verdicts": [], "hint": ""}
            if row.get("hint"):
                row["hint"] = row["hint"].format_map(spec.get("hint_bindings", {}))
            where = {} if step is None else dict(step=step["id"], item=(compiled.get("items") or {}).get(step["id"]),
                                                   title=(getattr((getattr(library, "checks", None) or {}).get(spec["check"]),
                                                                  "manifest", None) or {}).get("title"))
            record(dict(row, key=key, **{k: v for k, v in where.items() if v}))
            if receipt["status"] == "stopped":
                break
        return keys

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

    nproc = max(1, int(os.environ.get("HICAGENT_MAX_PROCS", max(1, (os.cpu_count() or 1) - 4))))
    config = Config()
    gc_tracks = reference_gc.GCTracks(config.cache)
    used_gc = {}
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
    active, pending, futures = [], [], {}
    # A job whose reuse key is already being computed in this run waits for it and reuses its objects.
    inflight = {}
    current_step = None

    try:
        # Declared peaks are checked against the execution host, then used to
        # cap the sum of concurrently scheduled jobs.
        if config.get("runner", "image") in {"image", "host"}:
            limit, limit_source = memory_limit()
        else:
            limit = configured_memory_limit(config.get("runner_options", {}))
            limit_source = "runner_options.memory_limit_gb" if limit is not None else "runner budget unspecified"
        receipt["memory_limit"] = dict(gb=limit, source=limit_source)
        too_big = [step for step in compiled["steps"]
                   if limit is not None and (_declared_memory(library, step) or 0) > limit]
        if too_big:
            receipt["status"], receipt["finished"] = "failed", _now()
            for step in too_big:
                receipt["errors"].append({"where": f"steps.{step['id']}", "what": "declared memory exceeds the limit",
                                          "peak_gb": _declared_memory(library, step),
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
                        raise _Unavailable(error["unavailable"])
                    if isinstance(error, dict):
                        raise FileNotFoundError(error["errno"], error["strerror"], error["filename"])
                    raise _StepError(error, fault=trace.get("fault"))
                if job.get("gc_tracks"):
                    output.stats["gc_tracks"] = job["gc_tracks"]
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
                for track in stats.get("gc_tracks", []):
                    used_gc.setdefault((track["assembly"], track["bin_size"]), dict(track, status="reused"))
                if stats.get("settings") or step["spec"].get("settings"):
                    # Library-call values the operator actually passed and values it computed
                    # (method notes and the delivered parameters table print them).
                    row["settings"] = stats.get("settings", {})
                # Parameters the operator replaced (e.g. balance settings inherited from `like`) or that had
                # no effect in this job: the delivered parameter rows give the value that took effect. `filtered`:
                # how many of the given positions each parameter left out (before, by, after), said on the first screen.
                for key in ("effective_params", "unused_params", "filtered"):
                    if stats.get(key):
                        row[key] = stats[key]
                # what a job found about its input data that the run goes on with (rebalance_matrix: a balance
                # that did not converge, D114): the reply's Data: lines
                for note in stats.get("data_notes") or []:
                    if note not in receipt.setdefault("dataset_notes", []):
                        receipt["dataset_notes"].append(note)
                if report:
                    reports.append({"job": row["job"],
                                    "stats": {k: stats[k] for k in report if k in stats}})

        def finish(state, job, result=None):
            step = state["step"]
            failure = None
            try:
                complete(state, job, result)
            except _Unavailable as exc:
                job["row"]["status"] = "unavailable"
                job["row"]["unavailable"] = str(exc)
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
                    receipt["hint"] = (f"{error['item']} failed (step {step['id']}) in your own script, not in the engine: "
                                       f"{error['what']}. Fix the script and run again; detail(run_id={receipt['run_id']!r}) "
                                       "has the errors and the step's parameters.")
                elif fault:
                    # a fault of the code, not an input: say which quantity, that no parameter changes it, and the call
                    # that leaves it out (failure.py); the run goes on without it
                    error.update(describe(compiled, step, error["item"], error["what"]), error_type=fault)
                    error.pop("params", None)
                else:
                    receipt["status"] = "failed"
                    receipt["hint"] = (f"{error['item']} failed (step {step['id']}); parameters you can give for it: {given}; "
                                       f"detail(run_id={receipt['run_id']!r}) has the errors and the step's parameters.")
                if isinstance(exc, FileNotFoundError) and exc.filename and "script" in step:
                    error["hint"] = _input_path_hint(Path(exc.filename), job["inputs"])
                    receipt["hint"] = error["hint"]
                receipt["errors"].append(error)
                failure = error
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
            queued = {state["step"]["id"] for state, _ in pending} | {s["id"] for s in waiting}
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
                    + (f" Still running, which cannot be stopped and finish in the background (their results are kept, so a "
                       f"rerun reuses them): {', '.join(running)}." if running else ""))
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

        # Steps whose result the data cannot give (a job raised DataUnavailable) and the steps that needed it:
        # their references bind to nothing. A step is unavailable when a slot or its for_each walks only such
        # references; a slot that also has available references (e.g. pairs: [full.x, depth.x]) runs without the
        # unavailable ones. receipt["unavailable"] says which step, why and through which step.
        gone = {}
        # a step that failed with an internal fault (partial delivery): the steps that needed it are left out and said
        # under it (receipt["failed_steps"]), not among the steps a limit of the data left out
        failed_root = {}

        def unavailable(step, reason, cause=None):
            gone[step["id"]] = reason
            bindings[step["id"]] = []
            for slot in step["spec"]["outputs"]:
                bindings[step["id"] + "." + slot] = []
                gone[step["id"] + "." + slot] = reason
            root = failed_root.get(cause)
            if root:
                failed_root[step["id"]] = root
                next(f for f in receipt["failed_steps"] if f["step"] == root)["left_out"].append(step["id"])
            else:
                receipt["unavailable"].append({"step": step["id"], "reason": reason, **({"because": cause} if cause else {})})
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
            """A step with a job that failed by a fault of the code, the run going on without it."""
            step = state["step"]
            errors = [e for e in receipt["errors"] if e.get("where") == f"steps.{step['id']}"]
            error = errors[0] if errors else {}
            reason = f"{error.get('item', step['id'])} failed by an internal fault ({error.get('error_type', 'error')})"
            failed_root[step["id"]] = step["id"]
            receipt["failed_steps"].append({"step": step["id"], "item": error.get("item", step["id"]), "reason": reason,
                                            "error": error.get("what", ""), "measures": error.get("measures", []),
                                            "without": error.get("without"), "left_out": []})
            gone[step["id"]] = reason
            bindings[step["id"]] = []
            for slot in step["spec"]["outputs"]:
                bindings[step["id"] + "." + slot] = []
                gone[step["id"] + "." + slot] = reason
                failed_root[step["id"] + "." + slot] = step["id"]
            receipt["progress"]["steps_done"] += 1
            persist()

        from hicagent.compiler import bind_inputs, input_refs

        def blocked(step):
            """The unavailable reference a step needs, when every reference of one of its slots is unavailable."""
            # Reuse candidates are optional: an unavailable candidate falls back to normal computation.
            slots = [input_refs(binding) for slot, binding in step["in"].items()
                     if slot not in step["spec"].get("reuse_inputs", {})]
            slots += [[step["for_each"]]] if step.get("for_each") else []
            for refs in slots:
                if refs and all(ref in gone for ref in refs):
                    return refs[0]

        def publish_finished():
            for state in list(active):
                if state["remaining"] == 0:
                    if all(job["row"]["status"] == "completed" for job in state["jobs"]):
                        publish(state)
                    elif all(job["row"]["status"] in ("completed", "unavailable") for job in state["jobs"]):
                        reasons = dict.fromkeys(job["row"]["unavailable"] for job in state["jobs"]
                                                if job["row"]["status"] == "unavailable")
                        unavailable(state["step"], "; ".join(reasons))
                    elif receipt["status"] == "running" and any(job["row"]["status"] == "failed" for job in state["jobs"]):
                        failed_step(state)
                    active.remove(state)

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
        with tempfile.TemporaryDirectory(prefix=receipt["run_id"] + "-", dir=scratch) as local, \
                make_runner(config, max_workers=nproc, read=read,
                            write={run_dir / "staging", Path(local)}, scratch=Path(local)) as runner:
            while waiting or active or futures:
                if receipt["status"] == "running":
                    for step in list(waiting):
                        current_step = step
                        refs = list(step["in"].values()) + ([step["for_each"]] if step.get("for_each") else [])
                        if not dependencies(refs) <= bindings.keys():
                            continue
                        waiting.remove(step)
                        cause = blocked(step)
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
                            inputs, references, key = _inputs(library, store, step, bound)
                            reuse = store.reuse(key)
                            row = {"id": step["id"], "job": index, "operator": step.get("operator", step.get("script")),
                                   "inputs": bound, "params": step["params"], "reuse_key": key, "elapsed_seconds": 0.0,
                                   "materialization": {"prepare_seconds": 0.0, "publish_seconds": 0.0,
                                                       "copied_bytes": 0, "hashed_bytes": 0},
                                   "reused_from": reuse["run_id"] if reuse else None, "outputs": [], "status": "running"}
                            job = {"row": row, "each": each, "inputs": inputs, "references": references, "reuse": reuse,
                                   "check_keys": check_keys}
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
                    free = nproc - sum(cores for _, _, cores in futures.values())
                    # Share free cores among ready steps first, then among each step's jobs:
                    # a single-job step (e.g. a merged-control balance) must not get one core
                    # just because a per-sample step queued many jobs beside it.
                    steps = list({id(state): state for state, _ in pending}.values())
                    steps.sort(key=lambda state: (state["step"]["id"] not in early, -depths[state["step"]["id"]]))
                    # Drain other work before dispatching a compound operator that needs its full core allocation.
                    exclusive = [state for state in steps
                                 if state["step"]["spec"].get("execution", {}).get("cores") == "all"]
                    if exclusive:
                        steps = [] if futures else [exclusive[0]]
                    queued = lambda state: [entry for entry in pending if entry[0] is state]

                    def shares(states, cores):
                        # Fair share per step in priority order; a step that declares `cores: N` takes at most N for
                        # each of its jobs, and what it leaves goes to the steps after it in this pass.
                        plan = []
                        remaining = cores
                        for rank, state in enumerate(states):
                            if remaining <= 0:
                                break
                            share = -(-remaining // (len(states) - rank))
                            cap = declared_cores(state["step"]["spec"])
                            if cap is not None:
                                share = min(share, cap * len(queued(state)))
                            jobs = queued(state)[:1 if exclusive else share]
                            each = [share // len(jobs) + (i < share % len(jobs)) for i in range(len(jobs))]
                            if cap is not None:
                                each = [min(n, cap) for n in each]
                            plan += list(zip(jobs, each))
                            remaining -= sum(each)
                        return plan
                    first = None if exclusive else min(
                        (state for state in steps if state["step"]["id"] in checked),
                        key=lambda state: (len(queued(state)), -depths[state["step"]["id"]]), default=None)
                    if first is None:
                        plan = shares(steps, free)
                    else:
                        # at least its fair share, as before, and one core for each of its jobs while cores are free
                        cores = min(free, max(free // max(1, min(free, len(steps))), len(queued(first))))
                        plan = shares([first], cores)
                        plan += shares([state for state in steps if state is not first],
                                       free - sum(n for _, n in plan))
                    used = sum(job["row"].get("memory_gb") or 0 for _, job, _ in futures.values())
                    fitting = []
                    for entry, cores in plan:
                        need = _declared_memory(library, entry[0]["step"]) or 0
                        if limit is None or used + need <= limit:
                            used += need
                            fitting.append((entry, cores))
                    plan = fitting
                    chosen = {id(entry) for entry, _ in plan}
                    pending[:] = [entry for entry in pending if id(entry) not in chosen]
                    for (state, job), cores in plan:
                        step = state["step"]
                        current_step = step
                        job["row"]["nproc"] = cores
                        job["row"]["memory_gb"] = _declared_memory(library, step)
                        directory = run_dir / "staging" / f"{step['id']}-{job['row']['job']}"
                        directory.mkdir(parents=True, exist_ok=True)
                        tmp = Path(local) / directory.name
                        tmp.mkdir()
                        image = operator_of(library, step).container if "operator" in step else None
                        if image:
                            job["row"]["container"] = image.provenance()
                        try:
                            references = job["references"]
                            axes = ((item.facts.get("reference", {}).get("assembly"),
                                     item.facts.get("binning", {}).get("bin_size"))
                                    for items in job["inputs"].values() for item in items)
                            for assembly, sizes in reference_gc.requested(step["spec"], step["params"],
                                                                          references, axes).items():
                                reference = references[assembly]
                                paths, computed = dict(reference["gc"]), {}
                                for size in sizes:
                                    path, track = gc_tracks.get(reference, size)
                                    paths[size] = str(path)
                                    computed[size] = track["method"]
                                    track = dict(track, assembly=assembly)
                                    used_gc.setdefault((assembly, size), track)
                                    job.setdefault("gc_tracks", []).append(track)
                                references[assembly] = dict(reference, gc=paths, computed_gc=computed)
                            job["context"] = StepContext(directory, tmp, cores, references, receipt["run_id"],
                                                         image.bind(directory, tmp) if image else None)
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
                                                   job["inputs"], step["params"], execution, interpreter)
                            if execution["mode"] == "image":
                                check_payload_mounts([Path(local), *job_paths(spec)])
                            future = runner.submit(spec)
                        except Exception as exc:
                            future = Future()
                            at = time.monotonic()
                            future.set_result((None, error_text(exc), at, at, {}))
                        job["since"] = _now()
                        futures[future] = state, job, cores
                if not futures:
                    break
                mark_running()
                flush()
                completed, _ = wait(futures, return_when=FIRST_COMPLETED)
                for future in completed:
                    state, job, _ = futures.pop(future)
                    current_step = state["step"]
                    finish(state, job, future.result())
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
                            waiter_state["remaining"] -= 1
                            receipt["steps"].append(waiter["row"])
                            continue
                        waiter["row"]["reused_from"] = receipt["run_id"]
                        finish(waiter_state, waiter)
                publish_finished()
                mark_running()
            if receipt["status"] in ('running', 'stopped'):
                current_step = None
                _outputs(library, store, compiled, bindings, run_dir, receipt)
                from hicagent.measure_evidence import trace_outputs
                trace_outputs(receipt, compiled, bindings, store)
                if receipt["status"] == "running":
                    failed = receipt["failed_steps"]
                    every = list(dict.fromkeys(m for f in failed for m in (f["measures"] or [f["item"]])))
                    names = ", ".join(every)
                    if not failed:
                        receipt["status"] = "completed"
                    elif nothing_left(compiled, set(every)) or not receipt["outputs"]:
                        # every quantity asked for failed or was blocked: nothing is delivered, so failed, not partial
                        receipt["status"] = "failed"
                        receipt["hint"] = (f"failed: no quantity was delivered; {names} failed by an internal fault of the "
                                           "engine (no parameter changes it). See failed_steps and errors.")
                    else:
                        receipt["status"] = "partial"
                        # one call that leaves out everything that failed (each step's own `without` leaves out only its)
                        receipt["without"] = call_without(compiled, set(every))
                        receipt["hint"] = (f"partial: {names} failed by an internal fault and was left out; everything that does "
                                           "not need it was computed and delivered. See failed_steps and errors.")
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
    if used_gc:
        receipt["gc_tracks"] = [used_gc[key] for key in sorted(used_gc)]
    if converted := conversion.receipt_rows(store, receipt["steps"]):
        receipt["conversions"] = converted
    receipt["checks"].sort(key=lambda row: (row["check"], row["key"]))
    receipt["finished"] = _now()
    persist()
    flush()
    return receipt
