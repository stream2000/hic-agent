"""Stage E of the planner: the input slots are resolved against the dataset and the store.

Moved out of `compiler._compile_query` unchanged (phase 2.1-b of the stage-2 split); CHANGELOG-S2.md maps the
old line ranges to the functions here."""


def resolve_inputs(plan):
    """Resolve the input slots against the dataset and the store (B35 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        CONTROL, UnbalancedLayer, _count, _declare_hint, _missing_external_hint, _refs, _without, map_units,
        select_with_earlier, slot_kinds)
    dataset, declarations, earlier = plan.dataset, plan.declarations, plan.earlier
    emptied, errors, invalid = plan.emptied, plan.errors, plan.invalid
    issue, library, needs = plan.issue, plan.library, plan.needs
    no_control, pending, provide = plan.no_control, plan.pending, plan.provide
    query, required, selected_signals = plan.query, plan.required, plan.selected_signals
    sources, step_inputs, store = plan.sources, plan.step_inputs, plan.store
    used, values = plan.used, plan.values
    inputs, types, counts, unknown_ids = {}, {}, {}, set()
    pool_notes = []   # how.pools: a reference pool that read a registered merged map in place of its sources
    unit_notes = []   # how.map_units: inputs that hold a registered merged map and its sources (map_units)
    input_specs = {**query["inputs"], **step_inputs}
    for slot, spec in input_specs.items():
        types[slot] = slot_kinds(spec["type"])
        counts[slot] = None
        if slot_kinds(spec["type"]) - library.types.keys():
            issue("inputs." + slot + ".type", "unknown type", got=spec["type"])
        if slot not in used:
            continue
        given = spec.get("given_as", slot)
        if given not in provide:
            required.update(_refs(spec.get("select", {})))
        if no_control and slot not in emptied and "select" in spec:
            spec = dict(spec, select=_without(spec["select"], CONTROL))
        if slot == "signals" and selected_signals is not None:
            inputs[slot] = selected_signals
        elif given in provide:
            ids = provide[given]
            inputs[slot] = [ids] if isinstance(ids, str) else list(ids)
        elif "select" in spec and not (_refs(spec["select"]) - values.keys()) and not (_refs(spec["select"]) & invalid):
            try:
                inputs[slot] = select_with_earlier(dataset, store, spec, values, earlier)
                if "external_sets" not in spec["select"]:
                    # samples the caller named (a samples parameter, groups) are honoured as given; engine defaults are not
                    named = any(sources.get(p) == "caller" and values.get(p) for p in
                                (_refs(spec["select"].get("samples")) | {"groups", "confirmed_groups"}))
                    inputs[slot], unit_note = map_units(dataset, store, slot, spec["select"], values, inputs[slot], named)
                    if unit_note:
                        unit_notes.append(unit_note)
            except (KeyError, ValueError, OSError) as exc:
                size = spec['select'].get('bin_size')
                available = dataset.options('shared_bin_sizes')
                missing_set = exc.args[0] if isinstance(exc, KeyError) and 'external_sets' in spec['select'] else None
                hint = (f"set {size} to one of the registered resolutions all samples have: {available}."
                        if isinstance(size, str) and size.startswith('$') and 'resolution' in str(exc)
                        and not isinstance(exc, UnbalancedLayer) else
                        _missing_external_hint(dataset, store, given, spec, missing_set) if missing_set else '')
                if isinstance(exc, UnbalancedLayer) and isinstance(size, str) and size.startswith('$'):
                    exc = exc.naming(size[1:])   # the parameter this request has (B10: decay_bin_size, not bin_size)
                issue("inputs." + slot + ".select", str(exc), **({'hint': hint} if hint else {}),
                      **({'external_set': missing_set} if missing_set else {}))
        elif "replaces" in spec:
            continue
        elif "select" not in spec:
            needs.append({"input": slot, "type": spec["type"], "count": spec.get("count", {})})
        if slot in inputs:
            counts[slot] = len(inputs[slot])
            before = len(errors)
            _count(counts[slot], spec, "inputs." + slot, errors)
            if len(errors) > before and not counts[slot] and "external_sets" in spec.get("select", {}):
                errors[-1]["hint"] = _declare_hint(dataset, spec)
            for object_id in inputs[slot]:
                try:
                    identity = store.get(object_id)
                except (KeyError, FileNotFoundError):
                    unknown_ids.add(object_id)
                    issue("inputs." + slot, "unknown object", got=object_id)
                    continue
                if identity["type"] not in slot_kinds(spec["type"]):
                    issue("inputs." + slot, "wrong object type", got=identity["type"], expected=spec["type"])
            # A slot taking several types carries the types actually selected on to the steps reading it.
            if isinstance(spec["type"], list) and inputs[slot]:
                types[slot] = {store.get(i)["type"] for i in inputs[slot] if i not in unknown_ids} or types[slot]
    for name in sorted(required - declarations.keys()):
        issue("params." + name, "undefined query parameter")
    from ..compiler import param_story
    for n in declarations:
        if n in required and n in pending and n not in no_control:
            story = param_story(library, dataset, plan.concepts, n)
            # what the parameter is and, for one that takes registered sets, the sets the dataset has (the page says them)
            needs.append({**pending[n], **({"means": story["means"]} if story["means"] else {}),
                          **({"set_type": story["set_type"], "options": story["options"]} if story["set_type"] else {})})
    plan.update(counts=counts, input_specs=input_specs, inputs=inputs, pool_notes=pool_notes, types=types,
                unit_notes=unit_notes, unknown_ids=unknown_ids)


def batch_check(plan):
    """Batch-check cost rule: the reason to re-plan with the batch check off, or None (B36 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan`; the body is the old code unchanged except for what it returns."""
    from ..compiler import (
        ASKED, closure)
    from ..label_rule import BATCH_MEASURES, BATCH_PARAM, added_by_generator, batch_only_conversions
    batched, dataset, errors = plan.batched, plan.dataset, plan.errors
    fixed, inputs, library = plan.fixed, plan.inputs, plan.library
    outputs, query, sources = plan.outputs, plan.query, plan.sources
    steps, store, values = plan.steps, plan.store, plan.values
    batch_named = sources.get(ASKED) == "caller" and any(
        m in (values.get(ASKED) or []) and m not in batched for m in BATCH_MEASURES)
    if (not errors and values.get(BATCH_PARAM) and not batch_named
            and BATCH_PARAM not in fixed and added_by_generator(query, BATCH_PARAM)
            and sources.get(BATCH_PARAM) != "caller" and sources.get("qc_bin_size") != "caller"):
        measure_outputs = query.get("measure_outputs") or {}
        batch_outputs = {k for measure in BATCH_MEASURES for k in measure_outputs.get(measure, ())}
        # the batch measures' summary tables (`summary_of`, stage 3) are of the batch branch too
        def of_batch(k, o):
            return k.partition(".")[0] in batch_outputs or o.get("summary_of") in BATCH_MEASURES
        batch_refs = [o["from"] for k, o in outputs.items() if of_batch(k, o)]
        other_refs = [o["from"] for k, o in outputs.items() if not of_batch(k, o)]
        step_map = {s["id"]: s for s in steps}
        branch = closure(step_map, batch_refs)
        shared = closure(step_map, [*other_refs, *(step_map.keys() - branch)])
        count = batch_only_conversions(library, steps, inputs, store, branch - shared, values)
        if count:
            size = values["qc_bin_size"]
            layer = f"{size // 1000} kb" if size % 1000 == 0 else f"{size} bp"
            jobs = "conversion" if count == 1 else "conversions"
            reason = f"its {layer} layer would need {count} .hic {jobs} used only by the batch check"
            # Re-expand with the switch off so liveness, table delivery and receipts agree.
            return reason
    return None


def check_inputs(plan):
    """Input files, runner paths and the requirements of the query (B37 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        Config, _count, check_runner_paths, replace_parameters, requirement_errors, sha256_json)
    checks, dataset, errors = plan.checks, plan.dataset, plan.errors
    inputs, invalid, library = plan.inputs, plan.invalid, plan.library
    query, store, unknown_ids = plan.query, plan.store, plan.unknown_ids
    values = plan.values
    # Stat only the bindings that survived replacement pruning; never hash raw files.
    known_ids = list(dict.fromkeys(i for ids in inputs.values() for i in ids if i not in unknown_ids))
    errors.extend(dataset.file_errors(known_ids, store))
    check_runner_paths(Config(), inputs=(store, library, known_ids))
    for requirement in query.get("requires", []):
        if "conditions" in requirement:
            selected_conditions = {values["reference_condition"], *values["conditions"]} if not invalid and "reference_condition" in values and "conditions" in values else set(dataset.conditions)
            _count(len(selected_conditions), {"count": requirement["conditions"]}, "requires.conditions", errors)
        if "declared" in requirement:
            ids = [i for i in inputs.get(requirement["of"], []) if i in known_ids]
            missing = [fact for fact in requirement["declared"]
                       if any(fact not in store.get(i).get("facts", {}) for i in ids)]
            if missing:
                checks.append({"check": "declared", "result": "unchecked", "line": "missing facts: " + ", ".join(missing),
                               "accepted": False, "verdicts": [],
                               "key": sha256_json(["declared", requirement["of"], ids, requirement["declared"]])})

    if not errors and any("replicates" in r or "resolutions" in r for r in query.get("requires", [])):
        errors.extend(requirement_errors(dataset, replace_parameters(query["requires"], values), values))
    plan.update(known_ids=known_ids)


def pool_inputs(plan):
    """Reference pools and passthrough inputs (B38 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        _unused_name, map_binding, pooled_maps)
    counts, dataset, input_specs = plan.counts, plan.dataset, plan.input_specs
    inputs, pool_notes = plan.inputs, plan.pool_notes
    steps, store, types = plan.steps, plan.store, plan.types
    unknown_ids = plan.unknown_ids

    # A reference pool reads a registered merged map in place of the maps it was merged from (pooled_maps): its own input
    # name (<input>_pool) holds the maps it merges, so the other steps reading the input still see every map.
    pools = {}
    for step in steps:
        ref = step.get("passthrough_single")
        if ref in inputs and ref not in pools and not (set(inputs[ref]) & unknown_ids):
            pooled, apart = pooled_maps(dataset, store, inputs[ref])
            if apart:
                name = _unused_name(f"{ref}_pool", set(inputs) | set(types) | {s["id"] for s in steps})
                pools[ref] = name
                inputs[name], types[name], counts[name], input_specs[name] = pooled, types[ref], len(pooled), input_specs[ref]
                pool_notes.append({"input": ref, "pool": name, "merged_maps": apart,
                                   "pooled": [store.get(i).get("facts", {}).get("sample", {}).get("value") for i in pooled]})
    for step in steps:
        name = pools.get(step.get("passthrough_single"))
        if name:
            redirect_pool = lambda r, ref=step["passthrough_single"], name=name: name if r == ref else r
            step["passthrough_single"] = name
            step["in"] = ({k: map_binding(v, redirect_pool) for k, v in step["in"].items()} if isinstance(step["in"], dict)
                          else [map_binding(v, redirect_pool) for v in step["in"]])
    # A reference pool with one declared matrix uses that identity directly.
    passthrough = {}
    for step in steps:
        ref = step.get("passthrough_single")
        if ref in inputs and len(inputs[ref]) == 1:
            passthrough[step['id']] = ref
    for name, ref in passthrough.items():
        inputs[name], types[name], counts[name] = inputs[ref], types[ref], 1
    steps = [step for step in steps if step['id'] not in passthrough]
    plan.update(passthrough=passthrough, steps=steps)
