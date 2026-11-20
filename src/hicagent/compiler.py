"""Compile flat query manifests without invoking operators."""
from __future__ import annotations

from copy import deepcopy
import difflib
from functools import cache
import heapq
import json
import math
import re

from pathlib import Path
from types import SimpleNamespace

from hicagent_config import Config

from . import chromnames, reference_gc
from .dataset import MATRIX_FORMATS, UnbalancedLayer, matrix_chroms, matrix_format, registered_files, sample_resolutions, unreadable
from .conversion import CONVERTED, insert_conversions, swaps as converted_swaps, weight_refusals
from .delivers import expand as expand_delivers
from .execution_identity import step_execution_identity
from .library.load import bind_environment, operator_of, operator_version
from .measure_plan import lower_measure_plan
from .runners import check_runner_paths
from .schema import sha256_json
from .value_expansion import expand_values, parameter_refs as _refs, replace_parameters, slot_kinds


def _enabled(value):
    return bool(value) and all(not isinstance(item, list) or bool(item) for item in value)


# A switch is a list parameter (on when non-empty) or a string parameter (on when not empty, e.g. an endpoint
# condition: giving it turns on the steps that need it).
SWITCH = ["list", "string"]


def _when(value, bind_parameter, where):
    # {not: $x} runs a branch only while switch x is off (e.g. call positions unless the caller gave some);
    # {equals: [$x, v]} only while the string parameter x is v (e.g. the .hic of a sample is read only for the
    # Juicer method of the compartment call).
    if isinstance(value, dict):
        if "equals" in value:
            name, expected = value["equals"]
            return bind_parameter(name, ["string"], where) == expected
        if "contains" in value:
            name, member = value["contains"]
            bound = bind_parameter(name, "list[string]", where)
            return isinstance(bound, list) and member in bound
        return not _when(value["not"], bind_parameter, where)
    # Keep each switch separate: flattening lists erases an empty component.
    if isinstance(value, list) and any(isinstance(item, dict) for item in value):
        return bool(value) and all(_when(item, bind_parameter, where) for item in value)
    if isinstance(value, list):
        return bool(value) and all(_enabled(bind_parameter(item, SWITCH, where)) for item in value)
    return _enabled(bind_parameter(value, SWITCH, where))


def _off(value, bind_parameter, where):
    """The switches in a `when` that turn it off, for the delivery's not_produced record."""
    off = []
    for item in value if isinstance(value, list) else [value]:
        if isinstance(item, dict):
            if not _when(item, bind_parameter, where):
                if "contains" in item:
                    off.append(str(item["contains"][0]).lstrip("$"))
                elif "equals" in item:
                    off.append(f"{str(item['equals'][0]).lstrip('$')} is not {item['equals'][1]}")
                else:
                    off.append("not " + str(item["not"]).lstrip("$"))
        elif not _enabled(bind_parameter(item, SWITCH, where)):
            off.append(str(item).lstrip("$"))
    return off


def _missing_references(spec, parameters, references, bin_sizes):
    missing = []
    for declaration in reference_gc.declarations(spec, parameters):
        track = declaration["track"]
        sizes = [declaration["bin_size"]] if "bin_size" in declaration else bin_sizes
        if track == "gc":
            for size in sizes:
                if not references.get("fasta") and not reference_gc.registered(references, size):
                    missing.append(dict(track=track, bin_size=size))
        elif not references.get(track):
            missing.append(dict(track=track))
    return [dict(row) for row in {tuple(row.items()): row for row in missing}.values()]


def _slot(spec):
    return {"type": spec} if isinstance(spec, str) else spec


def include_bindings(step, child, parent):
    """The one rule for what an include hands its child: {child parameter: (expression, how)}.
    how is 'explicit' (written in the include's params; wins) or 'inherited' (the enclosing template
    declares a same-named parameter, or an enclosing sweep binds that name). A parameter in neither is
    absent and takes the child's own default. parent: {name visible where the include is written: expression}."""
    supplied = step.get("params") or {}
    out = {}
    for name in child.get("parameters", {}):
        if name in supplied:
            out[name] = (supplied[name], "explicit")
        elif name in parent:
            out[name] = (parent[name], "inherited")
    return out


def _override_paths(chain):
    """The names a caller may write before the parameter in run(params={"alias.param": value}): the include
    aliases and step id leading to it, with or without the for_values block ids around them."""
    return {".".join(n for _, n in chain), ".".join(n for k, n in chain if k != "block")}


# Parameter types naming a place on the genome (written as the plotting and virtual 4C verbs read them). The
# chromosome is resolved at compile time and checked as chroms is (compile_query); the verbs parse the text again.
REGION_FORMS = {"region": "chrom:start-end (bp, 0-based half-open, commas allowed, e.g. chr18:20,000,000-25,000,000), "
                          "or chrom alone for the whole chromosome",
                "locus": "chrom:start-end (bp, 0-based half-open, commas allowed, e.g. chr18:31,000,000-31,020,000)"}
_REGION = re.compile(r"\s*([^:\s]+)(?::([\d,_]+)-([\d,_]+))?\s*")


def region_parts(value, kind):
    """(chrom, start, end) of a region or locus parameter value, start/end None for a whole chromosome; () for the
    empty region (a verb's "no region"); None when the text is not of the kind."""
    if kind == "region" and value == "":
        return ()
    m = _REGION.fullmatch(value) if isinstance(value, str) else None
    if not m or (kind == "locus" and m.group(2) is None):
        return None
    chrom, start, end = m.groups()
    if start is None:
        return chrom, None, None
    start, end = (int(x.replace(",", "").replace("_", "")) for x in (start, end))
    return (chrom, start, end) if end > start else None


def _typed(value, kind):
    if isinstance(kind, list):
        return any(_typed(value, k) for k in kind)
    if kind.startswith("list["):
        return isinstance(value, list) and all(_typed(v, kind[5:-1]) for v in value)
    predicate = {"int": lambda: type(value) is int,
                 "float": lambda: type(value) in (int, float),
                 "bool": lambda: type(value) is bool,
                 "list": lambda: isinstance(value, list),
                 "string": lambda: isinstance(value, str),
                 "condition": lambda: isinstance(value, str),
                 "sample": lambda: isinstance(value, str),
                 "mapping": lambda: isinstance(value, dict),
                 "region": lambda: region_parts(value, "region") is not None,
                 "locus": lambda: region_parts(value, "locus") is not None,
                 "null": lambda: value is None}.get(kind)
    return predicate() if predicate else None


def _without_refs(binding, drop):
    """The binding with the references in `drop` taken out (an optional slot reading a skipped step is left empty)."""
    if isinstance(binding, dict):
        refs = binding["from"] if isinstance(binding["from"], list) else [binding["from"]]
        return {**binding, "from": [r for r in refs if r not in drop]}
    if isinstance(binding, list):
        return [r for r in binding if r not in drop]
    return [] if binding in drop else binding


def input_refs(binding):
    if isinstance(binding, dict):
        refs = binding["from"]   # an include input bound to [] (or to a list) leaves a list here
        return refs if isinstance(refs, list) else [refs]
    return binding if isinstance(binding, list) else [binding]


def whole(binding):
    """`{from: <ref>, all: true}`: the whole list, also in a for_each step walking that reference."""
    return isinstance(binding, dict) and binding.get("all") is True


def matched(binding):
    """`{from: <ref>, match: <fact>}`: the one object whose fact equals the current for_each item's."""
    return isinstance(binding, dict) and "match" in binding


def binding_text(binding):
    """A slot's binding as plan and outline lines print it: `matrices`, `all matrices`, `matrices by sample`."""
    if whole(binding):
        return "all " + ", ".join(map(str, input_refs(binding)))
    if matched(binding):
        return f"{binding['from']} by {binding['match']}"
    return str(binding)


def map_binding(binding, function):
    if isinstance(binding, dict):
        # {from: [refs], match|all}: a list there too (a for_each walking several references, _expand)
        return {**binding, "from": map_binding(binding["from"], function)}
    if isinstance(binding, list):
        return [function(v) for v in binding]
    return function(binding)


def bind_inputs(step, bindings, store, each=None):
    result = {}
    for slot, binding in step["in"].items():
        if slot == CONVERTED:   # the conversions this step waits for: not a slot, they swap .hic matrices for coolers below
            continue
        ids = [oid for ref in input_refs(binding)
               for oid in ([each] if each is not None and ref == step.get("for_each") and not whole(binding)
                           else bindings[ref])]
        if matched(binding):
            fact = binding["match"]
            value = store.get(each)["facts"][fact]["value"]
            ids = [oid for oid in ids if store.get(oid)["facts"].get(fact, {}).get("value") == value]
            # `optional: true`: none is allowed (the object this one is paired with may not exist, e.g. the .hic of a
            # sample registered with only a cooler); the step gets an empty slot and says so itself. Two never is.
            if len(ids) != 1 and not (len(ids) == 0 and binding.get("optional")):
                raise ValueError(f"{step['id']}.{slot}: match {fact}={value!r} selected {len(ids)} objects, expected "
                                 + ("at most one" if binding.get("optional") else "one"))
        result[slot] = ids
    if CONVERTED in step["in"]:
        swapped = converted_swaps(step, bindings, store)
        result = {slot: [swapped.get(oid, oid) for oid in ids] for slot, ids in result.items()}
    return result


def _optional(spec):
    """An input declaring count min 0 may be omitted."""
    bounds = spec.get("count")
    return bounds is not None and (bounds if isinstance(bounds, int) else bounds.get("min", 0)) == 0


def _unbound_input(alias, query, slot, optional=False):
    return {"where": f"steps.{alias}.bind.{slot}", "what": "include input not bound",
            "hint": f"input slot {slot} of include {alias} ({query}) has no bind; "
                    f"write bind: {{{slot}: <outer input or step reference>}} in that include"
                    + (f"; this slot may be empty: if it is really not used, write {slot}: []." if optional else ".")}


def _empty_needed(origin, step, slot):
    """A step needs objects from an included input that an include bound to nothing (or left unbound)."""
    return {"where": origin["where"], "what": "include input empty but needed",
            "hint": f"{slot} of step {step} uses this input, but {origin['how']}, so it has no data. "
                    "Bind it to an outer input or a step reference, or turn off the switch that uses it."}


def _count(count, spec, where, errors):
    bounds = spec.get("count", {})
    if isinstance(bounds, int):
        bounds = {"min": bounds, "max": bounds}
    if count is not None and (count < bounds.get("min", 0) or count > bounds.get("max", float("inf"))):
        wanted = (f"{bounds.get('min', 0)}" if bounds.get('min', 0) == bounds.get('max') else
                  f"{bounds.get('min', 0)}–{bounds.get('max', 'any')}")
        errors.append({"where": where, "what": "wrong object count", "got": count, "expected": bounds,
                       "hint": f"{count} objects selected, {wanted} needed here" + (f"; selected by select {json.dumps(spec['select'], ensure_ascii=False)}: change the parameters it refers to (conditions, samples, resolution or external sets)"
                                                                       if spec.get('select') else '') + '.'})



def _declare_hint(dataset, spec):
    """An input chosen from external sets got none: say whether one is registered, and how to declare a file."""
    from .importing import ADAPTERS
    kind = spec["type"]
    registered = [n for n, r in dataset.external_sets.items()
                  if r.get("type", ADAPTERS.get(r.get("adapter"), [None])[0]) == kind]
    params = ", ".join(sorted(_refs(spec["select"]["external_sets"]))) or "select.external_sets"
    if registered:
        return f"the dataset registers {kind}: {registered}; put one of these names in {params}."
    adapter = next((a for a, (t, _) in ADAPTERS.items() if t == kind), None)
    return (f"the dataset registers no {kind} external set. Declare the file with run(external_sets={{set name: declaration}}, query=…), then put the set name in {params}; "
            f"declaration format: {{path: file path, type: {kind}, adapter: {adapter}, declare: {{assembly: as the file's source states it, optional (left out, the import checks it), "
            "coordinate_system: as in the original file, condition: original condition, cell: cell type, source: data source, role: use in this run}}; "
            "details in describe(names=[\"external_sets\"]).")


def _shared_in_formats(dataset, formats, samples=None):
    """The resolutions every sample has in one of the listed formats (`mcool`, `mcool,juicer_dense`), ascending."""
    kinds = [k.strip() for k in formats.split(",") if k.strip()]
    records = dataset.samples.values() if samples is None else (dataset.samples[name] for name in samples)
    sizes = [{r for r in {r for rs in sample_resolutions(s).values() for r in rs}
              if matrix_format(s, r) in kinds} for s in records]
    return sorted(set.intersection(*sizes)) if sizes else []


def _logbin_resolution(dataset, spec, context, formats):
    """The coarsest layer whose diagonal spacing fits the tightest nominal log bin."""
    limits = []
    asked = context.get("measures")
    for rule in spec.get("logbin_ranges", []):
        if asked and rule["measure"] not in asked:
            continue
        if any(not _enabled(context.get(gate[1:])) for gate in rule["when"]):
            continue
        bands = context.get(rule["range"][1:])
        if not isinstance(bands, list) or not bands:
            continue
        if not isinstance(bands[0], list):
            bands = [bands]
        density = rule["bins_per_decade"]
        for band in bands:
            if not isinstance(band, list) or len(band) != 2:
                continue
            lo, hi = band
            if all(isinstance(v, (float, int)) and math.isfinite(v) for v in band) and 0 <= lo < hi:
                # Fixed logbin_expected edges are rounded to whole diagonals. Use the spacing before rounding
                # to preserve the nominal density rather than count the wider bins the rounding leaves.
                limits.append((lo * math.expm1(math.log(10) / density), lo, hi, density))
    chosen = min(limits) if limits else None
    if chosen:
        limit, lo, hi, density = chosen
        samples = selected_samples(dataset, context) or None
        eligible = [r for r in _shared_in_formats(dataset, formats, samples) if r <= limit]
        if eligible:
            size = max(eligible)
            return size, (f"Decay layer {_distance_label(size)} is the coarsest shared layer that fits "
                          f"the nominal log bins at {_distance_label(lo)}–{_distance_label(hi)} "
                          f"(cooltools logbin_expected, {density} bins per decade).")
    shared = _shared_in_formats(dataset, formats) or dataset.options("shared_bin_sizes")
    size = min(shared, key=lambda r: (abs(r - 1000), r))
    why = ("no shared layer fits the nominal log-bin spacing" if chosen else "there is no active distance range")
    return size, f"Decay layer {_distance_label(size)} uses the nearest-1 kb default because {why}."


def _distance_label(bp):
    for unit, factor in (("Mb", 1_000_000), ("kb", 1_000)):
        if bp >= factor:
            return f"{bp / factor:g} {unit}"
    return f"{bp:g} bp"


def parameter_default(library, dataset, name, spec, context, included=False, basis=None):
    # An include's literal defaults belong to that module. Parent bindings
    # override them explicitly; dataset defaults apply to public parameters.
    if included and "default" in spec:
        return spec["default"], "query"
    # dataset_key: the dataset convention the parameter reads when it is named otherwise (e.g. a family's scale)
    key = spec.get("dataset_key", name)
    if key in dataset.defaults and spec.get("dataset_default", True):
        return dataset.defaults[key], "dataset"
    if "default" in spec:
        return spec["default"], "query"
    origin = spec.get("default_from")
    if origin == "assembly.autosomes":
        record = library.references[dataset.raw["assembly"]]
        autosomes = [c for c in record["chroms"] if str(c).removeprefix("chr").isdigit()]
        # Spelled as the dataset's matrices spell them (chr9 for a 9-spelled assembly table): chromnames.
        return chromnames.spell(autosomes, matrix_chroms(dataset), record.get("chromsizes_lengths")), "assembly"
    if origin and origin.startswith("dataset.matrix_chroms_except:"):
        # dataset.matrix_chroms_except:<chrom,chrom>: the chromosomes the registered matrices cover, as the registry spells
        # them, except those named (chromnames.key: chrY and Y are one); the lab standard of a question whose authors' products
        # cover chrX (standard_defaults). Without registered chromosome sizes the assembly's autosomes.
        # Unplaced and alternative contigs are left out too: "all chromosomes but chrY and chrM" means the assembly's primary
        # chromosomes (its registered chromosome table; without one, the names that are primary by spelling).
        left = {chromnames.key(c) for c in origin.split(":", 1)[1].split(",") if c}
        sizes = matrix_chroms(dataset)
        record = library.references.get(dataset.raw.get("assembly"))
        primary = {chromnames.key(c) for c in record["chroms"]} if record else None
        if sizes:
            return [c for c in sizes if chromnames.key(c) not in left
                    and (chromnames.key(c) in primary if primary else chromnames.is_primary(c))], "data"
        return parameter_default(library, dataset, name, {**spec, "default_from": "assembly.autosomes"}, context)
    if origin and origin.startswith("assembly.view:"):
        # assembly.view:<recipe parameter>:<value>=<view>,...: a recipe that allows one view only takes it (CustardPy's
        # Juicer PC1 is per whole chromosome, so compartment_method=custardpy_juicer gives chrom); any other value of
        # the recipe parameter, the assembly's preferred view. The compile resolves the recipe parameter first (_compile_query).
        _, recipe, mapping = origin.split(":", 2)
        fixed = dict(pair.split("=", 1) for pair in mapping.split(",") if "=" in pair)
        if context.get(recipe) in fixed:
            return fixed[context[recipe]], "query"
        return parameter_default(library, dataset, name, {**spec, "default_from": "assembly.view"}, context)
    if origin == "assembly.view":
        from .library import module_at
        domains = module_at(library.root / "domains.py")
        identity = SimpleNamespace(facts={"reference": {"value": {"assembly": dataset.raw["assembly"]}}})
        allowed = domains.compartment_views({"matrices": [identity]}, references=library.references)
        return domains.preferred_compartment_view(allowed), "assembly"
    if origin == "dataset.other_conditions":
        reference = context.get("reference_condition", dataset.defaults.get("reference_condition"))
        order = context.get("condition_order")
        if order and not (context.get("confirmed_groups") or context.get("groups")):
            # A caller who orders the conditions (a time course, a dose series) is asking about those: the default
            # takes the conditions of the order and the reference, not every condition the registry holds (a caller
            # who wants more gives conditions). Caller's groups bring their own selection (planning._off_order names
            # what lies off the order there).
            return [c for c in dict.fromkeys(order) if c != reference], "condition_order"
        return [c for c in dataset.conditions if c != reference and not dataset.derived_only(c)], "data"
    if origin == "dataset.factor_order":
        # treatment factors compared with the control (not a series): the control first, then the conditions this run
        # compares; an ordered-steps reader (trajectory_steps) takes them as an order and uses only its per-condition endpoints
        reference = context.get("reference_condition", dataset.defaults.get("reference_condition"))
        return [reference, *[c for c in context.get("conditions") or [] if c != reference]], "data"
    if origin == "dataset.condition_times":
        # Groups (caller's, else conditions) with their registered times; only groups
        # whose members share one time take part, so untimed controls stay off the axis.
        groups = context.get("confirmed_groups") or context.get("groups") or {
            c: dataset.members(c) for c in [context.get("reference_condition"), *context.get("conditions", [])] if c}
        return dataset.group_times(groups), "data"
    if origin and origin.startswith("param:"):
        # param:<name>: the value an earlier parameter resolved to (e.g. a fraction-of-full-effect reading's 100% end
        # defaults to the reference condition); the earlier one is declared before it
        return context.get(origin.split(":", 1)[1]), "query"
    if origin == "dataset.paired_controls":
        return paired_controls(dataset, context), "data"
    if origin and origin.startswith("dataset.registered_features:"):
        # dataset.registered_features:<role>: on exactly when some selected sample ships annotations of that role
        # (files.features.tad / loop): the dataset's own TAD or loop annotations are listed beside what is called here,
        # with the source, caller and resolution the registry gives; a dataset without any leaves the item out, no
        # error.
        role = origin.split(":", 1)[1]
        samples = selected_samples(dataset, context)
        return (["enabled"] if any(role in dataset.samples[s]["files"].get("features", {}) for s in samples) else []), "data"
    if origin == "dataset.single_samples":
        # the samples alone in their selected condition (the control too): split into halves, the difference of the
        # halves is their own noise ruler (split_half, pair_contrast halves)
        return [m[0] for m in selected_groups(dataset, context).values() if len(m) == 1], "data"
    if origin == "dataset.library_qc":
        # on by default exactly when the registry gives some sample alignment statistics or a batch
        return (["enabled"] if dataset.library_qc() else []), "data"
    if origin == "dataset.time_unit":
        return (dataset.time_axis or {}).get("unit", ""), "data"
    if origin == "dataset.finest_shared_resolution":
        return min(dataset.options("shared_bin_sizes")), "data"
    if origin and origin.startswith("dataset.finest_shared_resolution:"):
        # dataset.finest_shared_resolution:<format>[,<format>]: the finest resolution every sample has in one of the
        # listed formats (data/registry/FIELDS.md), for a family whose operators read only those (P(s) reads cooler:
        # a 1 kb bin that only the .hic has would bind Juicer maps the decay operators refuse). A resolution an
        # earlier format of MATRIX_FORMATS has is read from it, so a listed format later in the order counts only
        # where no earlier unlisted one has it. Without any, the finest shared resolution (the compile then says
        # which operator does not read the format).
        shared = _shared_in_formats(dataset, origin.split(":", 1)[1])
        return (shared[0] if shared else min(dataset.options("shared_bin_sizes"))), "data"
    if origin and origin.startswith("dataset.shared_resolution_for_log_bins:"):
        value, why = _logbin_resolution(dataset, spec, context, origin.split(":", 1)[1])
        if basis is not None:
            basis[name] = why
        return value, "data"
    if origin and origin.startswith("dataset.shared_resolution_near:"):
        # A conventional scale (e.g. 100 kb for compartments, 1 kb for P(s)) mapped onto what the data has; with
        # :<format>[,<format>] only the resolutions every sample has in those formats (as finest_shared_resolution).
        target, _, kinds = origin.split(":", 1)[1].partition(":")
        shared = _shared_in_formats(dataset, kinds) if kinds else []
        return min(shared or dataset.options("shared_bin_sizes"), key=lambda r: (abs(r - int(target)), r)), "data"
    if origin == "dataset.registered_loops":
        # Switch on when every selected sample has its own registered loop calls (files.features.loop): the
        # dataset's loops are used as they are, and calling loops again is the caller's explicit choice ([]).
        samples = selected_samples(dataset, context)
        registered = bool(samples) and all("loop" in dataset.samples[s]["files"].get("features", {}) for s in samples)
        return (["enabled"] if registered else []), "data"
    if origin and origin.startswith("dataset.matrix_format_choice:"):
        return matrix_format_choice(dataset, name, origin, context), "data"
    if origin == "dataset.hic_files":
        # Switch on when every selected sample registers a .hic (files.hic): a step that runs a Juicer tool on the
        # .hic (HiCCUPS loop calls) is the default there; a sample without one would need another tool, so one tool
        # for every sample of a comparison means on only when all have it.
        samples = selected_samples(dataset, context)
        return (["enabled"] if samples and all("hic" in dataset.samples[s]["files"] for s in samples) else []), "data"
    if origin == "loops.sample_calls":
        # Each sample's own loops are taken unless the positions are fixed (anchor_sets) and taking them means calling
        # every sample and every same-depth draw (no registered sample loops): with given positions, strength, per-loop
        # change and any readout of a later condition are read there, and calling each sample was most of a loop run.
        # anchor_sets is declared after this switch: the caller's value, else its default (the registered loop sets)
        anchors = context["anchor_sets"] if "anchor_sets" in context else \
            parameter_default(library, dataset, "anchor_sets", {"default_from": "external_sets.loop_set"}, context)[0]
        fixed = bool(anchors)
        # a call asking for a measure read from each sample's loops (params.measures) is asking for the calls
        asked = set(context.get("measures") or []) & sample_loop_measures(library)
        return (["enabled"] if not fixed or context.get("registered_sample_loops") or asked else []), "data"
    if origin and origin.startswith("dataset.registered_boundaries"):
        # dataset.registered_boundaries[:<bin parameter>:<windows parameter>]: on when every selected sample has the lab
        # pipeline's boundary calls registered (files.boundaries) at that bin size for every window asked; they are
        # used as they are, and calling boundaries again is the caller's explicit choice ([]).
        bins, windows = boundary_scales(origin, context)
        samples = selected_samples(dataset, context)
        def has(sample):
            calls = dataset.samples[sample]["files"].get("boundaries") or []
            return all(any(str(b.get("resolution")) == str(size) and str(b.get("window")) == str(w) for b in calls)
                       for size in bins for w in windows)
        return (["enabled"] if samples and bins and windows and None not in bins + windows and all(map(has, samples))
                else []), "data"
    if origin == "external_sets.loop_set":
        from .importing import ADAPTERS
        return [name for name, record in dataset.external_sets.items()
                if record.get("type", ADAPTERS.get(record.get("adapter"), [None])[0]) == "loop_set"], "data"
    if origin == "external_sets.peak_set":
        from .importing import ADAPTERS
        conditions = {context.get("reference_condition"), *context.get("conditions", [])}
        return [name for name, record in dataset.external_sets.items()
                if record.get("type", ADAPTERS.get(record.get("adapter"), [None])[0]) == "peak_set"
                and record.get("declare", {}).get("condition") in conditions], "data"
    return None

