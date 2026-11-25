"""Stage G of the planner: skips, the `how` record, extras, errors and the plan dict.

Moved out of `compiler._compile_query` unchanged (phase 2.1-a of the stage-2 split); CHANGELOG-S2.md maps the
old line ranges to the functions here."""

from pathlib import Path
import json

from .. import contract


def enabled_by(record):
    """{switch: the name the call gave that turned it on} (how.switched_on_by): the rows the `enabled_by` rule set, read from the
    plan record (the rule names what it read in `inputs`; a later rule that replaced the value keeps it in `changed_from`)."""
    out = {}
    for name, row in record.items():
        for held in (row, row.get("changed_from") or {}):
            if held.get("origin") == "rule:enabled_by":
                read = held.get("inputs") or {}
                out[name] = next(iter(read.get("params") or read.get("objects") or []))
                break
    return out


def report(plan):
    """Report: skips, how, extras, errors, the plan dict (B57-B64 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        ASKED, NATIVE_ROUTE, _declare_hint, _item_name, _refs, _reuse_inputs, asked_measures, assembly_mismatch,
        caller_errors, closure, measure_reads, measure_registry,
        pairing_notes, precondition_rows, primary_entries, replicate_origin_rows, selected_samples,
        param_story, silent_measures, step_owners, stops, unresolved_position_sets,
        unused_parameters, used_registered)
    from . import coverage
    from .unread import unread_inputs
    LABEL_CHECK, SEEDS, accept = plan.LABEL_CHECK, plan.SEEDS, plan.accept
    axis_choices = plan.axis_choices
    batched, bin_size_mapping, bin_snapped = plan.batched, plan.bin_size_mapping, plan.bin_snapped
    by_measures, cached_outputs, checks = plan.by_measures, plan.cached_outputs, plan.checks
    contig_rows, dataset, declarations = plan.contig_rows, plan.dataset, plan.declarations
    default_parameter, delivered_measures, depth = plan.default_parameter, plan.delivered_measures, plan.depth
    dotted_changes, errors, exported = plan.dotted_changes, plan.errors, plan.exported
    given_as, groups, inputs = plan.given_as, plan.groups, plan.inputs
    issue, kept, kept_delivery_tables = plan.issue, plan.kept, plan.kept_delivery_tables
    known_ids, labelled, labels = plan.known_ids, plan.labelled, plan.labels
    left_out, left_out_measures, library = plan.left_out, plan.left_out_measures, plan.library
    main, measure_names = plan.main, plan.measure_names
    needs, not_applied, not_produced = plan.needs, plan.not_applied, plan.not_produced
    notes, omitted_depth, optional_delivery_tables = plan.notes, plan.omitted_depth, plan.optional_delivery_tables
    outputs, outside_assembly, parameter_basis = plan.outputs, plan.outside_assembly, plan.parameter_basis
    passthrough, pool_notes, profile = plan.passthrough, plan.pool_notes, plan.profile
    query, read, reasons = plan.query, plan.read, plan.reasons
    rebalance_lines, required, restored = plan.rebalance_lines, plan.required, plan.restored
    reused, sample_of, scopes = plan.reused, plan.sample_of, plan.scopes
    sides, skip_fragments, skipped = plan.sides, plan.skip_fragments, plan.skipped
    sources, steps, store = plan.sources, plan.steps, plan.store
    supplied, switched_single = plan.supplied, plan.switched_single
    targets, total, types = plan.targets, plan.total, plan.types
    unavailable_components, unit_notes, unmet = plan.unavailable_components, plan.unit_notes, plan.unmet
    values, vector_choices, weight_reads = plan.values, plan.vector_choices, plan.weight_reads
    steps = [step for step in steps if step["id"] not in passthrough and step["id"] not in left_out]
    # what the skipped steps leave unavailable: one row per skipped step (its reason and fix), the items reading it
    skips, skipped_outputs, skip_hits = coverage.left_out_skips(plan)
    # the label check and the batch check a rule added run beside a measure the call names: when none of those is
    # computed (each skipped or switched off, the plan stops at them), the checks are not computed on their own either
    added = [*((labelled or {}).get("added") or []), *batched]
    dropped = []
    if added and kept is not None:
        table = query.get("measure_outputs") or {}
        named_out = {o for m in values.get(ASKED) or [] if m not in added for o in table.get(m, [])}
        if not any(k.partition(".")[0] in named_out for k in outputs):
            gone = {o for m in added for o in table.get(m, [])} - named_out
            for k in [k for k in outputs if k.partition(".")[0] in gone]:
                del outputs[k]
                dropped.append(k)
            keep = closure({s["id"]: s for s in steps}, [o["from"] for o in outputs.values()])
            steps = [s for s in steps if s["id"] in keep]
            if (labelled or {}).get("added"):
                labelled.update(on=False, why="no measure the call names is computed in this plan: the check "
                                             "runs beside one")
    for name, spec in outputs.items():
        spec["from"] = passthrough.get(spec["from"], spec["from"])
        if spec["from"] not in types:
            issue("outputs." + name + ".from", "unknown output reference", got=spec["from"])
        elif types[spec["from"]] and types[spec["from"]] != {spec["type"]}:
            issue("outputs." + name + ".type", "output types do not match", got=sorted(types[spec["from"]]), expected=spec["type"])
    unused = unused_parameters(declarations, values, sources, steps,
                               read | {"$" + r for r in required | _refs(query.get("requires", []))}, library)
    # Refuse a caller's native-Juicer normalization parameter when no step reads it.
    for name, switch in NATIVE_ROUTE.items():
        if name in unused and sources.get(name) == "caller":
            on = (f"Give {switch}=[\"enabled\"] to read the samples' .hic with {values[name]} (the native route), or "
                  f"leave {name} out to read the cooler weights." if switch in declarations else
                  f"This plan has no native .hic route; leave {name} out to use the converted cooler.")
            errors.append({"where": "params." + name, "what": "given but not read", "got": values[name],
                           "hint": f"{name}={values[name]!r} is the normalization of a native .hic read, but no step of "
                                   f"this plan reads a .hic natively. {on}"})
    how = {"samples": {slot: [store.get(i).get("facts", {}).get("sample", {}).get("value") for i in ids]
                       for slot, ids in inputs.items() if all(i in known_ids for i in ids)},
           "params": [{"name": n, "value": v, **({"unused": True} if n in unused else {}),
                       **({"given_as": given_as[n]} if n in given_as and plan.record[n]["from"] == "caller" else {}),
                       **plan.record[n]}
                      for n, v in values.items()],
           "steps": {"total": total, "reused": reused, "skipped_by_provided": skipped,
                     **({"restored_from_store": restored} if restored else {}),
                     **({"left_out_by_measures": by_measures} if kept is not None else {})}}
    if bin_size_mapping and not errors:
        how["bin_size_mapping"] = bin_size_mapping
    skipped_ice = [oid for step in steps
                   if step.get("inserted") == "conversion" and step["params"]["normalization"] in ("raw", "juicer")
                   for oid in inputs[step["for_each"]]]
    if skipped_ice:
        how["ice_skipped"] = [f"{sample_of(oid)} at {store.get(oid)['facts']['binning']['value']['bin_size']} bp"
                              for oid in skipped_ice]
    from ..label_rule import label_advice
    named = [m for m in asked_measures(query, values) if m not in
             {entry["measure"] for entry in query.get("auto_measures") or []}]
    extras = [
        {"what": f"{p['family'] or 'family'} same-depth draws", "why": p["why"],
         "switch": param, "value": SEEDS, "recommended": bool(p.get("hint"))}
        for param, p in (depth or {}).items() if not p["seeds"] and any(m["asked"] for m in p["measures"].values())
    ]
    extras.extend({"what": "same-depth readings for " + ", ".join(measures), "measures": measures,
                   "why": "their primary readings use full depth", "switch": param, "value": SEEDS,
                   "recommended": False}
                  for param, measures in omitted_depth.items() if measures)
    label_why, label_hint = label_advice(labelled, steps, named)
    if label_why:
        extras.append({"what": "sample label check (including same-depth SCC)", "why": label_why,
                       "switch": LABEL_CHECK, "value": ["enabled"], "recommended": bool(label_hint)})
    from ..extra_advice import side_products
    extras.extend(side_products(named, values, sources))
    if extras:
        how["not_run"] = extras
        how["hints"] = [{k: v for k, v in row.items() if k != "recommended"}
                        for row in extras if row["recommended"]]
    from ..measure_schema import annotate_params, recipe_rows
    annotate_params(library, query, how["params"], declarations,
                    lambda n: (default_parameter(n, declarations[n], dict(values), report=False) or (None,))[0],
                    profile=profile, reasons=reasons, dotted_changes=dotted_changes, reading_options=plan.reading_options)
    for row in how["params"]:
        if row["name"] in parameter_basis:
            row["basis"] = parameter_basis[row["name"]]
        if row["name"] in not_applied:
            row.update(applies=False, reason=not_applied[row["name"]])
    if not errors:
        how["measure_recipes"] = recipe_rows(library, query, values, (profile or {}).get("name"), params=how["params"])
    if plan.readings:
        how["readings"] = plan.readings
    if plan.parts:
        how["parts_given"] = True       # the coverage rows are the caller's parts (the plan page says so when they are not)
    if plan.part_targets:
        how["targets"] = plan.part_targets      # one row per part with a target: what it resolved to and what became of it
    if sides:
        how["sides"] = sides
    if switched_on_by := enabled_by(plan.record):
        how["switched_on_by"] = switched_on_by
    if pool_notes:
        how["pools"] = pool_notes
    if unit_notes:
        how["map_units"] = unit_notes
    # a value the template's lab standard (`standard_defaults`) gave a parameter the call and the dataset left open: said with its source
    standard_defaults = [{"param": n, "value": values.get(n), **{k: spec.get(k) for k in ("name", "rule", "source")}}
                         for n, spec in (query.get("standard_defaults") or {}).items()
                         if n in values and sources.get(n) == "data"]
    # a snapped default no step of this plan reads (the domain window with no domain target) is not said: the parameter row
    # carries `unused: true`, and a page line "500000 -> 400000" for a window nothing uses reads as a change that was made
    said_snapped = [r for r in bin_snapped if r["param"] not in unused]
    if said_snapped:
        how["bin_snapped"] = said_snapped
    if standard_defaults:
        how["standard_defaults"] = [{**r, "source": " ".join(str(r["source"] or "").split())} for r in standard_defaults]
    # an imported set whose coordinates may not be the matrices' (assembly not declared or another, ends past a
    # chromosome end): said on the run's first screen (the set's cards read how.coordinates), not refused; agrees:
    # not declared and read as the matrices' assembly from the coordinates (a fact, not something to check)
    from ..importing import coordinate_notes

    def imported():
        """(input slot, object id, identity) of the imported sets the inputs hold."""
        for slot, ids in inputs.items():
            for i in dict.fromkeys(ids):
                if i in known_ids and store.get(i).get("provenance", {}).get("external_set"):
                    yield slot, i, store.get(i)
    coordinates = [{"input": slot, "set": identity["provenance"]["external_set"], **note}
                   for slot, _, identity in imported() for note in coordinate_notes(identity, dataset.raw.get("assembly"))]
    if coordinates:
        how["coordinates"] = coordinates
    mismatch = assembly_mismatch(store, dataset, inputs, known_ids, values, accept)
    if mismatch:
        checks.append(mismatch)
    # rows of an imported set on chromosomes the matrices do not have (after the chr9 / 9 alias rule): counted here
    off = [{"input": slot, "set": identity["provenance"]["external_set"], "chrom": chrom, **entry}
           for slot, _, identity in imported()
           for chrom, entry in identity.get("facts", {}).get("rows_off_matrices", {}).get("value", {}).items()]
    if off:
        how["rows_off_matrices"] = off
    # registered sets (tracks, interval sets) that cover chromosomes the run's chroms leaves out: said on the plan page,
    # the reply and the cards, and the operators that label objects mark them excluded_by_chroms (hicagent/chrom_scope)
    from .. import chrom_scope
    if chrom_scope.chroms_params(values):
        sets = []
        for slot, i, identity in imported():
            if not identity["content"].get("external"):
                path = store.resolve(i).path
                if path.suffix == ".parquet" and path.exists():
                    sets.append({"input": slot, "set": identity["provenance"]["external_set"], "type": identity["type"],
                                 "counts": chrom_scope.rows_by_chrom(path)})
        if left := chrom_scope.records(values, sets, contract.dataset_chroms(dataset)):
            how["chroms_excluded"] = left
    # where a registered .hic's file-level vector list and the file's own per-resolution table differ (contract)
    if not errors and (disagree := [line for sample in selected_samples(dataset, values)
                                    if "hic" in (dataset.samples[sample].get("files") or {})
                                    if (line := contract.of_sample(dataset, sample, "hic").vector_disagreement())]):
        how["registry_disagrees"] = disagree
    # a .hic normalization vector a default chose that the registry's list for the file does not name (the footer holds it):
    # said in words, per sample and resolution (the record's inputs.vectors hold the lists)
    unlisted = {}
    for name, row in plan.record.items():
        for hit in contract.unlisted_vectors((row.get("inputs") or {}).get("vectors") or []):
            unlisted.setdefault((name, hit["chosen"]), []).append(hit)
    if unlisted:
        how["hic_vectors"] = [
            {"param": name, "vector": vector, "samples": sorted({h["sample"] for h in hits}),
             "hint": (f"{name}: {vector} is not in the registry's list of normalizations for "
                      + "; ".join(f"{h['sample']} ({', '.join(h['registry']) or 'none listed'})" for h in hits)
                      + f", but the .hic footer holds it at {', '.join(sorted({str(h['resolution']) for h in hits}))} bp, "
                        "so it is used.")}
            for (name, vector), hits in unlisted.items()]
    # where the chromosome scope stood on the matrices rather than the assembly's table (hicagent/chrom_scope.source_lines)
    scope_rows = contig_rows + [{"param": p, "assembly": a, "chroms": sorted(c), "kind": "outside_assembly"}
                                for (p, a), c in sorted(outside_assembly.items())]
    scope_rows += chrom_scope.homolog_rows(chrom_scope.chroms_params(values), plan.contig_bases)
    tableless = dataset.raw.get("assembly")
    if tableless and tableless not in library.references:
        scope_rows += [{"param": p, "assembly": tableless, "chroms": c, "kind": "no_assembly_table",
                        "from": sources.get(p)} for p, c in chrom_scope.chroms_params(values).items()]
    if scope_rows:
        how["chroms_source"] = scope_rows
    reuse_warnings = []
    path_hint = ('Declare external files with select.external_sets in inputs, or pass imported objects with provide; '
                 'scripts read from inputs, not from path parameters. See describe(names=["external_sets"]) and describe(names=["authoring"]).')
    def local_paths(value, where, script):
        if isinstance(value, dict):
            for name, item in value.items():
                local_paths(item, where + '.' + str(name), script)
        elif isinstance(value, list):
            for index, item in enumerate(value):
                local_paths(item, where + f'[{index}]', script)
        elif isinstance(value, str) and script and value.startswith('/'):
            # a script step's files must come in as declared inputs: only they enter its version and its binds
            errors.append(dict(where=where, what='an absolute path given as a script parameter', got=value, hint=(
                f'{where}={value!r} is an absolute path; a script step reads files only through its declared inputs, '
                'because only they enter the step\'s version and are bound into its image '
                '(an earlier run\'s object: declare an input of its type and give provide={input: {"object": "<object id>"}}, '
                'the id detail(run_id=..., section="steps") shows). ' + path_hint)))
        elif isinstance(value, str) and Path(value).is_absolute() and Path(value).is_relative_to(Path.cwd()):
            reuse_warnings.append(dict(where=where, value=value, hint=(
                f'{where}={value!r} is an absolute path under the caller\'s working directory; with another working directory, this parameter makes reuse fail. '
                + path_hint)))
    for step in steps:
        local_paths(step['params'], 'steps.' + step['id'] + '.params', 'script' in step)
    from ..literal_hint import literal_warnings
    # The quantities the template is asked for all need more samples than selected: stop before running, in the
    # quantity's words.
    # The template's main quantities are all under switches left at an empty default (an external set the user
    # supplies: motif sites, gene sets): its question is not answered, so stop and say which set to give.
    # a call naming its measures (measures=, plan-asked-only) asks only those: a main quantity it does not name is
    # not this call's question
    primary = primary_entries(query, values)
    off = [w.strip() for e in primary for w in str(e.get("when") or "").split(",") if w.strip()
           and w.strip() in declarations and w.strip() not in supplied and not values.get(w.strip())]
    said_off = set()
    if primary and not main and off:
        for switch in dict.fromkeys(off):
            slot = next((s for s in query.get("inputs", {}).values()
                         if "$" + switch in json.dumps(s.get("select", {}).get("external_sets", ""))), None)
            items = [e["measure"] for e in primary if switch in str(e.get("when"))]
            said_off.update(items)
            rest = [m for m in asked_measures(query, values)]
            errors.append({"where": "params." + switch, "what": "main quantity off",
                           "hint": f"{', '.join(items)} (what this template answers) needs {switch}, which is empty"
                                   + (f": {_declare_hint(dataset, slot)}" if slot else f"; give {switch}.")
                                   + (f" Giving {switch}=[] explicitly runs only the rest ({', '.join(rest)})." if rest else "")})
    short = [r for r in unmet if stops(r)]
    if main and set(main) <= {r["item"] for r in short}:
        # what the selection can give: not the checks the generator adds (`auto`: label, batch), which are no quantity
        # of the template and which the plan's own rules turn off for a selection that cannot give them
        autos = {e["measure"] for e in query.get("measures") or [] if isinstance(e, dict) and e.get("auto")}
        rest = [m for m in asked_measures(query, values) if m not in {r["item"] for r in short} and m not in added
                and m not in autos and not (measure_registry(library).get(m) or {}).get("feeds")]
        other = (f"; what this selection can give: compose(measures={json.dumps(rest)})" if rest else "")
        errors.extend({"where": "measures." + r["item"], "what": f"needs {r['needs']}", "got": r["has"],
                       "samples": r["samples"],
                       "hint": (f"{r['item']} {r['why']}; {r['has']}. To get it: {r['fix']}{other}."
                                if r["kind"] == "files" else
                                f"{r['item']} {r['why']} and needs {r['needs']}; this selection has {r['has']} "
                                f"({', '.join(r['samples']) or 'none'}). To meet it: {r['fix']}{other}.")}
                      for r in short if r["item"] in main)
    if not errors:
        errors.extend(unresolved_position_sets(steps, inputs, store))
    errors.extend(silent_measures(query, values, outputs, not_produced, skip_hits,
                                  said_off | {r["item"] for r in unmet if stops(r)},
                                  story=lambda p: param_story(library, dataset, plan.concepts, p)))
    errors[:] = caller_errors(errors, steps, declarations, supplied, list(groups) or dataset.options("condition"),
                              owners=step_owners(steps, query), asked=asked_measures(query, values))
    preconditions = precondition_rows(library, dataset, steps, values, notes, delivered_measures) if not errors else []
    said = {r["item"] for r in short}
    preconditions = [r for r in preconditions if r["item"] not in said]
    skips_dropped = [(s, "unmet_need") for s in skips if set(s["items"]) <= said]
    skips = [s for s in skips if not set(s["items"]) <= said]
    one = selected_samples(dataset, values) if not errors else []
    if len(one) == 1:
        # One sample: nothing is compared between samples. One line says it (single_sample below) instead of a
        # replicate row per comparison step and a skip row per pair step.
        pairs = [s for s in skips if str(s["needs"]).startswith("at least 2 samples")]
        single = dict(sample=one[0], left_out=sum(len(s["steps"]) for s in pairs),
                      no_replicates=sorted({r["item"] for r in preconditions}))
        skips = [s for s in skips if s not in pairs]
        skips_dropped += [(s, "single_sample") for s in pairs]
        preconditions = []
    else:
        single = None
    replicate_notes = replicate_origin_rows(library, dataset, steps, values) if not errors else []
    pairing = pairing_notes(library, dataset, steps, values, sources) if not errors else []
    # a delivered quantity's note that names a verb this plan does not run (it describes another branch)
    from ..delivers import held, method_claims
    text_warnings = [dict(quantity=item['quantity'], phrase=phrase, verbs=verbs, hint=(
        f"note of {item['quantity']!r} names {phrase!r} ({', '.join(verbs)}), which this plan does not run: "
        "the note describes another branch of the template; read the table, not the note"))
        for item in (query.get('delivers') or []) if held(item, values, scopes)
        for _, phrase, verbs in method_claims(library, [item.get('note', '')], {s.get('operator') for s in steps})
    ] + list(axis_choices.values()) if not errors else []
    if not errors:
        _reuse_inputs(steps)
    # the consumers' quality requirements (quality.yaml requires:) compiled into check rows on their steps, and evaluated on the
    # inputs the plan already knows: units to say on the plan page, and the outputs a refused consumer leaves not available
    from . import quality as quality_requirements
    quality_placed = quality_requirements.place(plan, steps, weight_reads) if not errors else []
    quality_requirements.bind_judged(plan, steps, quality_placed)
    quality_rows = quality_requirements.how_rows(quality_placed, checks)
    quality_refused = quality_requirements.refusals(quality_placed, checks, plan, steps)
    if quality_rows:
        how["quality"] = quality_rows
    empty = coverage.empty_input_steps(steps, query, inputs) if not errors else {}
    runnable = coverage.runnable_steps(steps, left_out_measures)
    weight_chroms = {}
    for sid, by_matrix in weight_reads.items():
        if sid in runnable:
            for oid, chroms in by_matrix.items():
                if oid not in targets:
                    weight_chroms.setdefault(oid, set()).update(chroms)
    # the measures that read a weight the engine recomputed (a rebalanced layer, D149): {measure: [samples]}, so a card puts
    # `[weights recomputed by the engine]` on the number lines of those samples
    from ..failure import measures_hit
    recomputed = {}
    for sid, by_matrix in weight_reads.items():
        samples = sorted({store.get(oid).get("facts", {}).get("sample", {}).get("value") for oid in by_matrix if oid in targets} - {None})
        if sid in runnable and samples:
            for measure in measures_hit({"query": query, "steps": steps, "outputs": outputs}, sid, None):
                recomputed[measure] = sorted(set(recomputed.get(measure, [])) | set(samples))
    from ..dataset import unconverged_notes
    unmet = [(r, bool(errors) and stops(r)) for r in unmet]
    registered = used_registered(query, values, sources, dataset)
    ledger = coverage.build(plan, outputs, skips, skips_dropped, skipped_outputs, skip_hits, empty, unmet, switched_single,
                            single, unavailable_components, dropped, registered, quality_refused)
    compile_keys = coverage.keys(ledger, plan, steps, outputs, errors)
    cost_switches = {name: row.get("cost_switches", {}) for name, row in labels.items()}
    for row in labels.values():
        row.pop("cost_switches", None)
    return {"query": query, "params": values, "param_sources": sources, "inputs": inputs, "steps": steps,
            "cached_outputs": [oid for step in reversed(steps) for oid in cached_outputs.get(step["id"], [])],
            "cost_switches": cost_switches,
            "preconditions": preconditions, "replicate_notes": replicate_notes, "pairing_notes": pairing,
            "text_warnings": text_warnings,
            "outputs": outputs, "errors": errors, "needs": needs, "checks": checks, "how": how,
            "includes": notes, "labels": labels, "switch_scopes": scopes,
            **({"measure_ports": {name: {**port, "refs": [ref for ref in exported.get(port["from"], [port["from"]])
                                                        if ref in types]}
                                 for name, port in plan.ports.items()}} if plan.ports else {}),
            "reuse_warnings": reuse_warnings, "unused_params": unused, "rebalance_notes": rebalance_lines, "rebalanced": list(targets), "weights_recomputed": recomputed,
            "conversion_notes": plan.conversion_notes if not errors else [],
            "unconverged_notes": unconverged_notes(store, weight_chroms, read_chroms=weight_chroms),
            "literal_warnings": literal_warnings(dataset, values, steps),
            "vector_choices": vector_choices if not errors else [],
            "coverage": coverage.coverage_rows(ledger, query, values), "coverage_ledger": ledger.rows,
            **({"unread_inputs": unread} if (unread := unread_inputs(plan)) else {}),
            **compile_keys,
            "depth_plan": depth, "depth_reads": measure_reads(query, values, outputs, depth, measure_names),
            "label_plan": labelled,
            "used_registered": registered,
            # the quantity a caller reads for each step (a failed step's error names it, not the step id)
            "owners": step_owners(steps, query),
            "items": {step["id"]: _item_name(step, notes, delivered_measures, skip_fragments()) for step in steps}}
