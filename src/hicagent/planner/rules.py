"""Named rules (stage 2.2-b): the executor and the generic rules.

A parameter's default is `default_from: <rule>[:<arg>…]`. The planner looks the rule up by its name in `RULES`, hands it
exactly the parameters the rule declares it reads (`given["params"]`) and writes what it returns, with what it read, on the
plan record (`rule:<name>`, `inputs`). A rule returns a dict: `value` and `source` (the old word of
`plan.sources`), or `defer` (another `default_from` to take instead), plus optional `why` (said in the parameter's basis) and
`facts` / `objects` (what it read beyond its declaration, said on the record).

Kinds: `default` fills an unset parameter, `switch` is a default whose values are `[]` / `["enabled"]`, `override` replaces a
value already bound (and the record says what it replaced), `map` sets other parameters from one. No rule adds or removes steps.

This module holds the generic rules: those over the registry's roles and over other parameters. The rules about genomics
and Hi-C data live with the asset set (`rules/` of the set, `rules:` in its manifest): each file has a `RULES` table of the
same shape, imports only the standard library, and is handed plain data: `given["params"]`; `given["inputs"]`, the engine-built
inputs it declares in `reads.inputs` (see `INPUTS`); `given["objects"]`, the contract records (`Contract.as_dict`) of the
samples' maps restricted to the fields it declares in `reads.objects`, for the samples `reads.samples` names (`all`,
`selected`, `reference`); `given["spec"]`, the keys of its own declaration it names in `reads.spec`. A `reads` item that depends
on the rule's string or declaration may be a function of `(args, spec)`. The library holds the files as `library.rules`; `table`
joins both.

Order and reads before use: the order a template's parameters resolve in is built from the rules' declared `reads` (bind
`resolution_of`): declaration order, each parameter behind those its default reads. A rule that tests only what the caller gave
declares that read under `called`; it neither moves the parameter first nor counts as a read before use. `reads_for` is what a
default reads and needs resolved first; `unread_before` names the parameters read before their own resolution, which only a
cycle leaves; with `CHECK_READS` on, the bind stage appends each such read to `VIOLATIONS` (a development aid: it never
changes a value)."""

CHECK_READS = False
VIOLATIONS = []

# what selected_groups / selected_samples read
SELECTION = ("reference_condition", "conditions", "confirmed_groups", "groups", "exclude_samples")

RULES = {}


def rule(name, kind, reads=None, says="", source="", split=None, param_args=(), by="default_from", outranks=None):
    """Register the function below as the rule `name`. `reads`: {params, facts, objects}; `split`: how many `:` parts of the
    default_from string are its arguments (None: all); `param_args`: the positions of the arguments that name a parameter the
    rule reads (a position, or (position, the parameter read when the string gives no such argument)); `by`: what applies it, a parameter's `default_from` or a stage reading the request (`request`)."""
    def register(fn):
        RULES[name] = dict(kind=kind, reads=reads or {}, says=says, source=source, split=split, param_args=tuple(param_args),
                           by=by, fn=fn)
        return fn
    return register


def table(library=None):
    """Every rule by name: the engine's, and those of the library's asset sets (`library.rules`)."""
    return {**RULES, **(getattr(library, "rules", None) or {})}


def entry(name, library=None):
    """The rule registered by `name` that a `default_from` applies, else None."""
    found = table(library).get(name)
    return found if found is not None and found.get("by", "default_from") == "default_from" else None


def parse(origin, library=None):
    """(name, args) of a `default_from` string: `<rule>[:<arg>…]`; the arguments of a rule that takes fewer than its
    colons keep the rest in the last one (a literal may hold colons)."""
    name, sep, rest = str(origin or "").partition(":")
    found = entry(name, library)
    if found is None or not sep:
        return name, []
    return name, rest.split(":", found["split"] - 1) if found.get("split") else rest.split(":")


def named(name, library=None):
    """Whether a parameter's `default_from` of this name is a registered rule."""
    return entry(name, library) is not None


def declared(found, key, args, spec=None):
    """What a rule declares under `reads[key]`: the list, or what its function says for this string and declaration."""
    value = found["reads"].get(key)
    return value(args, spec or {}) if callable(value) else (value or ())


def declared_reads(found, args, spec=None):
    """The parameters a rule reads and needs resolved first: those it declares and the arguments that name one. A read it
    declares under `called` is not here (see `declared_called`)."""
    named_args = {(a if isinstance(a, int) else a[0]): (None if isinstance(a, int) else a[1])
                  for a in found.get("param_args", ())}
    return {*declared(found, "params", args, spec),
            *(args[i] if i < len(args) else default for i, default in named_args.items() if i < len(args) or default)}


def declared_called(found, args, spec=None):
    """The parameters a rule reads only as the caller's own value (`reads: {called: [...]}`): it tests what the call gave, so
    the order does not put them first and the reads-before-use check does not count them."""
    return {*declared(found, "called", args, spec)}


def outranks_dataset(name, args, spec, context, library=None):
    """Whether the rule's value takes the place of the dataset's convention for this parameter in this context (the rule
    declares `outranks`: a function of its arguments and the parameters it reads)."""
    found = entry(name, library)
    test = found.get("outranks") if found else None
    if test is None:
        return False
    return bool(test(args, {p: context[p] for p in declared_reads(found, args, spec) | declared_called(found, args, spec)
                            if p in context}))


def _reads(spec, library, of):
    origin = str(spec.get("default_from") or "") if isinstance(spec, dict) else ""
    name, args = parse(origin, library)
    found = entry(name, library)
    if found is None:
        return set()
    reads = of(found, args, spec)
    if name == "param_or" and len(args) > 1:
        reads |= _reads({"default_from": args[1]}, library, of)
    return reads