def sample_loop_measures(library):
    """The measures read from each sample's own loops: those whose fragment the loop family includes under the switch
    sample_loop_calls (registry measures/*.yaml, `fragment`)."""
    from .library.load import _memo, parse_yaml
    family = (library.root / "fragments" / "loop-family" / "fragment.yaml")
    if not family.exists():
        return set()
    steps = _memo("yaml", family, lambda p: parse_yaml(p.read_text())).get("steps") or []
    gated = {s["include"] for s in steps if "include" in s and "$sample_loop_calls" in json.dumps(s.get("when"))}
    return {name for name, m in measure_registry(library).items() if m.get("fragment") in gated}


class DefaultRefused(Exception):
    """A derived default that has no value for this selection; the compile reports it at params.<name> with the hint."""

    def __init__(self, what, hint, got=None):
        super().__init__(what)
        self.what, self.hint, self.got = what, hint, got


FORMAT_WORDS = {"mcool": "cooler/mcool", "juicer_dense": "Juicer dense matrices", "hic": ".hic"}


def matrix_format_choice(dataset, name, origin, context):
    """dataset.matrix_format_choice:<bin parameter>:<format>=<value>,...: the value the format the selected samples' matrices
    are read from at that bin size (dataset.matrix_format: the first of MATRIX_FORMATS a sample has there) maps to, when
    every sample maps to one value: a parameter choosing between recipes that each read one format natively (one recipe
    per format, one id each) follows the data. Samples that map to different values take the value of the key `mixed`
    when the mapping has one (compartment_method: mixed=cooltools, the recipe that converts the other format, DESIGN
    10.2 route 2; the plan's how.params row carries this rule and the receipt the conversions); without it they are
    refused at plan time: one comparison is computed by one recipe, so the caller gives the parameter (or registers the
    missing format). A sample with no mapped format at that bin size gives no value (the compile says which matrix is
    missing)."""
    _, bin_name, mapping = origin.split(":", 2)
    choice = dict(pair.split("=", 1) for pair in mapping.split(",") if "=" in pair)
    size = context.get(bin_name)
    by_value = {}
    for sample in selected_samples(dataset, context):
        record = dataset.samples[sample]
        if size is not None:
            kind = matrix_format(record, size)
        else:
            have = sample_resolutions(record)
            kind = next((k for k in MATRIX_FORMATS if have.get(k)), None)
        if kind in choice:
            by_value.setdefault(choice[kind], {}).setdefault(kind, []).append(sample)
    if len(by_value) <= 1:
        return next(iter(by_value), None)
    if "mixed" in choice:
        return choice["mixed"]
    at = f" at {bin_name}={size}" if size is not None else ""
    found = "; ".join(f"{', '.join(samples)} as {FORMAT_WORDS.get(kind, kind)} ({name}={value})"
                      for value, kinds in by_value.items() for kind, samples in kinds.items())
    raise DefaultRefused(
        "selected samples need different recipes",
        f"The selected samples are read from different matrix formats{at}: {found}. One comparison is computed by one "
        f"recipe, so {name} has no default here. Give {name} explicitly: {' or '.join(by_value)} for every sample (a "
        f"recipe whose operator does not read a sample's format converts it where a conversion is registered, e.g. a "
        f".hic to a cooler; the compile names a sample it cannot read); or register the missing format for the other "
        f"samples, or select samples of one format.", got=sorted(by_value))


def boundary_scales(origin, context):
    """(bin sizes, windows) the boundary calls of a plan are made at: the parameters dataset.registered_boundaries
    names (:<bin parameter>:<windows parameter>), else the boundary and domain families' own bin sizes when the
    template has them, else bin_size; windows (or a single window)."""
    _, _, rest = origin.partition(":")
    bin_name, _, windows_name = rest.partition(":")
    names = [bin_name] if bin_name else ([n for n in ("boundary_bin_size", "domain_bin_size") if n in context] or ["bin_size"])
    windows = context.get(windows_name or "windows", context.get("window"))
    return [context.get(n) for n in names], (windows if isinstance(windows, list) else [windows])


def _origin(value, origins):
    """Where a step parameter's value comes from: "$<top query parameter>", "@dataset" for a dataset
    default of an included template, or None for a value the template itself fixes."""
    if not (isinstance(value, str) and value.startswith("$")):
        return None
    return origins.get(value[1:], value)


def _dependency_order(steps, errors):
    """Stable topological order; authoring order is not an execution dependency."""
    positions = {s['id']: i for i, s in enumerate(steps)}
    if len(positions) != len(steps):
        return steps  # the compiler reports duplicate ids with their locations
    dependencies, consumers = {}, {name: [] for name in positions}
    for step in steps:
        incoming = step.get('in', {})
        bindings = incoming.values() if isinstance(incoming, dict) else incoming
        refs = [ref for binding in bindings for ref in input_refs(binding)]
        producers = {ref if ref in positions else ref.rpartition('.')[0]
                     for ref in refs if isinstance(ref, str)}
        dependencies[step['id']] = producers & positions.keys()
        for producer in dependencies[step['id']]:
            consumers[producer].append(step['id'])
    ready = [positions[name] for name, parents in dependencies.items() if not parents]
    heapq.heapify(ready)
    result = []
    while ready:
        step = steps[heapq.heappop(ready)]
        result.append(step)
        for consumer in consumers[step['id']]:
            dependencies[consumer].remove(step['id'])
            if not dependencies[consumer]:
                heapq.heappush(ready, positions[consumer])
    if len(result) != len(steps):
        errors.append({'where': 'steps', 'what': 'cyclic step dependencies',
                       'got': [name for name, parents in dependencies.items() if parents]})
        return steps
    return result


def _expand(library, query, base, errors, bind_parameter, default_parameter=None, prefix="", bindings=None, parameters=None, stack=(), exported=None, unbound=None, origins=None,
            scope=(), bound=None, overrides=None, notes=None, labels=None, switched_off=None, drawn=None, empty=None,
            scopes=None, read=None, measure_checks=None, later_copies=None, unapplied=None):
    if default_parameter is None:
        def default_parameter(name, spec, context, included=False):
            if "default" in spec:
                return spec["default"], "query"
            if "default_from" in spec:
                return "$" + name, "data"
            return None
    bindings = bindings or {}
    parameters = parameters if parameters is not None else {k: "$" + k for k in query.get("parameters", {})}
    origins = origins if origins is not None else {k: "$" + k for k in query.get("parameters", {})}
    steps = []
    exported = {} if exported is None else exported
    unbound = {} if unbound is None else unbound
    bound = bound or {}
    notes = {} if notes is None else notes
    labels = {} if labels is None else labels
    switched_off = {} if switched_off is None else switched_off
    # Each expanded include's parameter values, by its path of include aliases (blocks left out), one entry per
    # instance (a block repeats it): what a delivers item's `alias.name` switch read this run.
    scopes = {} if scopes is None else scopes
    # Inputs of this level bound to nothing: name -> the include binding that made it empty (where, how).
    empty = {} if empty is None else empty
    # The top parameters a switch (`when`) or a sweep (`for_values`) of this expansion read, as "$name" origins
    # (compile_query's unused_params: a parameter read only by switched-off steps is unused this run).
    read = set() if read is None else read

    def blocks(items):
        for item in items:
            if "steps" in item:
                yield item
                yield from blocks(item["steps"])
    read.update(origins.get(r) for block in blocks(query["steps"]) for r in _refs(block.get("for_values", {})))
    sweeps = {}

    def ref(name):
        return bindings.get(name, prefix + name)

    # later_copies / unapplied: a swept parameter that does not apply to one named measure (measure_schema
    # measures_not_applying): its own switch is off in the sweep's later copies, and its fragment reads the value as null
    for original in expand_values(query["steps"], parameters, bind_parameter, sweeps, None if prefix else later_copies):
        alias = original.get("as", original.get("id", "")).rsplit(".", 1)[-1]
        chain = (*scope, *original.get("_scope", ()), ("include" if "include" in original else "step", alias))
        here = {**bound, **original.get("_bound", {})}
        if overrides is not None:
            overrides["paths"].update(_override_paths(chain))
        if "when" in original:
            read.update(origins.get(r) for r in _refs(original["when"]))
        on = lambda v, k, w: bind_parameter(replace_parameters(v, parameters), k, w)
        if "when" in original and not _when(original["when"], on, "steps.when"):
            if measure_checks and original.get("include") in measure_checks:
                name = original["include"]
                for output in library.queries[name]["outputs"]:
                    switched_off[prefix + original["as"] + "." + output] = _off(original["when"], on, "steps.when")
            continue
        if "include" in original:
            name = original["include"]
            where = "steps." + prefix + original["as"]
            if name not in library.queries or name in stack:
                errors.append({"where": where + ".include", "what": "unknown or recursive query", "got": name})
                continue
            child = library.queries[name]
            declared = child.get("parameters", {})
            given = include_bindings(original, child, {**{k: "$" + k for k in parameters}, **original.get("_bound", {}),
                                                       **original.get("_later", {})})
            supplied = {k: e for k, (e, _) in given.items()}
            how = {k: h for k, (_, h) in given.items()}
            for param in (unapplied or {}).get(name, {}):
                # only where the fragment says it takes null (its type lists it); elsewhere the first value labels it
                kinds = (declared.get(param) or {}).get("type")
                if param in declared and isinstance(kinds, list) and "null" in kinds:
                    supplied[param], how[param] = None, "not applied"
                    given[param] = (None, "not applied")
            # Where each value comes from, for the delivered parameters table.
            refs = {k: original.get("param_refs", {}).get(k, e) if h == "explicit" else
                       original["_bound_from"][k] if k in original.get("_bound", {}) else "$" + k
                    for k, (e, h) in given.items()}
            for key, value in (overrides or {}).get("values", {}).items():
                path, _, param = key.rpartition(".")
                if path not in _override_paths(chain):
                    continue
                overrides["used"].add(key)
                if param not in declared:
                    errors.append({"where": "params." + key, "what": "unknown included parameter",
                                   "hint": f"{name} (include alias {alias}) has no parameter {param}; parameters that can be changed: {', '.join(declared) or 'none'}."})
                elif how.get(param) == "explicit" and not _refs(supplied[param]):
                    errors.append({"where": "params." + key, "what": "fixed by the template",
                                   "got": value, "fixed": supplied[param],
                                   "hint": f"{param} is fixed to {json.dumps(supplied[param], ensure_ascii=False)} where {name} is included; "
                                           "this is a reviewed choice of the template and the caller cannot change it; for another value, use another template or compose a flow."})
                else:
                    supplied[param], how[param], refs[param] = value, "caller", "$" + key
                    overrides.setdefault("applied", []).append((key, param, value, name))
            defaults = {k: default_parameter(k, spec, replace_parameters(supplied, parameters), included=True)
                        for k, spec in declared.items() if k not in supplied}
            # Included inputs come from bind, never from the child's select, so a parameter
            # used only by those selects needs no value here.
            missing = sorted(k for k, value in defaults.items() if value is None and k in _refs(child["steps"]))
            extra = sorted((original.get("params") or {}).keys() - declared.keys())
            if missing:
                errors.append({"where": where + ".params", "what": "include parameters not bound", "missing": missing})
            if extra:
                errors.append({"where": where + ".params", "what": "unknown include parameters", "got": extra})
            # `[]` binds an input that may be empty (count min 0) to nothing, on purpose.
            # a list binds the input to several references together (the split halves beside the samples they come
            # from, render.py halves); a for_each walking it becomes one step per reference (below)
            # an include input takes the same {from, when} list as a step input: each item gives its references only
            # while its switch is on (one fixed domain set from this source or that, by a switch)
            def chosen(k, v):
                if not (isinstance(v, list) and any(isinstance(x, dict) for x in v)):
                    return v
                kept = []
                for x in v:
                    if isinstance(x, dict):
                        read.update(origins.get(r) for r in _refs(x.get("when", {})))
                        if "when" in x and not _when(x["when"], on, where + ".bind." + k):
                            continue
                        x = x["from"]
                    kept += x if isinstance(x, list) else [x]
                return kept[0] if len(kept) == 1 else kept   # one live reference binds as a plain one
            bind = {k: chosen(k, v) for k, v in original.get("bind", {}).items()}
            child_bind = {k: [] if v == [] else [r for x in v for r in (lambda y: y if isinstance(y, list) else [y])(ref(x))]
                          if isinstance(v, list) else ref(v) for k, v in bind.items()}
            alias_path = prefix + original['as']
            child_empty = {k: {"where": where + ".bind." + k, "how": f"include {alias_path} ({name}) binds {k} to []"}
                           if v == [] or isinstance(v, list) else empty[v] for k, v in bind.items() if child_bind[k] == []}
            # Declared order, not set order: slot order reaches engine-written records (and their ids).
            for slot in [s for s in child["inputs"] if s not in original.get("bind", {})]:
                if slot in query.get("inputs", {}) and slot_kinds(query["inputs"][slot]["type"]) <= slot_kinds(child["inputs"][slot]["type"]):
                    child_bind[slot] = ref(slot)
                    if child_bind[slot] == []:
                        child_empty[slot] = empty[slot]
                    continue
                if "replaces" in child["inputs"][slot]:
                    continue
                # An input the module gained after this include was written would stay empty without a word.
                errors.append(_unbound_input(prefix + original['as'], name, slot, _optional(child["inputs"][slot])))
                if _optional(child["inputs"][slot]):
                    child_bind[slot] = []  # one error, not another for every step reading it
                    child_empty[slot] = {"where": where + ".bind." + slot, "how": f"include {alias_path} ({name}) does not bind {slot}"}
            for slot in sorted(original.get("bind", {}).keys() - child["inputs"].keys()):  # B23: sorted, errors are user-visible
                errors.append({"where": where + ".bind." + slot, "what": "unknown include input"})
            notes[prefix + original["as"]] = {"include": name, "params": {k: how.get(k, "default") for k in declared}}
            child_origins = {k: _origin(refs[k], origins) if k in supplied else
                             ("@dataset" if defaults[k] is not None and defaults[k][1] in ("data", "dataset") else None)
                             for k in child.get("parameters", {})}
            child_params = {k: bind_parameter(replace_parameters(supplied[k], parameters) if k in supplied else defaults[k][0],
                                             spec["type"], where + ".params." + k)
                            if k in supplied or defaults[k] is not None else None
                            for k, spec in child.get("parameters", {}).items()}
            instances = scopes.setdefault(".".join(n for kind, n in chain if kind == "include"), [])
            if child_params not in instances:
                instances.append(child_params)
            steps.extend(_expand(library, child, library.query_dir(name), errors, bind_parameter, default_parameter,
                                 where.removeprefix("steps.") + ".",
                                 child_bind,
                                 child_params,
                                 (*stack, name), exported=exported, unbound=unbound, origins=child_origins,
                                 scope=chain, bound=here, overrides=overrides, notes=notes, labels=labels,
                                 switched_off=switched_off, empty=child_empty, scopes=scopes, read=read,
                                 measure_checks=measure_checks, unapplied=unapplied,
                                 # An include that binds `seed` outside a sweep over seed (a seeded depth draw,
                                 # e.g. seed: $depth_seed): its steps are on that draw. Inside a sweep the sweep
                                 # value already names the draw, and reading the sweep from outside pools draws.
                                 drawn=child_params["seed"] if "seed" in supplied and "seed" not in here else drawn))
            child_prefix = where.removeprefix("steps.") + "."
            for output, spec in child.get("outputs", {}).items():
                child_bind_parameter = lambda v, k, w: bind_parameter(replace_parameters(v, child_params), k, w)
                if "when" in spec:
                    read.update(child_origins.get(r) for r in _refs(spec["when"]))
                if "when" in spec and not _when(spec["when"], child_bind_parameter, where + ".outputs." + output):
                    # A parent output taken from this one is recorded as not produced, naming the switch.
                    switched_off[child_prefix + output] = [child_prefix + name for name in
                                                           _off(spec["when"], child_bind_parameter, where + ".outputs." + output)]
                    continue
                exported[child_prefix + output] = [child_bind.get(spec["from"], child_prefix + spec["from"])]
            continue
        step = {k: v for k, v in original.items() if k not in ("_scope", "_bound", "_bound_from", "_later")}
        step["id"] = prefix + step["id"]
        # Identity labels from the expansion path: enclosing include aliases and block ids, sweep values.
        labels[step["id"]] = {"scope": [n for _, n in chain[:-1]], "bound": here,
                              **({"drawn": drawn} if drawn is not None else {})}
        incoming = step.get("in", [])

        def switched(k, v):
            """A {from, when} binding gives its references only while its switch is on; in a list each
            item has its own switch."""
            if isinstance(v, list) and any(isinstance(item, dict) for item in v):
                picked = [switched(k, item) for item in v]
                return [r for item in picked for r in (item if isinstance(item, list) else [item])]
            if isinstance(v, dict) and 'when' in v:
                kept = {key: x for key, x in v.items() if key != 'when'}
                return (kept if len(kept) > 1 else v['from']) if _when(v['when'], lambda value, kind, where: bind_parameter(
                    replace_parameters(value, parameters), kind, where), 'steps.' + step['id'] + '.in.' + k) else []
            return v
        if isinstance(incoming, dict):
            incoming = {k: switched(k, v) for k, v in incoming.items()}

        def live(v):
            """A sweep copy whose include was switched off (a measure built in the first copy only) exports
            nothing: its references leave a list that still has others."""
            if isinstance(v, dict) and isinstance(v.get("from"), list):
                return {**v, "from": live(v["from"])}
            if isinstance(v, list) and any(isinstance(r, str) and r in switched_off for r in v):
                return [r for r in v if not (isinstance(r, str) and r in switched_off)] or v
            return v
        if isinstance(incoming, dict) and switched_off:
            incoming = {k: live(v) for k, v in incoming.items()}
        # for_each takes the same {from, when} list as an input, so one step can walk this input or that by a switch
        # (the PC1 step: every compared sample, or the samples the lab standard names)
        each = step.get("for_each")
        if isinstance(each, list) and any(isinstance(item, dict) for item in each):
            picked = switched("for_each", each)
            step["for_each"] = picked[0] if len(picked) == 1 else (picked or None)
        if prefix and any(value == [] for value in bindings.values()) and step.get("operator") in library.operators:
            slots = library.operators[step["operator"]].spec["inputs"]
            for slot, value in incoming.items() if isinstance(incoming, dict) else zip(slots, incoming):
                missing = [name for name in input_refs(value) if bindings.get(name) == []]
                if missing and slot in slots:
                    count_errors = []
                    _count(0, _slot(slots[slot]), "", count_errors)
                    if count_errors:
                        unbound[step['id'], slot] = [_empty_needed(empty[name], step['id'], slot) for name in missing]
        step["in"] = ({k: map_binding(v, ref) for k, v in incoming.items()} if isinstance(incoming, dict)
                      else [map_binding(v, ref) for v in incoming])
        step["for_each"] = ref(step["for_each"]) if step.get("for_each") else None
        if "passthrough_single" in step:
            single = ref(step.pop("passthrough_single"))
            # An input bound to nothing passes nothing through: the step stays and its count check reports it.
            if single != []:
                step["passthrough_single"] = single
        raw = step.get("params", {})
        unknown = _refs(raw) - parameters.keys()
        for name in sorted(unknown):
            errors.append({"where": "steps." + step["id"] + ".params." + name,
                           "what": "undefined query parameter"})
        step["params"] = replace_parameters(raw, parameters)
        # Where each value comes from, for the delivered parameters table (not part of reuse keys).
        refs = {**step.get("param_refs", {}), **{k: v for k, v in raw.items() if isinstance(v, str) and v.startswith("$")}}
        step["param_refs"] = {k: _origin(v, origins) for k, v in refs.items()}
        for key, value in (overrides or {}).get("values", {}).items():
            path, _, param = key.rpartition(".")
            if path not in _override_paths(chain):
                continue
            overrides["used"].add(key)
            operator = library.operators.get(step.get("operator"))
            # the parameters of the method this step runs (an operator with methods), not only the default method's;
            # a method given as a template parameter is read from the request's values
            method = step["params"].get("method")
            if isinstance(method, str) and method.startswith("$"):
                method = overrides.get("query_values", {}).get(method[1:], method)
            declared = (operator.for_params({"method": method}).spec.get("params", {}) if operator
                        else step.get("parameters", {}))
            if param not in declared:
                errors.append({"where": "params." + key, "what": "unknown step parameter",
                               "hint": f"step {step['id']} has no parameter {param}; parameters that can be changed: {', '.join(declared) or 'none'}."})
            elif (owned := overrides.get("owned", {}).get((step.get("operator"), param))) and value != owned[2].get("default"):
                from .measure_schema import refusal
                errors.append({"where": "params." + key, "what": f"{owned[0].replace('_', ' ')} by the measure {owned[1]}",
                               "got": value, "hint": refusal(f"{step.get('operator')}.{param}", owned[0], owned[1],
                                                             owned[2], library.root)})
            elif param in raw and not _refs(raw[param]):
                errors.append({"where": "params." + key, "what": "fixed by the template", "got": value, "fixed": raw[param],
                               "hint": f"{param} of step {step['id']} is fixed to {json.dumps(raw[param], ensure_ascii=False)}; "
                                       "this is a reviewed choice of the template and the caller cannot change it; for another value, use another template or compose a flow."})
            else:
                step["params"][param] = value
                step["param_refs"][param] = "$" + key
                overrides.setdefault("applied", []).append((key, param, value, query.get("name")))
        if "script" in step:
            step["script"] = str((Path(base) / step["script"]).resolve())
        steps.append(step)
    exported.update({prefix + name: [ref(v) for v in refs] for name, refs in sweeps.items()})
    if not prefix and overrides is not None:
        for key in sorted(overrides["values"].keys() - overrides["used"]):
            errors.append({"where": "params." + key, "what": "unknown include alias or step",
                           "hint": f"{key.rpartition('.')[0]} matches no include as or step id (aliases under a switch that is off or an empty sweep are not expanded); "
                                   f"available: {', '.join(sorted(overrides['paths']))}."})
    if not prefix:
        # Resolve aliases only after all includes and sweeps have been expanded.
        # Explicit internal output paths retain their original meaning.
        step_names = {step["id"] for step in steps}

        def off(name, visiting=()):
            if name in switched_off:
                return switched_off[name]
            if name in visiting or name not in exported or not exported[name]:
                return []
            reasons = [off(ref, (*visiting, name)) for ref in exported[name] if isinstance(ref, str)]
            return list(dict.fromkeys(reason for rs in reasons for reason in rs)) if reasons and all(reasons) else []

        if measure_checks:
            for name in exported:
                reasons = off(name)
                if reasons:
                    switched_off[name] = reasons

        def resolve(name, visiting=()):
            if isinstance(name, list):
                return [ref for item in name for ref in resolve(item, visiting)]
            if name not in exported or exported[name] == [name] or name.rpartition(".")[0] in step_names:
                return [name]
            if name in visiting:
                errors.append({'where': 'steps', 'what': 'cyclic output aliases', 'got': [*visiting, name]})
                return []
            return [ref for item in exported[name] for ref in resolve(item, (*visiting, name))]

        # A step whose for_each walks several references (an output gathered from a sweep, e.g. the two split
        # halves of halves_draw) is one step per reference, `<id>.e<i>`; a reference to it reads every copy.
        copies = {}

        def respell(ref):
            head, _, tail = ref.rpartition(".")
            if ref in copies:
                return copies[ref]
            return [f"{c}.{tail}" for c in copies[head]] if head in copies else [ref]

        def binding(value):
            if isinstance(value, dict):
                return {**value, "from": binding(value["from"])}
            refs = [r for ref in resolve(value) for r in respell(ref)]
            return refs if isinstance(value, list) or len(refs) != 1 else refs[0]

        # Resolve include/sweep aliases before ordering, then expand foreach copies
        # in dependency order so consumers can resolve every producer's copies.
        for step in steps:
            incoming = step['in']
            step['in'] = ({k: binding(v) for k, v in incoming.items()} if isinstance(incoming, dict)
                          else [binding(v) for v in incoming])
        steps[:] = _dependency_order(steps, errors)
        walked = []
        for step in steps:
            incoming = step["in"]
            step["in"] = ({k: binding(v) for k, v in incoming.items()} if isinstance(incoming, dict)
                          else [binding(v) for v in incoming])
            for key in ("for_each", "passthrough_single"):
                if step.get(key):
                    step[key] = binding(step[key])
            each = step.get("for_each")
            if not (isinstance(each, list) and len(each) > 1):
                walked.append(step)
                continue
            copies[step["id"]] = []
            for i, item in enumerate(each):
                copy = deepcopy(step)
                copy["id"] = f"{step['id']}.e{i}"
                copy["for_each"] = item
                if isinstance(copy["in"], dict):
                    copy["in"] = {k: item if v == each else v for k, v in copy["in"].items()}
                labels[copy["id"]] = labels[step["id"]]
                copies[step["id"]].append(copy["id"])
                walked.append(copy)
        steps[:] = walked
        step_names = {step["id"] for step in steps}
        exported.update({name: [r for ref in resolve(name) for r in respell(ref)] for name in exported})
        # A step outside a seeded draw that reads what one made (directly or through earlier steps) is on that
        # draw too. Reading the output of a sweep over seed from outside the sweep is not: that pools the draws.
        for step in steps:
            own = labels[step["id"]]
            if "seed" in own["bound"] or "drawn" in own:
                continue
            for name in (r for v in (step["in"].values() if isinstance(step["in"], dict) else step["in"])
                         for r in input_refs(v)):
                seed = labels.get(name if name in step_names else name.rpartition(".")[0], {}).get("drawn")
                if seed is not None:
                    labels[step["id"]] = {**own, "drawn": seed}
                    break
    return steps


