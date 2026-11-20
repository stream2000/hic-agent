"""A sample's .hic as a cooler, for the operators that read only coolers (D96 route 2; measure-schema DESIGN 10.2 and 10.3).

What the engine does, and where:
- compile (`insert_conversions`): a step whose operator does not list `juicer_hic` in `matrix_formats`, bound to a matrix
  input that holds a sample registered from a .hic (no cooler at that bin size), gets one `hic_to_cooler` step per input
  reference, walking the .hic matrices only. The consumer waits for it (`in.converted`, a reserved key naming the
  conversion's output) and reads the converted cooler in place of the .hic matrix (`swaps`, applied by bind_inputs).
  Without the operator in the library the old refusal stands (compiler, "matrix format the operator does not read").
- run: the conversion is an ordinary step (reuse key = operator version, .hic content hash, bin size, normalization
  parameter), and its object is also kept in the content-addressed `conversion_store` named in the engine config
  (`conversion_store` / HICAGENT_CONVERSION_STORE; unset = the workspace's own store only), so a second workspace copies
  it instead of balancing again.
- receipt: `conversions: [{sample, bin_size, from: {object_id, sha256}, to, tool, image, normalization}]`, and one
  methods line per conversion.
- check 1 (`weight_refusals`): a weight column named KR, VC, VC_SQRT or SCALE, or one that carries `divisive_weights`,
  is never handed to a call that multiplies counts by it. The converter writes no such column (check 2 is in the
  operator)."""
from __future__ import annotations

import json
import shutil
import uuid
from pathlib import Path

from .schema import sha256_file, sha256_json
from .value_expansion import slot_kinds

OPERATOR = 'hic_to_cooler'
CONVERTED = 'converted'
DIVISIVE_NAMES = ('KR', 'VC', 'VC_SQRT', 'SCALE')
FORMAT = 'juicer_hic'


def _refs(binding):
    if isinstance(binding, dict):
        binding = binding['from']
    return list(binding) if isinstance(binding, list) else [binding]


def is_hic_matrix(identity):
    return (identity.get('type') == 'matrix'
            and identity.get('facts', {}).get('matrix_format', {}).get('value') == FORMAT)


def _slot(spec):
    return spec if isinstance(spec, dict) else {'type': spec}


def _synthetic_name(ref, taken):
    base = 'hic_' + ref.replace('.', '_')
    name, n = base, 1
    while name in taken:
        n += 1
        name = f'{base}_{n}'
    return name


def insert_conversions(library, steps, inputs, store, taken):
    """(steps, {synthetic input name: .hic matrix ids, source input reference}).

    `steps` get the conversion steps in front and `in.converted` on the consumers. `taken` holds the names already used
    by inputs and steps. Only direct query inputs are converted, as only they are checked for their format."""
    if OPERATOR not in library.operators:
        return steps, {}
    extra, made, consumers = {}, {}, {}
    for step in steps:
        if "operator" not in step or step["operator"] not in library.operators:
            continue
        # the formats of the method the step runs (an operator with methods; hicagent.library.load)
        spec = library.operators[step["operator"]].for_params(step.get("params")).spec
        if FORMAT in (spec.get("matrix_formats") or []):
            continue
        incoming = step["in"]
        if not isinstance(incoming, dict):
            incoming = dict(zip(spec["inputs"], incoming))
        needed = []
        for slot, binding in incoming.items():
            if slot not in spec["inputs"] or "matrix" not in slot_kinds(_slot(spec["inputs"][slot])["type"]):
                continue
            for ref in _refs(binding):
                ids = [] if ref not in inputs else [o for o in inputs[ref] if _hic(store, o)]
                if ids:
                    needed.append(ref)
                    if ref not in made:
                        name = _synthetic_name(ref, taken | set(extra))
                        extra[name] = (ids, ref)
                        made[ref] = name
        if needed:
            step["in"] = incoming
            consumers[step["id"]] = list(dict.fromkeys(needed))
    if not made:
        return steps, {}
    conversion_steps = []
    for ref, name in made.items():
        sid = f'{OPERATOR}__{name}'
        conversion_steps.append({"id": sid, "operator": OPERATOR, "in": {"matrix": name}, "for_each": name,
                                 "params": {}, "param_refs": {}, "inserted": "conversion"})
        taken.add(sid)
    for step in steps:
        if step["id"] in consumers:
            step["in"][CONVERTED] = [f'{OPERATOR}__{made[ref]}.matrix' for ref in consumers[step["id"]]]
    return conversion_steps + steps, extra


def _hic(store, object_id):
    try:
        return is_hic_matrix(store.get(object_id))
    except (KeyError, FileNotFoundError):
        return False


def swaps(step, bindings, store):
    """{.hic matrix id: converted cooler id} for the conversions a step waits for (`in.converted`)."""
    out = {}
    for ref in _refs(step["in"].get(CONVERTED) or []):
        for oid in bindings.get(ref, []):
            source = store.get(oid).get("facts", {}).get("converted_from", {}).get("value") or {}
            if source.get("object_id"):
                out[source["object_id"]] = oid
    return out