def reads_for(spec, library=None):
    """The parameters the default of this declaration reads and needs resolved first: its rule's declared `reads` (a
    `default_from` of no registered rule reads nothing). The resolution order is built from these; a `called` read is not
    one (`called_for`)."""
    return _reads(spec, library, declared_reads)


def called_for(spec, library=None):
    """The parameters the default reads only as the caller's own value (the rule's `reads.called`)."""
    return _reads(spec, library, declared_called)


def all_reads_for(spec, library=None):
    """Every parameter the default reads, resolved first or the caller's own: what decides whether a parameter is used."""
    return reads_for(spec, library) | called_for(spec, library)


def unread_before(order, name, reads, scope=None):
    """The parameters in `reads` that the template declares after `name` (the resolution `order` of its parameters): read
    before they hold a value. A parameter the template does not declare (the caller's alone) is not one. `scope` maps a
    composed fragment's own names to the names they read."""
    names = list(order)
    at = names.index(name) if name in names else len(names)
    scope = scope or {}
    out = []
    for read in sorted(reads):
        target = scope.get(read, read)
        if target in names and names.index(target) > at:
            out.append(read)
    return out


def _selected(library, dataset, params, built):
    from ..compiler import selected_samples
    return selected_samples(dataset, params)


def _chroms(library, dataset, params, built):
    from .. import contract
    return contract.dataset_chroms(dataset)


def _mcool_layers(library, dataset, params, built):
    """{sample: {path, layers: {size: {path, group}}}} of the selected samples' multiresolution coolers."""
    from ..compiler import matrix_readers
    out = {}
    for sample in built["selected_samples"]:
        file = dataset.samples[sample]["files"].get("mcool") or {}
        out[sample] = dict(path=file.get("path"), layers={
            int(size): dict(path=spec.get("path", file.get("path")), group=matrix_readers.layer_group(spec, size, file))
            for size, spec in (file.get("resolutions") or {}).items()})
    return out


def _measure_parameters(library, dataset, params, built):
    from ..compiler import measure_registry
    registry = measure_registry(library)
    return {m: sorted((registry.get(m, {}).get("parameters") or {})) for m in params.get("measures") or []}


# The inputs an asset rule may declare in `reads.inputs`, each built (in the order declared, from the library, the dataset, the
# parameters the rule reads and the inputs built before it) only when asked for: a rule builds only what it declares. Plain
# data, never an engine object.
INPUTS = {
    "matrix_chroms": _chroms,                                                                 # {name: length} every matrix has
    "assembly": lambda library, dataset, params, built: dataset.raw.get("assembly"),
    "reference": lambda library, dataset, params, built: library.references.get(dataset.raw.get("assembly")),   # the table, or None
    "reference_tables": lambda library, dataset, params, built: sorted(library.references),
    "selected_samples": _selected,                                                            # the samples the selection holds
    "mcool_layers": _mcool_layers,
    "hiccups_resolutions": lambda library, dataset, params, built: _hiccups_resolutions(),
    "measure_parameters": _measure_parameters,                                                # {measure: [its parameters]}
    "shared_bin_sizes": lambda library, dataset, params, built: dataset.options("shared_bin_sizes"),   # every sample has them
    "feature_roles": lambda library, dataset, params, built: {                                # {sample: [roles it ships annotations of]}
        s: sorted((dataset.samples[s]["files"].get("features") or {})) for s in built["selected_samples"]},
    "boundary_calls": lambda library, dataset, params, built: {                               # {sample: [{resolution, window}]}
        s: [{"resolution": b.get("resolution"), "window": b.get("window")}
            for b in dataset.samples[s]["files"].get("boundaries") or []] for s in built["selected_samples"]},
    "registered_loop_sets": lambda library, dataset, params, built: external_set_names(dataset, "loop_set"),
    "registered_peak_factors": lambda library, dataset, params, built: {                    # {peak set: {condition, factor}} as declared
        name: {k: dataset.external_sets[name].get("declare", {}).get(k) for k in ("condition", "factor")}
        for name in external_set_names(dataset, "peak_set")},
    "sample_loop_measures": lambda library, dataset, params, built: _sample_loop_measures(library),
    "comparison_samples": lambda library, dataset, params, built: _comparison_samples(dataset, params),   # {groups, facts}
}


def _comparison_samples(dataset, params):
    """What the `design` rule reads of the registry: {groups: {condition: [samples]} of the reference, the compared and the
    between conditions (selected_groups: the caller's groups, else the registered members, minus exclude_samples), facts:
    {sample: {cohort, batch, paired_control}} for the facts the sample records}."""
    from ..compiler import selected_groups
    conditions = [*(params.get("conditions") or []), *(params.get("between_conditions") or [])]
    groups = selected_groups(dataset, {**params, "conditions": list(dict.fromkeys(conditions))})
    facts = {}
    for samples in groups.values():
        for s in samples:
            record = dataset.samples.get(s) or {}
            facts[s] = {k: record[k] for k in ("cohort", "batch", "paired_control") if record.get(k) not in (None, "")}
    return dict(groups={c: list(m) for c, m in groups.items()}, facts=facts)