def _reuse_inputs(steps):
    """Let a compound operator read compatible candidates already requested elsewhere in this graph.

    Candidates are optional data, never new computations. Exclude descendants to keep the graph acyclic; the
    receiving operator checks the producing computation's inputs and parameters before using a candidate.
    """
    owners = {ref: step["id"] for step in steps
              for ref in [step["id"], *(step["id"] + "." + slot for slot in step["spec"]["outputs"])]}
    parents = {step["id"]: {owners[ref] for binding in step["in"].values() for ref in input_refs(binding)
                            if ref in owners} for step in steps}
    for step in steps:
        if step.get("for_each") in owners:
            parents[step["id"]].add(owners[step["for_each"]])
    def depends(name, target):
        seen, todo = set(), [name]
        while todo:
            current = todo.pop()
            if current == target:
                return True
            if current not in seen:
                seen.add(current)
                todo.extend(parents[current])
        return False
    for step in steps:
        for slot, source in step["spec"].get("reuse_inputs", {}).items():
            if step["in"].get(slot):
                continue
            candidates = [candidate for candidate in steps
                          if candidate.get("operator") == source["operator"]
                          and source["output"] in candidate["spec"]["outputs"]
                          and not depends(candidate["id"], step["id"])]
            if candidates:
                step["in"][slot] = [candidate["id"] + "." + source["output"] for candidate in candidates]
                parents[step["id"]].update(candidate["id"] for candidate in candidates)
                step["reuse"]["status"] = "runtime"


def _by_content(value):
    """A fact as the reuse key reads it: a registered file record ({path, sha256, ...}: the dataset's features and
    boundaries) by its content, without where it lies (path) or when it was written (mtime_ns), as the object id
    takes it (dataset.py); the reader checks the sha256. Without this the same files at another path gave other keys."""
    if isinstance(value, dict):
        drop = ('path', 'mtime_ns') if 'path' in value and 'sha256' in value else ()
        return {k: _by_content(v) for k, v in value.items() if k not in drop}
    if isinstance(value, list):
        return [_by_content(v) for v in value]
    return value


def _key_params(library, step):
    """A step's parameters as its reuse key takes them. The parameter `method` of an operator with methods is left
    out at its default, so an operator that gains methods keeps the keys of its default path (its version already
    names the method); another method is in the key."""
    operator = library.operators.get(step.get("operator"))
    if operator is not None and operator.methods and step["params"].get("method") == operator.default_method:
        return {k: v for k, v in step["params"].items() if k != "method"}
    return step["params"]


def reuse_key(library, store, step, inputs):
    """The executor can use this same key once its input objects are registered."""
    content, assemblies, axes = {}, set(), set()
    for slot, ids in inputs.items():
        content[slot] = []
        for object_id in ids:
            identity = store.get(object_id)
            facts = identity.get("facts", {})
            reference = facts.get("reference", {}).get("value", {})
            if reference.get("assembly"):
                assemblies.add(reference["assembly"])
                axes.add((reference["assembly"], facts.get("binning", {}).get("value", {}).get("bin_size")))
            entry = {"hash": identity["content"]["hash"],
                     "internal": store.resolve(object_id).internal,
                     "facts": {name: _by_content(facts.get(name, {}).get("value"))
                               for name in step["spec"].get("reads_facts", {}).get(slot, [])}}
            files = identity["content"].get("files", [])
            if len(files) > 1:
                # The outputs of one multi-output step share one bundle, so one content hash; the object is the
                # bundle's primary file. Without it two such outputs (e.g. retained and new boundaries) give the
                # same key and a step run on the second reuses its run on the first. Single-file keys are unchanged.
                entry["primary"] = files[0]["path"]
            content[slot].append(entry)
    key = {"operator": step.get("operator", "script"), "version": step["version"],
           "execution": step["execution"] if "execution" in step else
           step_execution_identity(Config(), library, step["spec"].get("environment")),
           "inputs": content, "params": _key_params(library, step),
           "references": {a: sha256_json(library.references[a]["content"]) for a in sorted(assemblies)
                          if a in library.references}}
    calculated = reference_gc.requested(step["spec"], step["params"], library.references, axes)
    if calculated:
        key["computed_gc"] = {assembly: [reference_gc.track_identity(library.references[assembly], size) for size in sizes]
                              for assembly, sizes in calculated.items()}
    if "operator" not in step:
        # A script's output identity (e.g. reference: inherit) is declared in the query, not the file.
        key["outputs"] = step["spec"].get("outputs")
        if len(step["spec"].get("outputs", {})) > 1:
            # Multi-output scripts preserve the reserved result/ delivery tree.
            # Recompute old flattened bundles while retaining scientific inputs.
            key["script_bundle_layout"] = 2
    return sha256_json(key)


def _step_outputs(library, step):
    """A step's declared outputs before its spec is attached: its operator's, or a script step's own."""
    if "operator" in step:
        if step["operator"] not in library.operators:
            return {}
        return dict(operator_of(library, step).spec.get("outputs") or {})
    return {k: _slot(v) for k, v in (step.get("outputs") or {}).items()}


def replaced_output(library, steps, exported, name):
    """(references, type) of a step output named as the plan lists it: a step id (its one output), step.output, or an
    include's alias.output (the step it stands for); (None, None) when the name is no step output or its references
    differ in type. A single-output step is referred to both bare and as step.output, so both are replaced."""
    by_id = {step["id"]: step for step in steps}
    refs, kinds = [], set()
    for ref in exported.get(name, [name]):
        if ref in by_id:
            outputs = _step_outputs(library, by_id[ref])
            if len(outputs) != 1:
                return None, None
            [(output, spec)] = outputs.items()
            refs += [ref, ref + "." + output]
        else:
            sid, _, output = ref.rpartition(".")
            spec = _step_outputs(library, by_id[sid]).get(output) if sid in by_id else None
            if spec is None:
                return None, None
            refs.append(ref)
            if len(_step_outputs(library, by_id[sid])) == 1:
                refs.append(sid)
        kinds.add(json.dumps(spec["type"]))
    if len(kinds) != 1:
        return None, None
    return refs, json.loads(kinds.pop())


def select_with_earlier(dataset, store, spec, values, earlier):
    """An input's selection, where a set name the call gave for an earlier run's object (external_sets={name:
    reference}) is that object, in the order the names are given; the other names are the dataset's sets."""
    select = replace_parameters(spec["select"], values)
    names = select.get("external_sets") if earlier else None
    if names is None:
        return dataset.select({**spec, "select": select}, values, store)
    flat = []
    for name in [names] if isinstance(names, str) else names:
        flat.extend(name if isinstance(name, list) else [name])
    rest = list(dict.fromkeys(n for n in flat if n not in earlier))
    chosen = dict(zip(rest, dataset.select({**spec, "select": {**select, "external_sets": rest}}, values, store))) if rest else {}
    return list(dict.fromkeys(earlier[n] if n in earlier else chosen[n] for n in flat))


def selected_groups(dataset, params):
    """{condition: samples} this compile selects: the caller's groups for the reference and compared conditions,
    else the registered members of those conditions (all conditions when none is named), minus exclude_samples."""
    conditions = list(dict.fromkeys([params.get("reference_condition"), *(params.get("conditions") or [])]))
    declared = params.get("confirmed_groups") or params.get("groups")
    excluded = set(params.get("exclude_samples") or [])
    if declared and all(c in declared for c in conditions if c):
        return {c: [s for s in declared[c] if s not in excluded] for c in conditions if c}
    conditions = [c for c in conditions if c in dataset.conditions] or list(dataset.conditions)
    return {c: [s for s in dataset.members(c) if s not in excluded] for c in conditions}


# What has replicates, said without pressing the caller to pool samples of unknown origin as replicates to reach the
# count (a single sample gives a verdict with weak evidence, pair_contrast).
PRECONDITION_FIX = {
    "reference_condition": "conditions with at least {n} samples ({which}); another reference_condition only if it "
                           "is the right control for the question",
    "compared": "conditions with at least {n} samples ({which}); name samples together in groups only if they are "
                "replicates of one condition, not to reach {n}",
}
# No condition of the dataset has enough samples: no parameter meets it, so the hint says so instead of sending the
# caller to a parameter that cannot help.
NO_FIX = ("no condition of this dataset has {n} samples after exclusions, so no parameter meets it here; the numbers "
          "are what this data can give and the card says the evidence is weak (do not pool samples registered under "
          "different conditions as replicates to reach {n})")


def precondition_fix(kind, need, dataset, values):
    """What meets a replicates precondition on this dataset: the conditions that have at least `need` samples
    (after exclude_samples), or NO_FIX when none has."""
    excluded = set(values.get("exclude_samples") or [])
    enough = [c for c in dataset.conditions if len([s for s in dataset.members(c) if s not in excluded]) >= need]
    if kind == "compared":
        enough = [c for c in enough if c != values.get("reference_condition")]
    if not enough:
        return NO_FIX.format(n=need)
    return PRECONDITION_FIX[kind].format(n=need, which="this dataset: " + ", ".join(enough))


def unused_parameters(declarations, values, sources, steps, read):
    """{parameter: why} for the template parameters this plan does not read: no live step takes its value
    (param_refs), and no used input select, evaluated switch or sweep reads it (read: "$name" origins). Every
    declared parameter is read somewhere in the template (tests/core/engine/test_parameter_checks.py), so one unused here sits
    under a switch or branch this run left off, or feeds a step a provided object replaced."""
    from .param_use import ENGINE_READ, default_reads
    origins = set(read) | {o for step in steps for o in step.get("param_refs", {}).values()}
    used = {o[1:] for o in origins if isinstance(o, str) and o.startswith("$")} | ENGINE_READ
    for name in list(used & declarations.keys()):
        spec = declarations[name]
        if sources.get(name) not in ("caller", "confirmed_groups"):
            used |= default_reads(spec)
        if spec.get("requires") and values.get(name):
            used |= _refs(spec["requires"])
    return {name: "no step under the switches and branches of this run reads it" for name in declarations if name in values and name not in used}


def upstream_objects(steps, inputs, refs):
    """The template input objects the references read, through every step between (ids, in plan order)."""
    owner = {ref: step for step in steps for ref in [step["id"], *(step["id"] + "." + s for s in step["spec"]["outputs"])]}
    out, seen, todo = [], set(), list(refs)
    while todo:
        ref = todo.pop(0)
        if isinstance(ref, (list, dict)):
            todo.extend(input_refs(ref) if isinstance(ref, dict) else ref)
        elif ref in seen:
            continue
        elif ref in inputs:
            seen.add(ref)
            out.extend(inputs[ref])
        elif ref in owner:
            seen.add(ref)
            incoming = owner[ref]["in"]
            todo.extend(incoming.values() if isinstance(incoming, dict) else incoming)
    return list(dict.fromkeys(out))


def unresolved_position_sets(steps, inputs, store):
    """A named position set (operator position_sets) with a flag:<condition> atom whose condition no set on the right
    of the overlap it reads has: the step would stop the run when it got there (position_sets.flag_of), so the plan
    refuses now and says what to give. The right sets' conditions are the condition facts of the objects that reach
    the right slot of the step making the flags (overlap_intervals; combine_peaks keeps its peak sets' conditions)."""
    owner = {ref: step for step in steps for ref in [step["id"], *(step["id"] + "." + s for s in step["spec"]["outputs"])]}
    errors = []
    for step in steps:
        rules = (step.get("params") or {}).get("position_sets")
        if step.get("operator") != "position_sets" or not rules:
            continue
        flags = input_refs(step["in"].get("flags") or [])
        right = [owner[r]["in"]["right"] if r in owner and isinstance(owner[r]["in"], dict) and "right" in owner[r]["in"]
                 else r for r in flags]
        have = sorted({str(c) for i in upstream_objects(steps, inputs, right)
                       if (c := (store.get(i).get("facts", {}).get("condition") or {}).get("value")) is not None})
        treated = step["params"].get("treated_condition")
        for rule in rules:
            name, _, body = str(rule).partition("=")
            for atom in body.split("&"):
                atom = atom.strip().lstrip("!~").strip()
                if not atom.startswith("flag:") or (atom.startswith("flag:@treated") and not treated):
                    continue   # @treated without a treated condition: the step says to give treated_condition
                condition = atom[5:].replace("@treated", str(treated)).partition("/")[0]
                if condition in have:
                    continue
                errors.append({"where": f"steps.{step['id']}.params.position_sets", "what": "position set cannot be made",
                               "got": rule, "hint": f"The set {name.strip()} needs peaks of condition {condition} ({atom}); "
                               + (f"the peak sets given are of {', '.join(have)}. " if have else "no peak set is given. ")
                               + f"Give a peak set of {condition} (a registered set or one in external_sets with condition "
                               f"{condition}), or give position_sets=[] to leave the named sets out."})
    return errors


def caller_errors(errors, steps, declarations, supplied, conditions=()):
    """Errors named by the parameter the caller can give, not by the internal step path it reached.

    A step parameter whose value comes from a top query parameter (its param_refs origin "$name") is reported
    at params.<name> with the type the caller's parameter declares; no internal parameter or step path stays in
    the error (agents could not read lower_condition for treated_condition). The same mistake reached through
    several steps (the full and the same-depth branch) is reported once. A value left unset reads "required
    parameter not given" and says what to give. Errors that follow from another one are dropped then: an
    "undefined query parameter" for a name the template binds itself (a sweep variable such as seed) after an
    error on a caller parameter, and a step input's object count after an error on the caller's inputs."""
    by_id = {step["id"]: step for step in steps}
    out, seen = [], {}
    for error in errors:
        where = error.get("where", "")
        head, _, param = where.rpartition(".params.")
        step = by_id.get(head.removeprefix("steps.")) if head.startswith("steps.") else None
        origin = (step or {}).get("param_refs", {}).get(param)
        if step and isinstance(origin, str) and origin.startswith("$") and origin[1:] in declarations:
            name = origin[1:]
            kind = declarations[name].get("type") if isinstance(declarations[name], dict) else None
            error = dict(error, where="params." + name, **({"expected": kind} if "expected" in error and kind else {}))
            if "hint" in error:
                error["hint"] = error["hint"].replace(where, "params." + name)
            if error.get("got", 0) is None and name not in supplied:
                kinds = kind if isinstance(kind, list) else [kind]
                what = (f"a condition, one of {list(conditions)!r}" if "condition" in kinds and conditions
                        else next((k for k in kinds if k and k != "null"), "a value"))
                error.update(what="required parameter not given",
                             hint=f"give params.{name}: {what}; the switches given need it.")
                error.pop("got_type", None)
        key = (error["where"], error.get("what"), json.dumps(error.get("got"), sort_keys=True, default=str))
        if key not in seen:
            seen[key] = error
            out.append(error)
    caller = [e for e in out if e["where"].startswith("params.") and e.get("what") != "undefined query parameter"]
    if caller:
        out = [e for e in out if not (e.get("what") == "undefined query parameter"
                                      and e["where"].startswith("params.")
                                      and e["where"][7:] not in declarations and e["where"][7:] not in supplied)]
    if any(e["where"].startswith("inputs.") for e in out):
        out = [e for e in out if not (e["where"].startswith("steps.") and ".in." in e["where"]
                                      and e.get("what") == "wrong object count")]
    return out


def fragment_measures(library):
    """{fragment: [measure, ...]} from the asset set's measure registry (measures/*.yaml `fragment:`), if it has one."""
    out = {}
    for name, m in measure_registry(library).items():
        if m.get("fragment"):
            out.setdefault(m["fragment"], []).append(name)
    return out


def unavailable_names(row, by_measure, kept_outputs):
    """What a skipped step leaves unavailable, named at the level it is lost. An item (the measure) is named whole when
    none of its outputs (measure_outputs) is still produced, or when the template names no outputs per measure; a
    measure whose other outputs are delivered is named by the output it lost and the step that would have made it
    ("chromosome_pair_enrichment: output change (step chrom.change)"), so the line does not read as the measure gone."""
    names = []
    for item in row["items"]:
        outputs = by_measure.get(item) or []
        lost = [o for o in outputs if o in row["lost"]]
        names.append(f"{item}: output {', '.join(lost)} (step {', '.join(row['steps'])})"
                     if lost and kept_outputs & set(outputs) else item)
    return names


