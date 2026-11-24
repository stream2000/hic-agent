"""Typed converters (stage 2.2-f): the steps the planner inserts between a bound object and a reader that does not accept it.

A converter operator declares what it converts in its asset spec (`converts:`); a reader declares what it needs of the
conversion (`needs:`). Nothing here names an operator or a normalization:

- `converts: {from: <matrix format>, to: <format>, param: <the parameter that chooses the mode>, order: [<modes, lightest
  first>], carries: {<mode>: [<weight columns that mode supplies>]}, balance_param: <caller mode param>, stored_columns:
  {<stored vector>: <carried column>}}` converts the objects of format `from` for the readers that do not list `from` in
  their `matrix_formats`. Each mode supplies the columns of the lighter ones, so the mode of a conversion is the highest
  any reader of the object needs (`order`); the last mode is the converter's default and is not written in the step's
  params or its id.
- When `balance_param` is not explicitly set to `"ice"`, a reader of the default balancing column (`weight`) whose input
  holds a usable stored vector at the step's resolution (the first in the format reader's `vector_order` listed at that
  resolution and finite on the used bins) points its weight parameter at the carried reciprocal column (`stored_columns`)
  so the conversion runs in the lighter carried mode without re-balancing. When no stored vector is usable, or when
  `balance_param` asks for `"ice"`, the conversion falls back to the default balancing mode (ICE) with a note.
- `converts: {from: <format>, to: <format>, trigger: param:<p>, skip_when: {<reader field>: <value>}}` converts, in place,
  the objects that parameter `p` names and the plan's data makes unusable (`targets`); it feeds every reader except those whose
  declaration matches `skip_when`.
- a reader's `conversion_normalization: <mode>` fixes its mode; `conversion_weight_param: <name>` takes it from that
  parameter's value through `carries`; a reader that says neither reads the `weight` parameter the same way. These two are the
  reader's `needs` of the design; they keep their names because an operator's version hashes them (renaming them would
  change every reader's version and reuse keys).

Inserted step ids, `inserted:` marks and `for_each` names are those the engine always gave, so plans and reuse keys are the
same. The conversion store (`conversion.ConversionStore`) is a cache and type-neutral; it stays in conversion.py."""
from __future__ import annotations

from .. import contract
from ..conversion import CONVERTED, _refs, _slot, _synthetic_name
from ..value_expansion import replace_parameters, slot_kinds


def edges(library):
    """The converter operators of the library as {operator name: its `converts` declaration}. Two operators converting
    the same pair of formats, or two triggered by the same parameter, are a library error."""
    out, seen = {}, {}
    for name, operator in library.operators.items():
        declared = operator.spec.get("converts")
        if not declared:
            continue
        key = (declared.get("from"), declared.get("to"), declared.get("trigger"))
        if key in seen:
            raise ValueError(f"{name} and {seen[key]} both convert {key[0]} to {key[1]}"
                             + (f" on {key[2]}" if key[2] else "") + "; the planner takes one edge per pair")
        seen[key] = name
        out[name] = declared
    return out


def _by_type(library):
    """(operator name, declaration) of the one converter of a format-changing edge, or None."""
    for name, declared in edges(library).items():
        if "trigger" not in declared:
            return name, declared
    return None


def _format(store, object_id):
    try:
        identity = store.get(object_id)
    except (KeyError, FileNotFoundError):
        return None
    if identity.get("type") != "matrix":
        return None
    return identity.get("facts", {}).get("matrix_format", {}).get("value")


def _reader_spec(library, step, params):
    """The spec a step reads its inputs by (a script step declares them inline), or None when it is no reader."""
    if "script" in step and isinstance(step.get("inputs"), dict):
        # a script step reads coolers unless it declares matrix_formats, as an operator does (gap-fill 11-21: a .hic-only
        # sample reached a script's cooler.Cooler(obj.uri) and failed there, after compile passed)
        return {"inputs": step["inputs"], "matrix_formats": step.get("matrix_formats"), "params": step.get("parameters") or {}}
    if step.get("operator") in library.operators:
        # the formats of the method the step runs (an operator with methods; hicagent.library.load)
        return library.operators[step["operator"]].for_params(params).spec
    return None