def _sample_loop_measures(library):
    """The measures read from each sample's own loops: those whose fragment the loop family includes under the switch
    sample_loop_calls (registry measures/*.yaml, `fragment`)."""
    import json
    from ..compiler import measure_registry
    from ..library.load import _memo, parse_yaml
    family = (library.root / "fragments" / "loop-family" / "fragment.yaml")
    if not family.exists():
        return []
    steps = _memo("yaml", family, lambda p: parse_yaml(p.read_text())).get("steps") or []
    gated = {s["include"] for s in steps if "include" in s and "$sample_loop_calls" in json.dumps(s.get("when"))}
    return sorted(name for name, m in measure_registry(library).items() if m.get("fragment") in gated)


def _scope(library, dataset, params, scope):
    """The samples a rule reading `objects` is handed: `all` the registered samples, `selected` those the call's selection
    holds, `reference` those of the reference condition."""
    if scope == "all":
        return list(dataset.samples)
    from ..compiler import selected_groups, selected_samples
    if scope == "selected":
        return selected_samples(dataset, params)
    if scope == "reference":
        return selected_groups(dataset, params).get(params.get("reference_condition"), [])
    raise ValueError(f"no sample scope {scope!r}: one of all, selected, reference")


def _hiccups_resolutions():
    from ..compiler import matrix_readers
    return list(matrix_readers.HICCUPS_RESOLUTIONS)


def built_inputs(wanted, library, dataset, params):
    """{name: value} of the engine-built inputs `wanted` (INPUTS), each built from the parameters, the library and the inputs
    built before it."""
    built = {}
    for i in wanted:
        built[i] = INPUTS[i](library, dataset, params, built)
    return built


def _family_values(values, name):
    """The distinct values of the parameter `name` under the names a composition of several families gives it (one per family:
    boundary_reference_condition, integration_reference_condition ...), in order of appearance."""
    found = [v for k, v in values.items() if k.endswith("_" + name) and isinstance(v, str) and v]
    return list(dict.fromkeys(found))


def apply_design(library, dataset, values):
    """The `design` rule (the library's, `by="request"`: the stage that reads the request's own values) over the bound
    `values`: {comparisons, steps?}, plain data (see the rule). None when the library has no such rule.
    A composition of several families renames a parameter they share to one per family (reference_condition becomes
    boundary_reference_condition, integration_reference_condition ...) and leaves none under the plain name. The rule reads the
    plain name, so it found no reference, made no comparison and the design came out empty: the caller's pairing
    (`paired_controls`) was no longer read (Q12 If r1, r2). Without the plain name the rule runs once for each distinct value
    the families give, and the comparisons join."""
    found = table(library).get("design")
    if found is None:
        return None
    reads = found["reads"].get("params", ())
    params = {p: values[p] for p in reads if p in values}
    runs = [params]
    if not params.get("reference_condition"):
        runs = [{**params, "reference_condition": r} for r in _family_values(values, "reference_condition")] or runs
    out = None
    for given in runs:
        part = found["fn"]([], dict(params=given, inputs=built_inputs(found["reads"].get("inputs", ()), library, dataset, given),
                                    called=(), name="comparison_design"))["value"]
        if out is None:
            out = part
        else:
            out["comparisons"] += [c for c in part["comparisons"] if c not in out["comparisons"]]
    return out


def run(found, args, library, dataset, name, spec, context, called, trace=None, check=None):
    """Run the rule `found` (a name `entry` knows) for the parameter `name`; its result (see the module docstring). `check` is
    called with the parameters the rule reads before it runs (the bind stage's reads-before-use report)."""
    rule_ = entry(found, library)
    reads = declared_reads(rule_, args, spec) | declared_called(rule_, args, spec)
    if check is not None:
        check(found, reads_for({**spec, "default_from": ":".join([found, *args])}, library))
    given = dict(params={p: context[p] for p in sorted(reads) if p in context}, called=called, name=name)
    if wanted := declared(rule_, "inputs", args, spec):
        given["inputs"] = built_inputs(wanted, library, dataset, given["params"])
    if fields := declared(rule_, "objects", args, spec):
        from .. import contract
        scope = declared(rule_, "samples", args, spec) or "selected"
        given["objects"] = contract.sample_records(dataset, _scope(library, dataset, given["params"], scope), fields)
    if keys := declared(rule_, "spec", args, spec):
        given["spec"] = {k: spec[k] for k in keys if k in spec}
    if found in RULES:       # the engine's own rules take the registry's dataset; a library rule is handed plain data only
        given.update(dataset=dataset, library=library, spec=spec)
    result = rule_["fn"](args, given)
    if "defer" not in result and "refuse" not in result and trace is not None:
        inputs = {}
        if given["params"]:
            inputs["params"] = dict(given["params"])
        if read := result.get("read"):           # parameters the rule resolved itself (its own read of another default)
            inputs.setdefault("params", {}).update(read)
        if objects := result.get("objects"):
            inputs["objects"] = list(objects)
        if facts := result.get("facts", rule_["reads"].get("facts")):
            inputs["facts"] = list(facts)
        if vectors := result.get("vectors"):
            inputs["vectors"] = list(vectors)
        trace.clear()
        trace.update(rule=found, inputs=inputs)
    return result


# ---- the generic rules ------------------------------------------------------------------------------------------------

@rule("literal", "default", says="the text after the colon", split=1)
def literal(args, given):
    return dict(value=args[0] if args else "", source="query")


@rule("concept", "default", says="the single-sourced default declared by a vocabulary concept", split=1)
def concept_default(args, given):
    from ..library.load import _memo, parse_yaml
    name = args[0] if args else given.get("name")
    path = given["library"].root / "vocabulary" / "concepts" / f"{name}.yaml"
    entry = _memo("yaml", path, lambda p: parse_yaml(p.read_text())) if path.is_file() else {}
    defaults = (entry or {}).get("defaults") or {}
    if "default" not in defaults:
        raise KeyError(f"vocabulary concept {name!r} declares no defaults.default")
    return dict(value=defaults["default"], source="query", objects=[f"vocabulary/concepts/{name}.yaml"])