def _item_name(step, includes, measures, by_fragment=None):
    """The name a caller reads for a step's result: its result_key; else the delivered measure of the nearest
    include it sits in (the measure registry's fragment, e.g. registered-loops → registered_loop_count; or the
    fragment's own name, loop-per-loop-change → loop_per_loop_change), narrowed when a fragment serves several
    measures to those delivering a table of this step's verb (boundary-strength's compare_positions →
    boundary_insulation_change); else its id. measures: {delivered measure: {verb folders of its tables}}."""
    key = (step.get("params") or {}).get("result_key")
    if key:
        return key
    measures = measures if isinstance(measures, dict) else {m: set() for m in measures}
    verb = lambda names: [m for m in names if step.get("operator") in measures.get(m, set())]
    parts = step["id"].split(".")
    for n in range(len(parts) - 1, 0, -1):
        fragment = (includes.get(".".join(parts[:n])) or {}).get("include")
        if fragment and fragment.replace("-", "_") in measures:
            return fragment.replace("-", "_")
        names = [m for m in (by_fragment or {}).get(fragment, []) if m in measures]
        names = names if len(names) == 1 else verb(names)
        if len(names) == 1:
            return names[0]
    names = verb(measures)
    return names[0] if len(names) == 1 else step["id"]


def delivered_measures_of(query):
    """{measure: {the verb folders of its delivered tables}} of a template's delivers."""
    out = {}
    for item in query.get("delivers") or []:
        if item.get("measure"):
            out.setdefault(item["measure"], set()).add(str(item.get("table", "")).split("/")[0])
    return out


def measure_registry(library):
    """{measure: its registry entry} (measures/*.yaml), parsed once per file version; {} for a set without one."""
    root = library.root / "measures"
    if not root.is_dir():
        return {}
    from .library.load import _memo, parse_yaml
    out = {}
    for path in sorted(root.glob("*.yaml")):
        m = _memo("yaml", path, lambda p: parse_yaml(p.read_text())) or {}
        out[m.get("measure", path.stem)] = m
    return out


def measure_needs(library):
    """{measure: needs} from the asset set's measure registry (measures/*.yaml `needs:`):
        needs: {samples: 2}             at least this many selected samples (the measure compares samples;
                                        `why:` says it otherwise, e.g. the target depth comes from another sample)
        needs: {conditions: annotated}  the samples' experimental conditions must be registered (or given as groups)
        needs: {files: <field>}         the files the selected samples register under <field> must be readable
                                        where the engine runs (`why:` says what is read from them)
    A measure without `needs:` needs nothing of the selection."""
    return {name: m["needs"] for name, m in measure_registry(library).items() if m.get("needs")}


def primary_entries(query, values):
    """The template's `measures:` entries marked primary; when the call names measures (params.measures), only the
    named ones: a call asking for part of a template is asked for that part, not the template's question."""
    asked = called_measures(query, values)
    return [e for e in query.get("measures") or [] if e.get("primary") and (asked is None or e["measure"] in asked)]


def called_measures(query, values):
    """The measures the call names in params.measures (None when it names none or the template has no such
    parameter: every measure, as before)."""
    asked = values.get(ASKED) if ASKED in query.get("parameters", {}) else None
    return set(asked) if asked else None


def main_measures(library, query, values):
    """The quantities a template is asked for: its `measures:` entries marked primary that are switched on ([] when
    all are off); a template marking none (a composition), or a call naming measures none of which is primary, is
    asked for every listed (named) measure except the reference objects others read (registry `feeds`)."""
    if primary_entries(query, values):
        on = asked_measures(query, values)
        return [e["measure"] for e in primary_entries(query, values) if e["measure"] in on]
    registry = measure_registry(library)
    # a check the generator adds (the label check, `auto`) is quality control before the reading, not a quantity asked
    added = {e["measure"] for e in query.get("measures") or [] if isinstance(e, dict) and e.get("auto")}
    return [m for m in asked_measures(query, values) if not (registry.get(m) or {}).get("feeds") and m not in added]


def asked_measures(query, values):
    """The measures this compile delivers: the template's `measures:` entries whose switch (`when`, several joined
    by a comma) is on (of those the call names in params.measures, when it names some), else the measures its delivers
    name."""
    entries = query.get("measures") or []
    if not entries:
        return list(delivered_measures_of(query))
    asked = called_measures(query, values)
    entries = [e for e in entries if asked is None or e["measure"] in asked]
    on = lambda when: all(_enabled(values.get(w.strip())) if isinstance(values.get(w.strip()), list)
                          else bool(values.get(w.strip())) for w in str(when).split(",") if w.strip())
    return [e["measure"] for e in entries if not e.get("when") or on(e["when"])]


def selected_samples(dataset, values):
    """The distinct samples this compile's condition selection holds (selected_groups), in order."""
    return list(dict.fromkeys(s for members in selected_groups(dataset, values).values() for s in members))


# Selecting more samples, not grouping them: groups= says which samples are replicates of one condition, and naming
# samples together there to reach a count makes replicates of samples that may not be
SAMPLES_FIX = ("select more samples: name more conditions in conditions ({which}); or leave this quantity out")
SAMPLES_NO_FIX = "this dataset registers {total}, so no parameter meets it"


def samples_fix(dataset, values, need):
    excluded = set(values.get("exclude_samples") or [])
    left = [s for s in dataset.samples if s not in excluded]
    if len(left) < need:
        total = f"{len(left)} sample" + ("s" if len(left) != 1 else "") + (" after exclude_samples" if excluded else "")
        return SAMPLES_NO_FIX.format(total=total)
    return SAMPLES_FIX.format(which="this dataset: " + ", ".join(left[:12]) + (" …" if len(left) > 12 else ""))


def unmet_needs(library, dataset, query, values, supplied):
    """The delivered measures whose declared needs (measure_needs) this selection does not meet, one row each:
    {item, kind: samples | conditions, needs, has, samples, fix}. Checked before the steps are expanded, so the
    plan says it in the measure's words instead of a step path meeting an object count."""
    needs = measure_needs(library)
    if not needs:
        return []
    chosen = selected_samples(dataset, values)
    rows = []
    # a check the generator adds (the label check) is not asked for: the plan's label rule leaves it out when the
    # selection cannot give it (label_rule.py), it never stops the plan
    added = {e["measure"] for e in query.get("measures") or [] if isinstance(e, dict) and e.get("auto")}
    for measure in asked_measures(query, values):
        if measure in added:
            continue
        need = needs.get(measure) or {}
        if int(need.get("samples", 1)) > len(chosen):
            n = int(need["samples"])
            rows.append(dict(item=measure, kind="samples", needs=f"at least {n} selected samples",
                             has=len(chosen), samples=chosen, fix=samples_fix(dataset, values, n),
                             why=need.get("why") or "compares samples"))
        if need.get("conditions") == "annotated" and not getattr(dataset, "condition_annotated", True) \
                and not (supplied.get("groups") or supplied.get("confirmed_groups")):
            rows.append(dict(item=measure, kind="conditions", needs="the samples' experimental conditions",
                             has="the registry annotates none (each sample is its own group)", samples=chosen,
                             fix="give groups={group: [samples]} naming which samples are replicates of one condition, "
                                 "from the experiment's own record (not from the similarity)"))
        if need.get("files"):
            row = unreadable_row(dataset, chosen, measure, need)
            if row:
                rows.append(row)
    return rows


FILES_FIX = "correct the paths in the registry, or put the files back"


def stops(row):
    """An unmet need that leaves its measure nothing to compute: too few samples, or none of its files readable;
    when every quantity asked for has one, the plan stops at it."""
    return row["kind"] == "samples" or (row["kind"] == "files" and row.get("total"))


def unreadable_row(dataset, chosen, measure, need):
    """The unmet row of a `needs: {files: field}`: the registered files of the selected samples that are missing,
    checked at plan time so the run does not reach the step and fail there. total: all missing (the part read from them is unavailable); else those samples'
    rows are left out."""
    field = need["files"]
    samples = dataset.samples
    paths = {s: registered_files(samples.get(s) or {}, field) for s in chosen}
    registered = [p for ps in paths.values() for p in ps]
    missing = {s: [p for p in ps if unreadable(p)] for s, ps in paths.items()}
    missing = {s: ps for s, ps in missing.items() if ps}
    if not missing:
        return None
    lost = [p for ps in missing.values() for p in ps]
    total = len(lost) == len(registered)
    has = (f"none of the {len(registered)} registered {field} files is at its path" if total else
           f"{len(lost)} of the {len(registered)} registered {field} files are missing "
           f"(samples {', '.join(missing)})") + f", e.g. {lost[0]}"
    return dict(item=measure, kind="files", total=total, field=field, needs=f"its {field} files",
                has=has, samples=list(missing), unreadable=lost, fix=FILES_FIX,
                why=need.get("why") or f"reads the {field} files the registry gives")


def single_sample_switches(library, dataset, query, declarations, values, supplied, main=()):
    """Switches turned off because the selection holds one sample, as rows {param, was, why}; values changed in place.
    A same-depth switch (parameter marked depth_match) downsamples every sample to the shallowest one: with one
    sample nothing is thinned and the branch repeats the full map. A switch whose measures (the template's
    `measures:` entries under it) all need more samples than selected computes nothing meaningful. Only switches
    the caller did not give, and the same-depth ones only when no target depth is given (depth_reference,
    target_contacts); never a switch holding one of the quantities asked for (main: main_measures), which instead
    stops the plan or reads not evaluable (unmet_needs)."""
    chosen = selected_samples(dataset, values)
    if len(chosen) >= 2:
        return []
    needs = measure_needs(library)
    under = {}
    for entry in query.get("measures") or []:
        for when in str(entry.get("when") or "").split(","):
            if when.strip():
                under.setdefault(when.strip(), []).append(entry["measure"])
    rows = []
    from .label_rule import PARAM as LABEL_CHECK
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
    return rows


def _short_conditions(pre, params, values, groups, dataset):
    """(condition, members) a `replicates` precondition counts and finds short of at_least samples."""
    name, need = pre["replicates"], int(pre.get("at_least", 2))
    own = params.get("reference_condition", values.get("reference_condition"))
    if name == "compared":
        conditions = [c for c in groups if c != own]
    else:
        value = params.get(name, values.get(name))
        conditions = [c for c in (value if isinstance(value, list) else [value]) if c]
    out = []
    for condition in conditions:
        members = groups.get(condition, dataset.members(condition) if condition in dataset.conditions else [])
        if len(members) < need:
            out.append((condition, list(members)))
    return out


def _applies(pre, params):
    """A precondition's `when: {param: [values]}` holds for these step parameters."""
    return all(str(params.get(k)) in map(str, v if isinstance(v, list) else [v]) for k, v in (pre.get("when") or {}).items())


def skip_reason(spec, step, slot_count, params, values, groups, dataset):
    """Why a step is skipped (a declared precondition with otherwise: skip that this selection does not meet), or None.

        preconditions:
        - {objects: [sets, registered], at_least: 1, otherwise: skip, fix: <what the caller gives>}
        - {replicates: reference_condition, at_least: 2, otherwise: skip}

    objects: input slots whose objects are counted together (only when the count is known at compile time);
    replicates: as for no_variation (precondition_rows). The step then computes nothing meaningful: the plan
    leaves it out with everything that reads it, and names what is not available and why."""
    for pre in spec.get("preconditions") or []:
        if pre.get("otherwise") != "skip" or not _applies(pre, params):
            continue
        need = int(pre.get("at_least", 1 if "objects" in pre else 2))
        if "objects" in pre:
            counts = [slot_count(slot) for slot in pre["objects"]]
            if None not in counts and sum(counts) < need:
                return dict(needs=f"at least {need} " + pre.get("what", "object(s) in " + ", ".join(pre["objects"])),
                            has=sum(counts),
                            fix=pre.get("fix", "give the inputs these slots read"))
        elif "replicates" in pre:
            short = _short_conditions(pre, params, values, groups, dataset)
            if short:
                return dict(needs=f"at least {need} samples of " + ", ".join(c for c, _ in short),
                            has=", ".join(f"{c} has {len(m)}" for c, m in short),
                            fix=pre.get("fix", precondition_fix("reference_condition", need, dataset, values)))
    return None


PAIR_BY = ("registry", "replicate")


def replicate_number(record):
    """A sample's registered replicate number as text, or None (FIELDS.md replicate: null when not a numbered
    replicate)."""
    value = (record or {}).get("replicate")
    return None if value in (None, "") else str(int(value)) if isinstance(value, float) and value.is_integer() else str(value)


def replicate_pairs(dataset, context):
    """({sample: [control samples]}, [{sample, replicate, why}]) by replicate number (pair_by=replicate): each selected
    sample outside the reference group with the selected reference samples of the same registered replicate number.
    An assumption the registry does not state, made only when asked. The second list holds the compared samples left
    without a pair: no replicate number, or a number no selected control sample has."""
    groups = selected_groups(dataset, context)
    reference = context.get("reference_condition")
    samples = dataset.samples
    controls = {c: replicate_number(samples.get(c)) for c in groups.get(reference, [])}
    out, left = {}, []
    for condition, members in groups.items():
        if condition == reference:
            continue
        for sample in members:
            number = replicate_number(samples.get(sample))
            same = [c for c, n in controls.items() if number is not None and n == number]
            if same:
                out[sample] = same
            else:
                numbers = ", ".join(f"{c} {n if n is not None else 'none'}" for c, n in controls.items())
                left.append(dict(sample=sample, replicate=number,
                                 why="no registered replicate number" if number is None else
                                 f"no selected {reference} sample has replicate {number} ({numbers})"))
    return out, left


def paired_controls(dataset, context):
    """{sample: [control samples]} of the selected samples outside the reference group that the registry pairs with
    selected reference samples: its paired_control, else the reference samples of the same batch (FIELDS.md batch,
    one value or a list). Only facts the registry gives; nothing is guessed from names. Empty when it gives none.
    With pair_by=replicate, by replicate number instead (replicate_pairs), only because the caller asked."""
    if context.get("pair_by") == "replicate":
        return replicate_pairs(dataset, context)[0]
    groups = selected_groups(dataset, context)
    reference = context.get("reference_condition")
    controls = groups.get(reference, [])
    samples = dataset.samples
    def batches(s):
        value = (samples.get(s) or {}).get("batch")
        return {str(x) for x in (value if isinstance(value, list) else [] if value in (None, "") else [value])}
    out = {}
    for condition, members in groups.items():
        if condition == reference:
            continue
        for sample in members:
            declared = (samples.get(sample) or {}).get("paired_control")
            if declared in controls:
                out[sample] = [declared]
            elif batches(sample):
                same = [c for c in controls if batches(c) & batches(sample)]
                if same:
                    out[sample] = same
    return out


def pairing_notes(dataset, steps, values, sources):
    """Compared samples whose registered paired_control is not among the selected reference samples, so they are
    compared on every control pair: one row {sample, controls, why}. The reference group is the caller's choice, so
    the plan page names it. Only when a step pairs by the registry's default (paired_controls not given).
    With pair_by=replicate: one row per compared sample, kind `replicate` (paired by replicate number, assumed) or
    `replicate_unpaired` (left without a pair, and why)."""
    if sources.get("paired_controls") != "data" or not any(
            (s.get("params") or {}).get("pairs") is not None for s in steps if s.get("operator") == "pair_contrast"):
        return []
    if values.get("pair_by") == "replicate":
        pairs, left = replicate_pairs(dataset, values)
        samples = dataset.samples
        return ([dict(kind="replicate", sample=s, controls=c, why=f"replicate {replicate_number(samples.get(s))}")
                 for s, c in pairs.items()]
                + [dict(kind="replicate_unpaired", sample=r["sample"], controls=[], why=r["why"]) for r in left])
    groups = selected_groups(dataset, values)
    reference = values.get("reference_condition")
    controls = groups.get(reference, [])
    samples = dataset.samples
    rows = []
    for condition, members in groups.items():
        if condition == reference:
            continue
        for sample in members:
            declared = (samples.get(sample) or {}).get("paired_control")
            if declared and declared not in controls:
                why = (f"{declared} is excluded" if declared in set(values.get("exclude_samples") or [])
                       else f"{declared} is not in the selected {reference} group ({', '.join(controls)})")
                rows.append(dict(sample=sample, controls=[declared], why=why))
    return rows + inconsistent_pairing_rows(groups, samples, reference)


def inconsistent_pairing_rows(groups, samples, reference):
    """One row per compared condition whose samples do not pair with their controls the same way (registry
    paired_control), a warning only, the registry is not changed (the ruler would take them as replicates of
    one another): some samples of the condition have a paired control and others
    none, two samples share one control while a mate has another, or numbered replicates are grouped with samples that
    have no replicate number (another siRNA, a time point), each paired with its own control. Replicates all numbered
    and paired one to one (each its own control, the batch design) are consistent. {kind: condition_pairing, condition, samples, controls: {sample:
    control}, why}."""
    rows = []
    for condition, members in groups.items():
        if condition == reference or len(members) < 2:
            continue
        declared = {m: (samples.get(m) or {}).get("paired_control") for m in members}
        given = {m: c for m, c in declared.items() if c}
        why = []
        if given and len(given) < len(members):
            why.append("no paired control registered for " + ", ".join(m for m in members if m not in given))
        by_control = {}
        for m, c in given.items():
            by_control.setdefault(c, []).append(m)
        shared = {c: ms for c, ms in by_control.items() if len(ms) > 1}
        if shared and len(by_control) > 1:
            why.append("; ".join(f"{', '.join(ms)} share the paired control {c}" for c, ms in shared.items())
                       + f" while {', '.join(m for c, ms in by_control.items() if c not in shared for m in ms)} "
                       "pair with another")
        numbered = [m for m in members if (samples.get(m) or {}).get("replicate") not in (None, "")]
        plain = [m for m in given if m not in numbered]
        if numbered and plain and len(numbered) >= 1:
            why.append(f"numbered replicates ({', '.join(f'{m}->{given[m]}' for m in numbered if m in given)}) are mixed with "
                       f"samples with no replicate number ({', '.join(f'{m}->{given[m]}' for m in plain)}), each paired with "
                       "its own control: these are not replicates of one another")
        if why:
            rows.append(dict(kind="condition_pairing", condition=condition, samples=list(members), controls=given,
                             why="; ".join(why)))
    return rows


def replicate_origin_rows(library, dataset, steps, values):
    """Samples used as replicates whose origin the registry does not give (the replicate requirement could push
    agents to pool such samples). Only when a step judges against
    replicate variation (a `replicates` precondition) and only for the selected groups of two samples or more.

    One row per group: {condition, samples, why: [...]}, why naming each reason found:
    - samples the registry registers under different conditions, put in one group (by the caller's groups);
    - samples with no registered condition;
    - samples with no registered replicate (FIELDS.md: special treatments, time points and siRNA numbers are not
      replicates and carry none)."""
    if not any("replicates" in pre for s in steps if s.get("operator") in library.operators
               for pre in library.operators[s["operator"]].spec.get("preconditions") or []):
        return []
    samples = dataset.samples
    rows = []
    for condition, members in selected_groups(dataset, values).items():
        if len(members) < 2:
            continue
        registered = {m: (samples.get(m) or {}).get("condition") for m in members}
        why = []
        kinds = sorted({c for c in registered.values() if c})
        if len(kinds) > 1:
            why.append("grouped from samples registered under different conditions ("
                       + ", ".join(f"{m}: {c}" for m, c in registered.items() if c) + ")")
        bare = [m for m, c in registered.items() if not c]
        if bare:
            why.append("no condition registered for " + ", ".join(bare))
        unnumbered = [m for m in members if m in samples and (samples[m] or {}).get("replicate") in (None, "")]
        if unnumbered:
            why.append("no replicate registered for " + ", ".join(unnumbered)
                       + " (a special treatment, time point or merged sample is not a replicate)")
        if why:
            rows.append(dict(condition=condition, samples=list(members), why=why))
    return rows


def precondition_rows(library, dataset, steps, values, includes=None, measures=()):
    """Each step's declared preconditions (operator spec `preconditions:`) checked against what this compile
    selected, before anything runs.

        preconditions:
        - {replicates: reference_condition, at_least: 2, otherwise: no_variation}
        - {replicates: compared, at_least: 2, when: {within: [both, condition]}, otherwise: no_variation}

    replicates names whose samples are counted: a step parameter holding a condition or a list of conditions
    (reference_condition, order, ...), or `compared`: every selected condition other than the step's
    reference_condition. when: the step parameters under which the precondition applies. otherwise: what the
    step does when it is not met: weak_evidence (pair_contrast: the numbers are given and judged against the
    replicates the other side has, the evidence said to be weak; with replicates on no side, "no replicates"; nothing
    to meet, so no parameter or fix is named), no_variation (the step gives no replicate-based result for that
    condition, e.g. per-feature classes; the parameter a caller gives to meet it is named). One row per item (the
    step's result_key, else its id) and condition."""
    if not any((library.operators[s["operator"]].spec.get("preconditions") if s.get("operator") in library.operators
                else None) for s in steps):
        return []
    groups = selected_groups(dataset, values)
    reference = values.get("reference_condition")
    by_fragment = fragment_measures(library)
    rows, seen = [], set()
    for step in steps:
        spec = library.operators[step["operator"]].spec if step.get("operator") in library.operators else {}
        for pre in spec.get("preconditions") or []:
            params = step.get("params") or {}
            if any(str(params.get(k)) not in map(str, v if isinstance(v, list) else [v])
                   for k, v in (pre.get("when") or {}).items()):
                continue
            if "replicates" not in pre or pre.get("otherwise", "no_variation") not in ("no_variation", "weak_evidence"):
                continue
            weak = pre.get("otherwise") == "weak_evidence"
            name, need = pre["replicates"], int(pre.get("at_least", 2))
            own = params.get("reference_condition", reference)
            item = _item_name(step, includes or {}, measures, by_fragment)
            for condition, members in _short_conditions(pre, params, values, groups, dataset):
                if (item, condition) in seen:
                    continue
                seen.add((item, condition))
                parameter = "reference_condition" if condition == own and name != "compared" else "compared"
                # weak_evidence: nothing to meet (the verdict is given, said to be weak), so no parameter and no fix
                # judged against the two split halves of its sample (split_half_samples, pair_contrast halves)
                halves = step["in"].get("halves") if isinstance(step["in"], dict) else None
                split = weak and bool(input_refs(halves) if halves else []) and set(members) <= {
                    s for k, v in values.items() if k.endswith("split_half_samples") for s in (v or [])}
                rows.append(dict(item=item, step=step["id"], operator=step["operator"], condition=condition,
                                 samples=list(members), needs=f"at least {need} samples of {condition}",
                                 effect=pre.get("otherwise", "no_variation"), split_half=split,
                                 parameter=None if weak else
                                 "reference_condition" if parameter == "reference_condition" else "groups",
                                 fix="" if weak else precondition_fix(parameter, need, dataset, values)))
    return rows


CONTROL = "reference_condition"