def weight_refusals(spec, params, matrices):
    """[(what, hint)] for a weight column the step would multiply counts by that cooler reads divisively (KR, VC,
    VC_SQRT; the attribute divisive_weights) or that no reader flags (SCALE, silently wrong by v_i*v_j)."""
    name = params.get("weight")
    if "weight" not in (spec.get("params") or {}) or not isinstance(name, str):
        return []
    why = None
    if name in DIVISIVE_NAMES:
        why = (f"the column {name} is a Juicer normalization vector; "
               + ("cooler reads it divisively (balanced = raw / (v_i*v_j)) and cooltools raises for it"
                  if name != "SCALE" else "no reader flags it, so cooltools would silently multiply counts by it, wrong by v_i*v_j"))
    else:
        for obj in matrices:
            attrs = (obj.get("facts", {}).get("weights", {}).get("value") or {}).get(name)
            if isinstance(attrs, dict) and attrs.get("divisive_weights"):
                why = f"the column {name} of {obj['object_id']} carries divisive_weights (balanced = raw / (v_i*v_j))"
                break
    if why is None:
        return []
    return [(f"weight column {name} is divisive",
             f"weight={name!r} would be handed to a call that multiplies counts by the weight; {why}. Use a multiplicative "
             "weight: `weight` (ICE, what a .hic is balanced with when it is converted to a cooler), or a Juicer vector "
             "stored as its reciprocal (juicer_kr_mult).")]


# ---- the content-addressed store shared by workspaces ----------------------------------------------------------------

# What the converted object says of its sample and of its .hic matrix: the dataset's, not the conversion's, so a stored
# conversion does not carry it to another workspace (it is taken from that workspace's own .hic matrix instead).
LINEAGE = ('members', 'source_samples', 'pooled', 'biological_replicate_status', 'map_kind', 'merged_from',
           'alignment_stats', 'batch')


def store_root(config):
    """The configured conversion store, or None (then only the workspace keeps its conversions)."""
    return config.path("conversion_store")


def store_key(step, hic_hash, bin_size):
    """Converter version, .hic content hash, bin size and normalization: nothing of the dataset or the workspace."""
    return sha256_json({"converter": step["version"], "hic": hic_hash, "bin_size": int(bin_size),
                        "normalization": step["params"].get("normalization")})


def key_of(store, step, hic_id):
    identity = store.get(hic_id)
    return store_key(step, identity["content"]["hash"], identity["facts"]["binning"]["value"]["bin_size"])


def _portable(facts):
    facts = {k: v for k, v in facts.items() if k not in LINEAGE}
    facts["converted_from"] = {k: v for k, v in facts["converted_from"].items() if k != "object_id"}
    return facts


def _retarget(facts, hic_id, identity):
    facts = dict(facts, converted_from=dict(facts["converted_from"], object_id=hic_id))
    for name in LINEAGE:
        if name in identity["facts"]:
            facts[name] = identity["facts"][name]["value"]
    return facts


class ConversionStore:
    """<root>/<key[:2]>/<key>/{entry.json, data/}: written aside and renamed, never changed; a reader checks every hash."""

    def __init__(self, root):
        self.root = Path(root)

    def entry(self, key):
        digest = key.split(":")[-1]
        return self.root / digest[:2] / digest

    def find(self, key, hic_id, identity):
        """(main file name, facts for this workspace's .hic matrix, stats, {relative path: stored file}) or None."""
        entry = self.entry(key)
        record = entry / "entry.json"
        if not record.is_file():
            return None
        data = json.loads(record.read_text())
        files = {rel: entry / "data" / rel for rel in data["hashes"]}
        if any(not path.is_file() or sha256_file(path) != data["hashes"][rel] for rel, path in files.items()):
            return None
        return data["main"], _retarget(data["facts"], hic_id, identity), data["stats"], files

    def put(self, key, data_dir, main, facts, stats):
        """Keep a finished conversion (its object's data directory) under `key`; an existing entry is the same bytes."""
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
            (aside / "entry.json").write_text(json.dumps({"main": main, "hashes": hashes, "facts": _portable(facts),
                                                          "stats": stats}, sort_keys=True, indent=1))
            try:
                aside.rename(entry)
            except OSError:
                if not (entry / "entry.json").is_file():   # another workspace stored the same key first: same bytes
                    raise
        finally:
            shutil.rmtree(aside, ignore_errors=True)
        return entry


def receipt_rows(store, rows):
    """The receipt's `conversions` from the finished jobs of conversion steps (also the reused ones)."""
    out = []
    for row in rows:
        if row.get("operator") != OPERATOR or row.get("status") != "completed" or not row.get("outputs"):
            continue
        (source,) = row["inputs"]["matrix"]
        target = store.get(row["outputs"][0])
        facts = {k: v["value"] for k, v in target["facts"].items()}
        converter = facts.get("converter", {})
        out.append({"sample": facts.get("sample"), "bin_size": facts.get("converted_from", {}).get("bin_size"),
                    "from": {"object_id": source, "sha256": store.get(source)["content"]["hash"]},
                    "to": row["outputs"][0], "tool": f"{converter.get('tool')} {converter.get('version')}",
                    "balance_tool": f"{converter.get('balance_tool')} {converter.get('balance_version')}",
                    "image": converter.get("image_digest") or converter.get("image"),
                    "normalization": facts.get("normalization"),
                    "reused": bool(row.get("reused_from"))})
    return sorted(out, key=lambda r: (str(r["sample"]), r["bin_size"] or 0))


def methods_lines(conversions):
    return [f"{c['sample']}: converted from .hic with {c['tool']} ({c['normalization']}, cooler balance defaults)"
            for c in conversions]