@rule("param", "default", says="the value another parameter resolved to", split=1, param_args=(0,))
def param(args, given):
    return dict(value=given["params"].get(args[0]), source="query")


@rule("param_or", "default", says="the value the caller gave one parameter, else what another rule gives", split=2,
      param_args=(0,))
def param_or(args, given):
    # param_or:<name>:<rule>: the value the caller gave <name> (called: the names the call sets), else <rule>. A step whose own
    # default differs from a shared parameter's (the chromosome pairs' chromosomes beside the quality checks' autosomes) still
    # follows a caller who sets the shared one.
    other, inner = args
    if other in (given["called"] or ()) and given["params"].get(other) is not None:
        return dict(value=given["params"][other], source="query")
    return dict(defer=inner)


@rule("asked_switch", "switch", by="spec", reads=dict(spec=["default"]),
      says="on, because the call named a measure that sits under the switch (the measures are on the record); on the `measures` "
           "parameter, the measures the call named")
def asked_switch(args, given):
    # The composer (planner/compose) turns a switch on for the measures the call named: it writes the literal and `asked_by:
    # [<measure>...]` on the parameter. The bind stage hands the names to this rule (`by="spec"`: not a `default_from`), which
    # returns the literal and names them on the record.
    return dict(value=given["spec"]["default"], source="query", objects=list(args))


@rule("dataset.other_conditions", "default", says="the registered conditions other than the reference",
      reads=dict(params=["reference_condition"], called=["condition_order", "confirmed_groups", "groups"],
                 facts=["registry.conditions"]))
def other_conditions(args, given):
    # condition_order, groups and confirmed_groups are read as the caller's own values (`called`): the order of conditions a
    # default takes is the one the call asks about, and factor_order's default reads these conditions back.
    dataset, params = given["dataset"], given["params"]
    reference = params.get("reference_condition", dataset.defaults.get("reference_condition"))
    order = params.get("condition_order")
    if order and not (params.get("confirmed_groups") or params.get("groups")):
        # A caller who orders the conditions (a time course, a dose series) is asking about those: the default
        # takes the conditions of the order and the reference, not every condition the registry holds (a caller
        # who wants more gives conditions). Caller's groups bring their own selection (planning._off_order names
        # what lies off the order there).
        return dict(value=[c for c in dict.fromkeys(order) if c != reference], source="condition_order")
    return dict(value=[c for c in dataset.conditions if c != reference and not dataset.derived_only(c)], source="data")


@rule("dataset.factor_order", "default", says="the reference first, then the conditions this run compares",
      reads=dict(params=["reference_condition", "conditions"]))
def factor_order(args, given):
    # treatment factors compared with the control (not a series): the control first, then the conditions this run
    # compares; an ordered-steps reader (trajectory_steps) takes them as an order and uses only its per-condition endpoints
    dataset, params = given["dataset"], given["params"]
    reference = params.get("reference_condition", dataset.defaults.get("reference_condition"))
    return dict(value=[reference, *[c for c in params.get("conditions") or [] if c != reference]], source="data")


@rule("dataset.condition_times", "default", says="the registered time of each group whose members share one",
      reads=dict(params=["confirmed_groups", "groups", "reference_condition", "conditions"], facts=["registry.time_axis"]))
def condition_times(args, given):
    # Groups (caller's, else conditions) with their registered times; only groups
    # whose members share one time take part, so untimed controls stay off the axis.
    dataset, params = given["dataset"], given["params"]
    groups = params.get("confirmed_groups") or params.get("groups") or {
        c: dataset.members(c) for c in [params.get("reference_condition"), *params.get("conditions", [])] if c}
    return dict(value=dataset.group_times(groups), source="data")


@rule("dataset.paired_controls", "default", says="the control samples the registry pairs with each compared sample",
      reads=dict(params=[*SELECTION, "pair_by"], facts=["registry.pairing"]))
def paired_controls(args, given):
    from ..compiler import paired_controls as pairs
    return dict(value=pairs(given["dataset"], given["params"]), source="data")


@rule("dataset.held_out_callers", "default", says="the samples that call each reference sample's held-out boundaries",
      reads=dict(params=[*SELECTION, "bin_size"], facts=["registry.series", "registry.conditions"]))
def held_out_callers(args, given):
    # {reference sample: [calling samples]}: the other samples of the reference condition, and with a registry `series` fact
    # the samples of the other series at the same registered time; [] for a sample with neither (its boundaries stay self-called)
    from ..compiler import held_out_callers as callers
    value = callers(given["dataset"], given["params"])
    say = [f"{sample} is measured at boundaries called in {', '.join(names)}" if names else
           f"{sample} has no other sample of its condition (or of another series at its time) to call its boundaries, "
           f"so they stay self-called (flag self_called_boundaries)" for sample, names in value.items()]
    return dict(value=value, source="data", why="; ".join(say), facts=["registry.series", "registry.conditions", "registry.samples"])


@rule("dataset.held_out_samples", "default", says="the calling samples of held-out boundaries that are not selected",
      reads=dict(params=[*SELECTION, "bin_size", "boundary_sources"], facts=["registry.series", "registry.conditions"]))
def held_out_samples(args, given):
    # none when the held-out reading is switched off: their maps would be read for nothing
    from ..compiler import held_out_samples as extra
    if "held_out" not in (given["params"].get("boundary_sources") or []):
        return dict(value=[], source="data")
    return dict(value=extra(given["dataset"], given["params"]), source="data")


