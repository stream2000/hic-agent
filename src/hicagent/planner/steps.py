"""Stage F of the planner: the execution state, the inserted conversions, and the per-step loop.

Moved out of `compiler._compile_query` unchanged (phase 2.1-b of the stage-2 split); CHANGELOG-S2.md maps the
old line ranges to the functions here."""

from functools import cache
from pathlib import Path
from .state import StepState


def prepare(plan):
    """The execution state the step loop reads and extends (B39 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        Config, _content_stores, _refs, delivered_measures_of, fragment_measures, selected_groups,
        step_execution_identity)
    dataset, input_specs, inputs = plan.dataset, plan.input_specs, plan.inputs
    library, passthrough, query = plan.library, plan.passthrough, plan.query
    store, unknown_ids, values = plan.store, plan.unknown_ids, plan.values
    bindings = dict(inputs)
    cached_outputs = {}
    axis_choices = {}
    vector_choices = []   # native .hic steps whose fixed vector the files lack, served by another (plan page)
    ancestry = {slot: [store.get(oid) for oid in ids if oid not in unknown_ids]
                for slot, ids in inputs.items()}
    # Facts known before a step runs: actual objects and the promises made by caller scripts.
    known_grid_facts = {ref: [(obj["object_id"], {k: v["value"] for k, v in obj["facts"].items()})
                              for obj in objects] for ref, objects in ancestry.items()}
    # Which query inputs (and so which parameters) each reference's objects come from.
    lineage = {slot: {passthrough.get(slot, slot)} for slot in inputs}
    expected_chroms = {}  # an interval measured against an expected table uses that table's chromosome selection

    def sample_of(object_id):
        return None if object_id in unknown_ids else store.get(object_id).get("facts", {}).get("sample", {}).get("value")

    def origin(refs):
        parts = []
        for name in sorted(set().union(*(lineage.get(ref, set()) for ref in refs))):
            select = input_specs[name].get("select", {})
            used = sorted(_refs(select))
            if "samples" not in select and "external_sets" not in select:
                used += [key for key in ("confirmed_groups", "groups") if key in values][:1]
            if values.get("exclude_samples") and "exclude_samples" not in used:
                used.append("exclude_samples")
            setting = ", ".join(f"{key}={str(values.get(key))[:200]}" for key in used)
            parts.append(f"inputs.{name} selected {len(inputs.get(name, []))} (samples "
                         f"{[sample_of(i) for i in inputs.get(name, [])]})" + (f", set by parameters {setting}" if setting else ""))
        return "; ".join(parts)
    seen_checks, total, reused, restored = set(), 0, 0, 0
    left_out, delivered_measures = {}, delivered_measures_of(query)
    from .coverage import caller_inputs, caller_slots, optional_list
    given_sets = caller_inputs(query)   # query inputs the caller fills by naming sets: {input: its list parameters}
    config = Config()
    stores = _content_stores(config)

    @cache
    def execution(environment, cuda):
        return step_execution_identity(config, library, environment, cuda=cuda)

    skip_groups, skip_fragments = cache(lambda: selected_groups(dataset, values)), cache(lambda: fragment_measures(library))
    plan.update(ancestry=ancestry, axis_choices=axis_choices, bindings=bindings, cached_outputs=cached_outputs,
                config=config, delivered_measures=delivered_measures, execution=execution,
                expected_chroms=expected_chroms, given_sets=given_sets, known_grid_facts=known_grid_facts,
                left_out=left_out, lineage=lineage, origin=origin, restored=restored, reused=reused,
                sample_of=sample_of, seen_checks=seen_checks, skip_fragments=skip_fragments, skip_groups=skip_groups,
                stores=stores, total=total, vector_choices=vector_choices)


def convert(plan):
    """Insert the conversion and rebalance steps (B40 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import rebalance_targets, route_derived_matrix_methods
    from . import converters
    ancestry, bindings, counts = plan.ancestry, plan.bindings, plan.counts
    dataset, declarations, excluded_conversions = plan.dataset, plan.declarations, plan.excluded_conversions
    input_specs, inputs, library = plan.input_specs, plan.inputs, plan.library
    lineage, sources, steps = plan.lineage, plan.sources, plan.steps
    store, types, values = plan.store, plan.types, plan.values
    # Convert direct .hic inputs for cooler readers, selecting the conversion mode from their bound parameters.
    produced_formats = route_derived_matrix_methods(library, steps, inputs, declarations, sources)
    conv_choices = {}
    steps, hic_inputs = converters.insert_by_type(library, steps, inputs, store, set(types) | {s["id"] for s in steps},
                                                  values, excluded=excluded_conversions, choices=conv_choices)
    plan.vector_choices.extend(conv_choices.get("vector_choices") or [])
    conversion_notes = conv_choices.get("notes") or []
    found_conv = converters._by_type(library)
    balance_param = found_conv[1].get("balance_param") if found_conv else None
    if balance_param and conv_choices.get("basis") and balance_param in values:
        plan.parameter_basis[balance_param] = conv_choices["basis"]
        if conv_choices.get("vectors") and balance_param in plan.record:
            existing = dict(plan.record[balance_param].get("inputs") or {})
            existing["vectors"] = conv_choices["vectors"]
            plan.record[balance_param] = {**plan.record[balance_param], "inputs": existing}
    # A sample the caller named in rebalance_samples whose registered weights are all NaN at a bin size this plan reads:
    # one rebalance_matrix step balances each such matrix first, and its consumers read the copy (the same swap).
    balanced_inputs = {name: ids for name, ids in inputs.items()
                       if (input_specs.get(name, {}).get('select') or {}).get('require_balance') is not False}
    trigger = converters.triggered(library)
    asked = values.get(trigger[1]["trigger"].removeprefix("param:")) if trigger else None
    targets, rebalance_lines = rebalance_targets(dataset, store, balanced_inputs, asked)
    chroms_value = values.get("chroms") if isinstance(values.get("chroms"), list) else None
    steps, rebalance_inputs = converters.insert_triggered(library, steps, inputs, targets,
                                                          set(types) | {s["id"] for s in steps}, chroms=chroms_value)
    for name, (ids, named_by) in {**hic_inputs, **rebalance_inputs}.items():
        inputs[name], bindings[name], types[name], counts[name] = ids, ids, {"matrix"}, len(ids)
        ancestry[name], input_specs[name] = [store.get(oid) for oid in ids], input_specs.get(named_by[0], {})
        lineage[name] = set().union(*(lineage.get(ref, {ref}) for ref in named_by))
    weight_reads = {}
    plan.update(conversion_notes=conversion_notes, produced_formats=produced_formats, rebalance_lines=rebalance_lines,
                steps=steps, targets=targets, weight_reads=weight_reads)


def run(plan):
    """The per-step loop (B41-B55 of the former `_compile_query`; CHANGELOG-S2.md): every step goes through the functions
    below in order; `ctx` holds the step's own locals. A function that returns True drops the step (the old `continue`)."""
    for step in plan.steps:
        ctx = StepState(step)
        if resolve_operator(plan, ctx):
            continue
        if skip(plan, ctx):
            continue
        bind_step(plan, ctx)
        validate_step(plan, ctx)
        place_checks(plan, ctx)
        run_checks(plan, ctx)
        key_and_cost(plan, ctx)


def resolve_operator(plan, ctx):
    """Find the operator (or the script step spec) the step runs; True when the step is dropped from the loop (B41 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads the loop-wide state from `plan` and the step's own locals from `ctx`; the body is the old code unchanged."""
    from ..compiler import (
        _slot, bind_environment, hic_route_errors, map_binding, replace_parameters)
    counts, dataset, errors = plan.counts, plan.dataset, plan.errors
    input_specs, issue, library = plan.input_specs, plan.issue, plan.library
    passthrough, types, values = plan.passthrough, plan.types, plan.values
    step = ctx.step
    exists = image = path = None   # bound on one branch only; read where it is bound
    incoming = step["in"]
    redirect = lambda ref: passthrough.get(ref, ref)
    step["in"] = ({k: map_binding(v, redirect) for k, v in incoming.items()}
                  if isinstance(incoming, dict) else [map_binding(v, redirect) for v in incoming])
    step["for_each"] = redirect(step["for_each"])
    where = "steps." + step["id"]
    if step["id"] in types:
        issue(where + ".id", "duplicate input or step name")
    if "operator" in step:
        if step["operator"] not in library.operators:
            broken = getattr(library, "broken_operators", {}).get(step["operator"])
            issue(where + ".operator", broken or "unknown operator", got=step["operator"])
            types[step["id"]], counts[step["id"]] = set(), None
            return True
        operator = library.operators[step["operator"]]
        if operator.methods:
            # the method decides the wiring (implementation, image, formats, outputs), so it must be known here
            chosen = replace_parameters(step.get("params") or {}, values).get("method", operator.default_method)
            if chosen not in operator.methods:
                issue(where + ".params.method", "unknown method", got=chosen, expected=sorted(operator.methods),
                      hint=f"{step['operator']} has the methods {', '.join(sorted(operator.methods))}; "
                           "the method must be a literal or a parameter with a value at this point.")
                types[step["id"]], counts[step["id"]] = set(), None
                return True
            operator = operator.methods[chosen]
        spec, step["version"] = operator.spec, operator.version
        step["code"], step["runtime"] = operator.code, operator.runtime
        if "cost" in spec:
            spec = {k: v for k, v in spec.items() if k != "cost"}
    else:
        method = step.get("method", {})
        example = 'method: {does: "definition", reference: {source: "source"}, limits: "limits"}'
        if not isinstance(method, dict):
            issue(where + ".method", "expected mapping", got=method, expected="mapping", hint=example)
        elif "reference" in method and not isinstance(method["reference"], dict):
            issue(where + ".method.reference", "expected mapping", got=method["reference"],
                  expected="mapping, e.g. {source: \"source\"}", hint=example)
        spec = {"inputs": {k: _slot(v) for k, v in step["inputs"].items()},
                "outputs": {k: _slot(v) for k, v in step["outputs"].items()},
                "params": step.get("parameters", {}),
                **{k: step[k] for k in ("checks", "combine_checks", "reads_facts", "environment", "matrix_formats")
                   if k in step}}
        try:
            image = bind_environment(library, step["id"], spec)
        except ValueError as exc:
            issue(where + ".environment", str(exc))
            types[step["id"]], counts[step["id"]] = set(), None
            return True
        path = Path(step["script"])
        exists = path.is_file()
        if not exists:
            issue(where + ".script", "script file not found", path=str(path))
        step["version"] = step["code"] = step["runtime"] = None
    step["spec"] = spec
    errors.extend(e for e in hic_route_errors(dataset, values, spec, step, input_specs) if e not in errors)
    ctx.update(exists=exists, image=image, path=path, redirect=redirect, spec=spec, where=where)
    return False


def skip(plan, ctx):
    """Skip decision: a passthrough, an upstream that was left out, a missing control, a precondition; True when skipped (B42 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads the loop-wide state from `plan` and the step's own locals from `ctx`; the body is the old code unchanged."""
    from ..compiler import (
        CONTROL, _item_name, _refs, _slot, _without_refs, compared_conditions, input_refs, replace_parameters, skip_reason)
    from .coverage import caller_slots, optional_list
    counts, dataset, delivered_measures = plan.counts, plan.dataset, plan.delivered_measures
    emptied, given_sets, left_out = plan.emptied, plan.given_sets, plan.left_out
    no_control, notes, passthrough = plan.no_control, plan.notes, plan.passthrough
    pending, skip_fragments, skip_groups = plan.pending, plan.skip_fragments, plan.skip_groups
    types, values = plan.types, plan.values
    redirect, spec, step = ctx.redirect, ctx.spec, ctx.step
    ref = redirect(step.get("passthrough_single"))
    if ref is not None and counts.get(ref) == 1:
        passthrough[step["id"]] = ref
        passthrough.update({step["id"] + "." + slot: ref for slot in spec["outputs"]})
        plan.update(emptied=emptied)
        return True
    # A step whose declared skip precondition this selection does not meet, or that reads a skipped step, is
    # left out of the plan (with its outputs): it would compute nothing meaningful (skip_reason).

    def lost(ref):
        return left_out.get(ref) or left_out.get(ref.rpartition(".")[0])
    # An operator that declares `without_control` (its levels need no comparison: measure_summary) is planned, not left out, when the
    # control is what the plan lacks and the dataset holds no second condition to give: the parameters that read the control take the
    # declared values (one of them says why there is no contrast), and the declared input slots drop the steps left out for want of it
    # (the verdict steps and what only they write). The other cases (two conditions and no control given) are asked for as before.
    levels_only = spec.get("without_control")
    # The step may read the control through a parameter, or (a measure with no verdict step: its summary gets no control parameter,
    # S3-7) only through an input slot that lists a step left out for want of the control (an optional change table).
    reads_control = bool(levels_only and isinstance(step["in"], dict) and (
        (no_control and _refs(step.get("params") or {}) & no_control)
        or any((lost(r) or {}).get("control") for slot in levels_only.get("inputs") or [] for r in input_refs(step["in"].get(slot, [])))))
    if reads_control and len(compared_conditions(dataset, values, pending.get(CONTROL))) < 2:
        step["params"] = {**step["params"], **levels_only["params"]}
        for slot in levels_only.get("inputs") or []:
            if slot in step["in"]:
                binding = step["in"][slot]
                gone_for_control = {r for r in input_refs(binding) if (lost(r) or {}).get("control")}
                step["in"][slot] = ([item for item in binding if not set(input_refs(item)) & gone_for_control]
                                    if isinstance(binding, list) else _without_refs(binding, gone_for_control))
    listed = step["in"] if isinstance(step["in"], dict) else dict(zip(spec["inputs"], step["in"]))
    upstream = [r for b in listed.values() for r in input_refs(b)]
    # a step skipped because it got none of the caller's files is an empty input to an optional list slot reading
    # it (the slot is left empty below, and the step is skipped in turn only when it has nothing else either);
    # any other skipped upstream leaves the step out with it
    gone = next((lost(r) for slot, b in listed.items() for r in input_refs(b) if lost(r) and not (
        lost(r).get("empty") and slot in spec["inputs"] and optional_list(spec["inputs"][slot]))), None)

    def slot_count(slot):
        sizes = [counts.get(r) for r in input_refs(listed.get(slot, []))]
        return None if None in sizes else sum(sizes)
    lacking = sorted(_refs(step.get("params") or {}) & no_control
                     | ({CONTROL} if no_control and any(r in emptied for r in upstream) else set()))
    # a comparison with the control needs a second condition: where the dataset and the call hold one condition
    # only (a single pooled sample), there is no control to give and nothing to compare, so the step does not apply
    # (said, not asked for, and not a missing delivery; compared_conditions)
    alone = compared_conditions(dataset, values, pending.get(lacking[0])) if lacking else None
    why = None if gone else (
        dict(needs="a second condition to compare with the control",
             has=f"one condition ({alone[0]})" if alone else "no condition",
             control=lacking[0], options=[], fix="", not_applicable=True)
        if lacking and len(alone) < 2 else
        dict(needs=f"{lacking[0]} (the control condition the other conditions are compared with)", has="none given",
             control=lacking[0], options=list(pending[lacking[0]].get("options") or []),
             fix=f"give {lacking[0]}"
                 + (f", one of {', '.join(pending[lacking[0]]['options'])}" if pending[lacking[0]].get("options") else "")
                 + " (not guessed from the names; the quantities that do not compare with a control are computed without it)")
        if lacking else
        skip_reason(spec, step, slot_count, replace_parameters(step.get("params") or {}, values), values,
                    skip_groups(), dataset) if any(
            p.get("otherwise") == "skip" for p in spec.get("preconditions") or []) else None)
    emptied = {sid for sid, row in left_out.items() if row.get("empty")}
    if not gone and not why and spec["inputs"]:
        # every input of the step is an optional set of the caller's files, or reads steps skipped for that, and
        # none was given: nothing to compute from (a step whose empty input is literal or required keeps its
        # usual handling; coverage.caller_slots is the rule)
        caller = caller_slots(spec["inputs"], listed, given_sets, emptied)
        if len(caller) == len(spec["inputs"]) and all(slot_count(slot) == 0 for slot in caller):
            own = sorted({p for refs in caller.values() for r in refs if r in given_sets for p in given_sets[r]})
            above = [lost(r) for refs in caller.values() for r in refs if lost(r)]
            if above and not own:
                gone = above[0]     # read only from skipped steps: the same reason as theirs
            else:
                fed = sorted(set(own) | {p for row in above for p in row.get("params", [])})
                why = dict(needs="at least one input file", has="none given (every input of the step is empty)",
                           fix="give " + ", ".join(fed), empty=True, params=fed)
    if gone or why:
        root = gone["root"] if gone else step["id"]
        left_out[step["id"]] = dict(gone or why, root=root, step=step["id"], operator=step.get("operator"),
                                   files=[f for item in spec["outputs"].values() for f in _slot(item).get("files") or []
                                          if str(f).startswith("result/")],
                                   item=_item_name(step, notes, delivered_measures, skip_fragments()))
        types[step["id"]], counts[step["id"]] = set(), 0
        for slot in spec["outputs"]:
            types[step["id"] + "." + slot], counts[step["id"] + "." + slot] = set(), 0
        plan.update(emptied=emptied)
        return True
    ctx.update(lost=lost)
    plan.update(emptied=emptied)
    return False


def bind_step(plan, ctx):
    """Execution identity, slots, jobs and the step parameters (B43-B45 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads the loop-wide state from `plan` and the step's own locals from `ctx`; the body is the old code unchanged."""
    from ..compiler import (
        CONVERTED, _count, _declare_hint, _optional, _refs, _slot, _without_refs, caller_scope, input_refs, matched,
        short_digest, compose_version, operator_code, replace_parameters, slot_kinds, whole)
    accept, ancestry, bindings = plan.accept, plan.ancestry, plan.bindings
    counts, dataset, errors = plan.counts, plan.dataset, plan.errors
    execution, input_specs, inputs = plan.execution, plan.input_specs, plan.inputs
    invalid, issue, library = plan.invalid, plan.issue, plan.library
    lineage, normalize, origin = plan.lineage, plan.normalize, plan.origin
    sample_of, total, types = plan.sample_of, plan.total, plan.types
    unbound, unsupported_value, values = plan.unbound, plan.unsupported_value, plan.values
    exists, image, lost = ctx.exists, ctx.image, ctx.lost
    path, spec, step = ctx.path, ctx.spec, ctx.step
    where = ctx.where
    step["execution"] = execution(spec.get("environment"), spec.get("execution", {}).get("cuda", False))
    if "operator" not in step and exists:
        from ..confirmed_sources import ConfirmedSourceError, script_versions
        try:
            entry, closure_version = script_versions(path, asset_root=library.root)
        except ConfirmedSourceError as exc:
            issue(where + ".script", str(exc), path=str(path))
        else:
            step["script_source_version"] = entry
            step["script_closure_version"] = closure_version
            step["code"] = operator_code(spec, closure_version)
            step["runtime"] = library.runtime_digest()
            step["version"] = compose_version(step["code"], step["runtime"], image)
    step["key_parts"] = {"code": short_digest(step["code"]), "runtime": short_digest(step["runtime"]),
                         "execution": short_digest(step["execution"])}
    for direction in ("inputs", "outputs"):
        for slot, item in spec[direction].items():
            if slot_kinds(_slot(item)["type"]) - library.types.keys():
                issue(where + "." + direction + "." + slot, "unknown type", got=_slot(item)["type"])
    incoming = step["in"]
    if isinstance(incoming, list):
        omitted = list(spec["inputs"])[len(incoming):]
        if len(incoming) > len(spec["inputs"]) or any(not _optional(_slot(spec["inputs"][s])) for s in omitted):
            issue(where + ".in", "wrong number of input slots", got=len(incoming), expected=len(spec["inputs"]))
        incoming = dict(zip(spec["inputs"], incoming))
    step["in"] = incoming
    # optional list slots reading steps skipped for want of the caller's files: left empty, and said (`without`)
    without = {}
    for slot, binding in list(incoming.items()):
        dropped = [r for r in input_refs(binding) if (lost(r) or {}).get("empty")]
        if dropped:
            incoming[slot] = _without_refs(binding, set(dropped))
            without[slot] = sorted({p for r in dropped for p in lost(r).get("params", [])})
    if without:
        step["without"] = without
    for slot in [s for s in incoming if s not in spec["inputs"] and s != CONVERTED]:  # B23: binding order
        issue(where + ".in." + slot, "unknown operator slot")
    for slot in [s for s in spec["inputs"] if s not in incoming]:
        if _optional(_slot(spec["inputs"][slot])):
            incoming[slot] = []
        else:
            issue(where + ".in." + slot, "missing operator slot")
    each = step["for_each"]
    if each and each not in [ref for binding in incoming.values() for ref in input_refs(binding)]:
        issue(where + ".for_each", "for_each must reference an input", got=each)
    # bind_inputs hands every slot naming the for_each reference only the current item. A second such slot
    # reads like the whole list but is not (the depth draw's reference was each sample itself, so nothing was thinned).
    walking = [slot for slot, binding in incoming.items() if not isinstance(binding, dict) and each in input_refs(binding)]
    # (`{from: <ref>, all: true}` is the whole list, the way to bind it here.)
    for slot in walking[1:]:
        issue(where + ".in." + slot, "slot gets only the current for_each item", got=each,
              hint=f"{where}.in.{slot} is bound to the same reference {each} as for_each; when the items are expanded this slot gets only the current item each time, "
                   f"not the whole list. For the whole list write {{from: {each}, all: true}}; for the object matching the current item write {{from: {each}, match: sample}}.")
    jobs = counts.get(each) if each else 1
    total += jobs or 0
    for slot, binding in incoming.items():
        if slot == CONVERTED:
            continue
        refs = input_refs(binding)
        pairs = matched(binding)
        if pairs:
            match = binding["match"]
            if isinstance(match, dict):
                if set(match) != {"external_set"} or not isinstance(match.get("external_set"), str):
                    issue(where + ".in." + slot, "match expects {external_set: <name>}")
            elif not each:
                issue(where + ".in." + slot, "match requires for_each")
        for ref in refs:
            if ref not in types:
                issue(where + ".in." + slot, "unknown or forward input reference", got=ref)
            elif slot in spec["inputs"]:
                expected = _slot(spec["inputs"][slot])
                if types[ref] and not types[ref] <= slot_kinds(expected["type"]):
                    issue(where + ".in." + slot, "input types do not match", got=sorted(types[ref]), expected=expected["type"])
        if slot in spec["inputs"] and "matrix" in slot_kinds(_slot(spec["inputs"][slot])["type"]):
            unread = {}
            allowed = spec.get("matrix_formats") or ["cooler"]
            for ref in refs:
                for obj in ancestry.get(ref, []) if ref in inputs else []:
                    fmt = obj.get("facts", {}).get("matrix_format", {}).get("value") or "cooler"
                    if obj.get("type") == "matrix" and fmt not in allowed:
                        unread.setdefault(fmt, []).append(sample_of(obj["object_id"]) or obj["object_id"])
            for fmt, samples in unread.items():
                if fmt == "juicer_hic" and CONVERTED in incoming:
                    continue   # converted to a cooler by the hic_to_cooler step this one waits for
                readers = sorted(n if m is None else f"{n} (method {m})"
                                 for n, o in library.operators.items()
                                 for m, x in ((o.methods or {None: o}).items())
                                 if fmt in (x.spec.get("matrix_formats") or []))
                reader = step.get("operator") or "the script"
                issue(where + ".in." + slot, "matrix format the operator does not read", operator=reader, format=fmt,
                      samples=samples,
                      hint=f"{reader} (step {step['id']}) reads {', '.join(allowed)} matrices; "
                           f"{len(samples)} of the matrices bound to {where}.in.{slot} are {fmt} (Juicer maps: "
                           f"{', '.join(map(str, samples[:6]))}{' ...' if len(samples) > 6 else ''}). Operators that read {fmt}: "
                           f"{', '.join(readers) or 'none'}. Leave out the measures that need this step (measures=[...]), or "
                           "register a cooler/mcool of these samples; nothing was computed.")
        # a matched binding is one object, also from several references (a for_each walking several, _expand)
        sizes = [1] if pairs else [counts.get(ref) if whole(binding) else 1 if each == ref else counts.get(ref) for ref in refs]
        count = None if None in sizes else sum(sizes)
        if slot in spec["inputs"]:
            before = len(errors)
            _count(count, _slot(spec["inputs"][slot]), where + ".in." + slot, errors)
            if len(errors) > before and origin(refs):
                errors[-1]["hint"] = (f"{where}.in.{slot} needs {errors[-1]['expected']} objects, got {count}. "
                                      f"The count comes from {origin(refs)}; change these parameters so that the count fits.")
            if len(errors) > before:
                errors.extend(e for e in unbound.get((step['id'], slot), []) if not any(x["where"] == e["where"] for x in errors))
                # An input that may be empty (count min 0) selected no external set and this step needs one:
                # report it on the input with the same how-to-declare hint a required input gets.
                for name in sorted(set().union(*(lineage.get(ref, set()) for ref in refs))):
                    source = input_specs[name]
                    if (not inputs.get(name) and "external_sets" in source.get("select", {})
                            and not any(e["where"] == "inputs." + name for e in errors)):
                        errors.append({"where": "inputs." + name, "what": "wrong object count", "got": 0,
                                       "expected": errors[before]["expected"], "hint": _declare_hint(dataset, source)})
        # One object in two roles of the same slot (e.g. reference and comparison): only the caller's input
        # selections. Step outputs are known here only when reused, and two steps with the same operator, inputs
        # and parameters share one object (both overview count steps over empty sets), so judging them would
        # fail the second identical run that the first passed.
        holders = {}
        for ref in refs:
            if not pairs and ref != each and ref in inputs:
                for object_id in bindings.get(ref, []):
                    holders.setdefault(object_id, []).append(ref)
        repeated = [dict(object_id=i, sample=sample_of(i), refs=r) for i, r in holders.items() if len(r) > 1]
        if repeated:
            issue(where + ".in." + slot, "same object bound more than once", objects=repeated,
                  hint=f"in {where}.in.{slot}, {len(repeated)} objects come from more than one reference at once ("
                       + ", ".join(str(o["sample"] or o["object_id"]) + ": " + " + ".join(o["refs"]) for o in repeated)
                       + f"); put each object in one role only. The selection comes from {origin(refs)}; change these parameters so that the selections do not overlap.")
    raw_params = step["params"]
    actual = replace_parameters(raw_params, values)
    for name in [n for n in actual if n not in spec.get("params", {})]:  # B23: step params order
        # Scripts may omit parameter type declarations; params always holds actual values.
        if "operator" in step or step.get("parameters"):
            issue(where + ".params." + name, "unknown operator parameter")
    # `caller_gave: <step parameter>` on an operator parameter: the engine sets it (true or false) from how the call gave that
    # step parameter, so the operator can tell a scope the caller named from one a default filled (rebalance_matrix
    # chroms_given). It belongs to the step's parameters, hence to its reuse key: a named scope and a default scope are two jobs.
    gave = caller_scope(step, plan.sources)
    for name, declaration in spec.get("params", {}).items():
        if name not in actual and declaration.get("caller_gave"):
            actual[name] = declaration["caller_gave"] in gave
        elif name not in actual and "default" in declaration:
            actual[name] = declaration["default"]
        elif name not in actual:
            issue(where + ".params." + name, "missing operator parameter")
        if name in actual and not (_refs(raw_params.get(name)) - values.keys()) and not (_refs(raw_params.get(name)) & invalid):
            parameter_where = where + ".params." + name
            before = len(errors)
            actual[name] = normalize(actual[name], declaration["type"], parameter_where)
            if len(errors) == before and "choices" in declaration and actual[name] not in declaration["choices"]:
                unsupported_value(parameter_where, name, actual[name], declaration["choices"])
    if (step.get("operator") == "contact_ratio_track" and actual.get("oci_distal_scope") == "cis"
            and actual.get("local_distance_bp") is None
            and not (_refs(raw_params.get("local_distance_bp")) & invalid)):
        cutoff_ref = raw_params.get("local_distance_bp")
        cutoff_where = where + ".params.local_distance_bp"
        if isinstance(cutoff_ref, str) and cutoff_ref.startswith("$"):
            cutoff_where = "params." + cutoff_ref[1:]
        issue(cutoff_where, "local_distance_bp is required for cis-only OCI",
              hint="Give a positive local_distance_bp. Chandra et al. (2015), Fig. S1E–F, uses 20 Mb (20000000 bp).")
    # Accepted checks may override a parameter of the operator that places them (supplied PC1, for example).
    for placed in spec.get("checks", []):
        manifest = getattr((getattr(library, "checks", None) or {}).get(placed["check"]), "manifest", None) or {}
        if placed["check"] in accept:
            for name, value in (manifest.get("if_accepted_params") or {}).items():
                if name in spec.get("params", {}) and name not in raw_params:
                    actual[name] = value
    step["params"] = actual
    ctx.update(actual=actual, each=each, incoming=incoming, jobs=jobs, raw_params=raw_params)
    plan.update(total=total)


def validate_step(plan, ctx):
    """Input-fact checks: external columns, grid facts, compartment route, chromosome spelling and existence, references (B46-B50 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads the loop-wide state from `plan` and the step's own locals from `ctx`; the body is the old code unchanged."""
    from ..compiler import (
        INTERVAL_SET_TYPES, REGION_FORMS, _grid_fact_gaps, _missing_references, _refs,
        _script_output_facts, _table_parameter_slots, caller_set, chromnames, contract,
        fixed_tad_reference_refusal, gene_namespace_refusal, input_refs, region_parts, stored_vector_refusals,
        weight_refusals, when_switches)
    ancestry, assembly, axis_choices = plan.ancestry, plan.assembly, plan.axis_choices
    config, contig_bases, dataset = plan.config, plan.contig_bases, plan.dataset
    errors, expected_chroms, inputs = plan.errors, plan.expected_chroms, plan.inputs
    invalid, issue, known_grid_facts = plan.invalid, plan.issue, plan.known_grid_facts
    library, outside_assembly, produced_formats = plan.library, plan.outside_assembly, plan.produced_formats
    sources, stopping, store = plan.sources, plan.stopping, plan.store
    types, values, vector_choices = plan.types, plan.values, plan.vector_choices
    actual, incoming, jobs = ctx.actual, ctx.incoming, ctx.jobs
    raw_params, spec, step = ctx.raw_params, ctx.spec, ctx.step
    where = ctx.where
    if jobs != 0:
        for slot, parameter, mapped in _table_parameter_slots(step.get("operator"), actual.get("method")):
            column = actual.get(parameter)
            raw = raw_params.get(parameter)
            refs = _refs(raw)
            if not isinstance(column, str) or refs - values.keys() or refs & invalid:
                continue
            location = (f"params.{raw[1:]}" if isinstance(raw, str) and raw.startswith("$")
                        else f"{where}.params.{parameter}")
            for ref in input_refs(incoming.get(slot, [])):
                for oid in inputs.get(ref, []):
                    identity = store.get(oid)
                    derivation = identity.get('facts', {}).get('derivation', {}).get('value') or {}
                    if not derivation.get('external') or identity['content'].get('external'):
                        continue
                    from ..importing import imported_column_problem
                    provenance = identity['provenance']
                    source_files = provenance.get('source_files', [])
                    try:
                        problem = imported_column_problem(
                            store.resolve(oid), column, mapped=mapped, parameter=location,
                            source_path=source_files[0]['path'] if source_files else None)
                    except (OSError, ValueError) as exc:
                        problem = f"Cannot inspect imported columns: {exc}"
                    if problem:
                        name = provenance.get('external_set', oid)
                        issue(location, f"External set {name!r}: {problem}", got=column, object=oid)
    if jobs != 0 and step.get("operator") == "bin_signal":
        slot = next((slot for slot in ("switches", "intervals", "tracks")
                     if input_refs(incoming.get(slot, []))), None)
        for ref in input_refs(incoming.get(slot, [])):
            for name, facts in known_grid_facts.get(ref, ()):
                missing = _grid_fact_gaps(facts, slot, actual.get("signal_track"), library.references)
                if missing:
                    hint = ("Supply assembly, chromosome names and lengths, bin size and sample as applicable "
                            "in the input registration. For a script output, return these in StepOutput.facts "
                            "and declare what the script provides in outputs.<port>.identity using "
                            "reference: {assembly: ..., chroms: [[name, length]]}, "
                            "binning: {bin_size: ...} and sample: ... .")
                    issue(where + ".in." + slot, f"{name} is missing required coordinate facts",
                          missing=missing, hint=hint)
    if jobs != 0 and "script" in step:
        promises = _script_output_facts(step, incoming, known_grid_facts)
        known_grid_facts.update(promises)
        known_grid_facts[step["id"]] = [entry for entries in promises.values() for entry in entries]
    if jobs != 0 and step.get("operator") == "tad_endpoints":
        if hint := fixed_tad_reference_refusal(step, inputs, ancestry):
            issue(where + ".in.reference_matrix", "TAD reference_members must match the caller-pooled reference members",
                  hint=hint)
    if jobs != 0 and actual.get("gene_id_namespace") and spec.get("preconditions"):
        refs = _refs(raw_params.get("gene_id_namespace"))
        if refs <= values.keys() and not refs & invalid:
            if hint := gene_namespace_refusal(spec["preconditions"], step, inputs, ancestry):
                issue(where + ".params.gene_id_namespace", "namespace does not match registry",
                      got=actual["gene_id_namespace"], hint=hint)
    ancestors = {obj["object_id"]: obj
                 for binding in incoming.values() for ref in input_refs(binding)
                 for obj in ancestry.get(ref, [])}
    if step.get("operator") == "compartment_call":
        # the method is named by the plan (a measure's compartment_method, or the reference track's rule), never resolved here
        method = actual.get("method")
        if actual.get("axis") in ("gc", "e1_unless_off_axis") and method in ("custardpy_juicer", "juicer_eigenvector"):
            route = "Juicer eigenvector" if method == "juicer_eigenvector" else "CustardPy Juicer"
            axis_choices[route] = {"hint": f"{route} uses E1 as the compartment axis because its recipe supplies PC1."}
            actual["axis"] = "E1"
    ancestry[step["id"]] = list(ancestors.values())
    for slot in spec["outputs"]:
        ancestry[step["id"] + "." + slot] = list(ancestors.values())
    for what, hint in weight_refusals(spec, actual, [o for o in ancestors.values() if o.get("type") == "matrix"]):
        issue(where + ".params.weight", what, got=actual.get("weight"), hint=hint)
    for name, what, extra in stored_vector_refusals(where, spec, actual, incoming, ancestry, inputs, step["id"], raw_params, step.get("param_refs"),
                                                  when_switches(step.get("when")), caller_set(step, sources),
                                                  vector_choices):
        issue(where + ".params." + name, what, **extra)
    # One assembly check covers direct queries and every expanded include,
    # including steps whose upstream matrices will only exist at runtime.
    # Chromosome names are spelled as the input matrices spell them (else as the dataset's matrices do): chr9
    # and 9, chrM and MT name one chromosome when the lengths agree (chromnames). A request's chroms and an
    # assembly default are renamed to that spelling here, so either spelling compiles and gives one reuse key.
    # an imported track's lengths (reference lengths_source: a bigWig header, interval starts) never set the
    # spelling or narrow the chromosomes: only the maps' axes (and what inherits them) do
    matrix_axes, spelling, known_sizes = contract.step_scope(
        ancestors, contract.dataset_chroms(dataset),
        (library.references.get(assembly, {}).get("chromsizes_lengths") or {}) if assembly else {})
    axis = next(iter(matrix_axes.values()), None)
    axes = [(ancestors[oid], here) for oid, here in matrix_axes.items()]
    for name in ("chroms", "exclude_chroms"):
        if spelling and isinstance(actual.get(name), list):
            # A name the request writes as the assembly does takes the assembly's length (chrM / MT need it).
            actual[name] = chromnames.spell([str(c) for c in actual[name]], spelling, known_sizes)
    # A region or locus parameter names one chromosome: renamed to the same spelling and checked below as chroms
    # is, so a name the matrices lack stops here, not after the steps before the plot.
    places, spans = {}, {}
    for name, declaration in spec.get("params", {}).items():
        kind = declaration.get("type")
        parts = region_parts(actual.get(name), kind) if isinstance(kind, str) and kind in REGION_FORMS else None
        if parts:
            text = actual[name].strip()
            chrom = chromnames.spell([parts[0]], spelling, known_sizes)[0] if spelling else parts[0]
            actual[name] = chrom + text[len(parts[0]):]
            places[name] = chrom
            if parts[1] is not None:
                spans[name] = parts[1:]
    shown = chromnames.show(spelling or [], 40)
    scoped = (actual["chroms"] if isinstance(actual.get("chroms"), list) else []) + list(places.values())
    excluded = actual["exclude_chroms"] if isinstance(actual.get("exclude_chroms"), list) else []
    # The executor needs the source length to respell a mitochondrial name for a job with only the other alias.
    mito = {c: spelling[c] for c in scoped + excluded if spelling and c in spelling and chromnames.key(c) == "M"}
    if mito:
        step["mitochondrial_lengths"] = mito
    upstream = [ref for binding in incoming.values() for ref in input_refs(binding)]
    has_intervals = any(types.get(ref, set()) & INTERVAL_SET_TYPES for ref in upstream)
    expected_scopes = [expected_chroms.get(ref) for ref in upstream if "expected_table" in types.get(ref, set())]
    if has_intervals and expected_scopes and all(expected_scopes):
        scoped = scoped + [c for scope in expected_scopes for c in scope]
    if jobs != 0 and (scoped or has_intervals):
        for sample, first_sample, first, here, reason in contract.panel_conflicts(axes, scoped):
            names = list(dict.fromkeys([*first, *here]))
            issue(where + ".in", reason, sample=sample, reference_sample=first_sample, chromosomes=names,
                  chromosome_lengths=here, reference_chromosome_lengths=first,
                  hint=f"Sample {sample} has {here}, and sample {first_sample} has {first}. "
                       "Select samples whose chromosome names identify one sequence of the same length, "
                       "or correct the registered chromosome names and lengths.")

    # Each input matrix is checked in its own spelling (chromnames.key with the lengths: chr1 and 1 are one), so one
    # panel whose maps spell chr1 and 1 takes either list; the executor gives each job the names its inputs spell.
    def in_axis(c, here):
        return c in here or c in contract.rename_to([c], here, known_sizes)

    reference = library.references.get(assembly) if assembly else None
    if reference is not None:
        sizes = reference.get("chromsizes_lengths") or {c: None for c in reference["chroms"]}
        for name in ("chroms", "exclude_chroms", *places):
            chroms = [places[name]] if name in places else actual.get(name, [])
            if isinstance(chroms, list):
                known = chromnames.rename(chroms, sizes, axis)
                unknown = sorted(c for c in set(chroms) if c not in sizes and c not in known)
                # A name every input matrix has and the assembly table has under no spelling is the data's own
                # contig (phased chrXmat / chrXpat, a spike-in): accepted, and the plan says so (how.chroms_source).
                # A name the table has with another length (hg19 chrM is not MT) is still refused.
                keys = {chromnames.key(t) for t in sizes}
                own = [c for c in unknown if chromnames.key(c) not in keys
                       and matrix_axes and all(in_axis(c, here) for here in matrix_axes.values())]
                # a declared contig_base contig reads its base's tracks: not outside the assembly
                own = [c for c in own if c not in contig_bases]
                if own:
                    outside_assembly.setdefault((name, assembly), set()).update(own)
                if unknown := [c for c in unknown if c not in own and c not in contig_bases]:
                    issue(where + ".params." + name, "chromosomes absent from assembly", got=unknown, assembly=assembly,
                          matrix_chroms=list(spelling or []),
                          hint=f"{assembly} names its chromosomes {chromnames.show(sizes, 40)} and has no "
                               f"{', '.join(unknown)}; the input matrices have {shown}. Set {where}.params.{name} "
                               "to names of the matrices (chr9 / 9, chrM / MT are one chromosome when the lengths "
                               "agree).")
    bin_sizes = set()
    for obj in ancestors.values():
        facts = obj.get("facts", {})
        here = matrix_axes.get(obj["object_id"], {})
        for name in ("chroms", *places):
            chroms = [places[name]] if name in places else actual.get("chroms", [])
            if here and isinstance(chroms, list) and (absent := sorted(c for c in set(chroms) if not in_axis(c, here))):
                issue(where + ".params." + name, "chromosomes absent from input matrix", missing=absent,
                      object_id=obj["object_id"], matrix_chroms=list(here),
                      hint=f"the input matrix has no {', '.join(absent)}; its chromosomes are "
                           f"{chromnames.show(here, 40)}. Set {where}.params.{name} to some of them (chr9 / 9, "
                           "chrM / MT are one chromosome).")
        # A region or locus past the chromosome's end: the plot or profile would silently cover less than
        # was asked, or nothing (a start past the end).
        for name, (start, end) in spans.items():
            length = here.get(chromnames.spell([places[name]], here, known_sizes)[0]) if here else None
            if length and end > length and not any(e["where"] == where + ".params." + name for e in errors):
                fix = (f"{places[name]}:{start:,}-{length:,}" if start < length
                       else f"a start below {length:,}")
                issue(where + ".params." + name, "region beyond chromosome end", got=actual[name],
                      chrom=places[name], chrom_length=length,
                      hint=f"{places[name]} is {length:,} bp long in the input matrix, and {where}.params.{name} "
                           f"ends at {end:,}. Set the end to at most {length:,} ({fix}), or name the "
                           f"chromosome alone ({places[name]}) for all of it.")
        bin_sizes.add(facts.get("binning", {}).get("value", {}).get("bin_size"))
    if (not stopping and jobs != 0 and step.get("operator") == "call_loops"
            and actual.get("result_key") == "fixed_reference"):
        # cooltools 0.7 recommend_kernels only supplies default kernels in the 4–28 kb range.
        matrices = [obj for ref in input_refs(incoming["matrix"]) for obj in ancestry.get(ref, [])
                    if obj.get("type") == "matrix"]
        sizes = {obj["facts"].get("binning", {}).get("value", {}).get("bin_size") for obj in matrices}
        unsupported = sorted(size for size in sizes - {None} if not 4000 <= size <= 28000)
        if unsupported:
            issue(where + ".in.matrix", "cooltools dots has no default kernel at the pooled reference resolution",
                  got=unsupported,
                  hint="Choose an analysis resolution from 4 to 28 kb for this branch, supply a compatible "
                       "registered loop set, or choose reference_loop_caller=hiccups where 5 kb raw maps are available.")
    if requirement := spec.get("reference_set"):
        group = requirement["name"]
        selector = requirement.get("select")
        choice = actual.get(selector["param"]) if selector else None
        details = {selector.get("label", selector["param"]): choice} if selector else {}
        manifests = getattr(library, "reference_sets", {}).get(group, {})
        input_assemblies = {
            obj.get("facts", {}).get("reference", {}).get("value", {}).get("assembly") or assembly
            for obj in ancestors.values() if obj.get("type") == "matrix"
        }
        files_by_assembly = {}
        for name in sorted(input_assemblies, key=str):
            manifest = manifests.get(name)
            selected = manifest[selector["key"]].get(str(choice)) if manifest and selector else None
            target = f"{name} with {choice}" if selector else name
            if manifest is None or (selector and selected is None):
                issue(where + ".references." + group, f"no registered tracks for {target}",
                      assembly=name, hint=requirement["hint"], **details)
                continue
            records = [manifest[key] for key in requirement.get("files", ())]
            if selector:
                records.append(selected)
            paths = [config.reference_path(record, library.root / "references") for record in records]
            if missing := [path.name for path in paths if not path.is_file()]:
                issue(where + ".references." + group, f"registered tracks for {target} are missing",
                      assembly=name, files=missing, hint=requirement["hint"], **details)
                continue
            files_by_assembly[name] = [dict(record, path=str(path)) for record, path in zip(records, paths)]
        step["reference_files"] = files_by_assembly
    if assembly:
        # Without a table of the assembly every reference track the step reads is missing: said here, naming the
        # track, instead of failing when the step runs.
        for missing in _missing_references(spec, actual, reference or {}, sorted(bin_sizes - {None})):
            track = missing["track"]
            what = ("assembly has no registered GC at resolution" if track == "gc"
                    else "view=arms requires an assembly arm table" if track == "arms"
                    else "assembly has no registered reference track")
            extra = {} if reference is not None else {
                "hint": f"the asset library has no table of {assembly} (its tables: "
                        f"{', '.join(sorted(library.references)) or 'none'}), so {where} has no {track} track"
                        f"{' at ' + format(missing['bin_size'], ',') + ' bp' if missing.get('bin_size') else ''}. "
                        f"Leave out the measures that need it (measures=[...]), choose a method that does not read "
                        f"{track}, or add a {assembly} table with {track} to the asset library (references/assemblies)."}
            # the operator's own way around the missing track (its declaration's hint) goes after the general text
            own = missing.pop("hint", None)
            if own:
                extra["hint"] = (extra["hint"] + " " if extra.get("hint") else "") + own[0].upper() + own[1:] + "."
            issue(where + ".references." + track, what, assembly=assembly, **missing, **extra)
    ctx.update(ancestors=ancestors, excluded=excluded, known_sizes=known_sizes, matrix_axes=matrix_axes,
               scoped=scoped)


def place_checks(plan, ctx):
    """The outputs the step adds to the state, and where its checks are placed (B51-B52 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads the loop-wide state from `plan` and the step's own locals from `ctx`; the body is the old code unchanged."""
    from ..compiler import (
        CONVERTED, _slot, input_refs, matched, whole)
    counts, expected_chroms, issue = plan.counts, plan.expected_chroms, plan.issue
    library, lineage, query = plan.library, plan.lineage, plan.query
    types, values = plan.types, plan.values
    actual, each, incoming = ctx.actual, ctx.each, ctx.incoming
    jobs, raw_params, spec = ctx.jobs, ctx.raw_params, ctx.spec
    step, where = ctx.step, ctx.where
    lineage[step["id"]] = set().union(*(lineage.get(ref, set()) for binding in incoming.values()
                                        for ref in input_refs(binding)))
    types[step["id"]] = {_slot(v)["type"] for v in spec["outputs"].values()}
    counts[step["id"]] = jobs * len(spec["outputs"]) if jobs is not None else None
    for slot, output in spec["outputs"].items():
        ref = step["id"] + "." + slot
        types[ref], counts[ref] = {_slot(output)["type"]}, jobs
        lineage[ref] = lineage[step["id"]]
        if types[ref] == {"expected_table"} and isinstance(actual.get("chroms"), list):
            expected_chroms[ref] = actual["chroms"]
            if types[step["id"]] == {"expected_table"}:
                expected_chroms[step["id"]] = actual["chroms"]
    before, after, after_step = [], [], []
    for check in spec.get("checks", []):
        # An after-check on an optional input this step leaves unbound does not apply here (e.g. was the shared
        # cutoff used). Before-checks still run with the empty binding (they compare whatever was bound).
        if check.get("after") and any(slot in spec["inputs"] and not input_refs(incoming.get(slot, []))
                                      for slot in check["on"]):
            continue
        placed = after_step if check.get("after") == "step" else after if check.get("after") else before
        placed.append({"check": check["check"], "on": check["on"], "params": {**values, **actual}})
    combine = {}
    for slot, binding in incoming.items():
        if slot == CONVERTED:
            continue
        for kind in sorted(set().union(*(types.get(ref, set()) for ref in input_refs(binding)))):  # B23: sorted; sets the order of scheduled checks
            for name in library.types.get(kind, {}).get("combine_checks", []):
                if name not in spec.get("combine_checks", [name]):
                    continue
                combine.setdefault(name, []).append(slot)
    for name, slots in combine.items():
        sizes = []
        for slot in slots:
            binding = incoming[slot]
            sizes.extend([1] if matched(binding) else
                         [counts.get(ref) if whole(binding) else 1 if ref == each else counts.get(ref)
                          for ref in input_refs(binding)])
        if None in sizes or sum(sizes) >= 2:
            before.append({"check": name, "on": list(dict.fromkeys(slots)), "params": {**values, **actual}})
    step["checks_before"], step["checks_after"] = [], []
    placements = [(before, step["checks_before"], incoming), (after, step["checks_after"], {**incoming, **spec["outputs"]})]
    if after_step:
        # Once all jobs of the step are done, over the inputs and outputs of every job (executor.publish).
        step["checks_after_step"] = []
        placements.append((after_step, step["checks_after_step"], {**incoming, **spec["outputs"]}))
    for candidates, scheduled, allowed in placements:
        for check in candidates:
            if check["check"] not in library.checks:
                issue(where + ".checks", "unknown check", got=check["check"])
            elif set(check["on"]) - allowed.keys():
                issue(where + ".checks", "unknown check slot", got=sorted(set(check["on"]) - allowed.keys()))
            elif check not in scheduled:
                hint_names = {name: str(value)[1:] if isinstance(value, str) and value.startswith("$") else name
                              for name, value in raw_params.items()}
                for slot, binding in incoming.items():
                    ref = next(iter(input_refs(binding)), slot)
                    hint_names[slot] = next((name for name, item in query["inputs"].items()
                                            if name == ref or item.get("replaces") == ref), slot)
                check["hint_bindings"] = hint_names
                scheduled.append(check)


def run_checks(plan, ctx):
    """Archive file records, interval matching and the compile-time before-checks (B53-B54 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads the loop-wide state from `plan` and the step's own locals from `ctx`; the body is the old code unchanged."""
    from ..compiler import (
        CONVERTED, FileRecordError, bind_inputs, file_record, input_refs, matched, sha256_json, whole)
    from ..schema.file_facts import is_file_fact
    accept, bindings, checks = plan.accept, plan.bindings, plan.checks
    errors, issue, library = plan.errors, plan.issue, plan.library
    needs, seen_checks, store = plan.needs, plan.seen_checks, plan.store
    unknown_ids = plan.unknown_ids
    actual, each, incoming = ctx.actual, ctx.each, ctx.incoming
    jobs, spec, step = ctx.jobs, ctx.spec, ctx.step
    where = ctx.where
    known = all(ref in bindings for binding in incoming.values() for ref in input_refs(binding))
    # Check each known slot that reads a fact naming a file (by form: schema.file_facts.is_file_fact) even when other
    # inputs have yet to be produced.
    def file_facts_of(oid):
        facts = store.get(oid).get("facts", {})
        return [(f, (facts.get(f) or {}).get("value")) for f in reads_facts
                if is_file_fact(f, (facts.get(f) or {}).get("value")) and (f in facts or f == "count_archive")]
    for slot, reads_facts in spec.get("reads_facts", {}).items():
        if not reads_facts or slot not in incoming or jobs == 0:
            continue
        binding = incoming[slot]
        refs = input_refs(binding)
        ids = {oid for ref in refs for oid in bindings.get(ref, [])}
        if "count_archive" not in reads_facts and not any(file_facts_of(oid) for oid in ids - unknown_ids):
            continue
        if matched(binding) and all(ref in bindings for ref in refs):
            # A match on a literal external-set name can be resolved even when for_each
            # walks the output of another step. A match on a fact of that output cannot.
            match = binding["match"]
            objects = ([None] if isinstance(match, dict) and each not in refs else bindings.get(each))
            if objects is not None:
                ids = set()
                for object_id in objects:
                    try:
                        ids.update(bind_inputs({**step, "in": {slot: binding}}, bindings, store, object_id)[slot])
                    except (KeyError, ValueError):
                        continue  # the ordinary binding check reports this error
        for oid in sorted(ids - unknown_ids):
            identity = store.get(oid)
            for fact, value in file_facts_of(oid):
                try:
                    record = file_record(value)
                except (FileRecordError, OSError) as exc:
                    external = identity.get("provenance", {}).get("external_set")
                    field = f"external_sets.{external}.declare.{fact}" if external else f"{oid}.facts.{fact}"
                    issue(field, str(exc), object_id=oid, **getattr(exc, "details", {}))
                else:
                    step.setdefault("input_file_records", {}).setdefault(oid, {})[fact] = record
    interval_slots = {
        "match_boundaries": ("reference", ("query", "near")),
        "overlap_intervals": ("left", ("right",)),
    }.get(step.get("operator"))
    if interval_slots and jobs != 0 and not (errors or needs):
        from ..chrom_scope import matching_problem
        left, rights = interval_slots
        for right in rights:
            checked_in = {slot: incoming[slot] for slot in (left, right) if slot in incoming}
            if len(checked_in) != 2 or any(ref not in bindings for binding in checked_in.values()
                                           for ref in input_refs(binding)):
                continue
            depends_each = each and any(
                (matched(binding) and not isinstance(binding["match"], dict))
                or (each in input_refs(binding) and not whole(binding))
                for binding in checked_in.values()
            )
            if depends_each and each not in bindings:
                continue
            for object_id in bindings[each] if depends_each else [None]:
                try:
                    selected = bind_inputs({**step, "in": checked_in}, bindings, store, object_id)
                except (KeyError, ValueError):
                    continue  # the ordinary binding check reports this error
                for a in selected[left]:
                    for b in selected[right]:
                        problem = matching_problem(store.resolve(a), store.resolve(b), actual)
                        if problem:
                            issue(where + ".in." + right, "no common chromosome for interval matching", hint=problem)
    for check in step["checks_before"]:
        evaluate_before(plan, step, each, incoming, where, check)
    ctx.update(known=known)


def evaluate_before(plan, step, each, incoming, where, check):
    """Run one before-check of the step now when every object it reads is known (registered inputs, reused outputs): the body of
    the compile-time before-checks, also used for the check rows the quality requirements add (planner/quality.py)."""
    from ..compiler import CONVERTED, bind_inputs, input_refs, matched, sha256_json, whole
    accept, bindings, checks = plan.accept, plan.bindings, plan.checks
    issue, library = plan.issue, plan.library
    seen_checks, store = plan.seen_checks, plan.store
    keys = []
    checked_in = {slot: incoming[slot] for slot in check["on"]}
    # Preflight checks must see the same matrix replacements as execution.
    if CONVERTED in incoming:
        checked_in[CONVERTED] = incoming[CONVERTED]
    if all(ref in bindings for binding in checked_in.values() for ref in input_refs(binding)):
        depends_each = each and any(
            (matched(binding) and not isinstance(binding["match"], dict))
            or (each in input_refs(binding) and not whole(binding))
            for binding in checked_in.values()
        )
        for object_id in bindings.get(each, []) if depends_each else [None]:
            try:
                selected = bind_inputs({**step, "in": checked_in}, bindings, store, object_id)
            except (KeyError, ValueError) as exc:
                issue(where + ".in", str(exc))
                continue
            key = sha256_json({"check": check["check"], **({"requirement": check["requirement"]} if check.get("requirement") else {}),
                               "objects": {s: sorted(ids) for s, ids in selected.items()}})
            keys.append(key)
            if key in seen_checks:
                continue
            seen_checks.add(key)
            try:
                from ..checks import run_check
                check_params = check["params"]
                if step.get("converted_weights"):
                    from ..executor import job_params
                    jp = job_params(library, store, step, selected)
                    wparam = step.get("converted_weight_param", "weight")
                    if wparam in check_params and wparam in jp:
                        check_params = {**check_params, wparam: jp[wparam]}
                result = dict(run_check(library, check["check"], selected, check_params, store))
            except Exception as exc:
                result = {"check": check["check"], "result": "unchecked", "line": (str(exc).splitlines() or [type(exc).__name__])[0][:200],
                          "verdicts": [], "hint": ""}
            if result.get("hint"):
                result["hint"] = result["hint"].format_map(check["hint_bindings"])
            result.update(key=key, accepted=result["result"] == "mismatch" and check["check"] in accept)
            if check.get("requirement"):
                from ..quality import row_record
                result["quality"] = row_record(check, result)
            checks.append(result)
    return keys


def key_and_cost(plan, ctx):
    """Per job: memory, reuse key, reuse hit and the weight reads (B55 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads the loop-wide state from `plan` and the step's own locals from `ctx`; the body is the old code unchanged."""
    from ..compiler import (
        CONVERTED, _kept_elsewhere, _refs, bind_inputs, chromnames, input_refs, job_memory, operator_of, reuse_key)
    bindings, cached_outputs, errors = plan.bindings, plan.cached_outputs, plan.errors
    inputs, issue, library = plan.inputs, plan.issue, plan.library
    needs, restored, reused = plan.needs, plan.restored, plan.reused
    store, stores, values = plan.store, plan.stores, plan.values
    weight_reads = plan.weight_reads
    ancestors, each, excluded = ctx.ancestors, ctx.each, ctx.excluded
    incoming, jobs, known = ctx.incoming, ctx.jobs, ctx.known
    known_sizes, matrix_axes, scoped = ctx.known_sizes, ctx.matrix_axes, ctx.scoped
    spec, step, where = ctx.spec, ctx.step, ctx.where
    objects = bindings.get(each, []) if each else [None]
    hits, predicted, restorable = 0, [], 0
    for object_id in objects if known else []:
        try:
            group = bind_inputs(step, bindings, store, object_id)
        except (KeyError, ValueError) as exc:
            issue(where + ".in", str(exc))
            continue
        if errors or needs or _refs(step["params"]) - values.keys():
            continue
        if "operator" in step:
            # the largest memory one job of this step needs, by what it reads (hicagent.memory): the plan page
            # names a job that cannot fit the run's limit before anything runs
            gb, basis = job_memory.job_gb(operator_of(library, step), step, job_memory.units(store, step, group, operator_of(library, step)))
            worst = step.setdefault("memory", {"gb": 0.0, "source": basis, "jobs": 0})
            worst["jobs"] += 1
            if gb > worst["gb"]:
                worst.update(gb=round(gb, 2), source=basis, job=worst["jobs"] - 1)
        key = reuse_key(library, store, step, group)
        hit = store.reuse(key)
        if hit:
            hits += 1
            predicted.extend(hit["objects"])
        elif _kept_elsewhere(stores, store, step, group, key):
            restorable += 1
    if predicted:
        cached_outputs[step["id"]] = predicted
    reused += hits
    restored += restorable
    step["reuse"] = {"status": "runtime" if not known else "reuse" if hits and hits == len(objects) else "compute",
                     "reused": hits, "total": jobs,
                     # jobs another workspace's conversion or step store holds: the run copies them (B1, 11-20)
                     **({"restored": restorable} if restorable else {})}
    if jobs != 0 and not step.get("inserted"):
        # Only direct reads can use the registered weights. A downstream track or matrix has its own provenance.
        direct = {oid for slot, binding in incoming.items() if slot != CONVERTED
                  for ref in input_refs(binding) for oid in inputs.get(ref, [])}
        weight_reads[step["id"]] = {
            oid: (set(here) & set(chromnames.spell(scoped, here, known_sizes)) if scoped else set(here))
                 - set(chromnames.spell(excluded, here, known_sizes))
            for oid in direct if oid in matrix_axes and ancestors[oid].get("type") == "matrix"
            for here in [matrix_axes[oid]]
        }
    if known and hits == len(objects):
        bindings[step["id"]] = predicted
        for index, slot in enumerate(spec["outputs"]):
            bindings[step["id"] + "." + slot] = predicted[index::len(spec["outputs"])]
    plan.update(restored=restored, reused=reused)


def skipped_readers(plan):
    """The conversions whose readers a precondition skip removed (the driver re-plans when there are any) (B56 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan`; the body is the old code unchanged except for what it returns."""
    from ..compiler import (
        CONVERTED, HIC_CONVERTER)
    left_out, passthrough, steps = plan.left_out, plan.passthrough, plan.steps
    # Precondition skips are resolved after insertion. Replan when one removes a conversion reader.
    skipped_conversions = {step["id"] for step in steps if step["id"] in left_out or step["id"] in passthrough
                           if isinstance(step["in"], dict) and any(
                               ref.startswith(HIC_CONVERTER + "__") for ref in step["in"].get(CONVERTED, []))}
    return skipped_conversions
