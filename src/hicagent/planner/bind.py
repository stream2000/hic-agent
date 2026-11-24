"""Stage B of the planner: parameters are bound (defaults, caller values, derived values, switches, depth plan).

Moved out of `compiler._compile_query` unchanged (phase 2.1-b of the stage-2 split); CHANGELOG-S2.md maps the
old line ranges to the functions here."""

import difflib
import json

from . import rules

SCOPES_PARAM = "part_scopes"            # the template parameter the scoped targets fill (vocabulary concept part_scopes)
DESIGN_PARAM = "comparison_design"      # the template parameter the `design` rule fills (vocabulary concept comparison_design)


def _default_row(name, spec, source, trace):
    """The plan-record row of a value `parameter_default` gave: a registry convention (`dataset:<key>`), the rule that
    produced it with what it read (`rule:<name>`), or the template's own literal (`template`)."""
    if source == "dataset":
        return {"origin": f"dataset:{spec.get('dataset_key', name)}"}
    if trace and trace.get("rule"):
        return {"origin": f"rule:{trace['rule']}", **({"inputs": trace["inputs"]} if trace.get("inputs") else {})}
    if "default" in spec and spec.get("part_measures"):
        # the `measures` list, longer by what the call's parts need (compose select.part_measures): the first part is the record's
        first, *more = spec["part_measures"]
        return {"origin": "rule:part_measures", "inputs": {**first, **({"also": more} if more else {})}}
    if "default" in spec and "asked_by" in spec:
        # a switch the composer turned on for the measures the call named (or the `measures` parameter: the call's own list)
        found = rules.RULES["asked_switch"]["fn"](spec["asked_by"], {"spec": spec})
        return {"origin": "rule:asked_switch", **({"inputs": {"objects": found["objects"]}} if found["objects"] else {})}
    if "default" in spec and spec.get("declared_by"):
        # the value the named measures declare for a runtime slot they share (composer's choice_overrides): the first names it
        # and, as alternatives, the other values the group's members declare for it (`declared_others`: value, the first
        # member that declares it, its source)
        others = [{"value": o["value"], "origin": f"measure:{o['by']}", "why": "declared choice",
                   **({"source": o["source"]} if o.get("source") else {})} for o in spec.get("declared_others") or []]
        return {"origin": f"measure:{spec['declared_by'][0]}", "inputs": {"objects": list(spec["declared_by"])},
                **({"alternatives": others} if others else {})}
    return {"origin": "template"}


def _with_alternatives(plan, name, row):
    """`row` with the alternatives the plan holds for the name (a rule's) and the ones the row carries (a declared choice's)."""
    found = [*(plan.alternatives.get(name) or []), *row.get("alternatives", [])]
    return {**{k: v for k, v in row.items() if k != "alternatives"}, "alternatives": found or None}


def parameter_default(library, dataset, name, spec, context, included=False, basis=None, given=None, trace=None,
                      check=None):
    """The default of a declared parameter: the dataset's convention, the template's literal, else the named rule of its
    `default_from` (planner/rules.py for the generic ones, the asset set's `rules/` for the rest). `given`: the names the call
    sets; `trace`: where the rule says what it read; `check`: called with the parameters a rule reads (reads-before-use)."""
    # An include's literal defaults belong to that module. Parent bindings
    # override them explicitly; dataset defaults apply to public parameters.
    if included and "default" in spec:
        return spec["default"], "query"
    # dataset_key: the dataset convention the parameter reads when it is named otherwise (e.g. a family's scale)
    key = spec.get("dataset_key", name)
    found, args = rules.parse(spec.get("default_from"), library)
    if key in dataset.defaults and spec.get("dataset_default", True) and not (
            rules.named(found, library) and rules.outranks_dataset(found, args, spec, context, library)):
        return dataset.defaults[key], "dataset"
    if "default" in spec:
        return spec["default"], "query"
    if not rules.named(found, library):
        return None
    result = rules.run(found, args, library, dataset, name, spec, context, given, trace, check)
    if "refuse" in result:
        raise DefaultRefused(result["refuse"]["what"], result["refuse"]["hint"], got=result["refuse"].get("got"))
    if "defer" in result:
        return parameter_default(library, dataset, name, {**spec, "default_from": result["defer"]}, context, included,
                                 basis, given, trace, check)
    if basis is not None and result.get("why"):
        basis[name] = result["why"]
    return result["value"], result["source"]