@rule("dataset.registered_features", "switch", says="on when a selected sample ships annotations of that role",
      reads=dict(params=list(SELECTION)), split=1)
def registered_features(args, given):
    # dataset.registered_features:<role>: on exactly when some selected sample ships annotations of that role
    # (files.features.tad / loop): the dataset's own TAD or loop annotations are listed beside what is called here,
    # with the source, caller and resolution the registry gives; a dataset without any leaves the item out, no
    # error.
    from ..compiler import selected_samples
    dataset, role = given["dataset"], args[0]
    samples = selected_samples(dataset, given["params"])
    return dict(value=["enabled"] if any(role in dataset.samples[s]["files"].get("features", {}) for s in samples) else [],
                source="data", facts=[f"registry.files.features.{role}"])


@rule("dataset.single_samples", "default", says="the samples alone in their selected condition",
      reads=dict(params=list(SELECTION)))
def single_samples(args, given):
    # the samples alone in their selected condition (the control too): split into halves, the difference of the
    # halves is their own noise ruler (split_half, pair_contrast halves)
    from ..compiler import selected_groups
    return dict(value=[m[0] for m in selected_groups(given["dataset"], given["params"]).values() if len(m) == 1], source="data")


@rule("dataset.library_qc", "switch", says="on when the registry gives some sample alignment statistics or a batch",
      reads=dict(facts=["registry.library_qc"]))
def library_qc(args, given):
    return dict(value=["enabled"] if given["dataset"].library_qc() else [], source="data")


@rule("dataset.time_unit", "default", says="the unit of the registered time axis", reads=dict(facts=["registry.time_axis"]))
def time_unit(args, given):
    return dict(value=(given["dataset"].time_axis or {}).get("unit", ""), source="data")


def external_set_names(dataset, kind, conditions=None):
    from ..importing import ADAPTERS
    return [name for name, record in dataset.external_sets.items()
            if record.get("type", ADAPTERS.get(record.get("adapter"), [None])[0]) == kind
            and (conditions is None or record.get("declare", {}).get("condition") in conditions)]


@rule("external_sets.loop_set", "default", says="the registered loop sets", reads=dict(facts=["registry.external_sets"]))
def loop_set(args, given):
    return dict(value=external_set_names(given["dataset"], "loop_set"), source="data")


@rule("external_sets.role", "default", says="the registered external sets declared with that role for the dataset's assembly",
      reads=dict(facts=["registry.external_sets"]), split=1)
def by_role(args, given):
    # external_sets.role:<role>: the external sets whose declaration names that role (declare.role), and whose declared assembly,
    # when it names one, is the dataset's. A reference set a lab registers once for an assembly (an annotation of a kind a
    # measure reads, such as a class reference) is thereby found without the caller naming it; none registered = [].
    dataset = given["dataset"]
    assembly = (dataset.raw or {}).get("assembly")
    return dict(value=[name for name, record in dataset.external_sets.items()
                       if record.get("declare", {}).get("role") == args[0]
                       and record.get("declare", {}).get("assembly") in (None, assembly)], source="data")


@rule("external_sets.peak_set", "default", says="the registered peak sets declared for the compared conditions",
      reads=dict(params=["reference_condition", "conditions"], facts=["registry.external_sets"]))
def peak_set(args, given):
    params = given["params"]
    conditions = {params.get("reference_condition"), *params.get("conditions", [])}
    return dict(value=external_set_names(given["dataset"], "peak_set", conditions), source="data")


@rule("external_sets.gene_set", "default", says="the dataset's registered gene annotation, when exactly one gene set is registered",
      reads=dict(facts=["registry.external_sets"]))
def gene_set(args, given):
    # One annotation is the one to read; none, or several (which one?), leaves the list empty: the call that needs a gene
    # annotation (orientation_track=gene_density) says what to give, and the one that only reads it beside GC (the agreement of
    # the two phasing tracks) writes that there was no second track.
    names = external_set_names(given["dataset"], "gene_set")
    return dict(value=names if len(names) == 1 else [], source="data")


# ---- the rules the normalise and bind stages apply to the request's own values ------------------------------------------------

def apply(found, params, library=None, inputs=None, **objects):
    """Run the rule `found` over `params` (only those it declares it reads are given), the `inputs` the stage built for it and
    the objects it is handed (dataset, declarations, ...); its result. For the rules a stage applies where the request is
    read, not a parameter's default."""
    rule_ = table(library)[found]
    reads = rule_["reads"].get("params", ())
    return rule_["fn"]([], dict(params={p: params[p] for p in reads if p in params}, inputs=inputs or {}, library=library,
                                 **objects))


@rule("depth.sample_depths", "default", says="each sample's cis contacts as the depth rule read them", reads=dict(facts=["depth.depths"]))
def sample_depths(args, given):
    # The depth rule's read of each sample (a plan's `depth`: {group: {depths: {sample: contacts}}}), a reading a verdict row
    # reports beside its ruler; the verdict does not use it. Nothing read, nothing given.
    depth = (given.get("inputs") or {}).get("depth") or {}
    read = {k: v for group in depth.values() for k, v in (group.get("depths") or {}).items() if v}
    return dict(value=read, source="data", inputs={"facts": ["depth.depths"]}) if read else dict(value=None)


@rule("derived_matrix_method", "override", by="request",
      says="a step that reads only matrices this plan makes takes the method the format those matrices are produced in maps to")
