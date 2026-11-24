"""Stage D of the planner: the default depth draw is pruned, outputs are selected, steps not needed are dropped.

Moved out of `compiler._compile_query` unchanged (phase 2.1-a of the stage-2 split); CHANGELOG-S2.md maps the
old line ranges to the functions here."""


def prune_depth(plan):
    """Prune the default depth draw and apply the dotted overrides (B30 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        _typed_step_bindings, prune_default_depth)
    depth, depth_scopes, errors = plan.depth, plan.depth_scopes, plan.errors
    exported, invalid, labels = plan.exported, plan.invalid, plan.labels
    library, overrides, query = plan.library, plan.overrides, plan.query
    steps, values = plan.steps, plan.values
    dropped_depth, dropped_depth_outputs, omitted_depth = set(), set(), {}
    if depth_scopes and not errors:
        dropped_depth, dropped_depth_outputs, omitted_depth = prune_default_depth(
            steps, exported, labels, depth_scopes, depth)
        steps = [step for step in steps if step["id"] not in dropped_depth]
    dotted_changes = {}
    for name, (value, parameter, details) in (overrides or {}).get("conventions", {}).items():
        values[name] = value
        dotted_changes[name] = (parameter, details)
    typed_ref = _typed_step_bindings(library, steps, values)
    if overrides and overrides.get("applied"):
        # a dotted override of a length that must be whole bins (the same rule as above, `multiple_of`)
        from ..measure_schema import override_multiple_errors
        errors.extend(override_multiple_errors(library, query, {k: v for k, v in values.items() if k not in invalid},
                                               overrides["applied"]))
    # A parameter an operator declares with `default_from` (pair_contrast `sample_depths`: each sample's cis contacts as the depth
    # rule read them, said in every verdict row) is filled in the steps that leave it out, and is one plan parameter row.
    from . import rules
    for step in steps:
        operator = library.operators.get(step.get("operator"))
        for name, declared in ((operator.spec.get("params") if operator else None) or {}).items():
            if not declared.get("default_from") or (step.get("params") or {}).get(name):
                continue
            found = rules.apply(declared["default_from"], {}, library, inputs={"depth": depth})
            if found["value"]:
                step["params"] = dict(step.get("params") or {}, **{name: dict(found["value"])})
                if name not in values:
                    plan.set(name, found["value"], found["source"], f"rule:{declared['default_from']}", inputs=found["inputs"])
    plan.update(dotted_changes=dotted_changes, dropped_depth=dropped_depth,
                dropped_depth_outputs=dropped_depth_outputs, omitted_depth=omitted_depth, steps=steps,
                typed_ref=typed_ref)


def read_tables(library, all_steps, outputs, extras):
    """The outputs of the plan (`extras`: {output: [its step references]}: in a call naming measures the ones the engine kept after
    all for a table an asked measure delivers, compiler.table_outputs; in a template every produced output; `all_steps` {id: step}
    are the steps the plan keeps), read by the summary step of that measure when the step names the table in its rows or positions:
    a measure's registered outputs name what it is judged from, not every table it delivers (a measure of a pair table delivers
    each sample's numbers from a step beside it), and the composer wires the outputs of the measure's own fragments (the sibling
    that a step only the plan keeps writes, loop counts and the loop calls' table, is known only here). An output is the table
    when the step writes it (compiler.writes) and the output is the one named as the file (`measure.summary` is summary.tsv; a
    step named alone has one). Returns the ids of the summary steps that got a table."""
    from ..compiler import input_refs, writes
    from ..value_expansion import slot_kinds
    moved = set()
    for sid in {spec["from"].rpartition(".")[0] for spec in outputs.values() if spec.get("summary_of")}:
        step = all_steps.get(sid)
        if step is None or not isinstance(step.get("in"), dict) or "tables" not in step["in"] or step.get("operator") not in library.operators:
            continue
        summary = (step.get("params") or {}).get("summary") or {}
        declared = {tuple(t.split("/", 1)) for t in [row["table"] for row in summary.get("rows") or []]
                    + [(summary.get("positions") or {}).get("table") or ""] if "/" in t}
        taken = slot_kinds(library.operators[step["operator"]].spec["inputs"]["tables"]["type"])
        have = {r for item in step["in"]["tables"] for r in input_refs(item)} if isinstance(step["in"]["tables"], list) else set(input_refs(step["in"]["tables"]))
        for key, refs in extras.items():
            if (outputs.get(key) or {}).get("type") not in taken:
                continue
            for ref in refs:
                maker, _, name = ref.rpartition(".")
                if ref not in have and maker in all_steps and any(
                        writes(library, all_steps[maker], t) and name in ("", t[1].rpartition(".")[0]) for t in declared):
                    step["in"]["tables"] = [*(step["in"]["tables"] if isinstance(step["in"]["tables"], list) else [step["in"]["tables"]]), ref]
                    have.add(ref)
                    moved.add(sid)
    return moved


def prune_outputs(plan):
    """Select the outputs, keep the live steps, count what is left out (B32-B34 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        _off, _refs, _when, absent_control, asked_outputs, asked_tables, closure, input_refs,
        map_binding, table_outputs, table_writers)
    from .coverage import left_out_rows
    bind_parameter, dropped_depth, dropped_depth_outputs = plan.bind_parameter, plan.dropped_depth, plan.dropped_depth_outputs
    errors, exported, issue = plan.errors, plan.exported, plan.issue
    library, notes = plan.library, plan.notes
    pending, query, read = plan.pending, plan.query, plan.read
    replacements, scopes, steps = plan.replacements, plan.scopes, plan.steps
    switched_off, typed_ref, values = plan.switched_off, plan.typed_ref, plan.values
    # An output whose `when` list is empty is dropped together with its switched-off steps.
    # An output taken from a for_values export becomes one output per value (name, name.1, ...).
    # Outputs a switch turned off (here or in the included template they come from) are listed for the
    # delivery's not_produced, with the switches that are off.
    outputs, not_produced = {}, {}
    kept, left_out_measures, asked_errors = asked_outputs(query, values)
    errors += asked_errors
    asked_refs = {}   # the references of every produced output (kept or not), for the left-out measures' steps
    skipped = {}      # produced outputs not kept: kept after all when they carry an asked measure's table (table_outputs)
    delivery_refs = {}
    for k, v in query["outputs"].items():
        if k in dropped_depth_outputs or v["from"] in dropped_depth or v["from"].rpartition(".")[0] in dropped_depth:
            continue
        if {"summary", "answer"} & v.keys():
            issue("outputs." + k, "summary/answer output attributes are no longer supported", got=sorted({"summary", "answer"} & v.keys()),
                  hint="remove them; the run delivers every file of the output object and its tables are read with detail(run_id, section=\"table\").")
        read.update("$" + r for r in _refs(v.get("when")))
        if "when" in v and not _when(v["when"], bind_parameter, "outputs." + k + ".when"):
            not_produced[k] = _off(v["when"], bind_parameter, "outputs." + k + ".when")
            continue
        if v["from"] in switched_off:
            not_produced[k] = switched_off[v["from"]]
            continue
        refs = exported.get(v["from"], [v["from"]])
        # a sweep copy whose include was switched off (a measure built in the first copy only) exports nothing
        if any(r in switched_off for r in refs):
            live_refs = [r for r in refs if r not in switched_off]
            if not live_refs:
                not_produced[k] = switched_off[refs[0]]
                continue
            refs = live_refs
        refs = [typed_ref(ref, v["type"]) for ref in refs]
        if table := v.get("deliver_if_kept"):
            delivery_refs[k] = (table, [replacements.get(ref, ref) for ref in refs])
            continue
        asked_refs[k] = [replacements.get(ref, ref) for ref in refs]
        if kept is not None and k not in kept:
            skipped[k] = asked_refs[k]
            continue
        for i, ref in enumerate(refs):
            outputs[k if i == 0 else f"{k}.{i}"] = {**{f: x for f, x in v.items() if f != "when"},
                                                    "from": replacements.get(ref, ref)}
    for step in steps:
        incoming = step["in"]
        step["in"] = ({k: map_binding(v, lambda ref: replacements.get(ref, ref)) for k, v in incoming.items()} if isinstance(incoming, dict)
                      else [map_binding(v, lambda ref: replacements.get(ref, ref)) for v in incoming])
        step["for_each"] = replacements.get(step["for_each"], step["for_each"])
    all_steps = {s["id"]: s for s in steps}
    live, tables_kept = set(), {}

    def visit(name):
        if name not in all_steps:
            name = name.rpartition(".")[0]
        if name in all_steps and name not in live and name not in replacements:
            live.add(name)
            incoming = all_steps[name]["in"]
            for binding in incoming.values() if isinstance(incoming, dict) else incoming:
                for upstream in input_refs(binding):
                    visit(upstream)
            for upstream in input_refs(all_steps[name].get("for_each") or []):
                visit(upstream)

    measure_flow = bool(plan.measure_checks)
    if replacements or kept is not None or measure_flow:
        for spec in outputs.values():
            visit(spec["from"])
        if measure_flow:
            for alias, note in notes.items():
                required = plan.measure_checks.get(note["include"], {})
                if not required or not any(s.startswith(alias + ".") for s in live):
                    continue
                for name, kind in required.items():
                    source = alias + "." + name
                    for i, ref in enumerate(exported.get(source, ())):
                        ref = typed_ref(ref, kind)
                        ref = replacements.get(ref, ref)
                        visit(ref)
                        outputs[source if i == 0 else f"{source}.{i}"] = {"type": kind, "from": ref}
        if kept is not None:
            for sid in table_writers(library, query, values, scopes, all_steps, live):
                visit(sid)
            extra = set(table_outputs(library, query, values, scopes, all_steps, live, skipped))
            if extra:
                order = list(query["outputs"])
                for k in extra:
                    for i, ref in enumerate(skipped[k]):
                        outputs[k if i == 0 else f"{k}.{i}"] = {**{f: x for f, x in query["outputs"][k].items() if f != "when"},
                                                                "from": ref}
                outputs = dict(sorted(outputs.items(), key=lambda kv: order.index(kv[0].split(".")[0])))
                tables_kept = {k: skipped[k] for k in extra}
        steps = [s for s in steps if s["id"] in live]
    # The tables a summary step reads that the plan alone knows (read_tables): the one home of the rule for both paths. A call
    # naming measures reads the outputs the engine kept after all for a table they deliver; a template (nothing asked, every
    # output kept, no pruning) reads each output it produces, so the plan-time tables are wired the same way as in a call.
    if kept is None:
        tables_kept = dict(asked_refs)
    if tables_kept:
        moved = read_tables(library, {s["id"]: s for s in steps}, outputs, tables_kept)
        steps.sort(key=lambda s: s["id"] in moved)      # a summary step runs after the steps it now reads
    kept_steps = {step["id"] for step in steps}
    delivery_tables = asked_tables(query, values, scopes) if delivery_refs else set()
    optional_delivery_tables, kept_delivery_tables = set(), set()
    for name, (table, refs) in delivery_refs.items():
        if tuple(table.split("/", 1)) not in delivery_tables:
            continue
        optional_delivery_tables.add(table)
        for i, ref in enumerate(r for r in refs if r.rpartition(".")[0] in kept_steps):
            outputs[name if i == 0 else f"{name}.{i}"] = {"type": query["outputs"][name]["type"], "from": ref}
            kept_delivery_tables.add(table)
    left_out_measures = left_out_rows(query, all_steps, live, asked_refs, left_out_measures, set(replacements)) if kept is not None else []
    # steps a provided input made unnecessary, and those left out because no asked measure reads them (a left-out
    # measure's, or a table no measure is registered on)
    provided = (len(all_steps) - len(closure(all_steps, [r for refs in asked_refs.values() for r in refs], set(replacements)))
                if replacements else 0) if kept is not None else len(all_steps) - len(steps)
    by_measures = len(all_steps) - len(steps) - provided
    skipped = provided
    used = {spec["from"] for spec in outputs.values()}
    for step in steps:
        used.update(ref for binding in (step["in"].values() if isinstance(step["in"], dict) else step["in"])
                    for ref in input_refs(binding))
        used.update(input_refs(step.get("for_each") or []))
    required = set().union(*(_refs(s["params"]) for s in steps), set())
    no_control, emptied = absent_control(query, values, steps, outputs, pending)
    plan.update(asked_refs=asked_refs, by_measures=by_measures, emptied=emptied, errors=errors, kept=kept,
                kept_delivery_tables=kept_delivery_tables, left_out_measures=left_out_measures,
                no_control=no_control, not_produced=not_produced, optional_delivery_tables=optional_delivery_tables,
                outputs=outputs, required=required, skipped=skipped, steps=steps, used=used)