class DefaultRefused(Exception):
    """A derived default that has no value for this selection; the compile reports it at params.<name> with the hint."""

    def __init__(self, what, hint, got=None):
        super().__init__(what)
        self.what, self.hint, self.got = what, hint, got


def _format_choices(origin):
    return dict(pair.split("=", 1) for pair in origin.split(":", 2)[2].split(",") if "=" in pair)


def resolution_of(declarations, contexts, library=None):
    """The order the parameters of a template resolve in, from the rules' declared reads (planner/rules.py `reads_for`):
    declaration order, each parameter behind the parameters its default reads. A read the rule declares under `called` does not
    count, nor does one that closes a cycle (the parameter stays where it was declared). `contexts` maps a composed fragment's
    own names to the names they read."""
    needs = {}
    for name, spec in declarations.items():
        scope = contexts.get(name, {})
        reads = {scope.get(read, read) for read in rules.reads_for(spec, library)}
        needs[name] = [key for key in declarations if key in reads and key != name]
    order, state = [], {}

    def visit(name):
        if name in state:
            return
        state[name] = "open"
        for key in needs[name]:
            visit(key)
        state[name] = "done"
        order.append(name)

    for name in declarations:
        visit(name)
    return {name: declarations[name] for name in order}


def bind(plan):
    """Bind the parameters: defaults, caller values, derived values, switches (B13-B28 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        ASKED, CONTROL, ENGINE_CHECKS, PAIR_BY, _missing_references, _refs, _when, contract, depth_readings,
        main_measures, measure_registry, replace_parameters, select_with_earlier, selected_groups, stops, unmet_needs)
    accept, batch_off_reason, concepts = plan.accept, plan.batch_off_reason, plan.concepts
    dataset, declarations, derived = plan.dataset, plan.declarations, plan.derived
    earlier, errors, generated = plan.earlier, plan.errors, plan.generated
    issue, library = plan.issue, plan.library
    narrowed, normalize, parameter_basis = plan.narrowed, plan.normalize, plan.parameter_basis
    pending, provide, query = plan.pending, plan.provide, plan.query
    sources, store, supplied = plan.sources, plan.store, plan.supplied
    unsupported_value, values = plan.unsupported_value, plan.values

    assembly = dataset.raw.get("assembly")
    # contig_base (registry): haplotype contigs that read their base chromosome's assembly tracks; refused here when a
    # base is not in the table or its length differs from the contig's (hicagent/chrom_scope.contig_base)
    contig_bases, contig_rows = {}, []
    if dataset.raw.get("contig_base") and assembly in library.references:
        from .. import chrom_scope
        contig_bases, problems = chrom_scope.contig_base(
            dataset.raw["contig_base"], contract.dataset_chroms(dataset),
            library.references[assembly].get("chromsizes_lengths") or {})
        for problem in problems:
            issue("dataset.contig_base", "contig does not lie on its base chromosome", detail=problem,
                  hint=problem + "; correct contig_base in the dataset's registration, or remove the entry.")
        bases = {}
        for contig in contig_bases:
            bases.setdefault(str(dataset.raw["contig_base"][contig]), []).append(contig)
        if bases:
            contig_rows = [{"kind": "contig_base", "assembly": assembly, "bases": bases}]

    contexts = plan.contexts
    defaulted = plan.defaulted = {}      # {name: what the rule that gave its default read} (parameter_default's trace)

    def scoped_values(name, values):
        return {**values, **{key: values[target] for key, target in contexts.get(name, {}).items() if target in values}}

    refused = set()

    def reads_check(name):
        """The reads-before-use report of one parameter's default (a development aid, rules.CHECK_READS): each parameter its
        rule reads that the template resolves after it. The value is not touched."""
        def check(rule, reads):
            for read in rules.unread_before(resolution_order, name, reads, contexts.get(name)):
                row = dict(template=query.get("name"), parameter=name, rule=rule, read=read)
                if row not in rules.VIOLATIONS:
                    rules.VIOLATIONS.append(row)
        return check

    def default_parameter(name, spec, context, included=False, report=True):
        context = replace_parameters(context, values)
        # what the rule read, for the plan record: only the plan's own binding of a parameter records it
        trace = {} if report and not included else None
        if trace is not None:
            defaulted[name] = trace
        try:
            # the names the call itself sets, as this parameter's default rule spells them (scoped: a composed plan's
            # qc_chroms is the fragment's chroms)
            called = {k for k in supplied if "." not in k}
            given = called | {key for key, target in contexts.get(name, {}).items() if target in called}
            return parameter_default(library, dataset, name, spec, context if included else scoped_values(name, context),
                                     included, basis=parameter_basis if report else None, given=given, trace=trace,
                                     check=reads_check(name) if trace is not None and rules.CHECK_READS else None)
        except DefaultRefused as refusal:
            # only a default the plan takes refuses (the receipt's look at a given parameter's rule does not)
            if report and name not in refused:
                refused.add(name)
                issue("params." + name, refusal.what, got=refusal.got, hint=refusal.hint)
            return None, "refused"

    # "alias.param": a parameter of an included template or of a step, set by the caller (applied in _expand).
    dotted = {k: v for k, v in supplied.items() if "." in k and k not in declarations}
    measure_names = measure_registry(library)
    from ..depth_rule import SEEDS, retired_hint
    rule_params = list(query.get("depth_rule") or {})
    for name in [n for n in supplied if n not in declarations and n not in dotted]:  # B23: request (supplied) order
        if name in measure_names:
            # a measure name given as a parameter (library_qc=[] to leave the quantity out of a composition)
            composed = str(query.get("name", "")).startswith("composed-")
            issue("params." + name, "a measure, not a parameter",
                  hint=f"{name} is a measure, not a parameter: measures are named in "
                       + ("params.measures=[...] of this template" if ASKED in declarations and not composed
                          else "compose(measures=[...])")
                       + f". To leave it out, drop {name} from params (and from measures if it is there); to compute "
                       f"it, name it in measures.")
            continue
        defined = [m for m in (query.get("measure_outputs") or {}) if (measure_names.get(m) or {}).get("equal_depth_definition")]
        if defined and (name.endswith("depth_seeds") or name.endswith("same_depth")):
            # the quality checks' equal depth is part of what their measures are (one draw), not seeds of a check
            issue("params." + name, "unknown query parameter", got=supplied[name],
                  hint=f"{name} is not a parameter of this pipeline: {', '.join(defined)} are computed at equal depth as "
                       "the measures are defined (registry equal_depth_definition: one draw whenever asked, the "
                       "original depth beside it); no call turns it on or off or sets its seeds. Drop " + name + ".")
            continue
        # Prefer exact suffixes for a name declared by several families (e.g. loop_bin_size).
        # They can be different scientific settings, so offer each correction independently.
        scoped = [d for d in declarations if d.endswith("_" + name)]
        parameter_aliases = query.get("parameter_aliases") or {}
        close = scoped or difflib.get_close_matches(
            name, [*declarations, *(a for a in parameter_aliases if "." not in a)], 3, 0.5)
        candidates = dict.fromkeys(d if d in declarations else parameter_aliases[d] for d in close)
        fixes = []
        for d in candidates:
            concept, declaration = concepts.get(d) or {}, declarations.get(d, {})
            meaning = str(concept.get("says") or concept.get("means") or declaration.get("means")
                          or declaration.get("basis") or "").strip().rstrip(".")
            call = json.dumps({d: supplied[name]}, ensure_ascii=False, default=str)
            fixes.append(f"{d}" + (f" ({meaning})" if meaning else "") + f" → params={call}")
        hint = f"Remove params.{name}."
        if fixes:
            hint += " For each setting you intend to change, use its declared name: " + "; ".join(fixes) + "."
        else:
            hint += f" Parameters you can give: {', '.join(declarations)}."
        issue("params." + name, "unknown query parameter", got=supplied[name], hint=hint)
    for name in sorted(accept - library.checks.keys() - ENGINE_CHECKS):  # B23: sorted
        issue("accept", "unknown check", got=name)
    invalid = set()
    # The generated log-bin rule can read range and switch defaults declared after the scale; a recipe-dependent view
    # (assembly.view:<recipe>:...) resolves right after its recipe parameter, which may be declared after it.
    # The cooler HiCCUPS switch reads the requested measures, declared after the family parameters.
    resolution_order = resolution_of(declarations, contexts, library)
    # what the caller's typed part targets give the parameters whose concept takes them (part_targets.bind_targets): a value
    # given beforehand, so every rule that reads the parameter sees it; the caller's own value always wins
    from . import part_targets
    target_bound = part_targets.bind_targets(plan) if plan.part_targets else {}
    for name, spec in resolution_order.items():
        if name in supplied:
            value, source = supplied[name], ("confirmed_groups" if name in derived else
                                             "condition_order" if name in narrowed else
                                             "data" if name in generated else "caller")
            row = plan.supplied_origin.get(name) or {"origin": "caller"}
        elif name in target_bound:
            value, source = target_bound[name]["value"], "part_target"
            row = {"origin": "rule:part_targets", "inputs": target_bound[name]["inputs"]}
            default_key = spec.get("dataset_key", name)
            was = (dataset.defaults[default_key] if default_key in dataset.defaults and spec.get("dataset_default", True)
                   else spec.get("default"))
            if was not in (None, [], "") and was != value:
                row["changed_from"] = {"value": was, "origin": ("dataset:" + default_key if default_key in dataset.defaults
                                                                and spec.get("dataset_default", True) else "template"),
                                       "by": "rule:part_targets"}
        elif spec.get("suggest") == "condition_groups":
            pending[name] = {"param": name, "options": []}
            continue
        elif (default := default_parameter(name, spec, {**supplied, **values})) is not None:
            value, source = default
            if source == "refused":
                invalid.add(name)
                continue
            origin = str(spec.get("default_from") or "")
            if value is None and origin.startswith("param:") and origin[6:] in pending:
                # its default is a parameter still to be given (asked for above): not an error of its own
                invalid.add(name)
                continue
            row = _default_row(name, spec, source, defaulted.get(name))
        else:
            kind = spec["type"]
            suggest = spec.get("suggest", kind[5:-1] if kind.startswith("list[") else kind)
            options = dataset.options(suggest)
            if spec.get("suggest") and len(options) == 1:
                value, source = options[0], "data"
                row = {"origin": f"dataset:{suggest}"}
            else:
                pending[name] = {"param": name, "options": options}
                continue
        origin = str(spec.get("default_from") or "")
        if source != "caller" and origin.startswith("param:") and origin[6:] in invalid:
            # a default read from a parameter that is already wrong: that one error, not a second here
            invalid.add(name)
            plan.set(name, value, source, **_with_alternatives(plan, name, row))
            continue
        before = len(errors)
        values[name] = normalize(value, spec["type"], "params." + name)
        if len(errors) == before and "choices" in spec and values[name] not in spec["choices"]:
            unsupported_value("params." + name, name, values[name], spec["choices"])
        if len(errors) == before and "item_choices" in spec:
            options = spec["item_choices"]
            selected = list(dict.fromkeys(values[name]))
            unsupported = [item for item in selected if item not in options]
            if unsupported:
                issue("params." + name, "unsupported list item", got=unsupported, options=options)
            values[name] = selected
        if len(errors) != before:
            invalid.add(name)
        plan.set(name, values[name], source, **_with_alternatives(plan, name, row))

    if not invalid and values.get("signal_classes"):
        kind = values.get("signal_track", "registered")
        if values.get("signal_class_sets") and kind != "registered":
            issue("params.signal_track", "assembly composition uses the Hi-C bin grid",
                  hint="Leave out signal_class_sets to compare A/B bins or use signal_switch_classes for switch bins.")
        if values.get("signal_switch_classes"):
            if kind == "registered":
                issue("params.signal_track", "switch classes require an assembly composition track",
                      hint="Choose gc, at or cpg_oe.")
            if not values.get("reference_condition") or not values.get("conditions"):
                issue("params.signal_switch_classes", "switch classes require reference and compared conditions",
                      hint="Set reference_condition and conditions to the groups whose mean E1 signs will be compared.")

    # Resolve the interval-signal baseline before expanding the steps and assigning the measure's recipe ID.
    # Read the selected signal objects, whose conditions can differ from those of the Hi-C maps.
    selected_signals = None
    baseline = "signal_class_baseline"
    reference_param = "signal_reference_condition"
    signal_reference = values.get(reference_param)
    signal_slot = query["inputs"].get("signals")
    if (not invalid and values.get("signal_classes") and values.get("signal_class_sets")
            and not values.get("signal_switch_classes") and signal_slot):
        try:
            given_signals = provide.get(signal_slot.get("given_as", "signals"))
            if given_signals is None:
                selected_signals = select_with_earlier(dataset, store, signal_slot, values, earlier)
            else:
                selected_signals = [given_signals] if isinstance(given_signals, str) else list(given_signals)
            conditions = [store.get(oid).get("facts", {}).get("condition", {}).get("value")
                          for oid in selected_signals]
        except (KeyError, ValueError, OSError):
            # The usual input validation below reports selection and object errors with their hints.
            conditions = []
        signal_inputs = {"signal_conditions": conditions}
        found = rules.apply("signal_reference_condition", {reference_param: signal_reference}, library=library,
                            inputs=signal_inputs, called=sources.get(reference_param) == "caller")
        if found["value"] is not None:
            signal_reference = found["value"]
            plan.set(reference_param, signal_reference, found["source"], "rule:signal_reference_condition",
                     inputs={"objects": list(selected_signals), "facts": found["facts"]})
            parameter_basis[reference_param] = found["why"]
        found = rules.apply("signal_class_baseline", {baseline: values.get(baseline), reference_param: signal_reference},
                            library=library, inputs=signal_inputs)
        if found["applies"]:
            if sources[baseline] == "caller":
                issue("params." + baseline, found["why"], got="reference_class",
                      hint="Use signal_class_baseline=reference_all to compare each class with the overall signal median.")
            else:
                by = "rule:signal_class_baseline"
                plan.set(baseline, found["value"], "data", by, changed_from=plan.replaced(baseline, values[baseline], by),
                         inputs={"params": {reference_param: signal_reference}, "objects": list(selected_signals),
                                 "facts": found["facts"]})
                parameter_basis[baseline] = f"{baseline} reference_class → {found['value']}: {found['why']}"

    # pair_by: registry or replicate; replicate makes the pairs, so pairs given too would be two answers to one question
    by = values.get("pair_by")
    if by is not None and by not in PAIR_BY:
        issue("params.pair_by", "unknown pairing", got=by, options=list(PAIR_BY),
              hint=f"pair_by is one of {', '.join(PAIR_BY)}: registry (the registry's paired_control or batch, the "
                   "default) or replicate (by replicate number, an assumption the registry does not state).")
    elif by == "replicate" and sources.get("paired_controls") == "caller":
        issue("params.pair_by", "pairs given twice",
              hint="pair_by=replicate makes the pairs from the replicate numbers; give either pair_by=replicate or "
                   "paired_controls, not both.")

    for name, value in dotted.items():
        plan.set(name, value, "caller", "caller")

    # a length that must be whole bins (measure entry `multiple_of`): refused here, not left to fail in the operator
    from ..measure_schema import multiple_errors, snap_default_multiples
    # a default length on a grid it is not whole on (500 kb at 40 kb) takes the nearest whole bins; a given one is refused
    bin_snapped = snap_default_multiples(library, query, values, sources)
    for row in bin_snapped:
        by = "rule:snap_to_bins"
        plan.set(row["param"], values[row["param"]], sources[row["param"]], by,
                 inputs={"params": {row["base"]: row["bin_size"]}},
                 changed_from=plan.replaced(row["param"], row["default"], by))
    errors.extend(multiple_errors(library, query, {k: v for k, v in values.items() if k not in invalid}))

    # A grouping is determined by the selected conditions, never guessed from SCC.
    for name, spec in declarations.items():
        if name in pending and spec.get("suggest") == "condition_groups" and not invalid:
            dependencies = {"conditions", "reference_condition"}
            if dependencies <= values.keys():
                found = rules.apply("condition_groups", values, dataset=dataset)
                plan.set(name, found["value"], found["source"], "rule:condition_groups",
                         inputs={"params": {p: values[p] for p in sorted(dependencies)}, "facts": ["registry.conditions"]})
                del pending[name]

    # Component switches consult the declared dependencies of their verbs.
    unavailable_components = []
    for name, declaration in declarations.items():
        requirement = declaration.get("requires")
        if requirement and values.get(name):
            size = replace_parameters(requirement["bin_size"], values)
            for operator in requirement["operators"]:
                # the method the values choose (an operator with methods; its default when they name none)
                spec = library.operators[operator].for_params(values).spec
                parameters = {**{k: v["default"] for k, v in spec.get("params", {}).items() if "default" in v},
                              **values}
                for missing in _missing_references(spec, parameters, library.references.get(assembly, {}), [size]):
                    unavailable_components.append(dict(component=name, assembly=assembly, operator=operator,
                        **missing, requested=values[name], reason="reference track not registered"))
            if any(row["component"] == name for row in unavailable_components):
                by = "rule:unavailable_reference"
                plan.set(name, [], "unavailable_reference", by, changed_from=plan.replaced(name, values[name], by),
                         inputs={"facts": ["reference.table"]})

    # One selected sample: the same-depth branch and switches whose quantities all compare samples are off, and said.
    # The delivered quantities' declared needs (measures/*.yaml `needs:`) this selection does not meet. When every
    # quantity asked for falls short the plan stops below, so nothing is switched off first (switching the
    # same-depth branch off would leave the stopped quantity's steps an empty input to fail on instead).
    main = main_measures(library, query, values) if not invalid else []
    unmet = unmet_needs(library, dataset, query, values, supplied) if not invalid else []
    stopping = bool(main) and set(main) <= {r["item"] for r in unmet if stops(r)}
    switched_single = (rules.apply("single_sample_switches", values, library=library, dataset=dataset, query=query,
                                   declarations=declarations, values=values, supplied=supplied, main=main)["rows"]
                       if not invalid and not stopping else [])
    for row in switched_single:
        by = "rule:single_sample_switches"
        plan.set(row["param"], values[row["param"]], "single_sample", by,
                 changed_from=plan.replaced(row["param"], row["was"], by),
                 inputs={"params": {p: values[p] for p in rules.SELECTION if p in values}, "facts": ["registry.samples"]})
    if switched_single:
        unmet = unmet_needs(library, dataset, query, values, supplied)

    def bind_parameter(value, kind, where):
        if _refs(value) - values.keys() or _refs(value) & invalid:
            return value
        return normalize(replace_parameters(value, values), kind, where)

    # For the optional draw, [] and the fixed seeds are the only switch values.
    # The depth-sensitivity query has no depth rule and takes seeds as its main input.
    for name in rule_params + (["depth_seeds"] if rule_params and "depth_seeds" in declarations
                               and "depth_seeds" not in rule_params else []):
        if sources.get(name) == "caller" and name not in invalid and values.get(name) not in ([], SEEDS):
            issue("params." + name, "use [] or the fixed seeds", got=values[name], hint=retired_hint(name, rule_params))
    # a parameter that only works beside another (`only_with: <name>` in its entry; the second site set beside the first)
    # is refused when given alone: it would be read by nothing
    for name, spec in declarations.items():
        partner = spec.get("only_with")
        if partner and sources.get(name) == "caller" and values.get(name) and partner in declarations and not values.get(partner) \
                and name not in invalid and partner not in invalid:
            issue("params." + name, "given without " + partner, got=values[name],
                  hint=f"{name} is read only together with {partner}; give {partner} too, or drop {name}.")
    # whether the sample labels are checked before a change is read (label_rule.py): sets label_check before
    # expansion, and before the depth rule, which then sees the check's measures as asked (as a composition naming
    # them does)
    from ..label_rule import MEASURES as LABEL_MEASURES, PARAM as LABEL_CHECK, added_by_generator
    # a call waiting only for the control may still go without it (absent_control): its label and depth rules read
    # the samples the call selects, as they do when the control is given (loop-call planned 2 steps without it, 17
    # with it, when the depth rule waited)
    waiting = set(pending) - {CONTROL}
    asked_by_caller, label_was = values.get(ASKED), values.get(LABEL_CHECK)
    labelled = None
    if (LABEL_CHECK in (query.get("parameters") or {}) and added_by_generator(query, LABEL_CHECK)
            and not errors and not invalid and not waiting):
        found = rules.apply("label_check", values, library=library, called=sources.get(LABEL_CHECK) == "caller", inputs=dict(
            label_measures=list(LABEL_MEASURES), groups=selected_groups(dataset, values)))
        labelled = found["result"]
        if found["set"] is not None:
            values[LABEL_CHECK], sources[LABEL_CHECK] = found["set"], "label_rule"
        if found["measures"] is not None:
            values["measures"] = found["measures"]
    if labelled is not None and sources.get(LABEL_CHECK) == "label_rule":
        by = "rule:label_check"
        plan.set(LABEL_CHECK, values[LABEL_CHECK], "label_rule", by, changed_from=(
            plan.replaced(LABEL_CHECK, label_was, by) if label_was else None),
                 inputs={"params": {p: values[p] for p in rules.SELECTION if p in values}, "facts": ["registry.samples"]})
    if labelled and labelled["added"]:
        by = "rule:label_check"
        plan.set(ASKED, values[ASKED], sources[ASKED], by, changed_from=plan.replaced(ASKED, asked_by_caller, by),
                 inputs={"params": {LABEL_CHECK: values[LABEL_CHECK]}})
    # the batch check is computed beside the measures a call names, as the label check is (rules.batch_check); the
    # measures it added are not what the call named, so no call to copy carries them (`checks_added` below)
    from ..label_rule import BATCH_MEASURES, BATCH_PARAM
    batched = []
    if batch_off_reason:
        by = "rule:batch_only_conversions"
        plan.set(BATCH_PARAM, [], "data", by, changed_from=(
            plan.replaced(BATCH_PARAM, values[BATCH_PARAM], by) if values.get(BATCH_PARAM) else None),
                 inputs={"params": {"batch_off_reason": batch_off_reason}})
    if (BATCH_PARAM in (query.get("parameters") or {}) and added_by_generator(query, BATCH_PARAM)
            and not errors and not invalid and not waiting):
        asked_before = values.get(ASKED)
        parameters = query["parameters"]
        batched = rules.apply("batch_check", values, library=library, inputs=dict(
            batch_measures=list(BATCH_MEASURES), batch_default=(parameters[BATCH_PARAM] or {}).get("default"),
            measures_declared="measures" in parameters))["added"]
        if batched:
            values["measures"] = values["measures"] + batched
            by = "rule:batch_check"
            plan.set(ASKED, values[ASKED], sources[ASKED], by, changed_from=plan.replaced(ASKED, asked_before, by),
                     inputs={"params": {BATCH_PARAM: values.get(BATCH_PARAM)}})
    # which depth branch runs, per family seeds parameter (depth_rule.py): sets those parameters before expansion
    from ..depth_rule import depth_plan
    depth = None
    if query.get("depth_rule") and not errors and not invalid and not waiting:
        # An off-by-default seeds parameter cannot say whether the optional output
        # could be produced. Resolve its other switches with the draw enabled.
        draw_values = dict.fromkeys((*rule_params, "depth_seeds"), SEEDS)

        def bind_with_draw(value, kind, where):
            return bind_parameter(replace_parameters(value, draw_values), kind, where)

        readable = depth_readings(query, lambda w, k: _when(w, bind_with_draw, "outputs." + k + ".when"))
        if contexts:
            depth = {}
            for key, rule in query["depth_rule"].items():
                context = scoped_values(key, values)
                depth.update(depth_plan({"depth_rule": {key: rule}}, dataset, store, context, sources,
                                        selected_groups(dataset, context), readable, library))
                if key in context:
                    values[key] = context[key]
        else:
            depth = depth_plan(query, dataset, store, values, sources, selected_groups(dataset, values), readable, library)
        for param in depth:
            if sources.get(param) == "depth_rule" and param in values:
                plan.set(param, values[param], "depth_rule", "rule:depth_seeds",
                         inputs={"params": {"measures": values.get("measures")}, "facts": ["cis_contacts"]})
    # a swept qualifier that applies to none of the named measures (measure `applies_with`, read from the id parts of
    # the same resolved values, after the depth plan) runs on one value: the steps are built once, not per value
    not_applied = {}
    if not errors and not invalid and not waiting:
        from ..measure_schema import sweeps_not_applying
        not_applied = sweeps_not_applying(library, query, values)
        for name in not_applied:
            if isinstance(values.get(name), list) and len(values[name]) > 1:
                by = "rule:sweeps_not_applying"
                plan.set(name, values[name][:1], sources[name], by, changed_from=plan.replaced(name, values[name], by),
                         inputs={"params": {"measures": values.get("measures")}})
    # the readings the asked measures declare (`readings:` of a measure): which reading the bound values are, who chose it,
    # and the companions an unpinned axis computes beside (rules.readings; DESIGN-READINGS §3). It changes a value only to
    # add such a companion to a list parameter the caller, a template or a preset did not give.
    if not errors and not invalid:
        from ..measure_schema import reading_axes
        from ..measure_schema import fit_to_bins
        fitted = {}     # a companion's value through the snap_to_bins rule, once for each (parameter, value)

        def fit(param, value):
            if (param, value) not in fitted:
                fitted[param, value] = fit_to_bins(library, query, values, param, value)
            return fitted[param, value]

        found = rules.apply("readings", {}, library=library, axes=reading_axes(library, query, values.get(ASKED)), values=dict(values),
                            record=plan.record, skip=not_applied, composed=str(query.get("name", "")).startswith("composed-"), fit=fit)
        for name, value in found["set"].items():
            by = "rule:readings"
            plan.set(name, value, sources[name], by, changed_from=plan.replaced(name, values[name], by),
                     inputs={"params": {"measures": values.get("measures")}})
        plan.update(readings=found["rows"], reading_options=found["options"])
    # the design of each comparison a measure's summary makes (the library's `design` rule, DESIGN-IMPL §3.2): written to the template
    # parameter `comparison_design` only where the template has it (a summary step reads it) and the caller did not give it
    if not errors and not invalid and DESIGN_PARAM in declarations and DESIGN_PARAM not in supplied:
        found = rules.apply_design(library, dataset, values)
        if found is not None:
            reads = rules.table(library)["design"]["reads"]
            plan.set(DESIGN_PARAM, found, "data", "rule:design",
                     inputs={"params": {p: values[p] for p in reads.get("params", ()) if values.get(p) not in (None, [], {})},
                             "facts": list(reads.get("facts", ()))})
    # the scoped targets of the call's parts (how.targets rows with scoped tables), for a summary step that reads them
    if not errors and not invalid and SCOPES_PARAM in declarations and SCOPES_PARAM not in supplied and plan.part_targets:
        scopes = part_targets.scopes_of(plan.part_targets)
        if scopes:
            plan.set(SCOPES_PARAM, scopes, "data", "rule:part_targets",
                     inputs={"parts": list(dict.fromkeys(s["part"] for s in scopes))})
    later_copies, unapplied = {}, {}
    if not errors and not invalid and not waiting:
        from ..measure_schema import measures_not_applying
        later_copies, unapplied = measures_not_applying(library, query, values)
    plan.update(BATCH_MEASURES=BATCH_MEASURES, BATCH_PARAM=BATCH_PARAM, LABEL_CHECK=LABEL_CHECK,
                LABEL_MEASURES=LABEL_MEASURES, SEEDS=SEEDS, assembly=assembly, batched=batched,
                bin_snapped=bin_snapped, bind_parameter=bind_parameter, contig_bases=contig_bases,
                contig_rows=contig_rows, default_parameter=default_parameter, depth=depth, dotted=dotted,
                invalid=invalid, labelled=labelled, later_copies=later_copies, main=main,
                measure_names=measure_names, not_applied=not_applied, selected_signals=selected_signals,
                stopping=stopping, switched_single=switched_single, unapplied=unapplied,
                unavailable_components=unavailable_components, unmet=unmet)