def derived_matrix_method(args, given):
    # `choices` is the {format: method} map of the parameter's `dataset.matrix_format_choice` default; `kinds` the formats the
    # step's bound matrices are produced in (a registered matrix keeps the shared recipe, so it is not here). One format
    # that maps to another method than the step has takes it.
    kinds, choices = given["kinds"], given["choices"]
    method = choices.get(next(iter(kinds))) if len(kinds) == 1 else None
    return dict(value=method if method and method != given["method"] else None)


@rule("enabled_by", "switch", says="a switch whose branch only a given parameter or input reads is on when the call gives it", by="request")
def enabled_by(args, given):
    # A switch the template marks `enabled_by: [names]` (parameters or inputs) is turned on when the call gives one of
    # them and leaves the switch itself out: naming what only the switched branch reads asks for that branch. Done
    # before the registry roles fill anything, so only the caller's own values count. One row per switch turned on, in
    # declaration order (a switch turned on counts as given for the ones after it).
    supplied, provide, rows = dict(given["supplied"]), given["provide"], []
    for name, spec in given["declarations"].items():
        hit = next((b for b in spec.get("enabled_by") or [] if b in supplied or provide.get(b)), None)
        if hit and name not in supplied:
            supplied[name] = ["enabled"]
            rows.append(dict(name=name, value=["enabled"], hit=hit, why=f"Enabled because the call gave {hit}.",
                             inputs={"params": {hit: supplied[hit]}} if hit in supplied else {"objects": [hit]}))
    return dict(rows=rows)


def chosen_by(origin, composed=False):
    """Who chose a parameter's value, from its plan-record origin (DESIGN-READINGS §3.1): the caller of this call (`caller`), a verify
    query or preset (`template`, `preset:<name>`), a context rule (`rule:<name>`), or the library's default. In a composed
    plan the template is the composer's own, so its value is the vocabulary's default (a switch no measure declares)."""
    origin = str(origin or "caller")
    if origin == "caller":
        return "caller"      # the value was given in this call; nothing records that a question named it
    if origin == "template" and not composed:
        return "verify"
    if origin.startswith("preset:"):
        return "verify"
    if origin == "rule:asked_switch":
        return "default"     # the composer's own: the switch is on because a measure under it was named
    if origin.startswith("rule:"):
        return origin
    return "default"


PINNED = ("caller", "verify")


def _holds(value, wanted, listed):
    """Whether a bound value is the reading `wanted`: a list parameter's first element is its primary."""
    if listed:
        return isinstance(value, list) and bool(value) and value[0] == wanted
    return value == wanted


@rule("readings", "override", by="request",
      says="each axis of a measure's declared readings: which reading the bound values are, who chose it, and the companions "
           "its default computes beside")
def readings(args, given):
    """The generic `readings` rule (DESIGN-READINGS §3). It knows no measure or parameter: `given["axes"]` is one row per asked
    measure and axis, {measure, axis, spec (the measure's declared axis), params ({declared key: template parameter}),
    lists (the template parameters that take a list)}; `given["values"]` the bound values and `given["record"]` the plan
    record, whose origins say who chose each parameter. Returns `rows` (the plan's `how.readings`), `options` ({template
    parameter: the declared alternatives its axes give, each with its `reading` tag}) and `set` ({template parameter: the
    list value that also computes the companions its axis declares `beside`}, only for an axis nothing pinned). A caller's,
    template's or preset's value is never changed; a reading that cannot be added is said with why not.
    `given["fit"]` (optional) is `fit(parameter, value)`: where the parameter's values must be whole bins it returns {value,
    bin_size} for the value the `snap_to_bins` rule puts in place of one that is not whole, else None. An axis nothing pinned
    computes a declared value as that fitted value: the companion is added, matched and tagged as the value it really is
    (`snapped_to`, `bin_size` on its tag), and one that snaps onto the primary is not computed twice (`why_not`)."""
    values, record, composed = given["values"], given["record"], given.get("composed", False)
    fit = given.get("fit")
    rows, options, set_, skip = [], {}, {}, given.get("skip") or {}
    for axis in given["axes"]:
        spec, params, lists, name = axis["spec"], axis["params"], axis["lists"], axis["measure"]
        opts = spec["options"]
        if any(p not in values for p in params.values()):
            continue        # a parameter still to be given: nothing to say yet
        by = [chosen_by((record.get(p) or {}).get("origin"), composed) for p in params.values()] or ["default"]
        chose = next((b for b in PINNED if b in by), None) or next((b for b in by if b != "default"), "default")
        pinned = chose in PINNED

        def used(param, value):
            """(the value the plan computes for a declared one, what moved it): a caller's pinned list is taken as it is."""
            moved = None if fit is None or pinned else fit(param, value)
            return (moved["value"], moved) if moved else (value, None)

        matches = [o for o in opts if o.get("sets") and all(
            _holds(values.get(params[k]), used(params[k], v)[0], lists.get(params[k])) for k, v in o["sets"].items())]
        # an axis whose readings the primary step writes (no option sets anything) has the default as its primary
        written = not any(o.get("sets") for o in opts)
        # a switch axis (the default sets nothing, another option turns a list switch on): with every switch of the axis left
        # empty the default is the reading, not a value outside the declared ones
        default = next((o for o in opts if o.get("default")), None)
        off = bool(params) and bool(default) and not default.get("sets") and all(
            lists.get(p) and values.get(p) == [] for p in params.values())
        primary = matches[0] if matches else default if written or off else None
        row = {"measure": name, "axis": axis["axis"], "kind": spec["kind"],
               **({"question_names": True} if spec.get("question_names") else {}),
               "primary": primary["name"] if primary else None, "chosen_by": chose, "params": sorted(set(params.values()))}
        if primary is None:
            outside = {p: values.get(p) for p in row["params"]}
            row["value"] = next(iter(outside.values())) if len(outside) == 1 else outside
        companions = []
        for o in opts:
            if o is primary:
                continue
            tag = {"name": o["name"], "cost": o["cost"]}
            keys = [params[k] for k in o.get("sets") or {}]
            wanted = {k: used(params[k], v) for k, v in (o.get("sets") or {}).items()}
            moved = next((m for _, m in wanted.values() if m), None)
            if moved:
                tag.update(snapped_to=next(v for v, m in wanted.values() if m), bin_size=moved["bin_size"])
            onto = len(keys) == 1 and primary and primary.get("sets") and moved and all(
                used(params[k], v)[0] == wanted[k][0] for k, v in primary["sets"].items() if k in wanted)
            if not o.get("sets"):
                tag.update(computed=True, computed_by="the primary step")
            elif onto:
                tag.update(computed=False, why_not="snaps onto the primary at this bin")
            elif all(lists.get(p) and wanted[k][0] in (values.get(p) or []) for k, p in zip(o["sets"], keys)):
                tag.update(computed=True, computed_by=chose if pinned else "default")
            else:
                add = (o.get("computed") == "beside" and not pinned and o["cost"] != "expensive" and len(keys) == 1
                       and lists.get(keys[0]) and keys[0] not in skip)
                if add:
                    key = next(iter(o["sets"]))
                    value = [*values[keys[0]], wanted[key][0]]
                    set_[keys[0]] = value
                    values = {**values, keys[0]: value}
                    tag.update(computed=True, computed_by="rule:readings")
                else:
                    tag.update(computed=False, why_not=(
                        "expensive" if o["cost"] == "expensive" else "listed" if o.get("computed") != "beside" else
                        f"pinned by {(record.get(keys[0]) or {}).get('origin', 'caller')}" if pinned else
                        "not applied here" if keys[0] in skip else "listed"))
            companions.append(tag)
            for key in o.get("sets") or {}:
                options.setdefault(params[key], []).append(
                    {"value": wanted[key][0], "source": o.get("source"),
                     "reading": {"measure": name, "axis": axis["axis"], "name": o["name"], "kind": spec["kind"],
                                 **{k: v for k, v in tag.items() if k in ("cost", "computed", "why_not", "snapped_to", "bin_size")}}})
        row["companions"] = companions
        if primary and primary.get("source"):
            row["source"] = primary["source"]
        rows.append(row)
    return dict(rows=rows, options=options, set=set_)