def _matrix_refs(spec, incoming):
    for slot, binding in incoming.items():
        if slot in spec["inputs"] and "matrix" in slot_kinds(_slot(spec["inputs"][slot])["type"]):
            yield from _refs(binding)


def _weight_param(spec):
    """(param name, declaration) of a reader whose balancing column can be directed to a carried stored vector, else (None, None)."""
    if "conversion_normalization" in spec:
        return None, None
    name = spec.get("conversion_weight_param", "weight")
    params = spec.get("params") or {}
    if name not in params:
        return None, None
    return name, params[name]


def _carrying_mode(column, declared):
    for mode, columns in (declared.get("carries") or {}).items():
        if column in columns:
            return mode
    return declared["order"][-1]


def _step_chroms(spec, params):
    """Chromosomes a step reads from its resolved parameters (chroms list and region/locus params), or () for whole genome."""
    from ..compiler import REGION_FORMS, region_parts
    out = []
    if isinstance(params.get("chroms"), list):
        out.extend(str(c) for c in params["chroms"] if c)
    for name, declaration in (spec.get("params") or {}).items():
        kind = declaration.get("type") if isinstance(declaration, dict) else None
        value = params.get(name)
        if isinstance(kind, str) and kind in REGION_FORMS and isinstance(value, str):
            if parts := region_parts(value, kind):
                out.append(parts[0])
        elif name in ("region", "region2", "viewpoint") and isinstance(value, str) and value.strip():
            chrom = value.strip().split(":", 1)[0]
            if chrom:
                out.append(chrom)
    return tuple(dict.fromkeys(out))


def _walks_matrix(step, spec, incoming):
    """True when `for_each` walks the step's matrix slot(s) one object per job (no unwalked or `all: true` matrix slot)."""
    each = step.get("for_each")
    if not each:
        return False
    saw = False
    for slot, binding in incoming.items():
        if slot not in spec["inputs"] or "matrix" not in slot_kinds(_slot(spec["inputs"][slot])["type"]):
            continue
        saw = True
        if isinstance(binding, dict) and binding.get("all"):
            return False
        refs = _refs(binding)
        if any(r != each for r in refs):
            return False
    return saw


def stored_vector_choice(store, oid, declared, chroms=()):
    """Choose the stored normalization vector for one converted matrix object, following the format reader's native
    `vector_order` (e.g. SCALE, then KR).

    Usable = listed in the file's footer at the object's bin size (or declared normalizations when no file is readable on
    disk) AND, when the file is readable on disk, finite (and positive) on the used chromosomes (`chroms`, or all non-empty
    chromosomes of the matrix when `chroms` is empty). Returns a plain-data record with `vector`, `column`, `table`,
    `order`, `sample`, `bin_size` and `reason` (None when usable)."""
    identity = store.get(oid)
    held = contract.of_identity(identity)
    stored_columns = declared.get("stored_columns") or {}
    reader_order = tuple(contract.reader(held.format).vector_order)
    order = tuple(v for v in reader_order if v in stored_columns)
    bin_size = held.bin_size
    sample = held.sample or oid
    table = held.vector_table(bin_size)
    available = table["held"]
    reasons = []
    used = None
    for vec in order:
        if vec not in available:
            continue
        if table["footer"] is not None:
            if used is None:
                if chroms:
                    used = tuple(held.spell(list(chroms)))
                else:
                    empty = held.empty_chroms() or set()
                    sizes = held.sizes()
                    used = tuple(c for c in sizes if contract.key(c) not in empty) if sizes else ()
            ff = held.finite_fraction(vec, bin_size, used)
            if ff is None:
                where = ", ".join(used) if used else "used bins"
                reasons.append(f"stored {vec} has no readable vector on {where} at {bin_size} bp")
                continue
            bad = [c for c, frac in (ff.get("per_unit") or {}).items() if frac is None or frac <= 0]
            if ff["n_finite"] <= 0 or bad:
                where = ", ".join(bad) if bad else (", ".join(used) if used else "used bins")
                reasons.append(f"stored {vec} is non-finite on {where} at {bin_size} bp")
                continue
        return dict(oid=oid, sample=sample, bin_size=bin_size, vector=vec, column=stored_columns[vec],
                    table=table, order=order, reason=None)
    if not reasons:
        wanted = " or ".join(order) if order else "stored"
        have = ", ".join(available) or "none"
        at = f" at {bin_size} bp" if bin_size is not None else ""
        reasons.append(f"no stored {wanted} vector{at} (file holds: {have})")
    return dict(oid=oid, sample=sample, bin_size=bin_size, vector=None, column=None,
                table=table, order=order, reason="; ".join(reasons))


