"""A sample's .hic as a cooler, for the operators that read only coolers (D96 route 2; measure-schema DESIGN 10.2 and 10.3).

What the engine does, and where:
- compile (`planner.converters.insert_by_type`, from the converter's `converts:` and the readers' `needs:`): a step whose operator (or script step) does not list `juicer_hic` in `matrix_formats`, bound to a matrix
  input holding a sample registered from a .hic, waits for `hic_to_cooler`. The plan converts each map with the columns
  its readers need. Each consumer waits for the required conversion outputs
  (`in.converted`) and reads the coolers in place of the .hic inputs (`swaps`, applied by bind_inputs).
  Without the operator in the library the old refusal stands (compiler, "matrix format the operator does not read").
- run: the conversion is an ordinary step (reuse key = operator version, .hic content hash, bin size, normalization
  parameter), and its object is also kept in the content-addressed `conversion_store` named in the engine config
  (`conversion_store` / HICAGENT_CONVERSION_STORE; unset = the workspace's own store only), so a second workspace copies
  it instead of balancing again.
- receipt: `conversions: [{sample, bin_size, from: {object_id, sha256}, to, tool, image, normalization}]`, and one
  methods line per conversion, including any carried Juicer weights.
- check 1 (`weight_refusals`): a weight column named KR, VC, VC_SQRT or SCALE, or one that carries `divisive_weights`,
  is never handed to a call that multiplies counts by it. The converter writes no such column (check 2 is in the
  operator)."""
from __future__ import annotations

from . import contract
from .schema import sha256_json
from .step_store import ContentStore

OPERATOR = 'hic_to_cooler'
CONVERTED = 'converted'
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


def swaps(step, bindings, store):
    """{source matrix id: its replacement id} for the steps a step waits for (`in.converted`): a .hic matrix and its
    converted cooler (converted_from), or a registered matrix and the engine's rebalanced copy (planner.converters.insert_triggered: the
    one entry of source_matrices that rebalance_matrix records)."""
    out = {}
    for ref in _refs(step["in"].get(CONVERTED) or []):
        for oid in bindings.get(ref, []):
            facts = store.get(oid).get("facts", {})
            source = (facts.get("converted_from", {}).get("value") or {}).get("object_id")
            if not source and is_rebalance(ref.split(".")[0]):
                sources = facts.get("source_matrices", {}).get("value") or []
                source = sources[0] if len(sources) == 1 else None
            if source:
                out[source] = oid
    return out


# ---- the engine's rebalance of a layer whose stored weights are unusable (D149, 11-24; the caller's rebalance_samples before) --

REBALANCE = 'rebalance_matrix'


def is_rebalance(step_id):
    """Whether a step is the rebalance planner.converters.insert_triggered put in front of the consumers (by its id)."""
    return str(step_id).startswith(REBALANCE + "__")


def rebalance_note(identity):
    """The run's Data: line for one rebalanced matrix: what was rebalanced and whether its balance converged."""
    facts = identity.get("facts", {})
    sample = facts.get("sample", {}).get("value")
    size = (facts.get("binning", {}).get("value") or {}).get("bin_size")
    columns = facts.get("weights", {}).get("value") or {}
    converged = {column: (attrs or {}).get("converged") for column, attrs in columns.items()}
    said = ", ".join(f"{column} converged {str(value).lower() if isinstance(value, bool) else value}"
                     for column, value in converged.items()) or "convergence not recorded"
    return (f"{sample} at {size} bp: the engine rebalanced it with cooler balance defaults, store_final: {said}")


def rebalance_line(dataset, sample, size):
    """The plan's Data: line for a layer the engine rebalances because its stored weights are unusable."""
    columns = ", ".join(dataset.nan_weights.get((sample, size), ()))
    sizes = ", ".join(map(str, dataset.usable_sizes()))
    return (f"the stored balance of {sample} at {size} bp is unusable (the weight column {columns} has no finite value: the balance "
            "did not converge and its weights were stored as NaN); the engine rebalanced it with cooler balance defaults, "
            "keeping the final weights (--convergence-policy store_final). To avoid it: leave the sample out "
            f'(exclude_samples=["{sample}"])'
            + (f" or use a bin size where its stored weights are usable (bin_size one of: {sizes})." if sizes else "."))


def rebalance_asked_line(sample, size):
    """The plan's Data: line for a usable layer the caller asked the engine to rebalance (rebalance_samples)."""
    return (f"{sample} is in rebalance_samples: the engine rebalanced its layer at {size} bp with cooler balance defaults, "
            "keeping the final weights (--convergence-policy store_final), in place of the stored weights.")


def rebalance_targets(dataset, store, inputs, asked):
    """(matrix ids to rebalance, plan lines). A matrix is rebalanced when its registered layer has weights that are all
    NaN (Dataset.nan_weights), whether or not the caller named its sample (D149), and when the caller names its sample in
    rebalance_samples, at every bin size the plan reads, whatever its stored weights. A named sample the plan does not read
    is said, not rebalanced."""
    asked = list(dict.fromkeys(asked or []))
    read, targets, nan_weights = {}, [], getattr(dataset, "nan_weights", {})
    for oid in dict.fromkeys(o for ids in inputs.values() for o in ids):
        try:
            identity = store.get(oid)
        except (KeyError, FileNotFoundError):
            continue
        facts = identity.get("facts", {})
        sample = facts.get("sample", {}).get("value")
        size = (facts.get("binning", {}).get("value") or {}).get("bin_size")
        if identity.get("type") != "matrix" or sample is None or size is None or is_hic_matrix(identity):
            continue
        unusable = (sample, int(size)) in nan_weights
        read.setdefault(sample, {}).setdefault(int(size), unusable)
        if unusable or sample in asked:
            targets.append(oid)
    lines = []
    for sample in sorted(read):
        for size, unusable in sorted(read[sample].items()):
            if unusable:
                lines.append(rebalance_line(dataset, sample, size))
            elif sample in asked:
                lines.append(rebalance_asked_line(sample, size))
    lines.extend(f"rebalance_samples names {sample}, whose matrices this plan does not read: nothing rebalanced"
                 for sample in asked if not read.get(sample))
    return targets, lines