def bin_size_families(slots, declarations):
    """(the families a common `bin_size` can go to, whether the request is that one family alone). `slots` is what the
    composer gives for each family: {family: {slots: [parameter names], bin_size: follows | own, why, unless_alone}}, from
    the family fragment's own declaration. A family that is `own` and names its slot `bin_size` (a composition of that family
    alone) takes the common size by its own name, so no other family counts; a template that declares `bin_size` itself
    needs no mapping."""
    alone = len(slots) == 1
    own = next((f for f, spec in slots.items() if spec["bin_size"] == "own" and "bin_size" in spec["slots"]), None)
    if own:
        return {own: slots[own]}, alone
    return ({} if "bin_size" in declarations else slots), alone


@rule("common_bin_size", "map", says="a common bin_size goes to the resolution parameter of each family that follows it",
      by="request")
def common_bin_size(args, given):
    # The caller's one `bin_size` over a composed template: each family that `follows` gets it on its one resolution
    # slot (a slot the call already gave another value is refused); a family that is `own` keeps its own default and says
    # the common size as an alternative, unless it is the only family and `unless_alone` says it then takes the size.
    # Rows are the slots it sets, in family order; `mapping` is what how.bin_size_mapping says.
    size, supplied, declarations = given["size"], given["supplied"], given["declarations"]
    rows, alternatives, families, defaults, taken, problems = [], {}, {}, {}, {}, []
    inputs = {"params": {"bin_size": size}}
    for family, spec in given["families"].items():
        names = spec["slots"]
        if spec["bin_size"] == "own":
            for name in (n for n in names if n in declarations and n not in supplied):
                parameter = f"{family}_{name}" if name == "bin_size" else name
                if spec.get("unless_alone") and given["alone"]:
                    # Nothing else in the request reads a bin size, so the caller means this family's grid.
                    rows.append(dict(name=name, value=size, given_as=f"bin_size ({family}-only request)", inputs=inputs))
                    taken[family] = parameter
                else:
                    defaults[family] = {"parameter": parameter, "why": spec["why"]}
                    alternatives[name] = [{"value": size, "origin": "rule:common_bin_size", "why": spec["why"]}]
            continue
        if len(names) != 1 or names[0] not in declarations:
            detail = f"separate resolution slots ({', '.join(names)})" if len(names) > 1 else "no resolution slot"
            problems.append(f"{family} has {detail}")
            continue
        name = names[0]
        if name in supplied and supplied[name] != size:
            problems.append(f"{family} already gives {name}={supplied[name]!r}")
        families[family] = name
    if problems:
        return dict(rows=[], alternatives={}, mapping=None,
                    error={"where": "params.bin_size", "what": "cannot apply a common bin size", "got": size,
                           "hint": ". ".join(problems) + ". Give the family resolution parameters separately."})
    rows += [dict(name=name, value=size, given_as="bin_size", inputs=inputs) for name in families.values()
             if name not in supplied]
    return dict(rows=rows, alternatives=alternatives,
                mapping={"value": size, "families": families, **({"defaults": defaults} if defaults else {}),
                         **({"taken": taken} if taken else {})})