def mode_needed(spec, params, declared):
    """The conversion mode a reader of the converted objects needs, by its declaration and the converter's: a fixed
    `conversion_normalization`, else the value of the weight parameter it reads (`conversion_weight_param`, `weight` when
    it names none) taken through the converter's `carries` (the mode that supplies that column); a value no mode carries needs
    the converter's default. The unweighted value (`carries` of the first mode) counts only for a reader that names its
    weight parameter: one that does not keeps the default."""
    order, carries = declared["order"], declared.get("carries") or {}
    if "conversion_normalization" in spec:
        return spec["conversion_normalization"]
    named = "conversion_weight_param" in spec
    name = spec.get("conversion_weight_param", "weight")
    declaration = spec.get("params", {}).get(name, {})
    weight = params.get(name, declaration.get("default", "weight"))
    if weight == "by_input":
        weight = declaration.get("converted_hic_weight", "weight")
    for mode, columns in carries.items():
        if weight in columns and (named or mode != order[0]):
            return mode
    return order[-1]


def reader_needs(library, step, inputs, store, values=None):
    """(matrix bindings, the objects to convert by input reference, the mode the reader needs): what a step reading
    converted objects waits for. Nothing to convert is ({}, {}, None) (or the step's bindings and {} when it reads none)."""
    found = _by_type(library)
    params = replace_parameters(step.get("params") or {}, values or {})
    if found is None:
        return {}, {}, None
    _, declared = found
    spec = _reader_spec(library, step, params)
    if spec is None or declared["from"] in (spec.get("matrix_formats") or []):
        return {}, {}, None
    incoming = step["in"]
    if not isinstance(incoming, dict):
        incoming = dict(zip(spec["inputs"], incoming))
    needed = {}
    for ref in _matrix_refs(spec, incoming):
        held = [o for o in inputs.get(ref, ()) if _format(store, o) == declared["from"]]
        if held:
            needed[ref] = held
    if not needed:
        return incoming, needed, None
    return incoming, needed, mode_needed(spec, params, declared)


