"""A sample's .hic as a cooler, for the operators that read only coolers (D96 route 2; measure-schema DESIGN 10.2 and 10.3).

What the engine does, and where:
- compile (`insert_conversions`): a step whose operator does not list `juicer_hic` in `matrix_formats`, bound to a matrix
  input that holds a sample registered from a .hic (no cooler at that bin size), waits for one `hic_to_cooler` step that
  walks every .hic matrix the converting steps read, each once, however many inputs name it (B3: one sample set bound as
  hic_matrices, hic_reference_matrices and hic_qc_matrices was three steps and 22 jobs for 8 files). The consumer waits for it (`in.converted`, a reserved key naming the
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

from .schema import sha256_json
from .step_store import ContentStore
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
    """(steps, {synthetic input name: (.hic matrix ids, source input references)}).

    `steps` get the conversion step in front and `in.converted` on the consumers. `taken` holds the names already used
    by inputs and steps. Only direct query inputs are converted, as only they are checked for their format."""
    if OPERATOR not in library.operators:
        return steps, {}
    ids, refs, consumers = {}, [], []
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
        needed = False
        for slot, binding in incoming.items():
            if slot not in spec["inputs"] or "matrix" not in slot_kinds(_slot(spec["inputs"][slot])["type"]):
                continue
            for ref in _refs(binding):
                found = [] if ref not in inputs else [o for o in inputs[ref] if _hic(store, o)]
                if found:
                    needed = True
                    if ref not in refs:
                        refs.append(ref)
                    ids.update(dict.fromkeys(found))
        if needed:
            step["in"] = incoming
            consumers.append(step)
    if not ids:
        return steps, {}
    # one step over every .hic matrix read: the conversion of a matrix does not depend on which input named it
    name = _synthetic_name(refs[0] if len(refs) == 1 else 'inputs', set(taken))
    sid = f'{OPERATOR}__{name}'
    taken.add(sid)
    for step in consumers:
        step["in"][CONVERTED] = [f'{sid}.matrix']
    conversion = {"id": sid, "operator": OPERATOR, "in": {"matrix": name}, "for_each": name,
                  "params": {}, "param_refs": {}, "inserted": "conversion"}
    return [conversion] + steps, {name: (list(ids), refs)}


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
    """The configured conversion store; else `conversions/` in the step store (one setting keeps both); else None (then
    only the workspace keeps its conversions)."""
    root = config.path("conversion_store")
    if root is None and config.path("step_store") is not None:
        root = config.path("step_store") / "conversions"
    return root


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


class ConversionStore(ContentStore):
    """step_store.ContentStore's layout; an entry keeps the converted object's data directory, its main file, its
    portable facts and stats. Entries written before the shared class have the same layout."""

    def find(self, key, hic_id, identity):
        """(main file name, facts for this workspace's .hic matrix, stats, {relative path: stored file}) or None."""
        found = super().find(key)
        if found is None:
            return None
        data, files = found
        return data["main"], _retarget(data["facts"], hic_id, identity), data["stats"], files

    def put(self, key, data_dir, main, facts, stats):
        """Keep a finished conversion (its object's data directory) under `key`; an existing entry is the same bytes."""
        return super().put(key, data_dir, {"main": main, "facts": _portable(facts), "stats": stats})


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
                    # restored from another workspace's store counts as reused too (B1, 11-20): where from says which
                    "reused": bool(row.get("reused_from") or row.get("conversion_store") or row.get("step_store")),
                    "reused_from": ("this workspace" if row.get("reused_from") else
                                    "conversion_store" if row.get("conversion_store") else
                                    "step_store" if row.get("step_store") else None)})
    return sorted(out, key=lambda r: (str(r["sample"]), r["bin_size"] or 0))


def methods_lines(conversions):
    return [f"{c['sample']}: converted from .hic with {c['tool']} ({c['normalization']}, cooler balance defaults)"
            for c in conversions]