@rule("conditions_from_groups", "default", says="the conditions of the confirmed grouping other than the reference",
      reads=dict(params=["confirmed_groups", "groups", "reference_condition"]), by="request")
def conditions_from_groups(args, given):
    # The confirmed grouping is the single source: treated conditions follow from it.
    dataset, params = given["dataset"], given["params"]
    groups = params.get("confirmed_groups") or params.get("groups") or {}
    reference = params.get("reference_condition", dataset.defaults.get("reference_condition"))
    if not (groups and reference):
        return dict(value=None)
    reference = given["aliases"].get(reference, reference)
    return dict(value=[c for c in groups if c != reference], source="data",
                inputs={"params": {"groups": groups, "reference_condition": reference}})


@rule("time_groups", "default", says="condition x time groups when a condition's members carry more than one registered time",
      reads=dict(params=["exclude_samples", "condition_order", "conditions", "reference_condition"], facts=["registry.time_axis"]), by="request")
def time_groups(args, given):
    # A registered time axis with several times inside one condition: the default grouping is condition x time (group names
    # generated from the facts); the caller's groups win (the caller of this rule asks only when none are given). With an
    # ordered scope (condition_order, no conditions) the groups are the reference's and those on the order; a split condition
    # the caller named stands for all of its groups (`conditions`: the rewritten list, with the one it replaced).
    dataset, params, aliases = given["dataset"], given["params"], given["aliases"]
    timed = dataset.time_groups(params.get("exclude_samples", []))
    if not timed:
        return dict(value=None)
    out = dict(inputs={"facts": ["registry.time_axis"]}, narrowed=False)
    order = params.get("condition_order")
    if order and not params.get("conditions"):
        # the order is the question's scope (see other_conditions): the generated groups are the reference's and
        # those on the order, not every timed group the registry holds
        reference = aliases.get(params.get("reference_condition", dataset.defaults.get("reference_condition")),
                                params.get("reference_condition", dataset.defaults.get("reference_condition")))
        timed = {g: m for g, m in timed.items() if g == reference or g in order
                 or dataset.samples[m[0]]["condition"] == reference}
        out.update(narrowed=True, inputs={"params": {"condition_order": order, "reference_condition": reference},
                                          "facts": ["registry.time_axis"]})
    out["value"] = timed
    parts = {}
    for group, members in timed.items():
        parts.setdefault(dataset.samples[members[0]]["condition"], []).append(group)
    if isinstance(params.get("conditions"), list):
        named = params["conditions"]
        rewritten = list(dict.fromkeys(g for c in named for g in parts.get(aliases.get(c, c)) or [c]))
        if rewritten != named:
            out["conditions"] = dict(value=rewritten, was=named)
    return out


@rule("condition_groups", "default", says="the selected conditions as groups of their registered members",
      reads=dict(params=["conditions", "reference_condition", "exclude_samples"], facts=["registry.conditions"]), by="request")
def condition_groups(args, given):
    return dict(value=given["dataset"].groups(given["params"]), source="data")


@rule("single_sample_switches", "override", says="switches whose branch compares samples are off when one sample is selected",
      reads=dict(params=list(SELECTION), facts=["registry.samples"]), by="request")
def single_sample_switches(args, given):
    """Switches turned off because the selection holds one sample, as rows {param, was, why}; values changed in place.
    A same-depth switch (parameter marked depth_match) downsamples every sample to the shallowest one: with one
    sample nothing is thinned and the branch repeats the full map. A switch whose measures (the template's
    `measures:` entries under it) all need more samples than selected computes nothing meaningful. Only switches
    the caller did not give, and the same-depth ones only when no target depth is given (depth_reference,
    target_contacts); never a switch holding one of the quantities asked for (main: main_measures), which instead
    stops the plan or reads not evaluable (unmet_needs)."""
    from ..compiler import measure_needs, selected_samples
    from ..label_rule import PARAM as LABEL_CHECK
    library, dataset, query = given["library"], given["dataset"], given["query"]
    declarations, values, supplied, main = given["declarations"], given["values"], given["supplied"], given["main"]
    chosen = selected_samples(dataset, values)
    if len(chosen) >= 2:
        return dict(rows=[])
    needs = measure_needs(library)
    under = {}
    for entry in query.get("measures") or []:
        for when in str(entry.get("when") or "").split(","):
            if when.strip():
                under.setdefault(when.strip(), []).append(entry["measure"])
    rows = []
    for name, spec in declarations.items():
        if name in supplied or not isinstance(values.get(name), list) or not values[name]:
            continue
        if name == LABEL_CHECK:
            continue   # the plan's label rule turns it off with one sample and says so on its own line
        if spec.get("depth_match") and not values.get("depth_reference") and not values.get("target_contacts"):
            why = (f"only {len(chosen)} sample selected ({', '.join(chosen) or 'none'}): no other sample to bring to "
                   "the same depth, the branch would repeat the full map")
        elif under.get(name) and not set(under[name]) & set(main) and all(
                int((needs.get(m) or {}).get("samples", 1)) > len(chosen) for m in under[name]):
            why = (f"its quantities ({', '.join(under[name])}) compare samples and only {len(chosen)} sample is "
                   f"selected ({', '.join(chosen) or 'none'})")
        else:
            continue
        rows.append(dict(param=name, was=values[name], why=why))
        values[name] = []
    return dict(rows=rows)