def _without(value, name):
    """A selection with the list items that are the parameter `$name` taken out ([$reference_condition, $conditions]
    selects the compared conditions alone)."""
    if isinstance(value, dict):
        return {k: _without(v, name) for k, v in value.items()}
    if isinstance(value, list):
        return [_without(v, name) for v in value if v != "$" + name]
    return value


def absent_control(query, values, steps, outputs, pending):
    """(absent, emptied): the control condition a call does not give and nothing supplies (pending), when the
    composition (the template generated for the measures named in the call) can do without it. A composition of
    measures that do not compare with a control (the sample quality checks) has no use for it beyond selecting
    samples; one with a measure that does compare (the P(s) ratio to the control) must not lose the rest for it.
    absent: {reference_condition} when at least one asked measure needs no step that reads it, else empty (the plan
    asks for it as before, so a call that can give nothing without it stops at the plan page); emptied: the input
    slots that select nothing without it (the control's own matrices). The steps that read it or an emptied slot
    are left out with a reason (compile_query: unavailable, not given, how to give it); the control is never chosen
    for the caller. A template written by hand goes without it only when none of its outputs reads it (it only
    selects samples, as in the sample quality checks: the same samples are read either way); one with an output that
    compares with the control keeps asking, as its question is about the control. A measure counts as available when
    every output it does not list in the template's control_addons (a measure's secondary output marked
    `needs_control: optional`: a change against the control that its reading does without) is free; without that
    declaration all its outputs must be."""
    if CONTROL not in pending:
        return set(), set()
    emptied = {slot for slot, spec in query["inputs"].items()
               if CONTROL in _refs(spec.get("select", {}))
               and not _without(spec["select"].get("conditions"), CONTROL) and spec["select"].get("conditions") is not None}
    roots = {s["id"] for s in steps if CONTROL in _refs(s.get("params") or {})
             or any(r in emptied for b in (s["in"].values() if isinstance(s["in"], dict) else s["in"]) for r in input_refs(b))}
    dependent = roots | readers_of(steps, roots)
    ids = {s["id"] for s in steps}
    tied = {name.partition(".")[0] for name, spec in outputs.items()
            if (spec["from"] if spec["from"] in ids else spec["from"].rpartition(".")[0]) in dependent}
    free = {name.partition(".")[0] for name in outputs} - tied
    if tied and not str(query.get("name", "")).startswith("composed-"):
        return set(), set()
    table = query.get("measure_outputs") or {}
    asked = (values.get(ASKED) if ASKED in query.get("parameters", {}) else None) or list(table)
    if table:
        # the label check and the batch check the plan adds beside a cross-condition measure are not what the call asked for: it alone does
        # not make a call whose named measures all need the control worth running
        from .label_rule import BATCH_MEASURES, MEASURES as LABEL_MEASURES
        named = [m for m in asked if m not in LABEL_MEASURES and m not in BATCH_MEASURES] or asked
        # a measure is available without the control when all its outputs are: the P(s) ratio shares its bin tables
        # with measures that do not compare, but its ratios and verdict need the control. A measure that declares
        # add-ons (control_addons: outputs marked needs_control: optional) only needs its other outputs free; the add-ons
        # are left out and named, as for any step the control ties
        addons = query.get("control_addons") or {}
        core = {m: set(table.get(m, [])) - set(addons.get(m, [])) for m in named}
        available = [m for m in named if free & core[m] and not tied & core[m]]
    else:
        available = free
    return ({CONTROL}, emptied) if available else (set(), set())


def readers_of(steps, roots):
    """The step ids that read any of roots, directly or through other steps."""
    found, frontier = set(), set(roots)
    while frontier:
        nxt = set()
        for step in steps:
            if step["id"] in found or step["id"] in roots:
                continue
            refs = {r for binding in (step.get("in") or {}).values() for r in input_refs(binding)}
            if any(r in frontier or r.rpartition(".")[0] in frontier for r in refs):
                nxt.add(step["id"])
        found |= nxt
        frontier = nxt
    return found


def requirement_errors(dataset, requirements, params):
    errors = []
    groups = selected_groups(dataset, params)
    for requirement in requirements:
        if "replicates" in requirement:
            for condition, samples in groups.items():
                _count(len(samples), {"count": requirement["replicates"]},
                       "requires.replicates." + condition, errors)
        if "resolutions" in requirement:
            for name in dict.fromkeys(s for samples in groups.values() for s in samples):
                available = {r for rs in sample_resolutions(dataset.samples[name]).values() for r in rs}
                missing = set(requirement["resolutions"]) - available
                if missing:
                    errors.append({"where": "requires.resolutions." + name,
                                   "what": "registered resolutions absent", "missing": sorted(missing)})
    return errors


ASKED = "measures"   # the template parameter naming the measures a call asks for (asked_outputs)
# checks the engine makes itself at compile time (not registered in the asset set's checks/), accepted by name too
ENGINE_CHECKS = {"assembly"}


def assembly_mismatch(store, dataset, inputs, known_ids, values, accept):
    """The compile-time check `assembly`: the imported input sets whose coordinates the import check (assembly_check,
    the fact assembly_fit) places on another assembly than the matrices', as one mismatch, or None. It only reads
    facts the import already wrote, so a plan without such a set costs nothing more. Unaccepted, it stops the run
    before anything is computed (api.run: needs_input) with one message: the set, the assembly its coordinates fit, the
    matrices' assembly and the fix (the engine does not convert coordinates). accept=["assembly"] uses the coordinates
    as given."""
    matrices = dataset.raw.get("assembly")
    if not matrices:
        return None
    flagged = {}
    for slot, ids in inputs.items():
        for i in dict.fromkeys(ids):
            if i not in known_ids:
                continue
            identity = store.get(i)
            name = identity.get("provenance", {}).get("external_set")
            facts = identity.get("facts", {})
            likely = (facts.get("assembly_fit", {}).get("value") or {}).get("likely")
            if not name or not likely or likely == matrices:
                continue
            entry = flagged.setdefault(name, {
                "set": name, "object_id": i, "inputs": [], "likely": likely,
                "declared": (facts.get("reference", {}).get("value") or {}).get("assembly"),
                "past_end": sum(r["rows"] for r in facts.get("rows_start_past_chrom_end", {}).get("value") or [])})
            entry["inputs"].append(slot)
    if not flagged:
        return None
    sets = sorted(flagged.values(), key=lambda e: e["set"])
    def said(e):
        return (f"{e['set']} ({'registered as ' + e['declared'] if e['declared'] else 'no assembly registered'}; "
                f"coordinates fit {e['likely']}"
                + (f"; {e['past_end']} rows start past a chromosome end of the matrices" if e["past_end"] else "") + ")")
    # rows starting past a chromosome end have no position on the matrices: computing them as given is not offered
    past = [e["set"] for e in sets if e["past_end"]]
    many = len(sets) != 1
    line = (f"the coordinates of {len(sets)} input set{'s' if many else ''} are most likely on another genome "
            f"assembly than the matrices' {matrices} (the import check: rows near RefSeq TSSs on each assembly, McNemar "
            f"exact test; see how.coordinates): " + "; ".join(said(e) for e in sets))
    return {"check": "assembly", "title": "input coordinates on the matrices' genome assembly", "result": "mismatch",
            "line": line, "matrices": matrices, "sets": sets,
            "hint": f"lift {'them' if many else 'it'} with UCSC liftOver or CrossMap to {matrices} and declare "
                    f"{'them' if many else 'it'} again" + ("" if past else f", or accept=[\"assembly\"] when the "
                    f"coordinates are on {matrices} after all"), "past_end": past,
            "accepted": "assembly" in accept and not past, "verdicts": [],
            "key": sha256_json(["assembly", sorted(e["object_id"] for e in sets)])}


def asked_outputs(query, values):
    """(kept, left_out, errors) for a template that generates `measure_outputs` ({measure: the outputs it is read
    from}) and declares the parameter `measures`: kept = the outputs of the measures given there (None when it is
    empty or absent: every output, as before), left_out = the template's other measures in table order."""
    table = query.get("measure_outputs") or {}
    asked = values.get(ASKED) if ASKED in query.get("parameters", {}) else None
    if not asked:
        return None, [], []
    errors = [{"where": "params." + ASKED, "what": "unknown measure", "got": name,
               "hint": f"{name} is not a measure of this template; the measures it can compute: {', '.join(table)}."}
              for name in asked if name not in table]
    return {o for name in asked for o in table.get(name, [])}, [m for m in table if m not in asked], errors


SWITCH_ON = re.compile(r"Switch: given (\[[^\]]+\])")


def off_measures(query, values):
    """[{measure, switches: [{parameter, on}]}]: the template's measures (asked ones, when params.measures names some)
    that this plan does not compute because a switch of theirs (the measure entry's `when`) is off; `on` is the value
    that turns it on when the parameter's basis names one ("Switch: given [enabled]"), else None (the caller supplies
    the data the parameter names)."""
    asked = set(values.get(ASKED) or [])
    out = []
    for entry in query.get("measures") or []:
        if not isinstance(entry, dict) or not entry.get("when") or (asked and entry["measure"] not in asked):
            continue
        names = [n for n in re.split(r"[,\s]+", str(entry["when"])) if n]
        off = [n for n in names if not values.get(n)]
        if not off:
            continue
        specs = query.get("parameters") or {}
        switches = []
        for n in off:
            hit = SWITCH_ON.search(str((specs.get(n) or {}).get("basis") or ""))
            switches.append({"parameter": n, "on": hit.group(1) if hit else None,
                             "type": (specs.get(n) or {}).get("type")})
        out.append({"measure": entry["measure"], "switches": switches})
    return out


def silent_measures(query, values, outputs, not_produced, skip_hits, said):
    """Errors for the measures the call names (params.measures; a composition names its measures there) none of
    whose registered outputs (measure_outputs) this plan produces: a switch of theirs is off, inside the family too
    (qc-similarity reads P(s) only at ps_distances), or the step is skipped (no registered TAD set). Without the stop
    the run completes and the delivery lists the tables as "mode does not apply". One error per measure, naming the
    switch to turn on, or the need the selection does not meet. `said`: measures another error or unmet need already
    stops at."""
    table = query.get("measure_outputs") or {}
    asked = values.get(ASKED) if ASKED in query.get("parameters", {}) else None
    if not table or not asked:
        return []
    # entries the caller did not name: listed beside a named one (composer `alongside`) or added by the generator
    # (the label check, `auto`); the dataset or a rule leaving their switch off does not stop the call
    # `optional`: listed by default for data the caller may not have (the peak fraction without a peak set); its switch
    # off is the page's `off_measures` line, not an error
    unnamed = {e["measure"] for e in query.get("measures") or [] if isinstance(e, dict)
               and (e.get("alongside") or e.get("auto") or e.get("optional"))}
    errors = []
    for m in [m for m in asked if m in table and m not in said | unnamed]:
        # read on its own outputs (no other measure's) when it has any, as left_out_rows does: the loop measures share
        # the reference loops' list check, which is produced without any of them
        own = [o for o in table[m] if not any(o in v for n, v in table.items() if n != m)] or table[m]
        if any(k.partition(".")[0] in own for k in outputs):
            continue
        offs = sorted(([s.rpartition(".")[2] for s in not_produced[o]] for o in own if o in not_produced), key=len)
        skips = [skip_hits[o] for o in own if o in skip_hits]
        head = f"{m} is named but none of its outputs ({', '.join(own)}) is produced in this plan"
        if offs:
            switches = list(dict.fromkeys(offs[0]))
            now = "; ".join(f"{s} is {json.dumps(values.get(s), ensure_ascii=False)}" for s in switches)
            hint = f"{head}: {now}. To get it, give {', '.join(switches)} a value (describe the template for what each takes), or leave {m} out."
        elif skips:
            hit = skips[0]
            hint = (f"{head}: its step is skipped, it needs {hit['needs']} and this selection has {hit['has']}. "
                    f"To get it: {hit['fix'].rstrip('.')}, or leave {m} out.")
        else:
            continue
        errors.append({"where": "measures." + m, "what": "named measure produces nothing", "hint": hint})
    return errors


def measure_reads(query, values, outputs, depth, registry=None):
    """{measure: {branch, reason}} for every measure this plan delivers (asked and with an output produced), from the
    depth rule's choice and the measures defined at equal depth (registry equal_depth_definition;
    depth_rule.depth_reads); None for a template without measure_outputs, or without a depth plan and such a measure."""
    table = query.get("measure_outputs") or {}
    if not table:
        return None
    from .depth_rule import depth_reads
    asked = values.get(ASKED) or list(table)
    made = {k.rsplit(".", 1)[0] if k.rsplit(".", 1)[-1].isdigit() else k for k in outputs}
    defined = {m: e["equal_depth_definition"] for m, e in (registry or {}).items() if e.get("equal_depth_definition")}
    return depth_reads(depth, [m for m in asked if m in table and made & set(table[m])], defined)


# Parameters whose default takes a result the input already has (a registered loop set, each sample's registered loop
# calls) instead of computing it again (what the input has is used first); the plan
# page says which were used and the value that computes them instead.
REGISTERED_RESULTS = {
    "dataset.registered_loops": "each sample's registered loop calls (the dataset's files.features.loop) as its loops",
    "external_sets.loop_set": "the registered loop set {value} as the fixed positions",
    "dataset.registered_boundaries": "each sample's registered boundary calls (the dataset's files.boundaries, at this bin size and window) as its boundaries",
}