def weight_refusals(spec, params, matrices):
    """[(what, hint)] for a weight column the step would multiply counts by that cooler reads divisively (KR, VC,
    VC_SQRT; the attribute divisive_weights) or that no reader flags (SCALE, silently wrong by v_i*v_j)."""
    name = params.get("weight")
    if "weight" not in (spec.get("params") or {}) or not isinstance(name, str):
        return []
    why = None
    if contract.is_divisive(name):
        why = (f"the column {name} is a Juicer normalization vector; "
               + ("cooler reads it divisively (balanced = raw / (v_i*v_j)) and cooltools raises for it"
                  if name != "SCALE" else "no reader flags it, so cooltools would silently multiply counts by it, wrong by v_i*v_j"))
    else:
        for obj in matrices:
            if contract.of_identity(obj).is_divisive(name):
                why = f"the column {name} of {obj['object_id']} carries divisive_weights (balanced = raw / (v_i*v_j))"
                break
    if why is None:
        return []
    return [(f"weight column {name} is divisive",
             f"weight={name!r} would be handed to a call that multiplies counts by the weight; {why}. Use a multiplicative "
             "weight: `weight` (ICE, what a .hic is balanced with when ICE runs), or a Juicer vector "
             "stored as its reciprocal: juicer_scale_mult (SCALE), juicer_kr_mult (KR), juicer_gw_kr_mult "
             "(genome-wide KR), or juicer_vc_mult (VC), present when the .hic lists that vector at this bin size.")]


# ---- the content-addressed store shared by workspaces ----------------------------------------------------------------

# What the converted object says of its sample and of its .hic matrix: the dataset's, not the conversion's, so a stored
# conversion does not carry it to another workspace (it is taken from that workspace's own .hic matrix instead).
LINEAGE = (*contract.LINEAGE_FIELDS, 'alignment_stats', 'batch')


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


def receipt_rows(store, rows, plan_steps=None):
    """The receipt's `conversions` from the finished jobs of conversion steps (also the reused ones)."""
    stored_by_step = {step["id"]: step.get("stored_vectors") or {}
                      for step in (plan_steps or ()) if step.get("operator") == OPERATOR}
    out = []
    for row in rows:
        if row.get("operator") != OPERATOR or row.get("status") != "completed" or not row.get("outputs"):
            continue
        (source,) = row["inputs"]["matrix"]
        target = store.get(row["outputs"][0])
        facts = {k: v["value"] for k, v in target["facts"].items()}
        converter = facts.get("converter", {})
        carried = list(facts.get("carried_weights") or {})
        chosen = stored_by_step.get(row.get("id"), {}).get(source) or {}
        out.append({"sample": facts.get("sample"), "bin_size": facts.get("converted_from", {}).get("bin_size"),
                    "from": {"object_id": source, "sha256": store.get(source)["content"]["hash"]},
                    "to": row["outputs"][0], "tool": f"{converter.get('tool')} {converter.get('version')}",
                    **({"balance_tool": f"{converter['balance_tool']} {converter.get('balance_version')}"}
                       if converter.get("balance_tool") else {}),
                    "image": converter.get("image_digest") or converter.get("image"),
                    "normalization": facts.get("normalization"),
                    **({"vector": chosen["vector"]} if chosen.get("vector") else {}),
                    **({"weight_column": chosen["column"]} if chosen.get("column") else {}),
                    **({"fallback_reason": chosen["fallback_reason"]} if chosen.get("fallback_reason") else {}),
                    **({"carried_weights": carried} if carried else {}),
                    # restored from another workspace's store counts as reused too (B1, 11-20): where from says which
                    "reused": bool(row.get("reused_from") or row.get("conversion_store") or row.get("step_store")),
                    "reused_from": ("this workspace" if row.get("reused_from") else
                                    "conversion_store" if row.get("conversion_store") else
                                    "step_store" if row.get("step_store") else None)})
    return sorted(out, key=lambda r: (str(r["sample"]), r["bin_size"] or 0))


def methods_lines(conversions):
    lines = []
    for conversion in conversions:
        normalization = conversion['normalization']
        vector = conversion.get('vector')
        column = conversion.get('weight_column')
        if normalization == 'juicer' and vector and vector != 'ICE':
            description = f'stored {vector}' + (f' ({column})' if column else '') + '; no ICE re-balance'
        elif normalization == 'ICE' and conversion.get('fallback_reason'):
            description = f"ICE, cooler balance defaults ({conversion['fallback_reason']})"
        else:
            description = {'raw': 'raw counts', 'juicer': 'raw counts and available Juicer weights'}.get(
                normalization, f'{normalization}, cooler balance defaults')
        line = f"{conversion['sample']}: converted from .hic with {conversion['tool']} ({description})"
        if carried := conversion.get("carried_weights"):
            line += f". Carried Juicer weights: {', '.join(carried)}"
        lines.append(line)
    return lines