def _record_choices(choices, conversions, converted_inputs, oid_decisions, balance_param, balance_mode):
    """Populate `choices` with `vector_choices` rows, `notes`, `basis` and `vectors` for plan/receipt reporting."""
    vector_rows_out, notes, basis_parts, all_vectors = [], [], [], []
    seen_notes = set()

    def add_note(text):
        if text and text not in seen_notes:
            seen_notes.add(text)
            notes.append(text)

    for conv in conversions:
        sid = conv["id"]
        mode = conv["params"].get("normalization", "ICE")
        oids = converted_inputs[conv["for_each"]][0]
        # Group objects on this conversion step by (vector, column, bin_size, fallback, reason)
        groups = {}
        stored_meta = {}
        for oid in oids:
            dec = oid_decisions.get(oid)
            if dec is None:
                continue
            if mode == "ICE" and dec.get("vector") is not None and dec.get("mode") != "ICE":
                # Another consumer forced ICE on this object (e.g. a heterogeneous multi-matrix step)
                eff_vec, eff_col = "ICE", "weight"
                eff_fb = True
                eff_reason = dec.get("ice_reason") or "another consumer requires cooler ICE weight"
            else:
                eff_vec = dec.get("vector") or ("ICE" if mode == "ICE" else mode)
                eff_col = dec.get("column") or ("weight" if mode == "ICE" else None)
                eff_fb = bool(dec.get("fallback"))
                eff_reason = dec.get("reason")
            stored_meta[oid] = {"vector": eff_vec, "column": eff_col,
                                **({"fallback_reason": eff_reason} if eff_fb and eff_reason else {})}
            key = (eff_vec, eff_col, dec.get("bin_size"), eff_fb, eff_reason, bool(dec.get("explicit_ice")))
            groups.setdefault(key, []).append(dec)
        if stored_meta:
            conv["stored_vectors"] = stored_meta
        for (vec, col, bin_size, fallback, reason, explicit_ice), items in groups.items():
            samples = list(dict.fromkeys(str(it["sample"]) for it in items))
            tables = {str(it["sample"]): it["table"] for it in items if it.get("table") is not None}
            vrows = contract.vector_rows(tables, vec if vec not in ("ICE", "raw") else None) if tables else []
            all_vectors.extend(vrows)
            order = items[0].get("order") or ()
            at = f" at {bin_size} bp" if bin_size is not None else ""
            if explicit_ice:
                basis = f"converted .hic uses cooler ICE (weight){at} for {', '.join(samples)} ({balance_param}=\"ice\" requested)"
                hint = f"{sid}: {basis}."
                vector_rows_out.append(dict(
                    step=sid, param=balance_param or "normalization", route="converted_hic",
                    value="ICE", column="weight", bin_size=bin_size, samples=samples, basis=basis, hint=hint,
                    origin="caller",
                    inputs=dict(params={balance_param: balance_mode} if balance_param else {},
                                facts=["hic.footer_vectors", "registry.normalizations"], vectors=vrows)))
                basis_parts.append(f"ICE (weight){at} for {', '.join(samples)} (explicit request)")
            elif fallback:
                basis = f"converted .hic falls back to cooler ICE (weight){at} for {', '.join(samples)}: {reason}"
                hint = f"{sid}: {basis}."
                vector_rows_out.append(dict(
                    step=sid, param=balance_param or "normalization", route="converted_hic",
                    value="ICE", column="weight", bin_size=bin_size, samples=samples, fallback=True,
                    basis=basis, hint=hint, origin="rule:converted_hic_vector",
                    inputs=dict(params={balance_param: balance_mode} if balance_param else {},
                                facts=["hic.footer_vectors", "registry.normalizations"], vectors=vrows)))
                add_note(f"{', '.join(samples)}{at}: converted .hic fell back to cooler ICE (weight) because {reason}.")
                basis_parts.append(f"ICE fallback (weight){at} for {', '.join(samples)}: {reason}")
            elif vec and vec not in ("ICE", "raw") and col:
                order_text = ", ".join(order)
                basis = (f"converted .hic uses stored {vec} ({col}){at} for {', '.join(samples)}"
                         + (f" (native order: {order_text}; no ICE re-balance)" if order_text else " (no ICE re-balance)"))
                opt = f"; give {balance_param}=\"ice\" for cooler ICE" if balance_param else ""
                hint = f"{sid}: {basis}{opt}."
                vector_rows_out.append(dict(
                    step=sid, param=balance_param or "normalization", route="converted_hic",
                    value=vec, column=col, bin_size=bin_size, samples=samples, basis=basis, hint=hint,
                    origin="rule:converted_hic_vector",
                    inputs=dict(params={balance_param: balance_mode} if balance_param else {},
                                facts=["hic.footer_vectors", "registry.normalizations"], vectors=vrows)))
                basis_parts.append(f"stored {vec} ({col}){at} for {', '.join(samples)}")
    choices["vector_choices"] = vector_rows_out
    choices["notes"] = notes
    choices["basis"] = "; ".join(basis_parts) if basis_parts else None
    choices["vectors"] = all_vectors