def registered_loop_sources(dataset, values):
    """The detector and resolutions of the selected samples' registered loop calls, as the registry names them
    ('HiCCUPS, 5/10/25 kb'; several when the samples differ): what a count read from them is a count of."""
    found = []
    for members in selected_groups(dataset, values).values():
        for sample in members:
            loop = ((dataset.samples[sample].get("files") or {}).get("features") or {}).get("loop") or {}
            sizes = loop.get("resolution")
            sizes = [int(x) for x in (sizes if isinstance(sizes, (list, tuple)) else [sizes] if sizes else [])]
            kb = all(x % 1000 == 0 for x in sizes)
            size = "/".join(str(x // 1000 if kb else x) for x in sizes) + (" kb" if kb else " bp") if sizes else ""
            found.append(", ".join(x for x in (loop.get("algorithm"), size) if x))
    return " + ".join(dict.fromkeys(x for x in found if x))


def used_registered(query, values, sources, dataset=None):
    """[{parameter, value, what}]: the registered results this plan uses by default instead of computing them; and
    [{parameter, unmatched}] for registered boundary calls it cannot use because none is at this bin size and window
    (unmatched: the bin sizes and windows every selected sample has), so the page says how to use them."""
    out = []
    for name, spec in (query.get("parameters") or {}).items():
        origin = str(spec.get("default_from") or "")
        if origin == "loops.sample_calls" and sources.get(name) != "caller" and not values.get(name):
            # fixed positions given: measured there, no sample called (the page says how to call each sample)
            out.append({"parameter": name, "fixed": values.get("anchor_sets") or []})
            continue
        what = REGISTERED_RESULTS.get(origin.split(":")[0])
        if not what or sources.get(name) == "caller":
            continue
        if values.get(name):
            said = what.format(value=", ".join(map(str, values[name])))
            if origin.startswith("dataset.registered_loops") and dataset is not None:
                # what a count read from them is a count of (the registry's detector and resolutions)
                said += f" ({registered_loop_sources(dataset, values) or 'detector not registered'})"
            out.append({"parameter": name, "value": values[name], "what": said})
        elif origin.startswith("dataset.registered_boundaries") and dataset is not None:
            samples = [x for members in selected_groups(dataset, values).values() for x in members]
            have = [{(int(b["resolution"]), int(b["window"])) for b in dataset.samples[x]["files"].get("boundaries") or []
                     if b.get("resolution") and b.get("window")} for x in samples]
            common = sorted(set.intersection(*have)) if have and all(have) else []
            some = [x for x, h in zip(samples, have) if h]
            if some and len(some) < len(samples):
                # one detector for every sample of a comparison: registered calls are used only when all have them
                out.append({"parameter": name, "partial": some, "selected": len(samples)})
            elif common:
                _, _, rest = origin.partition(":")
                bin_name, _, windows_name = rest.partition(":")
                bins = [bin_name] if bin_name else ([n for n in ("boundary_bin_size", "domain_bin_size") if n in values]
                                                    or ["bin_size"])
                out.append({"parameter": name, "unmatched": common, "bin_parameter": " and ".join(bins),
                            "windows_parameter": windows_name or ("windows" if "windows" in values else "window")})
    return out


DEPTH_READING = re.compile(r"(?:^|_)depth_(?!.*draws$)")


def depth_readings(query, on):
    """The measures of measure_outputs with a same-depth reading this plan can produce: one of their depth_* outputs
    (not the draws) whose `when` is on. Registered sample loops exist only at each sample's own depth, so with
    registered_sample_loops the loop count, retention and length have none (their depth outputs are off), and the depth
    rule does not run three seeds of a same-depth block for them."""
    # a template without measure_outputs (written by hand) names no outputs per measure: every measure its rule lists
    # (None); a measure with no depth output of its own reads the depth branch through what it is computed from (the
    # quality checks' grouping and separation of conditions read the equal-depth SCC): kept
    if not query.get("measure_outputs"):
        return None
    outputs = query.get("outputs") or {}
    return {m for m, names in query["measure_outputs"].items()
            if not any(DEPTH_READING.search(n) for n in names)
            or any(DEPTH_READING.search(n) and n in outputs and ("when" not in outputs[n] or on(outputs[n]["when"], n))
                   for n in names)}


def closure(steps, refs, stop=()):
    """The ids of the steps (an {id: step} map) that the references read, through their inputs; a reference to a
    step output (step.slot) reads the step. Steps in stop are not entered."""
    live, todo = set(), list(refs)
    while todo:
        name = todo.pop()
        if name not in steps:
            name = name.rpartition(".")[0]
        if name in steps and name not in live and name not in stop:
            live.add(name)
            incoming = steps[name]["in"]
            todo.extend(r for b in (incoming.values() if isinstance(incoming, dict) else incoming) for r in input_refs(b))
    return live


def asked_tables(query, values, scopes):
    """(operator, file) of each delivered table of an asked measure whose switches are on: a table's first path part
    is its operator, the rest its file name (the delivery merges the per-window, per-seed subdirectories)."""
    from .delivers import held
    asked = set(values.get(ASKED) or [])
    return {tuple(item["table"].split("/", 1)) for item in query.get("delivers") or []
            if item.get("measure") in asked and held(item, values, scopes) and "/" in item["table"]}


TABLE_NAME = re.compile(r"\{(\w+)(?:\|([^}]*))?\}")


def step_tables(library, step):
    """The files a step writes, from its operator's outputs `tables` ({param} or {param|when empty} filled with the
    step's parameters; chance_baseline names its file by result_key); None when the operator names none, so the
    step counts as writing every table of its operator."""
    spec = operator_of(library, step).spec if step.get("operator") in library.operators else {}
    names = [t for o in (spec.get("outputs") or {}).values() if isinstance(o, dict) for t in o.get("tables") or []]
    if not names:
        return None
    fill = lambda hit: str(step["params"].get(hit.group(1)) or hit.group(2) or "")
    return {TABLE_NAME.sub(fill, name) for name in names}


def writes(library, step, table):
    """Whether a step writes the delivered table (operator, file)."""
    if step.get("operator") != table[0]:
        return False
    files = step_tables(library, step)
    return files is None or table[1] in files


def table_writers(library, query, values, scopes, all_steps, live):
    """The steps of the full plan that write a delivered table of an asked measure no kept step writes (e.g. the
    fixed positions after the distance filter, which the strength step writes; boundary retention's random baseline
    when the insulation's random baseline, the same operator, is in the plan): kept with what they read, so every
    table the asked measures declare is computed (table_outputs then delivers it). Matched table by table where the
    operator names its files, else by operator."""
    missing = [t for t in asked_tables(query, values, scopes) if not any(writes(library, all_steps[s], t) for s in live)]
    return [sid for sid, step in all_steps.items() if sid not in live and any(writes(library, step, t) for t in missing)]


def table_outputs(library, query, values, scopes, all_steps, live, skipped):
    """The template outputs a call naming measures did not keep (skipped: {name: its step references}) that a step of
    the plan writes, when that step writes a delivered table of an asked measure: kept, so the table is delivered. A
    measure's outputs (measure_outputs) name what it is judged from, not every table it declares: loop strength is
    judged from its pair table, and each sample's strengths (measure_loops/summary.tsv) are another output of the
    step the pairs read."""
    tables = asked_tables(query, values, scopes)
    step = lambda ref: ref if ref in all_steps else ref.rpartition(".")[0]
    return [k for k, refs in skipped.items()
            if all(step(r) in live and any(writes(library, all_steps[step(r)], t) for t in tables) for r in refs)]


def left_out_rows(query, all_steps, kept_steps, refs, left_out, stop=()):
    """One row per measure the call did not ask for: the steps only it needs (not in the plan), its outputs, and
    what it is, from the template's delivers (its first quantity)."""
    rows = []
    for name in left_out:
        outputs = query["measure_outputs"][name]
        steps = sorted(closure(all_steps, [r for o in outputs for r in refs.get(o, [])], stop) - kept_steps)
        quantity = next((d["quantity"] for d in query.get("delivers") or [] if d.get("measure") == name), None)
        # produced: on in this call. Read on its own outputs (no other measure's), when it has any: a measure under a
        # switch that is off shares its tables with others (a measure derived from another reads the other's tables), not its own steps
        own = [o for o in outputs if not any(o in v for m, v in query["measure_outputs"].items() if m != name)]
        rows.append({"measure": name, "quantity": quantity, "outputs": outputs, "steps": steps,
                     "operators": {sid: all_steps[sid].get("operator") for sid in steps},
                     "produced": any(o in refs for o in own or outputs)})
    return rows


def compile_query(library, dataset, store, query, params=None, provide=None, accept=None, base=None,
                  *, lowering=None, earlier=None, profile=None):
    """The plan of a query (_compile_query). The split halves (split_half_samples, by default every single sample of
    the selection) are narrowed to the samples a comparison of this plan reads (halves_read): a single sample whose
    condition no verdict step reads the halves of is not split, and the plan is compiled once more with the narrowed
    list (the halves of a condition no pair compares are not computed). An external set the registry filled in that
    only a list check would read is left out the same way (sets_unread). A list the caller
    gives is kept as given. Confirmed scripts use the version of the source bundle that will run.
    A caller that has lowered the request can pass that same record for both compiles. earlier: {set name: object id}
    of the earlier runs' objects the call names in external_sets (earlier_objects.resolve_call), selected by that
    name like a registered set."""
    if isinstance(query, str):
        name = query
        if name not in library.queries:
            return _refused(name, [{"where": "query", "what": "unknown query", "got": name}])
        query = library.queries[name]
        if query.get("kind") == "fragment":
            return _refused(name, [{"where": "query", "what": "fragment cannot run alone", "got": name,
                    "hint": f"{name} is a fragment and can only be included by another template; use a template that includes it."}])
        base = base or library.query_dir(name)
    if lowering is None:
        try:
            lowering = lower_measure_plan(library, query)
        except ValueError as exc:
            return _refused(query.get("name"), [{"where": "steps", "what": str(exc)}])
    library, query = lowering.library, lowering.query
    if hasattr(library, "delivers_errors") and query is library.queries.get(query.get("name")):
        delivery_errors = library.delivers_errors.get(query["name"], [])
    else:
        own_delivers = lowering.own_delivers if lowering.checks else query.get("delivers")
        merged, delivery_errors = expand_delivers(library, query, own_delivers, (query.get("name"),),
                                                  measure_fragments=lowering.checks)
        if merged or "delivers" in query:
            query["delivers"] = merged
    base = Path(base or ".")
    first = _compile_query(dataset, store, params, provide, accept, base, lowering, delivery_errors, earlier, profile)
    narrowed = dict(x for x in [halves_read(first, dataset)] if x)
    narrowed.update(sets_unread(first, library, query))
    if not narrowed:
        return first
    plan = _compile_query(dataset, store, dict(params or {}, **narrowed), provide, accept, base, lowering,
                          delivery_errors, earlier, profile)
    if plan["errors"]:
        return first
    # still the data's default, narrowed by the plan: said as such, not as the caller's
    for name in narrowed:
        plan["param_sources"][name] = first["param_sources"][name]
        for row in plan["how"].get("params") or []:
            if row["name"] == name:
                row["from"] = first["param_sources"][name]
    return plan


def sets_unread(plan, library, query):
    """{parameter: []} for each external-set parameter the registry filled (default_from external_sets.*, source data)
    whose input no step of the plan reads except a check of the lists (an operator writing a measure's registered
    list_check table, e.g. loop_list_check): nothing measures on that set, so it is not chosen, loaded or checked, and
    the plan does not list it as used (R4/R11 11-19: the registered loop set untreated_loops, 185 loops, was filled in
    as "the fixed positions", loaded and checked, while every measure asked read each sample's own calls). A plan without steps yet (errors, needs) reads
    nothing, so it narrows nothing: the needs page still names the registered set."""
    if plan.get("errors") or plan.get("needs") or not plan.get("steps"):
        return {}
    tables = {m["list_check"]["table"].split("/")[0] for m in measure_registry(library).values() if m.get("list_check")}
    checkers = {name for name, op in library.operators.items()
                if any(f.startswith("result/") and f.split("/")[1] in tables
                       for out in (op.spec.get("outputs") or {}).values() for f in out.get("files") or [] if f.count("/"))}
    out = {}
    for name, spec in (query.get("parameters") or {}).items():
        if not str(spec.get("default_from") or "").startswith("external_sets.") or not plan["params"].get(name) \
                or plan["param_sources"].get(name) != "data":
            continue
        slots = {slot for slot, s in (query.get("inputs") or {}).items() if f'"${name}"' in json.dumps(s.get("select") or {})}
        readers = [s for s in plan["steps"] if slots & {r for b in (s.get("in") or {}).values() for r in input_refs(b)}]
        if slots and all(s.get("operator") in checkers for s in readers):
            out[name] = []
    return out


def halves_read(plan, dataset):
    """(parameter, samples) when the plan splits single samples no comparison reads the halves of, else None. A
    verdict step that reads halves (pair_contrast in.halves) reads those of its reference condition, and with
    within=both those of every condition it compares (every selected condition: pair_contrast compares each with the
    reference). Only a default (not the caller's list) is narrowed; the result is the same, the unread halves are
    not made."""
    if plan.get("errors"):
        return None
    names = [n for n in plan["params"] if n.endswith("split_half_samples")
             and plan["param_sources"].get(n) not in ("caller", "query") and plan["params"][n]]
    if len(names) != 1:
        return None
    name = names[0]
    groups = selected_groups(dataset, plan["params"])
    read = set()
    for step in plan["steps"]:
        halves = (step.get("in") or {}).get("halves") if isinstance(step.get("in"), dict) else None
        if step.get("operator") != "pair_contrast" or not input_refs(halves or []):
            continue
        read.add(step["params"].get("reference_condition"))
        if step["params"].get("within") == "both":
            read |= set(groups)
    condition = {s: c for c, members in groups.items() for s in members}
    kept = [s for s in plan["params"][name] if condition.get(s) in read]
    return None if kept == list(plan["params"][name]) else (name, kept)


def _class_key(text):
    """A class term of the lab vocabulary or a registered group value, compared as lower-case words without "and":
    cohesin_and_loaders, Cohesin-and-loaders and "cohesin and loaders" are one."""
    return " ".join(w for w in re.findall(r"[a-z0-9]+", str(text).lower()) if w != "and")


def lab_standard(library, query):
    """The standard roles a template names (its `standard_roles`) with the lab vocabulary's class terms
    (vocabulary/group_classes/), for registered_sides; None for a template without them."""
    spec = query.get("standard_roles")
    if not spec:
        return None
    classes, known = {}, {}
    folder = library.root / "vocabulary" / "group_classes"
    if folder.is_dir():
        from .library.load import _memo, parse_yaml
        from . import targets
        v = {"group_classes": [_memo("yaml", f, lambda f: parse_yaml(f.read_text())) or {}
                               for f in sorted(folder.glob("*.yaml"))]}
        for c in v.get("group_classes") or []:
            for term in [c["name"], *(c.get("terms") or [])]:
                classes[_class_key(term)] = _class_key(c["name"])
        known = targets.vocabulary(v.get("group_classes"), _class_key)
    return {"spec": spec, "classes": classes, "targets": known,
            "segment_calling": ((query.get("parameters") or {}).get("segment_calling") or {}).get("default")}


def standard_from_grouping(dataset, held, standard, derived=False):
    """The roles of the template's lab standard read off the grouping `held` ({value: [samples]}: the registry's own
    grouping, or with `derived` the one the lab vocabulary gives the registered perturbation targets): the treated and
    comparison sides (the values whose class the vocabulary gives them; several values of one class pool), what is on
    neither side, the units (every registered sample on a side), the DRF reference map (the one merged map of the
    registry's reference condition) and the similarity samples (one representative map per perturbation target among the
    perturbed samples, the merged map where one exists: hicagent.targets). The registry's declared grouping wins over the
    vocabulary: where a sample's targets belong to another class than its declared group, it stays where the registry puts
    it and the record lists it (`disagreements`). None when the template has no standard or the values are not both
    classes of the vocabulary: nothing is assumed then."""
    if not standard:
        return None
    from . import targets as target_facts
    spec, classes = standard["spec"], standard["classes"]
    kind = {v: classes.get(_class_key(v)) for v in held}
    treated = {v: m for v, m in held.items() if m and kind[v] == _class_key(spec["treated"])}
    comparison = {v: m for v, m in held.items() if m and kind[v] == _class_key(spec["comparison"])}
    if not treated or not comparison:
        return None
    left_out = {_class_key(x): x for x in spec.get("neither") or []}
    named = {v: left_out[kind[v]] for v in held if v not in treated and v not in comparison and kind[v] in left_out}
    reference_condition = dataset.defaults.get("reference_condition")
    maps = [m for m, r in dataset.samples.items() if r.get("condition") == reference_condition
            and str(r.get("map_kind") or "") == "merged"]
    known = standard.get("targets") or {}
    on_held = {m for ms in held.values() for m in ms}
    similarity, why = target_facts.similarity_default(dataset, [m for m in dataset.samples if m in on_held])
    pc1, pc1_why = (target_facts.pc1_default(dataset, [m for ms in treated.values() for m in ms])
                    if spec.get("pc1") else (None, None))
    authors = spec.get("similarity_reference")
    return {"name": spec.get("name"), "source": " ".join(str(spec.get("source") or "").split()), "cite": spec.get("cite"),
            "treated": treated, "comparison": comparison,
            "neither": {v: len(m) for v, m in held.items() if v not in treated and v not in comparison},
            "neither_classes": named,
            "units": [m for side in (treated, comparison) for ms in side.values() for m in ms],
            "reference": maps if len(maps) == 1 else [], "reference_condition": reference_condition,
            "segment_calling": spec.get("segment_calling"), "similarity": similarity, "similarity_why": why,
            "pc1": pc1, "pc1_why": pc1_why, "pc1_rule": spec.get("pc1"),
            "similarity_vs_authors": _against_authors(dataset, similarity, authors),
            "similarity_authors": ({"source": authors.get("source"), "samples": list(authors.get("samples") or [])}
                                   if similarity and authors else None),
            "derived_from_targets": bool(derived),
            "target_source": {n: v["source"] for n, v in known.items()} if derived else {},
            "disagreements": [] if derived else target_facts.disagreements(dataset, held, kind, known, skip=maps)}


def _against_authors(dataset, picks, authors):
    """The default similarity set against the authors' set (`similarity_reference` of the standard), where both are in the
    registry: the default's samples the authors' set does not hold (by label) and the authors' samples it does not hold."""
    if not picks or not authors:
        return None
    theirs = [m for m in authors.get("samples") or [] if m in dataset.samples]
    ours = list(picks.values())
    if not theirs:
        return None
    return {"extra": {l: m for l, m in picks.items() if m not in theirs}, "missing": [m for m in theirs if m not in ours],
            "same": [m for m in ours if m in theirs]}


def _role_changes(dataset, supplied, generated, std):
    """What the call set itself that differs from the lab standard `std`: [{role, standard, call}] (lists of samples
    or one value). Roles the call left to the standard are not listed."""
    out = []

    def differ(role, standard, call):
        if set(standard) != set(call):
            out.append({"role": role, "standard": list(standard), "call": list(call)})
    groups = supplied.get("confirmed_groups") or supplied.get("groups") or {}
    if groups:
        reference = supplied.get("reference_condition", dataset.defaults.get("reference_condition"))
        asked = supplied.get("conditions")
        differ("treated side", [m for ms in std["treated"].values() for m in ms],
               [m for g, ms in groups.items() if g != reference and (not asked or g in asked) for m in ms])
        differ("comparison side", [m for ms in std["comparison"].values() for m in ms], list(groups.get(reference) or []))
    declared = [*(supplied.get("interval_samples") or []), *(supplied.get("independent_units") or {})] \
        if "interval_samples" not in generated else []
    if declared:
        differ("interval units", std["units"], dict.fromkeys(declared))
    if "reference_samples" in supplied and "reference_samples" not in generated and std["reference"]:
        differ("DRF reference map", std["reference"], supplied["reference_samples"])
    if "pc1_samples" in supplied and "pc1_samples" not in generated and std.get("pc1"):
        differ("PC1 maps (besides the reference)", std["pc1"], supplied["pc1_samples"])
    call = supplied.get("segment_calling")
    if call and std.get("segment_calling") and call != std["segment_calling"]:
        out.append({"role": "segment calling", "standard": std["segment_calling"], "call": call})
    return out


def registered_sides(dataset, supplied, errors, needs, generated, standard=None, provided_tracks=False):
    """The two sides of a two-sided comparison (the DRF script's treated group and its control group), taken from the
    registry's own grouping: a column of the sample table (samples.<name>.table.<column>, Dataset.grouping) named by
    group_column (default: the only such column), its values named by treated_groups and comparison_groups. Fills
    supplied groups, reference_condition (the comparison side) and interval_samples (every registered sample on a side
    is one unit as registered, a merged map registered as its own sample included) as the call's own values, and returns
    the record `how.sides` (what the plan page and the run's first screen say: which samples are on which side, where
    that came from, and where the call replaces the registered grouping). None when the registry has no grouping.
    A call that names neither side, no groups and no conditions is asked for both (needs), unless the template has
    standard roles (`standard`, lab_standard) and the registry's group values are the lab's classes: then the lab
    standard fills the sides, the units, the reference map and the similarity samples, and a call that sets a role
    itself gets what it replaced in the record (`standard.changes`)."""
    wanted = supplied.get("group_column")
    if not wanted and standard:
        # the column whose values are the lab's classes, when the registry has several grouping columns
        fitting = [c for c, g in dataset.grouping_columns().items() if standard_from_grouping(dataset, g, standard)]
        wanted = fitting[0] if len(fitting) == 1 else None
    try:
        column, registered = dataset.grouping(wanted)
    except ValueError as exc:
        errors.append({"where": "params.group_column", "what": "unknown grouping column",
                       "got": supplied.get("group_column"), "hint": str(exc)})
        return None
    exclude = set(supplied.get("exclude_samples") or [])
    held = {value: [m for m in members if m not in exclude] for value, members in registered.items()}
    # A registry that declares no grouping but records perturbation targets gets the grouping the lab vocabulary gives them
    # (the registry's own grouping, when it has one, wins). A target the vocabulary does not know leaves no standard to apply.
    derived, unresolved = False, {}
    if not registered and standard and not supplied.get("group_column") and standard.get("targets"):
        from . import targets as target_facts
        maps = [m for m, r in dataset.samples.items() if r.get("condition") == dataset.defaults.get("reference_condition")
                and str(r.get("map_kind") or "") == "merged"]
        grouping = target_facts.derived_grouping(dataset, standard["targets"], maps if len(maps) == 1 else [], exclude)
        if grouping:
            column, held, unresolved = "perturbation_target", grouping[0], grouping[1]
            registered, derived = held, True
    treated, comparison = supplied.get("treated_groups"), supplied.get("comparison_groups")
    given = supplied.get("confirmed_groups") or supplied.get("groups")
    if not registered:
        if treated or comparison:
            errors.append({"where": "params.treated_groups", "what": "the registry has no grouping",
                           "hint": "the registry's sample table (samples.<name>.table.<column>) has no column that splits the "
                                   "samples into groups; give groups={group name: [samples]} instead."})
        return None
    counts = {value: len(members) for value, members in held.items()}
    std = None if unresolved else standard_from_grouping(dataset, held, standard, derived)
    applied = bool(std and not (treated or comparison) and not given
                   and not any(k in supplied for k in ("conditions", "reference_condition", "selection_conditions")))
    if std:
        if std["reference"] and "reference_samples" not in supplied:
            supplied["reference_samples"] = list(std["reference"])
            generated.add("reference_samples")
        if std["similarity"] and "similarity_samples" not in supplied and "similarity_labels" not in supplied and applied:
            supplied["similarity_samples"] = list(std["similarity"].values())
            supplied["similarity_labels"] = {c: m for c, m in std["similarity"].items()}
            generated.update(("similarity_samples", "similarity_labels"))
        if std["pc1"] and "pc1_samples" not in supplied and applied and not provided_tracks:
            supplied["pc1_samples"] = list(std["pc1"])
            generated.add("pc1_samples")
    if applied:
        treated, comparison = list(std["treated"]), list(std["comparison"])
        supplied["treated_groups"], supplied["comparison_groups"] = treated, comparison
        generated.update(("treated_groups", "comparison_groups"))

    def standard_note():
        if not std:
            return {}
        return {"standard": {**std, "applied": applied, "changes": _role_changes(dataset, supplied, generated, std),
                             "confidence": supplied.get("confidence", 0.99)}}
    if treated or comparison:
        wrong = [(name, v) for name, values in (("treated_groups", treated), ("comparison_groups", comparison))
                 for v in values or [] if v not in held]
        for name, v in wrong:
            errors.append({"where": "params." + name, "what": "unknown group", "got": v,
                           "hint": f"{v!r} is not a value of the registry's {column} column; its values and their number of "
                                   f"samples: {json.dumps(counts, ensure_ascii=False)}."})
        for name in ("treated_groups", "comparison_groups"):
            if not supplied.get(name):
                errors.append({"where": "params." + name, "what": "the other side is missing", "hint":
                               f"name both sides, treated_groups and comparison_groups, values of the {column} column "
                               f"({json.dumps(counts, ensure_ascii=False)})."})
        if given:
            errors.append({"where": "params.groups", "what": "sides given twice", "hint":
                           "treated_groups and comparison_groups take the sides from the registry's grouping; groups gives "
                           "them by sample names: give one of the two."})
        both = set(treated or []) & set(comparison or [])
        if both:
            errors.append({"where": "params.comparison_groups", "what": "a group on both sides", "got": sorted(both)})
        if wrong or both or given or not (treated and comparison):
            return None
        side_comparison = "+".join(comparison)
        sides = {side_comparison: [m for v in comparison for m in held[v]],
                 **{v: held[v] for v in treated}}
        supplied["groups"] = sides
        generated.add("groups")
        reference = supplied.get("reference_condition")
        if reference not in (None, side_comparison):
            errors.append({"where": "params.reference_condition", "what": "not the comparison side", "got": reference,
                           "hint": f"with sides from the registry's {column} column the comparison side is "
                                   f"{side_comparison!r}; leave reference_condition out."})
            return None
        supplied["reference_condition"] = side_comparison
        generated.add("reference_condition")
        on_sides = [m for members in sides.values() for m in members]
        if "interval_samples" not in supplied and not supplied.get("independent_units"):
            supplied["interval_samples"] = on_sides
            generated.add("interval_samples")
        # units the call declares itself replace the registered ones; the samples it leaves out are named in the notes
        declared = set(supplied.get("interval_samples") or []) | set(supplied.get("independent_units") or {})
        not_units = [m for m in on_sides if m not in declared] if "interval_samples" not in generated else []
        merged = [m for members in sides.values() for m in members
                  if str(dataset.samples[m].get("map_kind") or "") == "merged"]
        named = set(treated) | set(comparison)
        return {"column": column, "source": "registry", "registered": counts, **({"derived": True} if derived else {}),
                "treated": {v: held[v] for v in treated}, "comparison": {side_comparison: sides[side_comparison]},
                "merged_maps": merged, "neither": {v: n for v, n in counts.items() if v not in named},
                **({"not_units": not_units} if not_units else {}), **standard_note()}
    if given:
        chosen = {m for members in given.values() for m in members}
        values = {g: [v for v, members in held.items() if any(m in members for m in group)] for g, group in given.items()}
        used = {v for vs in values.values() for v in vs}
        return {"column": column, "source": "caller", "registered": counts, **({"derived": True} if derived else {}), "members": held,
                "caller_groups": {g: list(m) for g, m in given.items()}, "registered_values": values,
                "left_out": {v: [m for m in held[v] if m not in chosen] for v in held
                             if v in used and any(m not in chosen for m in held[v])}, **standard_note()}
    if not any(k in supplied for k in ("conditions", "reference_condition", "selection_conditions")):
        spec = (standard or {}).get("spec") or {}
        unmatched = (f" The values are not the lab's classes ({spec.get('treated')} / {spec.get('comparison')} / "
                     f"{', '.join(spec.get('neither') or [])}), so no standard role is assumed.") if standard else ""
        if unresolved:
            unmatched = (" The registry declares no grouping; the perturbation targets it records are sorted by the lab vocabulary "
                         "(vocabulary/group_classes/), but these samples have no class there and nothing is guessed: "
                         + "; ".join(f"{s} ({why})" for s, why in unresolved.items())
                         + ". Name the two sides from the values above (the samples without a class stay on neither side), "
                         "or give groups={group: [samples]}.")
        for name, role in (("treated_groups", "the treated side (the script's treated group, tested against the comparison side)"),
                           ("comparison_groups", "the comparison side (the script's control group)")):
            needs.append({"param": name, "options": list(held), "samples": counts, "why":
                          f"the registry groups the samples by its {column} column; name {role}; a merged map the registry "
                          "lists counts as the sample it is. Or give groups={group: [samples]} to replace the registered grouping."
                          + unmatched})
    return {"column": column, "source": None, "registered": counts, **({"derived": True} if derived else {}),
            **({"unresolved": unresolved} if unresolved else {}), **standard_note()}


def _refused(name, errors):
    """The plan of a call refused before anything is compiled: only the errors."""
    return {"query": {"name": name}, "params": {}, "param_sources": {}, "inputs": {}, "steps": [], "outputs": {},
            "errors": errors, "needs": [], "checks": [],
            "how": {"samples": {}, "params": [], "steps": {"total": 0, "reused": 0, "skipped_by_provided": 0}}}


def _content_stores(config):
    """The conversion store and the step store this host is configured with (executor.execute opens the same)."""
    from . import conversion, step_store
    roots = (conversion.store_root(config), step_store.store_root(config))
    return tuple(step_store.ContentStore(root) if root else None for root in roots)


def _kept_elsewhere(stores, store, step, group, key):
    """Whether the run will copy this job from another workspace's store instead of computing it (executor: a .hic
    conversion from the conversion store, any other registered operator from the step store). Existence only: the
    run checks the files' hashes, so a changed entry is computed then (B1, 11-20)."""
    from . import conversion, step_store
    conversions, stored = stores
    try:
        if conversions and step.get("operator") == conversion.OPERATOR:
            (hic,) = group["matrix"]
            if conversions.has(conversion.key_of(store, step, hic)):
                return True
        return bool(stored and step_store.storable(step, conversion.OPERATOR)
                    and stored.has(step_store.store_key(store, key, group)))
    except (KeyError, TypeError, ValueError):
        return False


def _compile_query(dataset, store, params, provide, accept, base, lowering, delivery_errors, earlier=None, profile=None):
    library, query = lowering.library, lowering.query
    errors, needs, checks = list(delivery_errors), [], []
    # the checks the dataset's registry lets through by default (defaults.accept), with the call's own accept: said as
    # such where they matter (receipt default_accept, the top of the answer, the plan page)
    supplied, provide, accept = params or {}, provide or {}, set(accept or []) | set(dataset.defaults.get("accept") or [])
    declarations = query.get("parameters", {})
    values, sources, pending = {}, {}, {}
    parameter_basis = {}
    aliases = {alias: name for name, spec in dataset.conditions.items() for alias in spec.get("aliases", [])}
    # The user's wording and the registered name are the same condition: a group keyed by a
    # registered alias is renamed to the registered name (Control) once, here.
    supplied = dict(supplied)
    # <family>_<name>: the name a parameter of that family takes when another family of the template uses the same
    # name (the layered set's combine); a template that does not rename it accepts the long form too, so a name a plan
    # page of another composition showed still compiles.
    given_as = {}   # {name: the long form the caller wrote}, said on the plan's parameter row
    for alias, name in (query.get("parameter_aliases") or {}).items():
        if alias in supplied and alias not in declarations:
            value = supplied.pop(alias)
            if name not in supplied:
                given_as[name] = alias
            if name in supplied and supplied[name] != value:
                errors.append({"where": "params." + alias, "what": "parameter given twice", "got": value,
                               "hint": f"{alias} is {name} in this template, and {name} is given too with another "
                                       f"value; give one of them."})
            supplied.setdefault(name, value)
    fixed = lowering.fixed_params
    # D95: a call sets only runtime slots of the measures this template computes (measure_schema.check_call)
    from .measure_schema import check_call
    errors.extend(check_call(library, query, supplied, profile))
    for name in [n for n in supplied if n in fixed]:  # B23: request (supplied) order
        if supplied[name] != fixed[name]:
            errors.append({"where": "params." + name, "what": "fixed by the flow", "fixed": fixed[name],
                           "got": supplied[name]})
        del supplied[name]
    for key in ("confirmed_groups", "groups"):
        if isinstance(supplied.get(key), dict):
            supplied[key] = {aliases.get(k, k): [s for s in v if s not in supplied.get("exclude_samples", [])]
                             for k, v in supplied[key].items()}
    # Group members are sample names; anything else would fail deep in grouping (agents wrote condition names).
    unknown = [{"where": f"params.{key}.{group}", "what": "unknown sample", "got": member,
                "hint": "members of groups {group name: [sample names]} must be sample names; " + (f"the samples of condition {member} are {dataset.members(member)}."
                        if member in dataset.conditions else f"samples to choose from: {dataset.options('sample')}.")}
               for key in ("confirmed_groups", "groups") if isinstance(supplied.get(key), dict)
               for group, members in supplied[key].items() for member in members if member not in dataset.samples]
    unknown += [{"where": f"params.{key}", "what": "wrong parameter type", "got": supplied[key],
                 "hint": f"write {key} as {{group name: [sample names]}}, e.g. {json.dumps({c: dataset.members(c) for c in list(dataset.conditions)[:2]}, ensure_ascii=False)}."}
                for key in ("confirmed_groups", "groups") if key in supplied and not isinstance(supplied[key], dict)]
    if unknown:
        return _refused(query.get("name"), unknown)
    derived, generated, narrowed = set(), set(), set()
    # a template with two sides (treated_groups) takes them from the registry's own grouping
    sides = registered_sides(dataset, supplied, errors, needs, generated, lab_standard(library, query),
                             provided_tracks=bool(provide.get("drf_tracks"))) if "treated_groups" in declarations else None
    # A registered time axis with several times inside one condition: the default grouping is
    # condition x time (group names generated from the facts); the caller's groups win.
    if "groups" in declarations and not (supplied.get("confirmed_groups") or supplied.get("groups")):
        timed = dataset.time_groups(supplied.get("exclude_samples", []))
        if timed:
            supplied["groups"] = timed
            generated.add("groups")
            order = supplied.get("condition_order")
            if order and not supplied.get("conditions"):
                # the order is the question's scope (see parameter_default): the generated groups are the reference's and
                # those on the order, not every timed group the registry holds
                reference = aliases.get(supplied.get("reference_condition", dataset.defaults.get("reference_condition")),
                                        supplied.get("reference_condition", dataset.defaults.get("reference_condition")))
                supplied["groups"] = timed = {g: m for g, m in timed.items() if g == reference or g in order
                                              or dataset.samples[m[0]]["condition"] == reference}
                narrowed.update(("groups", "conditions"))
            # A split condition named by the caller stands for all of its groups.
            parts = {}
            for group, members in timed.items():
                parts.setdefault(dataset.samples[members[0]]["condition"], []).append(group)
            if isinstance(supplied.get("conditions"), list):
                supplied["conditions"] = list(dict.fromkeys(
                    g for c in supplied["conditions"] for g in parts.get(aliases.get(c, c)) or [c]))
    groups = supplied.get("confirmed_groups") or supplied.get("groups") or {}
    # The confirmed grouping is the single source: treated conditions follow from it.
    reference = supplied.get("reference_condition", dataset.defaults.get("reference_condition"))
    if groups and "conditions" in declarations and "conditions" not in supplied and reference:
        reference = aliases.get(reference, reference)
        supplied["conditions"] = [c for c in groups if c != reference]
        (generated or derived).add("conditions")

    def issue(where, what, **extra):
        if "options" in extra:
            extra["hint"] = f"{where}={extra.get('got')!r} matches nothing; values allowed: {extra['options']!r}."
            if what == "unknown condition":
                extra["hint"] += sample_as_condition(where, extra.get("got"))
        errors.append({"where": where, "what": what, **extra})

    def sample_as_condition(where, value):
        """A sample name given for a condition: which condition it belongs to, and the call with that condition written instead. Not
        replaced here: the caller decides."""
        given = supplied.get("groups") or {}
        owner = next((g for g, ms in given.items() if value in ms), None) if given else \
            (dataset.samples.get(value) or {}).get("condition")
        name = where.removeprefix("params.")
        if not owner or name == where or name not in supplied:
            return ""
        old = supplied[name]
        new = dict(supplied, **{name: [owner if v == value else v for v in old] if isinstance(old, list) else owner})
        if str(query.get("name", "")).startswith("composed-"):
            named = (query.get("parameters", {}).get(ASKED) or {}).get("default") or [
                e["measure"] for e in query.get("measures") or [] if isinstance(e, dict)]
            call = (f"compose(measures={json.dumps(named, ensure_ascii=False)}, params="
                    + json.dumps({k: v for k, v in new.items() if k != ASKED}, ensure_ascii=False) + ")")
        else:
            call = f"run(query={json.dumps(query.get('name'))}, params={json.dumps(new, ensure_ascii=False)})"
        return (f" {value!r} is a sample, of condition {owner!r} (its samples: "
                f"{', '.join(given[owner] if given else dataset.members(owner))}); a condition parameter takes the "
                f"condition, all its samples together. With the condition: {call}.")

    def normalize(value, kind, where):
        valid = _typed(value, kind)
        if valid is None:
            issue(where, "unknown parameter type", got=kind)
            return value
        if not valid:
            form = REGION_FORMS.get(kind) if isinstance(kind, str) else None
            issue(where, "wrong parameter type", got=value, expected=kind,
                  got_type=type(value).__name__,
                  hint=(f"{where} should be {kind!r}: {form}; got {type(value).__name__} {value!r}." if form else
                        f"{where} should be {kind!r}; it is {type(value).__name__}: {value!r}. Change this parameter."))
            return value
        if isinstance(kind, str) and kind.startswith("list["):
            return [normalize(v, kind[5:-1], where) for v in value]
        if kind == "condition":
            if value in groups:
                return value
            canonical = aliases.get(value, value)
            if groups:
                if canonical in groups:
                    return canonical
                issue(where, "unknown condition", got=value, options=list(groups))
            else:
                value = canonical
                if value not in dataset.conditions:
                    issue(where, "unknown condition", got=value, options=dataset.options("condition"))
        if kind == "sample" and value not in dataset.samples:
            issue(where, "unknown sample", got=value, options=dataset.options("sample"))
        return value

    assembly = dataset.raw.get("assembly")

    contexts = lowering.contexts

    def scoped_values(name, values):
        return {**values, **{key: values[target] for key, target in contexts.get(name, {}).items() if target in values}}

    refused = set()

    def default_parameter(name, spec, context, included=False, report=True):
        context = replace_parameters(context, values)
        try:
            return parameter_default(library, dataset, name, spec, context if included else scoped_values(name, context),
                                     included, basis=parameter_basis if report else None)
        except DefaultRefused as refusal:
            # only a default the plan takes refuses (the receipt's look at a given parameter's rule does not)
            if report and name not in refused:
                refused.add(name)
                issue("params." + name, refusal.what, got=refusal.got, hint=refusal.hint)
            return None, "refused"

    # "alias.param": a parameter of an included template or of a step, set by the caller (applied in _expand).
    dotted = {k: v for k, v in supplied.items() if "." in k and k not in declarations}
    measure_names = measure_registry(library)
    from .depth_rule import SEEDS, retired_hint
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
        # the long forms the template accepts (parameter_aliases) are names the caller can give too
        close = difflib.get_close_matches(name, [*declarations, *(a for a in query.get("parameter_aliases") or {} if "." not in a)], 3, 0.5)
        issue("params." + name, "unknown query parameter",
              hint=f"{name} is not a parameter of this pipeline; " + (f"did you mean {', '.join(close)}? " if close else '')
                   + f"parameters you can give: {', '.join(declarations)}. Leave out values you do not need.")
    for name in sorted(accept - library.checks.keys() - ENGINE_CHECKS):  # B23: sorted
        issue("accept", "unknown check", got=name)
    invalid = set()
    # The generated log-bin rule can read range and switch defaults declared after the scale; a recipe-dependent view
    # (assembly.view:<recipe>:...) resolves right after its recipe parameter, which may be declared after it.
    from .param_use import default_reads
    resolution_order = dict(declarations)
    for name, spec in declarations.items():
        if str(spec.get("default_from") or "").startswith("dataset.shared_resolution_for_log_bins:"):
            reads = default_reads(spec)
            scope = contexts.get(name, {})
            reads |= {scope.get(key, key) for key in reads}
            before = {key: item for key, item in resolution_order.items() if key in reads}
            resolution_order = {**before, **resolution_order}
    for name, spec in declarations.items():
        origin = str(spec.get("default_from") or "")
        if origin.startswith("assembly.view:"):
            recipe = contexts.get(name, {}).get(origin.split(":")[1], origin.split(":")[1])
            if recipe in resolution_order:
                keys = [k for k in resolution_order if k != name]
                keys.insert(keys.index(recipe) + 1, name)
                resolution_order = {k: resolution_order[k] for k in keys}
    for name, spec in resolution_order.items():
        if name in supplied:
            value, source = supplied[name], ("confirmed_groups" if name in derived else
                                             "condition_order" if name in narrowed else
                                             "data" if name in generated else "caller")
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
        else:
            kind = spec["type"]
            options = dataset.options(spec.get("suggest", kind[5:-1] if kind.startswith("list[") else kind))
            if spec.get("suggest") and len(options) == 1:
                value, source = options[0], "data"
            else:
                pending[name] = {"param": name, "options": options}
                continue
        origin = str(spec.get("default_from") or "")
        if source != "caller" and origin.startswith("param:") and origin[6:] in invalid:
            # a default read from a parameter that is already wrong: that one error, not a second here
            invalid.add(name)
            values[name], sources[name] = value, source
            continue
        before = len(errors)
        values[name] = normalize(value, spec["type"], "params." + name)
        if len(errors) == before and "choices" in spec and values[name] not in spec["choices"]:
            issue("params." + name, "unsupported parameter value", got=values[name], options=spec["choices"])
        if len(errors) != before:
            invalid.add(name)
        sources[name] = source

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
        values[name], sources[name] = value, "caller"

    # a length that must be whole bins (measure entry `multiple_of`): refused here, not left to fail in the operator
    from .measure_schema import multiple_errors
    errors.extend(multiple_errors(library, query, {k: v for k, v in values.items() if k not in invalid}))

    # A grouping is determined by the selected conditions, never guessed from SCC.
    for name, spec in declarations.items():
        if name in pending and spec.get("suggest") == "condition_groups" and not invalid:
            dependencies = {"conditions", "reference_condition"}
            if dependencies <= values.keys():
                values[name], sources[name] = dataset.groups(values), "data"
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
                values[name] = []
                sources[name] = "unavailable_reference"

    # One selected sample: the same-depth branch and switches whose quantities all compare samples are off, and said.
    # The delivered quantities' declared needs (measures/*.yaml `needs:`) this selection does not meet. When every
    # quantity asked for falls short the plan stops below, so nothing is switched off first (switching the
    # same-depth branch off would leave the stopped quantity's steps an empty input to fail on instead).
    main = main_measures(library, query, values) if not invalid else []
    unmet = unmet_needs(library, dataset, query, values, supplied) if not invalid else []
    stopping = bool(main) and set(main) <= {r["item"] for r in unmet if stops(r)}
    switched_single = (single_sample_switches(library, dataset, query, declarations, values, supplied, main)
                       if not invalid and not stopping else [])
    for row in switched_single:
        sources[row["param"]] = "single_sample"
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
    from .label_rule import label_plan, MEASURES as LABEL_MEASURES, PARAM as LABEL_CHECK
    # a call waiting only for the control may still go without it (absent_control): its label and depth rules read
    # the samples the call selects, as they do when the control is given (loop-call planned 2 steps without it, 17
    # with it, when the depth rule waited)
    waiting = set(pending) - {CONTROL}
    labelled = label_plan(query, values, sources, selected_groups(dataset, values)) \
        if LABEL_CHECK in (query.get("parameters") or {}) and not errors and not invalid and not waiting else None
    # the batch check is computed beside the measures a call names, as the label check is (label_rule.batch_plan); the
    # measures it added are not what the call named, so no call to copy carries them (`checks_added` below)
    batched = []
    if not errors and not invalid and not waiting:
        from .label_rule import batch_plan
        batched = batch_plan(query, values)
    # which depth branch runs, per family seeds parameter (depth_rule.py): sets those parameters before expansion
    from .depth_rule import depth_plan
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
                                        selected_groups(dataset, context), readable))
                if key in context:
                    values[key] = context[key]
        else:
            depth = depth_plan(query, dataset, store, values, sources, selected_groups(dataset, values), readable)
    # a swept qualifier that applies to none of the named measures (measure `applies_with`, read from the id parts of
    # the same resolved values, after the depth plan) runs on one value: the steps are built once, not per value
    not_applied = {}
    if not errors and not invalid and not waiting:
        from .measure_schema import sweeps_not_applying
        not_applied = sweeps_not_applying(library, query, values)
        for name in not_applied:
            if isinstance(values.get(name), list) and len(values[name]) > 1:
                values[name] = values[name][:1]
    later_copies, unapplied = {}, {}
    if not errors and not invalid and not waiting:
        from .measure_schema import measures_not_applying
        later_copies, unapplied = measures_not_applying(library, query, values)
    exported, unbound, notes, labels, switched_off, scopes, read = {}, {}, {}, {}, {}, {}, set()
    overrides = {"values": dotted, "used": set(), "paths": set(), "query_values": values} if dotted else None
    if overrides:
        from .measure_schema import locked_operator_params
        overrides["owned"] = locked_operator_params(library, query)
    steps = _expand(library, query, base, errors, bind_parameter, default_parameter, stack=(query.get("name"),),
                    exported=exported, unbound=unbound, overrides=overrides, notes=notes, labels=labels,
                    switched_off=switched_off, scopes=scopes, read=read, measure_checks=lowering.checks,
                    later_copies=later_copies, unapplied=unapplied)
    if overrides and overrides.get("applied"):
        # a dotted override of a length that must be whole bins (the same rule as above, `multiple_of`)
        from .measure_schema import override_multiple_errors
        errors.extend(override_multiple_errors(library, query, {k: v for k, v in values.items() if k not in invalid},
                                               overrides["applied"]))
    # Each sample's cis contacts (the depth rule's read) go to every verdict step as `sample_depths`, so a verdict row says the
    # depth ratio of the pairs in its ruler and in its step: a reading, the verdict rule does not use it (pair_contrast)
    read_depths = {k: v for plan in (depth or {}).values() for k, v in (plan.get("depths") or {}).items() if v}
    if read_depths:
        for step in steps:
            if step.get("operator") == "pair_contrast" and not (step.get("params") or {}).get("sample_depths"):
                step["params"] = dict(step.get("params") or {}, sample_depths=dict(read_depths))
    replacements, step_inputs = {}, {}
    for slot in provide:
        if slot not in query["inputs"]:
            # a step's output given instead of computed (an earlier run's object, D77): an input of that output's type
            # that replaces it, as a declared input with `replaces` does
            stands_for = exported.get(slot, [slot])
            if len(stands_for) > 1:
                # one object would stand for every step of a for_values export (one per value): name the step meant
                issue("provide." + slot, "one object for several steps", got=stands_for[:20],
                      hint="give the object for one step: provide={\"<step id or step.output>\": ...}, one entry per step.")
                continue
            refs, kind = replaced_output(library, steps, exported, slot)
            if kind is None:
                issue("provide." + slot, "unknown input",
                      hint="provide takes an input the flow declares, or a step's output as the plan lists it (step id, "
                           "step.output or an include's alias.output), which the given object then replaces.")
                continue
            # named apart from the step references it replaces (an input and a step output share one namespace at
            # execution); the receipt shows it as given:<name>
            step_inputs["given:" + slot] = {"type": kind, "given_as": slot}
            replacements.update((ref, "given:" + slot) for ref in refs)
        elif query["inputs"][slot].get("replaces"):
            source = query["inputs"][slot]["replaces"]
            replacements.update((ref, slot) for ref in exported.get(source, [source]))
    step_names = {s["id"] for s in steps}
    # A provided object may replace one named output of a step (step.output), e.g. the expected
    # table of contact_decay; the step itself is then dropped if nothing else uses it.
    for name in sorted(replacements.keys() - step_names):  # B23: sorted
        if name.rpartition(".")[0] in step_names:
            continue
        issue("inputs." + replacements[name] + ".replaces", "unknown replaced step", got=name)
    # An output whose `when` list is empty is dropped together with its switched-off steps.
    # An output taken from a for_values export becomes one output per value (name, name.1, ...).
    # Outputs a switch turned off (here or in the included template they come from) are listed for the
    # delivery's not_produced, with the switches that are off.
    outputs, not_produced = {}, {}
    kept, left_out_measures, asked_errors = asked_outputs(query, values)
    errors += asked_errors
    asked_refs = {}   # the references of every produced output (kept or not), for the left-out measures' steps
    skipped = {}      # produced outputs not kept: kept after all when they carry an asked measure's table (table_outputs)
    for k, v in query["outputs"].items():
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
    live = set()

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

    measure_flow = bool(lowering.checks)
    if replacements or kept is not None or measure_flow:
        for spec in outputs.values():
            visit(spec["from"])
        if measure_flow:
            for alias, note in notes.items():
                required = lowering.checks.get(note["include"], {})
                if not required or not any(s.startswith(alias + ".") for s in live):
                    continue
                for name, kind in required.items():
                    source = alias + "." + name
                    for i, ref in enumerate(exported.get(source, ())):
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
        steps = [s for s in steps if s["id"] in live]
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
    inputs, types, counts, unknown_ids = {}, {}, {}, set()
    input_specs = {**query["inputs"], **step_inputs}
    for slot, spec in input_specs.items():
        types[slot] = slot_kinds(spec["type"])
        counts[slot] = None
        if slot_kinds(spec["type"]) - library.types.keys():
            issue("inputs." + slot + ".type", "unknown type", got=spec["type"])
        if slot not in used:
            continue
        required.update(_refs(spec.get("select", {})))
        if no_control and slot not in emptied and "select" in spec:
            spec = dict(spec, select=_without(spec["select"], CONTROL))
        if spec.get("given_as", slot) in provide:
            ids = provide[spec.get("given_as", slot)]
            inputs[slot] = [ids] if isinstance(ids, str) else list(ids)
        elif "select" in spec and not (_refs(spec["select"]) - values.keys()) and not (_refs(spec["select"]) & invalid):
            try:
                inputs[slot] = select_with_earlier(dataset, store, spec, values, earlier)
            except (KeyError, ValueError, OSError) as exc:
                size = spec['select'].get('bin_size')
                available = dataset.options('shared_bin_sizes')
                hint = (f"set {size} to one of the registered resolutions all samples have: {available}."
                        if isinstance(size, str) and size.startswith('$') and 'resolution' in str(exc)
                        and not isinstance(exc, UnbalancedLayer) else
                        f"the dataset has no external set {exc.args[0]!r}; registered: {', '.join(dataset.external_sets) or 'none'}. "
                        "Declare unregistered files in run's external_sets (how: describe(names=[\"external_sets\"]))."
                        if isinstance(exc, KeyError) and 'external_sets' in spec['select'] else '')
                missing_set = exc.args[0] if isinstance(exc, KeyError) and 'external_sets' in spec['select'] else None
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
    needs.extend(pending[n] for n in declarations if n in required and n in pending and n not in no_control)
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

    # A reference pool with one declared matrix uses that identity directly.
    passthrough = {}
    for step in steps:
        ref = step.get("passthrough_single")
        if ref in inputs and len(inputs[ref]) == 1:
            passthrough[step['id']] = ref
    for name, ref in passthrough.items():
        inputs[name], types[name], counts[name] = inputs[ref], types[ref], 1
    steps = [step for step in steps if step['id'] not in passthrough]
    bindings = dict(inputs)
    ancestry = {slot: [store.get(oid) for oid in ids if oid not in unknown_ids]
                for slot, ids in inputs.items()}
    # Which query inputs (and so which parameters) each reference's objects come from.
    lineage = {slot: {passthrough.get(slot, slot)} for slot in inputs}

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
    from .not_produced import caller_inputs, caller_slots, optional_list
    given_sets = caller_inputs(query)   # query inputs the caller fills by naming sets: {input: its list parameters}
    config = Config()
    stores = _content_stores(config)

    @cache
    def execution(environment):
        return step_execution_identity(config, library, environment)

    skip_groups, skip_fragments = cache(lambda: selected_groups(dataset, values)), cache(lambda: fragment_measures(library))
    # A sample registered with only a .hic, read by an operator that reads coolers: one hic_to_cooler step converts every
    # such matrix first, each once (hicagent.conversion), and the consumers read the converted coolers.
    steps, hic_inputs = insert_conversions(library, steps, inputs, store, set(types) | {s["id"] for s in steps})
    for name, (ids, named_by) in hic_inputs.items():
        inputs[name], bindings[name], types[name], counts[name] = ids, ids, {"matrix"}, len(ids)
        ancestry[name], input_specs[name] = [store.get(oid) for oid in ids], input_specs.get(named_by[0], {})
        lineage[name] = set().union(*(lineage.get(ref, {ref}) for ref in named_by))
    for step in steps:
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
                issue(where + ".operator", "unknown operator", got=step["operator"])
                types[step["id"]], counts[step["id"]] = set(), None
                continue
            operator = library.operators[step["operator"]]
            if operator.methods:
                # the method decides the wiring (implementation, image, formats, outputs), so it must be known here
                chosen = replace_parameters(step.get("params") or {}, values).get("method", operator.default_method)
                if chosen not in operator.methods:
                    issue(where + ".params.method", "unknown method", got=chosen, expected=sorted(operator.methods),
                          hint=f"{step['operator']} has the methods {', '.join(sorted(operator.methods))}; "
                               "the method must be a literal or a parameter with a value at this point.")
                    types[step["id"]], counts[step["id"]] = set(), None
                    continue
                operator = operator.methods[chosen]
            spec, step["version"] = operator.spec, operator.version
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
                    **{k: step[k] for k in ("checks", "combine_checks", "reads_facts", "environment") if k in step}}
            try:
                image = bind_environment(library, step["id"], spec)
            except ValueError as exc:
                issue(where + ".environment", str(exc))
                types[step["id"]], counts[step["id"]] = set(), None
                continue
            path = Path(step["script"])
            exists = path.is_file()
            if not exists:
                issue(where + ".script", "script file not found", path=str(path))
            step["version"] = None
        step["spec"] = spec
        ref = redirect(step.get("passthrough_single"))
        if ref is not None and counts.get(ref) == 1:
            passthrough[step["id"]] = ref
            passthrough.update({step["id"] + "." + slot: ref for slot in spec["outputs"]})
            continue
        # A step whose declared skip precondition this selection does not meet, or that reads a skipped step, is
        # left out of the plan (with its outputs): it would compute nothing meaningful (skip_reason).
        listed = step["in"] if isinstance(step["in"], dict) else dict(zip(spec["inputs"], step["in"]))
        upstream = [r for b in listed.values() for r in input_refs(b)]

        def lost(ref):
            return left_out.get(ref) or left_out.get(ref.rpartition(".")[0])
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
        why = None if gone else (
            dict(needs=f"{lacking[0]} (the control condition the other conditions are compared with)", has="none given",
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
            # usual handling; not_produced.caller_slots is the rule)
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
                                       item=_item_name(step, notes, delivered_measures, skip_fragments()))
            types[step["id"]], counts[step["id"]] = set(), 0
            for slot in spec["outputs"]:
                types[step["id"] + "." + slot], counts[step["id"] + "." + slot] = set(), 0
            continue
        step["execution"] = execution(spec.get("environment"))
        if "operator" not in step and exists:
            from .confirmed_sources import ConfirmedSourceError, script_versions
            try:
                entry, closure_version = script_versions(path, asset_root=library.root)
            except ConfirmedSourceError as exc:
                issue(where + ".script", str(exc), path=str(path))
            else:
                step["script_source_version"] = entry
                step["script_closure_version"] = closure_version
                step["version"] = operator_version(spec, [closure_version], image)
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
            if pairs and not each:
                issue(where + ".in." + slot, "match requires for_each")
            for ref in refs:
                if ref not in types:
                    issue(where + ".in." + slot, "unknown or forward input reference", got=ref)
                elif slot in spec["inputs"]:
                    expected = _slot(spec["inputs"][slot])
                    if types[ref] and not types[ref] <= slot_kinds(expected["type"]):
                        issue(where + ".in." + slot, "input types do not match", got=sorted(types[ref]), expected=expected["type"])
            if slot in spec["inputs"] and "operator" in step and "matrix" in slot_kinds(_slot(spec["inputs"][slot])["type"]):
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
                    issue(where + ".in." + slot, "matrix format the operator does not read", operator=step["operator"], format=fmt,
                          samples=samples,
                          hint=f"{step['operator']} (step {step['id']}) reads {', '.join(allowed)} matrices; "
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
        for name, declaration in spec.get("params", {}).items():
            if name not in actual and "default" in declaration:
                actual[name] = declaration["default"]
            elif name not in actual:
                issue(where + ".params." + name, "missing operator parameter")
            if name in actual and not (_refs(raw_params.get(name)) - values.keys()) and not (_refs(raw_params.get(name)) & invalid):
                actual[name] = normalize(actual[name], declaration["type"], where + ".params." + name)
        # A check the call accepts can name the step parameters that accepting it sets (check.yaml
        # if_accepted_params): pc1_orientation keeps E1 where it is not the GC axis, which the step otherwise
        # withholds (B5, 11-20). Only on the steps that place the check, and only where the step does not set the
        # parameter itself; the value is in the step's params, so the reuse key tells the two apart.
        for placed in spec.get("checks", []):
            manifest = getattr((getattr(library, "checks", None) or {}).get(placed["check"]), "manifest", None) or {}
            if placed["check"] in accept:
                for name, value in (manifest.get("if_accepted_params") or {}).items():
                    if name in spec.get("params", {}) and name not in raw_params:
                        actual[name] = value
        step["params"] = actual
        ancestors = {obj["object_id"]: obj
                     for binding in incoming.values() for ref in input_refs(binding)
                     for obj in ancestry.get(ref, [])}
        ancestry[step["id"]] = list(ancestors.values())
        for slot in spec["outputs"]:
            ancestry[step["id"] + "." + slot] = list(ancestors.values())
        for what, hint in weight_refusals(spec, actual, [o for o in ancestors.values() if o.get("type") == "matrix"]):
            issue(where + ".params.weight", what, got=actual.get("weight"), hint=hint)
        # One assembly check covers direct queries and every expanded include,
        # including steps whose upstream matrices will only exist at runtime.
        # Chromosome names are spelled as the input matrices spell them (else as the dataset's matrices do): chr9
        # and 9, chrM and MT name one chromosome when the lengths agree (chromnames). A request's chroms and an
        # assembly default are renamed to that spelling here, so either spelling compiles and gives one reuse key.
        axis = next((dict(a) for obj in ancestors.values()
                     if (a := obj.get("facts", {}).get("reference", {}).get("value", {}).get("chroms"))), None)
        spelling = axis or matrix_chroms(dataset)
        assembly_sizes = (library.references.get(assembly, {}).get("chromsizes_lengths") or {}) if assembly else {}
        for name in ("chroms", "exclude_chroms"):
            if spelling and isinstance(actual.get(name), list):
                # A name the request writes as the assembly does takes the assembly's length (chrM / MT need it).
                actual[name] = chromnames.spell([str(c) for c in actual[name]], spelling, assembly_sizes)
        # A region or locus parameter names one chromosome: renamed to the same spelling and checked below as chroms
        # is, so a name the matrices lack stops here, not after the steps before the plot.
        places, spans = {}, {}
        for name, declaration in spec.get("params", {}).items():
            kind = declaration.get("type")
            parts = region_parts(actual.get(name), kind) if isinstance(kind, str) and kind in REGION_FORMS else None
            if parts:
                text = actual[name].strip()
                chrom = chromnames.spell([parts[0]], spelling, assembly_sizes)[0] if spelling else parts[0]
                actual[name] = chrom + text[len(parts[0]):]
                places[name] = chrom
                if parts[1] is not None:
                    spans[name] = parts[1:]
        shown = chromnames.show(spelling or [], 40)
        if assembly in library.references:
            reference = library.references[assembly]
            sizes = reference.get("chromsizes_lengths") or {c: None for c in reference["chroms"]}
            for name in ("chroms", "exclude_chroms", *places):
                chroms = [places[name]] if name in places else actual.get(name, [])
                if isinstance(chroms, list):
                    known = chromnames.rename(chroms, sizes, axis)
                    if unknown := sorted(c for c in set(chroms) if c not in sizes and c not in known):
                        issue(where + ".params." + name, "chromosomes absent from assembly", got=unknown, assembly=assembly,
                              matrix_chroms=list(spelling or []),
                              hint=f"{assembly} names its chromosomes {chromnames.show(sizes, 40)} and has no "
                                   f"{', '.join(unknown)}; the input matrices have {shown}. Set {where}.params.{name} "
                                   "to names of the matrices (chr9 / 9, chrM / MT are one chromosome when the lengths "
                                   "agree).")
            bin_sizes = set()
            for obj in ancestors.values():
                facts = obj.get("facts", {})
                axis = dict(facts.get("reference", {}).get("value", {}).get("chroms", []))
                for name in ("chroms", *places):
                    chroms = [places[name]] if name in places else actual.get("chroms", [])
                    if axis and isinstance(chroms, list) and (absent := sorted(set(chroms) - axis.keys())):
                        issue(where + ".params." + name, "chromosomes absent from input matrix", missing=absent,
                              object_id=obj["object_id"], matrix_chroms=list(axis),
                              hint=f"the input matrix has no {', '.join(absent)}; its chromosomes are "
                                   f"{chromnames.show(axis, 40)}. Set {where}.params.{name} to some of them (chr9 / 9, "
                                   "chrM / MT are one chromosome).")
                # A region or locus past the chromosome's end: the plot or profile would silently cover less than
                # was asked, or nothing (a start past the end).
                for name, (start, end) in spans.items():
                    length = axis.get(places[name])
                    if length and end > length and not any(e["where"] == where + ".params." + name for e in errors):
                        fix = (f"{places[name]}:{start:,}-{length:,}" if start < length
                               else f"a start below {length:,}")
                        issue(where + ".params." + name, "region beyond chromosome end", got=actual[name],
                              chrom=places[name], chrom_length=length,
                              hint=f"{places[name]} is {length:,} bp long in the input matrix, and {where}.params.{name} "
                                   f"ends at {end:,}. Set the end to at most {length:,} ({fix}), or name the "
                                   f"chromosome alone ({places[name]}) for all of it.")
                bin_sizes.add(facts.get("binning", {}).get("value", {}).get("bin_size"))
            for missing in _missing_references(spec, actual, reference, sorted(bin_sizes - {None})):
                track = missing["track"]
                what = ("assembly has no registered GC at resolution" if track == "gc"
                        else "view=arms requires an assembly arm table" if track == "arms"
                        else "assembly has no registered reference track")
                issue(where + ".references." + track, what, assembly=assembly, **missing)
        lineage[step["id"]] = set().union(*(lineage.get(ref, set()) for binding in incoming.values()
                                            for ref in input_refs(binding)))
        types[step["id"]] = {_slot(v)["type"] for v in spec["outputs"].values()}
        counts[step["id"]] = jobs * len(spec["outputs"]) if jobs is not None else None
        for slot, output in spec["outputs"].items():
            ref = step["id"] + "." + slot
            types[ref], counts[ref] = {_slot(output)["type"]}, jobs
            lineage[ref] = lineage[step["id"]]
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
        known = all(ref in bindings for binding in incoming.values() for ref in input_refs(binding))
        for check in step["checks_before"]:
            checked_in = {slot: incoming[slot] for slot in check["on"]}
            if all(ref in bindings for binding in checked_in.values() for ref in input_refs(binding)):
                depends_each = any(matched(binding) or (each in input_refs(binding) and not whole(binding))
                                   for binding in checked_in.values())
                for object_id in bindings.get(each, []) if depends_each else [None]:
                    try:
                        selected = bind_inputs({**step, "in": checked_in}, bindings, store, object_id)
                    except (KeyError, ValueError) as exc:
                        issue(where + ".in", str(exc))
                        continue
                    key = sha256_json({"check": check["check"], "objects": {s: sorted(ids) for s, ids in selected.items()}})
                    if key in seen_checks:
                        continue
                    seen_checks.add(key)
                    try:
                        from .checks import run_check
                        result = dict(run_check(library, check["check"], selected, check["params"], store))
                    except Exception as exc:
                        result = {"check": check["check"], "result": "unchecked", "line": (str(exc).splitlines() or [type(exc).__name__])[0][:200],
                                  "verdicts": [], "hint": ""}
                    if result.get("hint"):
                        result["hint"] = result["hint"].format_map(check["hint_bindings"])
                    result.update(key=key, accepted=result["result"] == "mismatch" and check["check"] in accept)
                    checks.append(result)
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
            key = reuse_key(library, store, step, group)
            hit = store.reuse(key)
            if hit:
                hits += 1
                predicted.extend(hit["objects"])
            elif _kept_elsewhere(stores, store, step, group, key):
                restorable += 1
        reused += hits
        restored += restorable
        step["reuse"] = {"status": "runtime" if not known else "reuse" if hits and hits == len(objects) else "compute",
                         "reused": hits, "total": jobs,
                         # jobs another workspace's conversion or step store holds: the run copies them (B1, 11-20)
                         **({"restored": restorable} if restorable else {})}
        if known and hits == len(objects):
            bindings[step["id"]] = predicted
            for index, slot in enumerate(spec["outputs"]):
                bindings[step["id"] + "." + slot] = predicted[index::len(spec["outputs"])]
    steps = [step for step in steps if step["id"] not in passthrough and step["id"] not in left_out]
    # what the skipped steps leave unavailable: one row per skipped step (its reason and fix), the items reading it
    skips, gates = [], {}
    for item in query.get("delivers") or []:
        for gate in str(item.get("when") or "").split(","):
            if gate.strip() and not gate.strip().startswith("not "):
                gates.setdefault(item.get("measure"), []).append(gate.strip().rpartition(".")[2])
    skipped_outputs, skip_hits, lost_outputs = {}, {}, {}
    for name in list(outputs):
        ref = outputs[name]["from"]
        hit = left_out.get(ref) or left_out.get(ref.rpartition(".")[0])
        if hit:
            skipped_outputs[name] = f"skipped: {hit['item']} needs {hit['needs']}, has {hit['has']}"
            skip_hits[name.partition(".")[0]] = hit
            lost_outputs.setdefault(hit["root"], []).append(name.partition(".")[0])
            del outputs[name]
    kept_outputs = {name.partition(".")[0] for name in outputs}
    merged = {}
    for root in dict.fromkeys(row["root"] for row in left_out.values()):
        head = left_out[root]
        items = list(dict.fromkeys(r["item"] for r in left_out.values() if r["root"] == root))
        key = (head["item"], head["needs"], head["has"], head["fix"], tuple(items))
        if key in merged:
            merged[key]["steps"].append(root)
            merged[key]["lost"].extend(o for o in lost_outputs.get(root, []) if o not in merged[key]["lost"])
            continue
        switches = list(dict.fromkeys(g for n in items for g in gates.get(n, [])))
        merged[key] = dict(steps=[root], operator=head["operator"], item=head["item"], needs=head["needs"],
                           has=head["has"], fix=head["fix"], switches=switches, items=items,
                           lost=list(dict.fromkeys(lost_outputs.get(root, []))))
        skips.append(merged[key])
    for row in skips:
        row["unavailable"] = unavailable_names(row, query.get("measure_outputs") or {}, kept_outputs)
        del row["lost"]
    # the label check and the batch check a rule added run beside a measure the call names: when none of those is
    # computed (each skipped or switched off, the plan stops at them), the checks are not computed on their own either
    added = [*((labelled or {}).get("added") or []), *batched]
    if added and kept is not None:
        table = query.get("measure_outputs") or {}
        named_out = {o for m in values.get(ASKED) or [] if m not in added for o in table.get(m, [])}
        if not any(k.partition(".")[0] in named_out for k in outputs):
            gone = {o for m in added for o in table.get(m, [])} - named_out
            for k in [k for k in outputs if k.partition(".")[0] in gone]:
                del outputs[k]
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
                               read | {"$" + r for r in required | _refs(query.get("requires", []))})
    how = {"samples": {slot: [store.get(i).get("facts", {}).get("sample", {}).get("value") for i in ids]
                       for slot, ids in inputs.items() if all(i in known_ids for i in ids)},
           "params": [{"name": n, "value": v, "from": sources[n], **({"unused": True} if n in unused else {}),
                       **({"given_as": given_as[n]} if n in given_as and sources[n] == "caller" else {})}
                      for n, v in values.items()],
           "steps": {"total": total, "reused": reused, "skipped_by_provided": skipped,
                     **({"restored_from_store": restored} if restored else {}),
                     **({"left_out_by_measures": by_measures} if kept is not None else {})}}
    from .label_rule import label_advice
    named = [m for m in asked_measures(query, values) if m not in
             {entry["measure"] for entry in query.get("auto_measures") or []}]
    extras = [
        {"what": f"{p['family'] or 'family'} same-depth draws", "why": p["why"],
         "switch": param, "value": SEEDS, "recommended": bool(p.get("hint"))}
        for param, p in (depth or {}).items() if not p["seeds"] and any(m["asked"] for m in p["measures"].values())
    ]
    label_why, label_hint = label_advice(labelled, steps, named)
    if label_why:
        extras.append({"what": "sample label check (including same-depth SCC)", "why": label_why,
                       "switch": LABEL_CHECK, "value": ["enabled"], "recommended": bool(label_hint)})
    from .extra_advice import side_products
    extras.extend(side_products(named, values, sources))
    if extras:
        how["not_run"] = extras
        how["hints"] = [{k: v for k, v in row.items() if k != "recommended"}
                        for row in extras if row["recommended"]]
    from .measure_schema import annotate_params, recipe_rows
    annotate_params(library, query, how["params"], declarations,
                    lambda n: (default_parameter(n, declarations[n], dict(values), report=False) or (None,))[0])
    for row in how["params"]:
        if row["name"] in parameter_basis:
            row["basis"] = parameter_basis[row["name"]]
        if row["name"] in not_applied:
            row.update(applies=False, reason=not_applied[row["name"]])
    if not errors:
        how["measure_recipes"] = recipe_rows(library, query, values, (profile or {}).get("name"))
    if sides:
        how["sides"] = sides
    # a value the template's lab standard (`standard_defaults`) gave a parameter the call and the dataset left open: said with its source
    standard_defaults = [{"param": n, "value": values.get(n), **{k: spec.get(k) for k in ("name", "rule", "source")}}
                         for n, spec in (query.get("standard_defaults") or {}).items()
                         if n in values and sources.get(n) == "data"]
    if standard_defaults:
        how["standard_defaults"] = [{**r, "source": " ".join(str(r["source"] or "").split())} for r in standard_defaults]
    # an imported set whose coordinates may not be the matrices' (assembly not declared or another, ends past a
    # chromosome end): said on the run's first screen (the set's cards read how.coordinates), not refused; agrees:
    # not declared and read as the matrices' assembly from the coordinates (a fact, not something to check)
    from .importing import coordinate_notes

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
    from . import chrom_scope
    if chrom_scope.chroms_params(values):
        sets = []
        for slot, i, identity in imported():
            if not identity["content"].get("external"):
                path = store.resolve(i).path
                if path.suffix == ".parquet" and path.exists():
                    sets.append({"input": slot, "set": identity["provenance"]["external_set"], "type": identity["type"],
                                 "counts": chrom_scope.rows_by_chrom(path)})
        if left := chrom_scope.records(values, sets, matrix_chroms(dataset)):
            how["chroms_excluded"] = left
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
    from .literal_hint import literal_warnings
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
                                  said_off | {r["item"] for r in unmet if stops(r)}))
    errors[:] = caller_errors(errors, steps, declarations, supplied, list(groups) or dataset.options("condition"))
    preconditions = precondition_rows(library, dataset, steps, values, notes, delivered_measures) if not errors else []
    said = {r["item"] for r in short}
    preconditions = [r for r in preconditions if r["item"] not in said]
    skips = [s for s in skips if not set(s["items"]) <= said]
    one = selected_samples(dataset, values) if not errors else []
    if len(one) == 1:
        # One sample: nothing is compared between samples. One line says it (single_sample below) instead of a
        # replicate row per comparison step and a skip row per pair step.
        pairs = [s for s in skips if str(s["needs"]).startswith("at least 2 samples")]
        single = dict(sample=one[0], left_out=sum(len(s["steps"]) for s in pairs),
                      no_replicates=sorted({r["item"] for r in preconditions}))
        skips = [s for s in skips if s not in pairs]
        preconditions = []
    else:
        single = None
    replicate_notes = replicate_origin_rows(library, dataset, steps, values) if not errors else []
    pairing = pairing_notes(dataset, steps, values, sources) if not errors else []
    # a delivered quantity's note that names a verb this plan does not run (it describes another branch)
    from .delivers import held, method_claims
    text_warnings = [dict(quantity=item['quantity'], phrase=phrase, verbs=verbs, hint=(
        f"note of {item['quantity']!r} names {phrase!r} ({', '.join(verbs)}), which this plan does not run: "
        "the note describes another branch of the template; read the table, not the note"))
        for item in (query.get('delivers') or []) if held(item, values, scopes)
        for _, phrase, verbs in method_claims(library, [item.get('note', '')], {s.get('operator') for s in steps})
    ] if not errors else []
    if not errors:
        _reuse_inputs(steps)
    from .not_produced import empty_input_steps, will_not_produce
    empty = empty_input_steps(steps, query, inputs) if not errors else {}
    return {"query": query, "params": values, "param_sources": sources, "inputs": inputs, "steps": steps,
            "preconditions": preconditions, "replicate_notes": replicate_notes, "pairing_notes": pairing,
            "text_warnings": text_warnings,
            # declared needs of the delivered quantities not met (unmet_needs) and switches a one-sample selection
            # turned off (single_sample_switches); both said on the plan page and the reply
            "unmet_needs": [r for r in unmet if not errors or not stops(r)], "switched_single": switched_single,
            "single_sample": single,
            "outputs": outputs, "errors": errors, "needs": needs, "checks": checks, "how": how,
            "includes": notes, "labels": labels, "switch_scopes": scopes,
            **({"measure_ports": {name: {**port, "refs": [ref for ref in exported.get(port["from"], [port["from"]])
                                                        if ref in types]}
                                 for name, port in lowering.ports.items()}} if lowering.ports else {}),
            "reuse_warnings": reuse_warnings, "unused_params": unused,
            "literal_warnings": literal_warnings(dataset, values, steps),
            "unavailable_components": unavailable_components, "not_produced": not_produced,
            "skipped": skips, "skipped_outputs": skipped_outputs, "left_out_measures": left_out_measures,
            # the steps that get no input file of the caller's, and the results this call will not produce (explain)
            "empty_inputs": empty,
            "will_not_produce": will_not_produce(query, steps, outputs, not_produced, skipped_outputs, skip_hits,
                                                 asked_refs, empty, left_out_measures,
                                                 {m: e.get("title", m) for m, e in measure_names.items()})
                                if not errors else [],
            # every step left out, by step id and by operator (a delivered table's folder): its reason
            "skipped_steps": {k: f"skipped: {row['item']} needs {row['needs']}, has {row['has']}"
                              for row in left_out.values() for k in (row["step"], row.get("operator")) if k},
            "depth_plan": depth, "depth_reads": measure_reads(query, values, outputs, depth, measure_names),
            "label_plan": labelled,
            # the label check the rule turned off (no replicates) has its own line; it is not a switch to turn on
            "off_measures": [o for o in off_measures(query, values)
                             if not (labelled and not labelled["on"] and o["measure"] in LABEL_MEASURES
                                     and any(g["parameter"] == LABEL_CHECK for g in o["switches"]))],
            "used_registered": used_registered(query, values, sources, dataset),
            # the quantity a caller reads for each step (a failed step's error names it, not the step id)
            "items": {step["id"]: _item_name(step, notes, delivered_measures, skip_fragments()) for step in steps}}