def insert_by_type(library, steps, inputs, store, taken, values=None, *, excluded=(), choices=None):
    """(steps, {synthetic input name: (the objects to convert, the source input references)}).

    Each mode supplies all the columns of the lighter modes. The mode of a conversion is the highest any reader of the object
    needs. Under `converted_balance=stored` (the default), readers of the default balancing column (`weight`) use a usable
    stored vector in the native order (carried as e.g. `juicer_scale_mult` / `juicer_kr_mult`) without running ICE; when no
    stored vector is usable, or when `converted_balance=ice`, ICE runs with a note. `in.converted` wires each reader to the
    conversion jobs for its direct inputs."""
    found = _by_type(library)
    if found is None:
        return steps, {}
    operator, declared = found
    order = declared["order"]
    rank = {mode: i for i, mode in enumerate(order)}
    balance_param = declared.get("balance_param")
    balance_mode = (values or {}).get(balance_param, "stored") if balance_param else "stored"
    stored_columns = declared.get("stored_columns") or {}

    requirements, modes_by_map, oid_decisions = [], {}, {}
    for step in steps:
        if step["id"] in excluded:
            continue
        incoming, needed, mode = reader_needs(library, step, inputs, store, values)
        if not needed:
            continue
        step["in"] = incoming
        params = replace_parameters(step.get("params") or {}, values or {})
        spec = _reader_spec(library, step, params)
        wname, wdecl = _weight_param(spec) if spec is not None else (None, None)
        current_weight = params.get(wname, wdecl.get("default", "weight")) if wname else None
        per_oid_mode = {}
        if mode == order[-1] and stored_columns and wname is not None and current_weight == "weight":
            hic_oids = list(dict.fromkeys(oid for ids in needed.values() for oid in ids))
            chroms = _step_chroms(spec, params)
            if balance_mode == "ice":
                for oid in hic_oids:
                    info = stored_vector_choice(store, oid, declared, chroms)
                    per_oid_mode[oid] = order[-1]
                    oid_decisions[oid] = dict(info, vector="ICE", column="weight", mode=order[-1],
                                              fallback=False, explicit_ice=True, reason=None)
            else:
                evaluated = {oid: stored_vector_choice(store, oid, declared, chroms) for oid in hic_oids}
                all_oids = [o for ref in _matrix_refs(spec, incoming) for o in inputs.get(ref, ())]
                has_non_hic = any(_format(store, o) != declared["from"] for o in all_oids)
                cols = {info["column"] for info in evaluated.values()}
                if not has_non_hic and None not in cols and len(cols) == 1:
                    # Homogeneous stored vector across every matrix this step reads: point the step's weight param directly.
                    col = next(iter(cols))
                    carried_mode = _carrying_mode(col, declared)
                    step.setdefault("params", {})[wname] = col
                    for oid, info in evaluated.items():
                        per_oid_mode[oid] = carried_mode
                        oid_decisions.setdefault(oid, dict(info, mode=carried_mode, fallback=False, explicit_ice=False))
                elif _walks_matrix(step, spec, incoming):
                    # Heterogeneous for_each step (e.g. mixed cooler + .hic, or some .hic lacking stored vectors): per-job column.
                    step_cw = step.setdefault("converted_weights", {})
                    for oid, info in evaluated.items():
                        if info["column"] is not None:
                            carried_mode = _carrying_mode(info["column"], declared)
                            step_cw[oid] = info["column"]
                            step["converted_weight_param"] = wname
                            per_oid_mode[oid] = carried_mode
                            oid_decisions.setdefault(oid, dict(info, mode=carried_mode, fallback=False, explicit_ice=False))
                        else:
                            per_oid_mode[oid] = order[-1]
                            oid_decisions[oid] = dict(info, vector="ICE", column="weight", mode=order[-1],
                                                      fallback=True, explicit_ice=False)
                else:
                    # Multi-matrix step without a single shared stored vector across all inputs: ICE weight on the .hic inputs.
                    for oid, info in evaluated.items():
                        per_oid_mode[oid] = order[-1]
                        reason = info["reason"] or f"step {step['id']} combines matrices without a shared stored vector"
                        oid_decisions[oid] = dict(info, vector="ICE", column="weight", mode=order[-1],
                                                  fallback=True, explicit_ice=False, reason=reason, ice_reason=reason)
        else:
            for oid in (oid for ids in needed.values() for oid in ids):
                per_oid_mode[oid] = mode

        requirements.append((step, needed, per_oid_mode))
        for oid, oid_mode in per_oid_mode.items():
            if oid_mode in rank:
                modes_by_map[oid] = max(modes_by_map.get(oid, order[0]), oid_mode, key=rank.__getitem__)

    routes = {}
    for step, needed, per_oid_mode in requirements:
        for ref, ids in needed.items():
            for oid in ids:
                oid_mode = per_oid_mode[oid]
                chosen = modes_by_map[oid] if oid_mode in rank else oid_mode
                objects, sources, consumers = routes.setdefault(chosen, ({}, {}, {}))
                objects[oid] = None
                sources[ref] = None
                consumers[step["id"]] = step

    conversions, converted_inputs = [], {}
    for mode, (ids, refs, consumers) in routes.items():
        base = next(iter(refs)) if len(refs) == 1 else "inputs"
        if mode != order[-1]:
            base += "_" + mode
        name = _synthetic_name(base, taken | converted_inputs.keys())
        sid = f"{operator}__{name}"
        taken.add(sid)
        for step in consumers.values():
            step["in"].setdefault(CONVERTED, []).append(f"{sid}.matrix")
        params = {} if mode == order[-1] else {declared["param"]: mode}
        conversions.append({"id": sid, "operator": operator, "in": {"matrix": name}, "for_each": name,
                            "params": params, "param_refs": {}, "inserted": "conversion"})
        converted_inputs[name] = (list(ids), list(refs))
    if choices is not None:
        _record_choices(choices, conversions, converted_inputs, oid_decisions, balance_param, balance_mode)
    else:
        _record_choices({}, conversions, converted_inputs, oid_decisions, balance_param, balance_mode)
    return conversions + steps, converted_inputs


def triggered(library):
    """(operator name, declaration) of the converter a parameter's objects trigger, or None."""
    for name, declared in edges(library).items():
        if "trigger" in declared:
            return name, declared
    return None


def _skipped(spec, skip_when):
    return any(spec.get(key) == value for key, value in (skip_when or {}).items())


def insert_triggered(library, steps, inputs, targets, taken, chroms=None):
    """(steps, {synthetic input name: (matrix ids, source input references)}), as insert_by_type: one step of the triggered
    converter walks every target object (one job per sample and bin size, an ordinary content-addressed reuse key), and
    every step with a matrix slot bound to an input that holds one waits for it (`in.converted`) and reads the converted copy
    in its place (conversion.swaps). chroms: the request's chromosome parameter reference, the chromosomes whose weights
    decide whether the copy can be used (the converter's `chroms`)."""
    found = triggered(library)
    if not targets or found is None:
        return steps, {}
    operator, declared = found
    wanted, refs, consumers = set(targets), [], []
    for step in steps:
        if "operator" not in step or step["operator"] not in library.operators or step.get("inserted"):
            continue
        spec = library.operators[step["operator"]].for_params(step.get("params")).spec
        if _skipped(spec, declared.get("skip_when")):
            continue
        incoming = step["in"]
        if not isinstance(incoming, dict):
            incoming = dict(zip(spec["inputs"], incoming))
        needed = False
        for ref in _matrix_refs(spec, incoming):
            if ref in inputs and wanted & set(inputs[ref]):
                needed = True
                if ref not in refs:
                    refs.append(ref)
        if needed:
            step["in"] = incoming
            consumers.append(step)
    if not consumers:
        return steps, {}
    name = _synthetic_name(refs[0] if len(refs) == 1 else "inputs", set(taken)).replace("hic_", "rebalance_", 1)
    sid = f"{operator}__{name}"
    taken.add(sid)
    for step in consumers:
        step["in"][CONVERTED] = [*_refs(step["in"].get(CONVERTED) or []), f"{sid}.matrix"]
    inserted = {"id": sid, "operator": operator, "in": {"matrix": name}, "for_each": name,
                "params": {"chroms": chroms} if chroms else {},
                "param_refs": {"chroms": "$chroms"} if chroms else {}, "inserted": "rebalance"}
    return [inserted] + steps, {name: (list(dict.fromkeys(targets)), refs)}
