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
from . import memory as job_memory
from . import contract
from .contract import matrix_format, sample_resolutions
from . import readers as matrix_readers
from .readers import MATRIX_FORMATS
from .dataset import UnbalancedLayer, registered_files, unreadable
from .conversion import CONVERTED, OPERATOR as HIC_CONVERTER, rebalance_targets, swaps as converted_swaps, weight_refusals
from .delivers import _tokens as delivery_switches
from .delivers import expand as expand_delivers
from .delivers import sources as delivery_sources
from .execution_identity import step_execution_identity
from .library.load import bind_environment, compose_version, operator_code, operator_of
from .planner.compose.lower import lower_measure_plan
from .runners import check_runner_paths
from .schema import sha256_json
from .schema.file_facts import FileRecordError, file_record
from .value_expansion import expand_values, parameter_refs as _refs, replace_parameters, slot_kinds
from .planner.state import Plan
from .planner.normalise import normalise
from .planner.bind import (DefaultRefused, _format_choices, bind,  # noqa: F401 (re-exported)
                           parameter_default)
from .planner.expand import _expand, expand_fragments, bind_provided  # noqa: F401 (_expand: other modules import it from here)
from .planner.prune import prune_depth, prune_outputs
from .planner.inputs import batch_check, check_inputs, pool_inputs, resolve_inputs
from .planner.steps import convert, prepare, run as run_steps, skipped_readers
from .planner.report import report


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
        if track in reference_gc.METHODS:
            for size in sizes:
                if not references.get("fasta") and not reference_gc.registered(references, size, track):
                    # an operator that can do without the table names the way in its declaration (hint)
                    missing.append(dict(track=track, bin_size=size, **({"hint": declaration["hint"]} if "hint" in declaration else {})))
        elif not references.get(track):
            missing.append(dict(track=track))
    return [dict(row) for row in {tuple(row.items()): row for row in missing}.values()]


def _slot(spec):
    return {"type": spec} if isinstance(spec, str) else spec


def _grid_fact_gaps(facts, slot, kind, references):
    reference = facts.get("reference") or {}
    assembly = reference.get("assembly") or facts.get("assembly")
    registered = references.get(assembly, {})
    missing = []
    if not assembly:
        missing.append("reference")
    if slot != "intervals" and kind != "registered" and not (facts.get("binning") or {}).get("bin_size"):
        missing.append("binning")
    if not (reference.get("chroms") or facts.get("chrom_lengths") or registered.get("chroms")
            or registered.get("chromsizes_lengths") or registered.get("chromsizes")):
        missing.append("chromosomes")
    if slot == "tracks" and not facts.get("sample"):
        missing.append("sample")
    return missing


def _script_output_facts(step, incoming, known):
    """Facts a script promises explicitly or can inherit from its known inputs."""
    upstream = [facts for binding in incoming.values() for ref in input_refs(binding)
                for _, facts in known.get(ref, ())]
    source = upstream[0] if upstream else {}
    each = step.get("for_each")
    parents = [facts for _, facts in known.get(each, ())] if each else [source] if len(upstream) == 1 else [{}]
    rows = {}
    for output, decl in step["spec"]["outputs"].items():
        identity = decl.get("identity") or {}
        ref = f'{step["id"]}.{output}'
        rows[ref] = [(ref, {
            **{k: parent[k] for k in ("sample", "condition", "replicate") if k in parent},
            **{k: (parent or source)[k] for k in ("reference", "binning")
               if identity.get(k) == "inherit" and k in (parent or source)},
            **{k: v for k, v in identity.items() if v != "inherit"},
        }) for parent in parents or [{}]]
    return rows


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
            match = binding["match"]
            if isinstance(match, dict):
                value = match.get("external_set")
                fact = "external_set"
                ids = [oid for oid in ids if store.get(oid).get("provenance", {}).get(fact) == value]
            else:
                fact = match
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
    adapter = " or ".join(a for a, (t, _) in ADAPTERS.items() if t == kind) or None
    return (f"the dataset registers no {kind} external set. Declare the file with run(external_sets={{set name: declaration}}, query=…), then put the set name in {params}; "
            f"declaration format: {{path: file path, type: {kind}, adapter: {adapter}, declare: {{assembly: as the file's source states it, optional (left out, the import checks it), "
            "coordinate_system: as in the original file, condition: original condition, cell: cell type, source: data source, role: use in this run}}; "
            "details in describe(names=[\"external_sets\"]).")


def _missing_external_hint(dataset, store, slot, spec, missing):
    """Give copyable bindings for workspace objects that can fill the refused slot."""
    named = ', '.join(dataset.external_sets) or 'none'
    matches = [(oid, obj) for oid, obj in store.objects()
               if obj.get('type') in slot_kinds(spec['type']) and obj.get('provenance', {}).get('external_set')]
    matches.sort(key=lambda pair: pair[1]['provenance']['external_set'] != missing)
    shown = ', '.join(f"{obj['provenance']['external_set']}: {oid}" for oid, obj in matches[:8])
    hint = (f"The dataset has no external set {missing!r}. Registered set names: {named}. "
            'Declare the files in external_sets in the same call (see describe(names=["external_sets"])), '
            f'or reuse the registered object IDs from an earlier run with provide={{{slot!r}: ["<object ID>"]}}. Include all intended objects for this input.')
    if shown:
        hint += f' Matching registered object IDs in this workspace: {shown}'
        hint += f' (+{len(matches) - 8} more).' if len(matches) > 8 else '.'
    return hint


def _table_parameter_slots(operator, method):
    if operator == 'gene_compartment_class':
        return (('genes', 'value_column', False), ('compartments', 'interval_class_column', True))
    if operator == 'bin_signal':
        return (('intervals', 'interval_class_column', True),)
    if operator == 'count_table_to_gene_table' and method == 'precomputed_values':
        return (('counts', 'value_column', False),)
    if operator == 'class_comparison':
        return (('table', 'value_column', False), ('table', 'class_column', False))
    return ()


def route_derived_matrix_methods(library, steps, inputs, declarations, sources):
    """Resolve a format-based default for steps whose matrix inputs are made by this plan.

    Direct selections keep the shared recipe, including the declared mixed-format policy.
    Output format comes from the producing slot, never from its registered ancestors.
    """
    from .planner import rules
    formats = {}
    for step in steps:
        operator = library.operators.get(step.get("operator"))
        if operator is None:
            continue
        params = step["params"]
        spec = operator.for_params(params).spec
        incoming = step["in"]
        if not isinstance(incoming, dict):
            incoming = dict(zip(spec["inputs"], incoming))
        ref = (step.get("param_refs", {}).get("method") or "").removeprefix("$")
        origin = declarations.get(ref, {}).get("default_from") or ""
        if sources.get(ref) == "data" and origin.startswith("dataset.matrix_format_choice:"):
            bound = [r for slot, binding in incoming.items()
                     if "matrix" in slot_kinds(_slot(spec["inputs"].get(slot, {})).get("type", ""))
                     for r in input_refs(binding) if r not in inputs or inputs[r]]
            kinds = {formats.get(r) for r in bound}
            choices = _format_choices(origin)
            choices["cooler"] = choices.get("mcool")
            if method := rules.apply("derived_matrix_method", {}, library, kinds=kinds, choices=choices,
                                     method=params.get("method"))["value"]:
                params["method"] = method
                spec = operator.for_params(params).spec
        for slot, output in spec["outputs"].items():
            if kind := _slot(output).get("matrix_format"):
                formats[f"{step['id']}.{slot}"] = kind
                if len(spec["outputs"]) == 1:
                    formats[step["id"]] = kind
    return formats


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


def pooled_maps(dataset, store, ids):
    """(the maps a reference pool merges, {merged map: [the maps it stands for]}). A registered merged map
    (map_kind: merged) already holds the reads of the maps it was merged from; pooling it with them counts those reads
    twice. So the pool takes the merged map in place of its sources: the samples its merged_from names, or, when the
    registry does not say, the other maps of its condition in the selection that are not merged maps themselves. The
    merged map is the condition's map the data's producers pooled (Nakato 2023 called its fixed reference on the merged
    control, as the registered TAD sets on it record), and the DRF standard takes the same map as its reference
    (standard_from_grouping). A caller who wants the replicates pooled instead leaves the merged map out
    (exclude_samples). Without a merged map, or when it stands for none of the others, nothing changes."""
    # the contract's lineage: the six fields for every format (an object carries map_kind and merged_from as facts on
    # the .hic path only, so the registry's record completes it)
    ones = {i: contract.of(store, i, dataset) for i in ids}
    condition = lambda i: (dataset.samples.get(ones[i].sample) or {}).get("condition")
    merged = [i for i in ids if ones[i].is_merged()]
    left, apart = set(), {}
    for m in merged:
        sources = ones[m].merged_from()
        for i in ids:
            if i in merged or i in left:
                continue
            if (ones[i].sample in sources) if sources else (condition(i) == condition(m)):
                left.add(i)
                apart.setdefault(ones[m].sample, []).append(ones[i].sample)
    return [i for i in ids if i not in left], apart


def pool_lines(rows):
    """The plan-page lines for how.pools: which maps a reference pool merges and which it leaves to a merged map."""
    lines = []
    for row in rows or []:
        for merged, sources in row["merged_maps"].items():
            lines.append(f"Reference pool ({row['input']}): {', '.join(row['pooled'])}. The registered merged map "
                         f"{merged} stands for the maps it was merged from ({', '.join(sources)}), which are not pooled "
                         f"again (that would count the same reads twice). To pool those maps instead, give "
                         f"exclude_samples=[\"{merged}\"] (that leaves it out of the whole analysis).")
    return lines


MAP_UNITS = ("merged", "replicates")


def map_units(dataset, store, slot, select, values, ids, named=None):
    """(the maps an input measures, how.map_units row or None). A selection for one measurement never holds both a
    registered merged map (map_kind: merged) and the maps it was merged from (merged_from, else the other single maps of
    its condition in the selection, as pooled_maps finds them): holding both counts the same reads twice. The input
    declares which one its measure needs with `maps` in its select: `merged` (one map per condition or factor: the
    merged map is taken in place of its sources) or `replicates` (replicate statistics: the sources are taken, the merged
    map is left out), or a mapping {by: $param, <value>: merged | replicates} when a parameter of the measure decides
    (classification_mode: paper -> merged, replicate_vote -> replicates). A caller who names the samples (samples,
    groups, confirmed_groups: `named`, from the parameters' sources; without it, any of them given) is honoured as
    given, and so is an input that declares nothing; the row says the selection holds both, for the plan page (fix
    lead 2026-11-21, coverage wave Q07 and Q04)."""
    _, apart = pooled_maps(dataset, store, ids)
    if not apart:
        return ids, None
    unit = replace_parameters(select.get("maps"), values)
    if isinstance(unit, dict):
        unit = unit.get(str(unit.get("by")))
    if unit is not None and unit not in MAP_UNITS:
        raise ValueError(f"maps must be one of {', '.join(MAP_UNITS)} (or a mapping by a parameter to them); got {unit!r}")
    explicit = named if named is not None else (
        "samples" in select or bool(values.get("confirmed_groups") or values.get("groups")))
    sample = lambda i: (store.get(i).get("facts", {}).get("sample") or {}).get("value")
    sources = {s for names in apart.values() for s in names}
    row = {"input": slot, "unit": None if explicit else unit, "merged_maps": apart, **({"named": True} if explicit else {})}
    if explicit or unit is None:
        return ids, row
    drop = sources if unit == "merged" else set(apart)
    return [i for i in ids if sample(i) not in drop], dict(row, left_out=sorted(drop))


def unit_lines(rows):
    """The plan-page lines for how.map_units: which maps an input measures when a merged map and its sources are both
    registered; inputs with the same choice share one line."""
    said = {}
    for row in rows or []:
        for merged, sources in row["merged_maps"].items():
            said.setdefault((row.get("unit"), bool(row.get("named")), merged, tuple(sources)), []).append(row["input"])
    lines = []
    for (unit, named, merged, sources), slots in said.items():
        where, maps = ", ".join(slots), ", ".join(sources)
        if unit == "merged":
            lines.append(f"Maps measured ({where}): the registered merged map {merged} in place of the maps it was merged "
                         f"from ({maps}): this measure reads one map per condition, and holding both would count the same "
                         f"reads twice.")
        elif unit == "replicates":
            lines.append(f"Maps measured ({where}): the replicates {maps}, without their registered merged map {merged}: "
                         f"this measure reads replicate statistics, and holding both would count the same reads twice.")
        else:
            lines.append(f"Maps measured ({where}) hold the registered merged map {merged} together with the maps it was "
                         f"merged from ({maps}), as {'the call named them' if named else 'the template selects them'}; a "
                         f"measure that pools or compares them counts the same reads twice. To keep one side, give "
                         f"exclude_samples.")
    return lines


def _unused_name(name, taken):
    out, n = name, 1
    while out in taken:
        n += 1
        out = f"{name}{n}"
    return out


def _key_params(library, step):
    """A step's parameters as its reuse key takes them. The parameter `method` of an operator with methods is left
    out at its default, so an operator that gains methods keeps the keys of its default path (its version already
    names the method); another method is in the key."""
    operator = library.operators.get(step.get("operator"))
    if operator is not None and operator.methods and step["params"].get("method") == operator.default_method:
        return {k: v for k, v in step["params"].items() if k != "method"}
    return step["params"]


def _job_spelled(library, store, step, inputs):
    """The step with its params as this job's inputs spell the chromosomes (executor.job_params): the job computes with
    those names, so its key holds them too. A step's chroms follow the spelling of the plan's first matrix, which
    changes with the selection when the maps spell chr1 and 1 differently (Q07: a pool of Control_merged alone spelled
    the step's chroms 1..22, and the 26 insulation jobs on chr-spelled maps, the same computations, missed reuse)."""
    if "spec" not in step:
        return step
    from .executor import job_params
    params = job_params(library, store, step, inputs)
    return step if params is step["params"] else dict(step, params=params)


def short_digest(value):
    """Twelve hex digits of the content hash of a value (what a `key_parts` entry holds); a digest string is cut as it is."""
    text = value if isinstance(value, str) and value.startswith("sha256:") else sha256_json(value)
    return text.removeprefix("sha256:")[:12]


def reuse_key(library, store, step, inputs):
    """The key alone (`reuse_key_parts` returns it with the digests of its components)."""
    return reuse_key_parts(library, store, step, inputs)[0]


def reuse_key_parts(library, store, step, inputs):
    """The executor can use this same key once its input objects are registered. A fact a step lists in `reads_facts` is hashed by
    content; `external_set` and `quality` are not facts of the object but what the executor hands the step (the name the object
    was declared under; what the step's quality requirements say of its units, hicagent.quality.object_record)."""
    from .quality import object_record as quality_record
    content, assemblies, axes = {}, set(), set()
    file_records = step.get("input_file_records", {})
    for slot, ids in inputs.items():
        content[slot] = []
        for object_id in ids:
            identity = store.get(object_id)
            facts = identity.get("facts", {})
            records = file_records.get(object_id, {})
            reference = facts.get("reference", {}).get("value", {})
            if reference.get("assembly"):
                assemblies.add(reference["assembly"])
                axes.add((reference["assembly"], facts.get("binning", {}).get("value", {}).get("bin_size")))
            entry = {"hash": identity["content"]["hash"],
                     "internal": store.resolve(object_id).internal,
                     "facts": {name: (identity.get("provenance", {}).get("external_set") if name == "external_set"
                                      else quality_record(library, store, object_id, step["params"].get("requirements") or [])
                                      if name == "quality"
                                      else _by_content(records.get(name, facts.get(name, {}).get("value"))))
                               for name in step["spec"].get("reads_facts", {}).get(slot, [])}}
            files = identity["content"].get("files", [])
            if len(files) > 1:
                # The outputs of one multi-output step share one bundle, so one content hash; the object is the
                # bundle's primary file. Without it two such outputs (e.g. retained and new boundaries) give the
                # same key and a step run on the second reuses its run on the first. Single-file keys are unchanged.
                entry["primary"] = files[0]["path"]
            content[slot].append(entry)
    key = {"operator": step.get("operator", "script"), "code": step["code"], "runtime": step["runtime"],
           "execution": step["execution"] if "execution" in step else
           step_execution_identity(Config(), library, step["spec"].get("environment"),
                                   cuda=step["spec"].get("execution", {}).get("cuda", False)),
           "inputs": content, "params": _key_params(library, _job_spelled(library, store, step, inputs)),
           "references": {a: sha256_json(library.references[a]["content"]) for a in sorted(assemblies)
                          if a in library.references}}
    for track, assembly, size in reference_gc.requested(step["spec"], step["params"], library.references, axes):
        identities = key.setdefault(f"computed_{track}", {}).setdefault(assembly, [])
        identities.append(reference_gc.track_identity(library.references[assembly], size, track))
    if files := step.get("reference_files", {}):
        key["reference_files"] = {assembly: [r["sha256"] for r in files[assembly]]
                                  for assembly in sorted(assemblies & files.keys())}
    if "operator" not in step:
        # A script's output identity (e.g. reference: inherit) is declared in the query, not the file.
        key["outputs"] = step["spec"].get("outputs")
        if len(step["spec"].get("outputs", {})) > 1:
            # Multi-output scripts preserve the reserved result/ delivery tree.
            # Recompute old flattened bundles while retaining scientific inputs.
            key["script_bundle_layout"] = 2
    # one short digest per component: a diff of two keys names the component that moved (the plan step and the receipt row
    # of a job carry them as `key_parts`). Whatever the key hashes besides the five named ones is the reference part.
    named = ("code", "runtime", "execution", "params", "inputs")
    parts = {name: short_digest(key[name]) for name in named}
    parts["references"] = short_digest({k: v for k, v in key.items() if k not in (*named, "operator")})
    return sha256_json(key), parts


def _step_outputs(library, step):
    """A step's declared outputs before its spec is attached: its operator's, or a script step's own."""
    if "operator" in step:
        if step["operator"] not in library.operators:
            return {}
        return dict(operator_of(library, step).spec.get("outputs") or {})
    return {k: _slot(v) for k, v in (step.get("outputs") or {}).items()}


def _typed_step_bindings(library, steps, values):
    """Resolve a bare reference to a unique compatible port when the whole bundle cannot bind."""
    specs = {}
    for step in steps:
        operator = library.operators.get(step.get("operator"))
        if operator:
            spec = operator.for_params(replace_parameters(step["params"], values)).spec
        elif "operator" in step:
            continue
        else:
            spec = step
        specs[step["id"]] = spec
    bundles = {sid: {port: slot_kinds(_slot(out)["type"]) for port, out in spec["outputs"].items()}
               for sid, spec in specs.items() if len(spec.get("outputs", {})) > 1}

    def resolve(ref, kind):
        ports = bundles.get(ref)
        if ports:
            accepted = slot_kinds(kind)
            if set().union(*ports.values()) <= accepted:
                return ref
            compatible = [port for port, kinds in ports.items() if kinds <= accepted]
            if len(compatible) == 1:
                return f"{ref}.{compatible[0]}"
        return ref

    for step in steps:
        slots = specs.get(step["id"], {}).get("inputs", {})
        incoming = step["in"]
        items = incoming.items() if isinstance(incoming, dict) else zip(slots, incoming)
        each = step["for_each"]
        walking = set()
        for index, (slot, binding) in enumerate(items):
            if slot not in slots:
                continue
            kind = _slot(slots[slot])["type"]
            resolved = map_binding(binding, lambda ref: resolve(ref, kind))
            if each in input_refs(binding) and not matched(binding):
                walking.add(resolve(each, kind))
            if isinstance(incoming, dict):
                incoming[slot] = resolved
            else:
                incoming[index] = resolved
        if len(walking) == 1:
            step["for_each"] = walking.pop()
    return resolve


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


def reference_of(params):
    """The plan's reference condition: `reference_condition`, else the one value every family's renamed
    `<family>_reference_condition` holds (a composed plan carries it under the family's name, and the plain name
    alone read None: the controls were then left out of the selected groups and every registered paired control
    was called "not selected"); None when there is none or the families disagree."""
    if params.get("reference_condition"):
        return params["reference_condition"]
    named = {v for k, v in params.items() if k.endswith("_reference_condition") and isinstance(v, str) and v}
    return next(iter(named)) if len(named) == 1 else None


def selected_groups(dataset, params):
    """{condition: samples} this compile selects: the caller's groups for the reference and compared conditions,
    else the registered members of those conditions (all conditions when none is named), minus exclude_samples."""
    conditions = list(dict.fromkeys([reference_of(params), *(params.get("conditions") or [])]))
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


def unused_parameters(declarations, values, sources, steps, read, library=None):
    """{parameter: why} for the template parameters this plan does not read: no live step takes its value
    (param_refs), and no used input select, evaluated switch or sweep reads it (read: "$name" origins). Every
    declared parameter is read somewhere in the template (tests/core/engine/test_parameter_checks.py), so one unused here sits
    under a switch or branch this run left off, or feeds a step a provided object replaced."""
    from .param_use import ENGINE_READ
    from .planner import rules
    origins = set(read) | {o for step in steps for o in step.get("param_refs", {}).values()}
    used = {o[1:] for o in origins if isinstance(o, str) and o.startswith("$")} | ENGINE_READ
    for name in list(used & declarations.keys()):
        spec = declarations[name]
        if sources.get(name) not in ("caller", "confirmed_groups"):
            used |= rules.all_reads_for(spec, library)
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


def step_owners(steps, query):
    """{step id: [the measures whose outputs it feeds]} from the template's measure_outputs and its declared outputs."""
    by_id = {step["id"]: step for step in steps}
    declared = query.get("outputs") or {}
    out = {}
    for measure, names in (query.get("measure_outputs") or {}).items():
        refs = []
        for name in names:
            source = declared.get(name, {}).get("from") if isinstance(declared.get(name), dict) else None
            refs += source if isinstance(source, list) else [source] if source else []
        for sid in sorted(closure(by_id, refs)):
            out.setdefault(sid, []).append(measure)
    return out


_STEP_PATH = re.compile(r"steps\.[\w.\-\[\]]*[\w\]]")


def _owner_of(path, owners, fallback):
    """The measure(s) that own the step a `steps.<id>[.<port path>]` location names, said as one name."""
    parts = path.removeprefix("steps.").split(".")
    for n in range(len(parts), 0, -1):
        if found := owners.get(".".join(parts[:n])):
            return " / ".join(found)
    return fallback


def caller_errors(errors, steps, declarations, supplied, conditions=(), owners=None, asked=()):
    """Errors named by the parameter the caller can give, not by the internal step path it reached.

    A step parameter whose value comes from a top query parameter (its param_refs origin "$name") is reported
    at params.<name> with the type the caller's parameter declares; no internal parameter or step path stays in
    the error (agents could not read lower_condition for treated_condition). The same mistake reached through
    several steps (the full and the same-depth branch) is reported once. A value left unset reads "required
    parameter not given" and says what to give. Errors that follow from another one are dropped then: an
    "undefined query parameter" for a name the template binds itself (a sweep variable such as seed) after an
    error on a caller parameter, and a step input's object count after an error on the caller's inputs.

    No page names an internal step path (`steps.<…>`): a value no call parameter binds that is missing reads as a library
    defect of the measure that owns the step (`owners`: {step id: [measures]}; `asked`: the call's measures, the fallback
    owner), and any other error at a step is said at its measure, the step path taken out of its text."""
    by_id = {step["id"]: step for step in steps}
    owners = owners or {}
    fallback = asked[0] if len(asked) == 1 else "this plan"
    out, seen = [], {}
    for error in errors:
        where = error.get("where", "")
        head, _, param = where.rpartition(".params.")
        step = by_id.get(head.removeprefix("steps.")) if head.startswith("steps.") else None
        origin = (step or {}).get("param_refs", {}).get(param)
        if not step and not origin and head.startswith("steps.") and param:
            # an include of a template inside another (not a compiled step): the caller's parameter that carries this value is
            # the declared one of that name or, renamed beside another family (integration_reference_condition), the one that
            # reads the same dataset key (dataset_key) under the prefix of the include's family
            first = head.removeprefix("steps.").split(".")[0]
            named = [d for d, spec in declarations.items() if d == param or (isinstance(spec, dict) and spec.get("dataset_key") == param)]
            named = [d for d in named if d == param or (d.endswith("_" + param) and first.startswith(d[:-len(param) - 1]))] or (
                [d for d in named if d == param] or (named if len(named) == 1 else []))
            if len(named) == 1 and error.get("what") in ("wrong parameter type", "required parameter not given") \
                    and error.get("got", 0) is None:
                origin = "$" + named[0]
        if (step or origin) and isinstance(origin, str) and origin.startswith("$") and origin[1:] in declarations:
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
                if name == CONTROL:
                    # the one form for a missing control (silent_measures says the same for a skipped measure)
                    error.update(options=list(conditions), hint=(
                        f"{CONTROL} is needed (this dataset has no default): a step of this plan compares each condition "
                        f"with the control. Choose one of {list(conditions)!r} (not guessed from the names)."))
                    error.pop("expected", None)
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
    named = {e["where"] for e in out if e["where"].startswith("measures.")}
    final, said = [], set()
    for error in out:
        internal = bool(asked or owners)      # a hand-written flow's own step ids are the caller's, said as they are
        folds = [f"measures.{m}" for m in _owner_of(error["where"], owners, fallback).split(" / ")
                 if f"measures.{m}" in named] if internal and error["where"].startswith("steps.") else []
        if folds:
            # the measure's own line says it: this one stays on the receipt and off the page, and the receipt says it at the
            # measure too (F1 item 5: no internal step path in a where, folded or not)
            error = {**_at_measure(error, owners, fallback), "folded_into": folds[0]}
        elif internal and error["where"].startswith("steps."):
            error = _at_measure(error, owners, fallback)
        elif internal and "steps." in json.dumps(error, default=str):
            error = _scrub_paths(error, by_id, declarations, owners, fallback)      # a hint that names a step path
        key = json.dumps(error, sort_keys=True, default=str)
        if key not in said:
            said.add(key)
            final.append(error)
    return final


def _scrub_paths(error, by_id, declarations, owners, fallback):
    """An error at a caller parameter or an input whose text names an internal step path: a `steps.<id>.params.<p>` is said as
    the call parameter that binds it (the step's param_refs), any other path as the measure that owns the step."""
    def one(match):
        path = match.group(0)
        head, _, param = path.rpartition(".params.")
        origin = (by_id.get(head.removeprefix("steps.")) or {}).get("param_refs", {}).get(param)
        if isinstance(origin, str) and origin.startswith("$") and origin[1:] in declarations:
            return "params." + origin[1:]
        return _owner_of(path, owners, fallback)

    def scrub(value):
        return (_STEP_PATH.sub(one, value) if isinstance(value, str) else
                [scrub(v) for v in value] if isinstance(value, list) else
                {k: scrub(v) for k, v in value.items()} if isinstance(value, dict) else value)
    return {k: scrub(v) for k, v in error.items()}


def _at_measure(error, owners, fallback):
    """An error at a step, said at the measure that owns the step (no internal step path). A missing value of a step parameter
    that no call parameter binds is a defect of the library, said so with the way out; any other error keeps its fields with the
    step path replaced by the measure's name."""
    where = error["where"]
    measure = _owner_of(where, owners, fallback)
    _, _, param = where.rpartition(".params.")
    if param and error.get("got", 0) is None:
        return {"where": measure,
                "what": (f"an internal value ({param}) that no call parameter sets is missing; this is a library defect, "
                         "not something the call can give. Leave this measure out (see the last line).")}
    def scrub(value):
        return (_STEP_PATH.sub(measure, value) if isinstance(value, str) else
                [scrub(v) for v in value] if isinstance(value, list) else
                {k: scrub(v) for k, v in value.items()} if isinstance(value, dict) else value)
    return {**{k: scrub(v) for k, v in error.items()}, "where": measure}


def fragment_measures(library):
    """{fragment: [measure, ...]} from the asset set's measure registry (measures/*.yaml `fragment:`), if it has one."""
    out = {}
    for name, m in measure_registry(library).items():
        if m.get("fragment"):
            out.setdefault(m["fragment"], []).append(name)
    return out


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
        for measure in delivery_sources(item):
            if measure:
                out.setdefault(measure, set()).add(str(item.get("table", "")).split("/")[0])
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


NO_NEW_FILES = ("No one will supply new or replacement files during this session; work with the files given (a damaged file can be read in part, or the part reported as not done with the reason).")
# A step failed on a file it was given (an operator raised an exception marked `input_file`, or a file of its inputs is gone): the
# routes the caller has, said after NO_NEW_FILES, on the run reply and the run page (executor.finish).
INPUT_FILE_ROUTES = ("What you can do: read the readable part with your own step (the script page shows how), run without this "
                     "sample and say so in the answer, or report the part as not done with this reason.")
FILES_FIX = "correct the paths in the registry, or put the files back. " + NO_NEW_FILES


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


def fixed_tad_reference_refusal(step, inputs, ancestry):
    """Why a fixed TAD set cannot take the reference maps a tad_endpoints step reads, or None. The set records the samples
    its domains were called on (reference_members) and the step takes their coordinates only if the plan's reference is
    those same samples (a merged map and its replicates are different references: the reads would not be the ones the
    domains came from). Both lists are registry facts, so it is said at compile time instead of 40 minutes in. Reads
    only identities bound directly to the step; the operator still checks what it receives (a pooled map made by an
    earlier step carries its own members)."""
    def facts_of(slot):
        objects = []
        for ref in input_refs(step["in"].get(slot, [])):
            if ref not in inputs:
                return None
            objects.extend(ancestry.get(ref, []))
        return objects
    tads, maps = facts_of("tads"), facts_of("reference_matrix")
    if not tads or not maps:
        return None
    fact = lambda obj, name: (obj.get("facts", {}).get(name) or {}).get("value")
    members = [m for obj in maps for m in (fact(obj, "members") or [fact(obj, "sample")]) if m]
    for obj in tads:
        declared = list(fact(obj, "reference_members") or [])
        if set(declared) != set(members):
            name = (obj.get("provenance") or {}).get("external_set") or obj["object_id"]
            return (f"TAD set {name} declares reference_members {sorted(declared) or 'none'}, but the reference maps this "
                    f"plan reads are {sorted(set(members))}; the domains' coordinates are used only with the maps they "
                    f"were called on. Select those maps (for a merged control and its replicates, exclude_samples or "
                    f"reference_condition decide which one the plan holds), or register the TAD set with the reference_members "
                    f"it was called on.")
    return None


def gene_namespace_refusal(preconditions, step, inputs, ancestry):
    """Check a given namespace against known inputs of slots marked `all` or `first`.

    A step output may carry a different namespace than its own inputs, so read only identities bound directly here.
    The operator still checks what it receives at runtime, including outputs whose facts are not yet known.
    """
    given = step["params"].get("gene_id_namespace")
    if not isinstance(given, str) or not given:
        return None
    for pre in preconditions:
        slots = pre.get("gene_id_namespace")
        if not slots or not _applies(pre, step["params"]):
            continue
        objects = {}
        for slot, take in slots.items():
            binding = step["in"].get(slot, [])
            if matched(binding):
                continue  # which object is read depends on the match
            for ref in input_refs(binding):
                if ref not in inputs:
                    if take == "first":
                        break
                    continue
                candidates = ancestry[ref]
                if take == "first" and (ref != step["for_each"] or whole(binding)):
                    candidates = candidates[:1]
                objects.update((obj["object_id"], obj["facts"]) for obj in candidates)
                if take == "first" and candidates:
                    break
        declared = [(facts.get("source", {}).get("value") or object_id,
                     facts.get("gene_id_namespace", {}).get("value")) for object_id, facts in objects.items()]
        values = {value for _, value in declared}
        if not values or values == {given}:
            continue
        if len(values) == 1 and (value := next(iter(values))):
            return (f"gene_id_namespace={given} was given; the registry declares {value} on every gene set: "
                    f"give gene_id_namespace={value} or leave it empty")
        return (f"gene_id_namespace={given} was given; gene sets must declare one shared namespace: "
                + ", ".join(f"{name}={value}" for name, value in declared))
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


def held_out_callers(dataset, context):
    """{reference sample: [samples that call its held-out boundaries]} for the selected reference condition: the boundaries
    a reference sample is measured at must not be called in that sample (measured where they were selected, the depth is
    biased high). The calling samples are the other samples of the reference condition (its replicates) and, when the
    registry declares a `series` fact, the samples of the other series at the same registered time (a series' reference
    is its time-0 state; another series' time-0 sample is another sample of it). A reference sample with neither maps to
    [] and keeps its self-called boundaries, flagged. Excluded samples never call, and a sample without a matrix at the
    plan's bin size cannot (nothing is read for it). Only facts the registry gives; nothing is guessed from names."""
    reference = context.get("reference_condition")
    excluded = set(context.get("exclude_samples") or [])
    mine = selected_groups(dataset, context).get(reference, [])
    bin_size = context.get("bin_size")
    samples = dataset.samples

    def reads(name):
        return bin_size is None or contract.matrix_format(samples.get(name) or {}, bin_size) is not None
    out = {}
    for sample in mine:
        callers = [s for s in mine if s != sample]
        place = dataset.series_position(sample)
        if place:
            callers += [s for s in samples if s not in excluded and s not in callers and s != sample
                        and (other := dataset.series_position(s)) and other[0] != place[0] and other[1] == place[1]
                        and reads(s)]
        out[sample] = callers
    return out


def held_out_samples(dataset, context):
    """The samples that call held-out boundaries (held_out_callers) without being among the selected samples: they are read
    only to call boundaries on and are measured nowhere, so their maps are added to the plan beside the selected ones."""
    chosen = set(selected_samples(dataset, context))
    called = {s for callers in held_out_callers(dataset, context).values() for s in callers}
    return [s for s in dataset.samples if s in called and s not in chosen]


def _composition(library):
    """The library's composition.yaml (what the composing set declares of its verdict operator and split-half switch), {} without one."""
    from .planner.compose.assets import composition_of
    return composition_of(library) or {}


def pairing_notes(library, dataset, steps, values, sources):
    """Compared samples whose registered paired_control is not among the selected reference samples, so they are
    compared on every control pair: one row {sample, controls, why}. The reference group is the caller's choice, so
    the plan page names it. Only when a step pairs by the registry's default (paired_controls not given).
    With pair_by=replicate: one row per compared sample, kind `replicate` (paired by replicate number, assumed) or
    `replicate_unpaired` (left without a pair, and why)."""
    verdict = (_composition(library).get("verdicts") or {}).get("by")
    if sources.get("paired_controls") != "data" or not verdict or not any(
            (s.get("params") or {}).get("pairs") is not None for s in steps if s.get("operator") == verdict):
        return []
    if values.get("pair_by") == "replicate":
        pairs, left = replicate_pairs(dataset, values)
        samples = dataset.samples
        return ([dict(kind="replicate", sample=s, controls=c, why=f"replicate {replicate_number(samples.get(s))}")
                 for s, c in pairs.items()]
                + [dict(kind="replicate_unpaired", sample=r["sample"], controls=[], why=r["why"]) for r in left])
    groups = selected_groups(dataset, values)
    reference = reference_of(values)
    if reference is None:
        return []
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
    halves_switch = (_composition(library).get("split_halves") or {}).get("switch")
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
                # judged against the two split halves of its sample (the set's split-half switch, its verdict operator's halves)
                halves = step["in"].get("halves") if isinstance(step["in"], dict) else None
                split = weak and bool(input_refs(halves) if halves else []) and set(members) <= {
                    s for k, v in values.items() if halves_switch and k.endswith(halves_switch) for s in (v or [])}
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


def compared_conditions(dataset, values, pending):
    """The conditions a comparison with the control could draw on in this call: those it selects and those the
    dataset offers as the control (the pending reference_condition's options), in order. Fewer than two: no control
    comparison applies, whatever the call gives."""
    selected = values.get("conditions") or []
    selected = [selected] if isinstance(selected, str) else list(selected)
    options = list((pending or {}).get("options") or [])
    return list(dict.fromkeys([*selected, *options]))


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


def hic_route_errors(dataset, values, spec, step, input_specs):
    """A step in the plan that reads the samples' .hic (an operator slot of type hic_file bound to a template input,
    not as an optional per-sample match) on a selection where some samples register no .hic: the step would run for
    the others only, or for none (a native-.hic route switched on for an mcool-only dataset compiled to downstream jobs
    with an empty hics input). The plan refuses and names the samples; a slot bound with `optional: true` is the
    operator's own business (it reports the sample unavailable)."""
    incoming = step["in"] if isinstance(step["in"], dict) else dict(zip(spec["inputs"], step["in"]))
    out = []
    for slot, binding in incoming.items():
        if slot not in spec["inputs"] or "hic_file" not in slot_kinds(_slot(spec["inputs"][slot])["type"]):
            continue
        if isinstance(binding, dict) and binding.get("optional"):
            continue
        for ref in input_refs(binding):
            if (input_specs.get(ref) or {}).get("type") != "hic_file":
                continue
            samples = selected_samples(dataset, values)
            missing = [s for s in samples if s in dataset.samples and "hic" not in dataset.samples[s].get("files", {})]
            if missing:
                out.append({"where": "inputs." + ref, "what": "samples without a registered .hic", "got": missing,
                            "hint": f"this plan reads each selected sample's .hic (step {step['id']}, {step.get('operator')}), "
                                    f"but {len(missing)} of {len(samples)} register none ({', '.join(missing[:8])}"
                                    f"{' ...' if len(missing) > 8 else ''}). Leave the .hic route off (e.g. hic_maps=[]) to "
                                    "read their cooler/mcool, select samples that have a .hic, or register one; nothing "
                                    "was computed."})
    return out


def _vector_fix(where, name, raw, step_id, common, switches=()):
    """How the caller changes the vector, from where the step's value came (`raw`: its param_refs origin, else the template's literal): a parameter
    (`$name`; caller_errors names it params.<name>), a literal the template fixes (no call changes it), or nothing,
    the operator's default (the step parameter `<step id>.<param>`, a dotted override)."""
    held = f"one the files hold ({', '.join(common)})" if common else "a vector every file holds"
    # a switch the step runs under is a way out that keeps the rest of the call: its other route
    off = "".join(f" Or give params.{s}=[] to leave this step out (its switch); the call then takes the other route."
                  for s in switches)
    return _vector_way(where, name, raw, step_id, held) + off


def _vector_way(where, name, raw, step_id, held):
    if isinstance(raw, str) and raw.startswith("$"):
        return f"Give {where}.params.{name} {held}, or NONE for raw counts."
    if raw is not None:
        return (f"The template fixes {name}={raw!r} for this step, so no call changes it: leave out the measures that "
                f"need this step, or use samples whose .hic holds {raw}.")
    return f"Give {step_id}.{name} {held}, or NONE for raw counts (run(params={{'{step_id}.{name}': ...}}))."


def caller_set(step, sources):
    """The step parameters whose value the call gave: through a template parameter the caller set, or a dotted
    override (its param_refs origin is the dotted key)."""
    out = set()
    for name, ref in (step.get("param_refs") or {}).items():
        if isinstance(ref, str) and ref.startswith("$") and ("." in ref[1:] or sources.get(ref[1:]) == "caller"):
            out.add(name)
    return out


def caller_scope(step, sources):
    """The step parameters whose value the call itself gave: caller_set, and the values the caller's typed part targets
    bound (origin part_target). A value a default filled (the assembly's autosomes, the dataset's convention, a template
    literal) is not here."""
    out = caller_set(step, sources)
    for name, ref in (step.get("param_refs") or {}).items():
        if isinstance(ref, str) and ref.startswith("$") and sources.get(ref[1:]) == "part_target":
            out.add(name)
    return out


def when_switches(when):
    """The parameters a step's `when` turns it on with: a bare "$name" (or one in a list of conditions), not a negation."""
    items = when if isinstance(when, list) else [when]
    return [w[1:] for w in items if isinstance(w, str) and w.startswith("$")]


# The order a native .hic read falls back through when the files lack the value a template or operator fixes (A1) is
# matrix_readers.VECTOR_ORDER: SCALE, the juicer_tools 1.22.01 default and the lab pipeline's -k; KR, the default of
# juicer_tools 1.9.9 and the Juicer pipelines of the Rao 2014/2017 era. The assets' default_from
# dataset.hic_vector:SCALE,KR lists the same order.


def vector_fallback_basis(value, preferred, lacking, scope="every sample"):
    """The reason for one common native normalization and the options before running."""
    subject = ", ".join(lacking)
    verb = "holds" if len(lacking) == 1 else "hold"
    return (f"{value} for {scope} because {subject} {verb} no {preferred}. "
            f"Exclude with exclude_samples={json.dumps(lacking, ensure_ascii=False)} "
            f"to reconsider {preferred}, or accept {value} for all.")


def read_resolutions(params, held):
    """The bin size(s) a step reads a .hic at: its `resolutions` list, else its `resolution`, else its `bin_size` (the
    step's bound bin size), else the object's own binning; None when none is known (the file-level list then stands)."""
    for name in ("resolutions", "resolution", "bin_size"):
        value = params.get(name)
        if isinstance(value, (list, tuple)) and value and all(isinstance(v, int) for v in value):
            return list(value)
        if isinstance(value, int) and not isinstance(value, bool):
            return [value]
    return None if held.bin_size is None else [held.bin_size]


def unlisted_words(vector, samples):
    """The sentence for a chosen normalization vector that the registry's list of a file does not name, though the file's own
    footer holds it (the plan page and the run receipt carry it)."""
    return (f" {vector} is not in the registry's list of normalizations for {', '.join(samples)}; the .hic footer holds it "
            f"at the resolution read, so it is used.")


def stored_vector_refusals(where, spec, params, incoming, ancestry, inputs, step_id, raw_params, param_refs, switches=(),
                           given=frozenset(), chosen=None):
    """[(param, what, extra)] for a step parameter naming a Juicer normalization vector (operator param `stored_in:
    [<input slot>, ...]`) that a registered .hic bound to one of those slots does not hold (its fact normalizations,
    the registered inventory). The step would fail when it reads the file (juicer_tools dump, _juicer.normalization_of);
    the plan refuses now and names the samples, the vector asked for and the vectors each file has. NONE (raw counts)
    is always there; a null value is the vector the operator reads then (`null_reads`), or unchecked. Only the caller's own .hic objects are read (a slot that
    waits for a conversion reads the converted cooler instead, which has no Juicer vectors).
    A value the caller did not give (`given`: the names a call set, directly or by a dotted override) that some file
    lacks is not refused when another vector serves: the value stays first when every file holds it, else the first of
    matrix_readers.VECTOR_ORDER every file holds replaces it in `params`, and a row for the plan page goes to `chosen`. Only a
    call's own value, or files with no vector of the order in common, are refused. A parameter declared `exact_vector:
    true` names the vector the method is defined by (the manuscript's VC_SQRT): a file without it is refused whoever
    gave the value, never served by another vector."""
    out = []
    for name, declaration in (spec.get("params") or {}).items():
        slots = declaration.get("stored_in") if isinstance(declaration, dict) else None
        value = params.get(name)
        if value is None and slots:
            value = declaration.get("null_reads")   # what the operator reads from a .hic when the step leaves it null
        if not slots or not isinstance(value, str) or value == "NONE":
            continue
        lacking, every, tables = {}, {}, {}
        for slot in slots:
            binding = incoming.get(slot)
            if binding is None:
                continue
            for ref in input_refs(binding):
                for obj in ancestry.get(ref, []) if ref in inputs else []:
                    facts = obj.get("facts", {})
                    if (facts.get("normalizations") or {}).get("value") is None or (
                            CONVERTED in incoming and obj.get("type") == "matrix"):
                        continue
                    # the vectors the file holds at the resolution(s) this step reads it at (the registry's file-level
                    # list when the file cannot be read here or the step names no resolution the file lists)
                    held = contract.of_identity(obj)
                    table = held.vector_table(read_resolutions(params, held))
                    stored = table["held"]
                    sample = (facts.get("sample") or {}).get("value") or obj["object_id"]
                    tables[sample] = table
                    every[sample] = list(stored)
                    if value not in stored:
                        lacking[sample] = list(stored)
        if lacking and name not in given and not declaration.get("exact_vector"):
            served = next((v for v in matrix_readers.VECTOR_ORDER if v != value and all(v in s for s in every.values())), None)
            if served is not None:
                params[name] = served
                if chosen is not None:
                    samples = sorted(map(str, lacking))
                    basis = vector_fallback_basis(served, value, samples, "every sample in this step")
                    rows = contract.vector_rows(tables, served)
                    unlisted = sorted({row["sample"] for row in contract.unlisted_vectors(rows)})
                    chosen.append(dict(step=step_id, param=name, value=served, instead_of=value,
                                       samples=samples, basis=basis,
                                       hint=f"{step_id}: {basis}" + (unlisted_words(served, unlisted) if unlisted else ""),
                                       origin="rule:stored_vector_fallback",
                                       inputs=dict(params={name: value}, facts=["hic.footer_vectors", "registry.normalizations"],
                                                   vectors=rows),
                                       **({"not_in_registry": unlisted} if unlisted else {})))
                continue
        if lacking:
            held = {}
            for sample, stored in lacking.items():
                held.setdefault(", ".join(stored) or "none", []).append(str(sample))
            have = "; ".join(f"{', '.join(samples)}: {vectors}" for vectors, samples in held.items())
            common = sorted(set.intersection(*(set(v) for v in lacking.values())))
            out.append((name, "normalization not stored in the .hic", dict(
                got=value, samples=sorted(map(str, lacking)), stored={str(k): v for k, v in lacking.items()},
                hint=f"{value} is not a normalization vector of the .hic of {len(lacking)} sample"
                     f"{'s' if len(lacking) != 1 else ''} this step reads (registered vectors: {have}); the step would "
                     f"stop when it reads the file. " + _vector_fix(where, name, (param_refs or {}).get(name, (raw_params or {}).get(name)), step_id,
                                                                     common, switches) + " Nothing was computed.")))
    return out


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
                available = set(contract.shared_resolutions([dataset.samples[name]]))
                missing = set(requirement["resolutions"]) - available
                if missing:
                    errors.append({"where": "requires.resolutions." + name,
                                   "what": "registered resolutions absent", "missing": sorted(missing)})
    return errors


# a caller parameter that only a native .hic read uses, and the switch that turns that route on (H1)
NATIVE_ROUTE = {"hic_normalization": "hic_maps"}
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
    empty or absent: every output, as before), left_out = the template's other measures in table order. An output that
    declares `summary_of: <measure>` (the measure's `measure_summary` tables, stage 3) is kept with its measure; it is
    in no entry of `measure_outputs`."""
    table = query.get("measure_outputs") or {}
    asked = values.get(ASKED) if ASKED in query.get("parameters", {}) else None
    if not asked:
        return None, [], []
    errors = [{"where": "params." + ASKED, "what": "unknown measure", "got": name,
               "hint": f"{name} is not a measure of this template; the measures it can compute: {', '.join(table)}."}
              for name in asked if name not in table]
    # a measure's summary outputs (`summary_of: <measure>`) are no entry of `measure_outputs`; they follow their measure
    summaries = {o for o, spec in (query.get("outputs") or {}).items() if spec.get("summary_of") in asked}
    return {o for name in asked for o in table.get(name, [])} | summaries, [m for m in table if m not in asked], errors


def param_story(library, dataset, concepts, name):
    """What a parameter is, for the line that says it is required: {means: the first sentence of its vocabulary concept (None
    when the concept has none), set_type: the registered set type(s) it takes (None when it takes no sets), options: the
    dataset's registered sets of that type (None for a parameter that takes no sets)}."""
    concept = concepts.get(name) or next((c for c in concepts.values() if c.get("list") == name), None) or {}
    means = " ".join(str(concept.get("means") or "").split())
    from .input_sources import first_sentence
    first = first_sentence(means) if means else None
    story = {"means": first or None, "set_type": None, "options": None}
    from .catalog import composes, external_inputs
    if getattr(library, "manifest", None) is not None and composes(library):
        types = [t for b in external_inputs(library).values() if b.get("parameter") == name
                 for t in (b["type"] if isinstance(b["type"], list) else [b["type"]])]
        if types:
            from .planner.part_targets import set_types
            types = list(dict.fromkeys(types))
            story["set_type"] = " or ".join(types)
            story["options"] = [n for n, r in getattr(dataset, "external_sets", {}).items() if set(set_types(r)) & set(types)]
    return story


def required_text(name, story):
    """The line for a parameter that is needed and not given: what it is, then the options the dataset has or the way to get
    one (`story`: param_story, plus `options` as the plan found them for a parameter that takes no sets)."""
    out = f"{name}: " + (f"{story['means']}; " if story.get("means") else "") + "not given, and this dataset has no rule for it."
    options = story.get("options")
    if options:
        out += (f" Options here: {', '.join(str(o) for o in options)}; ask the user where one is present; otherwise choose and "
                "say which and why.")
    elif story.get("set_type"):
        out += (f" This dataset registers no {story['set_type']}; declare one with external_sets "
                "(describe(names=[\"external_sets\"])) or leave this measure out.")
    return out


def silent_measures(query, values, outputs, not_produced, skip_hits, said, story=None):
    """Errors for the measures the call names (params.measures; a composition names its measures there) none of
    whose registered outputs (measure_outputs) this plan produces: a switch of theirs is off, inside the family too
    (qc-similarity reads P(s) only at ps_distances), or the step is skipped (no registered TAD set). Without the stop
    the run completes and the delivery lists the tables as "mode does not apply". One error per measure, naming the
    switch to turn on, or the need the selection does not meet. `said`: measures another error or unmet need already
    stops at. `story`: parameter name -> param_story, for the switches that are lists of registered sets."""
    table = query.get("measure_outputs") or {}
    asked = values.get(ASKED) if ASKED in query.get("parameters", {}) else None
    if not table or not asked:
        return []
    # entries the caller did not name: listed beside a named one (composer `alongside`) or added by the generator
    # (the label check, `auto`); the dataset or a rule leaving their switch off does not stop the call
    # `optional`: listed by default for data the caller may not have (the peak fraction without a peak set); its switch
    # off is the page's `off_measures` line, not an error
    unnamed = {e["measure"] for e in query.get("measures") or [] if isinstance(e, dict)
               and (e.get("alongside") or e.get("auto") or e.get("optional") or e.get("side"))}
    errors = []
    for m in [m for m in asked if m in table and m not in said | unnamed]:
        # read on its own outputs (no other measure's) when it has any, as left_out_rows does: the loop measures share
        # the reference loops' list check, which is produced without any of them
        own = [o for o in table[m] if not any(o in v for n, v in table.items() if n != m)] or table[m]
        if any(k.partition(".")[0] in own for k in outputs):
            continue
        offs = sorted(([s.rpartition(".")[2] for s in not_produced[o]] for o in own if o in not_produced), key=len)
        skips = [skip_hits[o] for o in own if o in skip_hits]
        # an output whose step is skipped is not produced by turning a switch on: the skip is the reason to say first
        # (compartment_switching without a control: plots off is true, but plots would not bring it back)
        blocked = [skip_hits[o] for o in own if o in skip_hits and o not in not_produced]
        head = f"{m} is named but none of its outputs ({', '.join(own)}) is produced in this plan"
        control = next((h for h in blocked or skips if h.get("control")), None)
        if control and control.get("not_applicable") and (blocked or not offs):
            errors.append({"where": "params.measures", "what": "measure does not apply", "got": m, "measure": m,
                           "hint": f"{m} compares each condition with the control, and this call and dataset hold "
                                   f"{control['has']}: there is no control to give and nothing to compare. Leave {m} "
                                   "out, or register a second condition."})
            continue
        elif control and (blocked or not offs):
            options = control.get("options") or []
            hint = (f"{control['control']} is needed (this dataset has no default): {m} compares each condition with "
                    f"the control. Choose one of {options!r}"
                    + f" (not guessed from the names), or leave {m} out.")
            errors.append({"where": "params." + control["control"], "what": "required parameter not given", "got": None,
                           "measure": m, "options": options, "hint": hint})
            continue
        if blocked:
            offs = []
        if offs:
            switches = list(dict.fromkeys(offs[0]))
            stories = {sw: story(sw) for sw in switches} if story else {}
            sets = [sw for sw in switches if stories.get(sw, {}).get("set_type")]
            if sets:        # a list of registered sets the dataset has none of (or none given): what it is, what to do
                hint = f"{head}: " + " ".join(required_text(sw, stories[sw]) for sw in sets)
            else:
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
            todo.extend(input_refs(steps[name].get("for_each") or []))
    return live


def prune_default_depth(steps, exported, labels, depth_scopes, depth):
    """Keep the draw dependencies of measures whose primary reading uses automatic seeds.

    A family exports its readings and verdicts by measure. Use those bindings
    to remove unused draw steps and unlink their depth inputs from full-depth
    verdicts, even when another measure still needs the same draw output.
    """
    by_id = {step["id"]: step for step in steps}

    def producer(ref):
        return ref if ref in by_id else ref.rpartition(".")[0]

    def without_draw(binding, drawn):
        remove = {ref for ref in input_refs(binding) if producer(ref) in drawn}
        return _without_refs(binding, remove) if remove else binding

    dropped, dropped_outputs, omitted = set(), set(), {}
    for source, scopes in depth_scopes.items():
        # A handwritten query can declare a depth rule without assigning outputs to measures.
        if not scopes:
            continue
        drawn = {sid for sid in by_id if labels[sid].get("seed_source") == source}
        if not drawn:
            continue
        plan = depth[source[1:]]
        keep_refs, omit_refs = set(), set()
        other_outputs, primary_outputs = set(), set()
        for prefix, query, measures in scopes:
            for measure in measures:
                reading = plan["measures"].get(measure)
                if reading is None:
                    continue
                primary = reading["branch"] == "depth"
                for name in query["measure_outputs"].get(measure, ()):
                    spec = query["outputs"][name]
                    alias = prefix + name if prefix else spec["from"]
                    refs = exported.get(alias, [alias])
                    if spec["type"] != "depth_draw_table":
                        (keep_refs if primary else omit_refs).update(refs)
                    if not prefix and DEPTH_READING.search(name):
                        (primary_outputs if primary else other_outputs).add(name)
        needed = closure(by_id, keep_refs)
        dropped.update(drawn - needed)
        dropped_outputs.update(other_outputs - primary_outputs)

        # Other readings keep their full-depth inputs. An explicitly planned
        # draw in another family is outside this seed sweep.
        for sid in closure(by_id, omit_refs) - needed - drawn:
            step = by_id[sid]
            incoming = step["in"]
            step["in"] = ({key: without_draw(binding, drawn) for key, binding in incoming.items()}
                          if isinstance(incoming, dict) else [without_draw(binding, drawn) for binding in incoming])

        omitted[source[1:]] = [m for m, row in plan["measures"].items()
                                if row["asked"] and row["branch"] == "main"]
    if dropped:
        for name, refs in exported.items():
            exported[name] = [ref for ref in refs if producer(ref) not in dropped]
        # A step that lists the draw's outputs among several (the summary step of a measure reads every depth block of its tables:
        # `measure_summary` tables) must not keep a reference to a step that is gone: the closure above reaches only what the measures'
        # outputs read. A single required input is left as it is (that is an error of its own).
        for step in steps:
            if step["id"] in dropped or not isinstance(step["in"], dict):
                continue
            step["in"] = {key: ([item for item in binding if not {producer(ref) for ref in input_refs(item)} & dropped]
                                if isinstance(binding, list) else binding)
                          for key, binding in step["in"].items()}
    return dropped, dropped_outputs, omitted


def asked_tables(query, values, scopes):
    """(operator, file) of each delivered table of an asked measure whose switches are on: a table's first path part
    is its operator, the rest its file name (the delivery merges the per-window, per-seed subdirectories)."""
    from .delivers import held
    asked = set(values.get(ASKED) or [])
    return {tuple(item["table"].split("/", 1)) for item in query.get("delivers") or []
            if held(item, values, scopes, measures=asked) and "/" in item["table"]}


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
    """Whether a step writes the delivered table (operator, file). The first part is the operator's name, or the
    `delivery_folder` its spec declares (an operator split out of one that delivered under the old name)."""
    operator = library.operators.get(step.get("operator"))
    if step.get("operator") != table[0] and (operator is None or operator.spec.get("delivery_folder") != table[0]):
        return False
    files = step_tables(library, step)
    return files is None or table[1] in files


def table_writers(library, query, values, scopes, all_steps, live):
    """The steps of the full plan that write a delivered table of an asked measure no kept step writes (e.g. the
    fixed positions after the distance filter, which the strength step writes; boundary retention's random baseline
    when the insulation's random baseline, the same operator, is in the plan): kept with what they read, so every
    table the asked measures declare is computed (table_outputs then delivers it). Matched table by table where the
    operator names its files, else by operator."""
    passive = {tuple(o["deliver_if_kept"].split("/", 1)) for o in query["outputs"].values() if "deliver_if_kept" in o}
    missing = [t for t in asked_tables(query, values, scopes) - passive
               if not any(writes(library, all_steps[s], t) for s in live)]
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


INTERVAL_SET_TYPES = {"boundary_set", "domain_set", "tad_set", "gene_set", "peak_set", "loop_set", "motif_set"}


def only_condition_plan(first, dataset, store, query, params, provide, accept, base, lowering, delivery_errors, earlier, profile,
                        compose_resolution, parts):
    """A dataset with exactly one condition and no declared control (S1): a control parameter (reference_condition, or a family's
    renamed form of it: the dataset convention it reads is reference_condition) that the plan asks for is that one condition. The
    plan is compiled once more with it given; its row says `dataset:only_condition`, not the caller's. The contrasts are then
    empty, with the single-condition reason the summary writes. Where the plan did not ask for it (the comparison steps were left
    out as not applicable), or the second plan has errors, the first plan stands."""
    if len(dataset.conditions) != 1 or CONTROL in dataset.defaults:
        return first
    declared = query.get("parameters") or {}

    def control(name):
        return (declared.get(name, {}).get("dataset_key", name) == CONTROL
                and declared.get(name, {}).get("dataset_default", True))
    asked = [n["param"] for n in first.get("needs") or [] if "param" in n]
    asked += [e["where"].removeprefix("params.") for e in first.get("errors") or []
              if e.get("where", "").startswith("params.") and e.get("what") == "required parameter not given"]
    names = list(dict.fromkeys(n for n in asked if control(n)))
    if not names:
        return first
    only = next(iter(dataset.conditions))
    plan = _compile_query(dataset, store, dict(params or {}, **{n: only for n in names}), provide, accept, base, lowering,
                          delivery_errors, earlier, profile, compose_resolution=compose_resolution, parts=parts)
    if any(n["param"] in names for n in plan.get("needs") or [] if "param" in n) or any(
            e.get("where") in {f"params.{n}" for n in names} for e in plan["errors"]):
        return first        # still asked for: the one condition did not settle it. Any other error is the plan's own: said as it is
    for row in plan["how"].get("params") or []:
        if row["name"] in names:
            row.update(origin="dataset:only_condition", **{"from": "dataset"})
            plan["param_sources"][row["name"]] = "dataset"
    return plan


def compile_query(library, dataset, store, query, params=None, provide=None, accept=None, base=None,
                  *, lowering=None, earlier=None, profile=None, compose_resolution=False, parts=None):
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
            lowering = lower_measure_plan(library, query, params=params, provide=provide)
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
    first = _compile_query(dataset, store, params, provide, accept, base, lowering, delivery_errors, earlier, profile,
                           compose_resolution=compose_resolution, parts=parts)
    first = only_condition_plan(first, dataset, store, query, params, provide, accept, base, lowering, delivery_errors, earlier,
                                profile, compose_resolution, parts)
    narrowed = dict(x for x in [halves_read(first, dataset, query, library)] if x)
    narrowing = {name: "rule:halves_read" for name in narrowed}
    unread = sets_unread(first, library, query)
    narrowed.update(unread)
    narrowing.update({name: "rule:sets_unread" for name in unread})
    if not narrowed:
        return first
    plan = _compile_query(dataset, store, dict(params or {}, **narrowed), provide, accept, base, lowering,
                          delivery_errors, earlier, profile, compose_resolution=compose_resolution, parts=parts)
    if plan["errors"]:
        return first
    # still the data's default, narrowed by the plan: said as such, not as the caller's
    for name in narrowed:
        plan["param_sources"][name] = first["param_sources"][name]
        was = next(row for row in first["how"]["params"] if row["name"] == name)
        for row in plan["how"].get("params") or []:
            if row["name"] == name:
                row["from"] = first["param_sources"][name]
                # the second compile read the narrowed list as the caller's; the record says which rule narrowed what the first gave
                row.pop("inputs", None)
                row.update(origin=narrowing[name], changed_from={
                    "value": was["value"], "origin": was.get("origin", "caller"), "by": narrowing[name]})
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


def halves_read(plan, dataset, query, library):
    """(parameter, samples) when the plan splits single samples no comparison reads the halves of, else None. A
    verdict step (the operator the library's composition.yaml names under verdicts.by) that reads halves (its `slot`) reads
    those of its reference condition, and, with the declared both_sides value, those of every condition it compares (every
    selected condition: it compares each with the reference). Only a default (not the caller's list) is narrowed; the result
    is the same, the unread halves are not made. A library whose composition declares no such reading is not narrowed."""
    from .planner.compose.assets import composition_of
    composition = composition_of(library) or {}
    reads = (composition.get("verdicts") or {}).get("reads_halves")
    if plan.get("errors") or not reads:
        return None
    verdict, slot, reference = composition["verdicts"]["by"], reads["slot"], reads["reference"]
    both = reads["both_sides"]
    names = [n for n in plan["params"] if n.endswith(composition["split_halves"]["switch"])
             and plan["param_sources"].get(n) not in ("caller", "query") and plan["params"][n]]
    if len(names) != 1:
        return None
    name = names[0]
    groups = selected_groups(dataset, plan["params"])
    read = set()
    for step in plan["steps"]:
        halves = (step.get("in") or {}).get(slot) if isinstance(step.get("in"), dict) else None
        if step.get("operator") != verdict or not input_refs(halves or []):
            continue
        read.add(step["params"].get(reference))
        if step["params"].get(both["param"]) == both["value"]:
            read |= set(groups)
    # A side family can share this selector with an asked family. Keep the same
    # ordered half inputs and reuse keys for the asked comparisons across its switch.
    side = {entry["measure"] for entry in query.get("measures") or []
            if isinstance(entry, dict) and entry.get("side")}
    if read and any(step.get("id") in side and step.get("operator") == verdict
                    and step["params"].get(both["param"]) == both["value"] and step.get("in", {}).get(slot)
                    for step in query["steps"]):
        return None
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
    return {"spec": spec, "classes": classes, "targets": known}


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
            "similarity": similarity, "similarity_why": why,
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
    if "reference_samples" in supplied and "reference_samples" not in generated and std["reference"]:
        differ("DRF reference map", std["reference"], supplied["reference_samples"])
    if "pc1_samples" in supplied and "pc1_samples" not in generated and std.get("pc1"):
        differ("PC1 maps (besides the reference)", std["pc1"], supplied["pc1_samples"])
    return out


OTHERS_SIDE = "@others"   # comparison_groups=[@others]: every group of the column the treated side does not name


def registered_sides(dataset, supplied, errors, needs, generated, standard=None, provided_tracks=False, select_pc1=True):
    """The two sides of a two-sided comparison (the DRF script's treated group and its control group), taken from the
    registry's own grouping: a column of the sample table (samples.<name>.table.<column>, Dataset.grouping) named by
    group_column (default: the only such column), its values named by treated_groups and comparison_groups. Fills
    supplied groups and reference_condition (the comparison side; every registered sample on a side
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
        errors.extend(sides_name_the_reference(supplied, list(supplied.get("reference_samples") or []), given))
        if treated or comparison:
            errors.append({"where": "params.treated_groups", "what": "the registry has no grouping",
                           "hint": "the registry's sample table (samples.<name>.table.<column>) has no column that splits the "
                                   "samples into groups; give groups={group name: [samples]} instead."})
        return None
    std = None if unresolved else standard_from_grouping(dataset, held, standard, derived)
    if std and std["reference"] and "reference_samples" not in supplied:
        supplied["reference_samples"] = list(std["reference"])
        generated.add("reference_samples")
    # The DRF reference map is a role, not a unit of either side: a reading against itself is zero by construction and the
    # script refuses a map given twice. Where the registered grouping puts it in a group it is set apart (said in the
    # record, `reference_apart`); a call that puts it on a side by name is refused (sides_name_the_reference).
    reference = list(supplied.get("reference_samples") or [])
    apart = {m: v for v, members in held.items() for m in members if m in reference and not (derived and v == "reference")}
    if apart:
        held = {v: [m for m in members if m not in apart] for v, members in held.items()}
        std = None if unresolved else standard_from_grouping(dataset, held, standard, derived)
    errors.extend(sides_name_the_reference(supplied, reference, given))
    counts = {value: len(members) for value, members in held.items()}
    applied = bool(std and not (treated or comparison) and not given
                   and not any(k in supplied for k in ("conditions", "reference_condition", "selection_conditions")))
    if std:
        if std["similarity"] and "similarity_samples" not in supplied and "similarity_labels" not in supplied and applied:
            supplied["similarity_samples"] = list(std["similarity"].values())
            supplied["similarity_labels"] = {c: m for c, m in std["similarity"].items()}
            generated.update(("similarity_samples", "similarity_labels"))
        if select_pc1 and std["pc1"] and "pc1_samples" not in supplied and applied and not provided_tracks:
            supplied["pc1_samples"] = list(std["pc1"])
            generated.add("pc1_samples")
    if applied:
        # NL-3c: with a registered group column the lab standard's comparison side is every group the treated side does not name,
        # controls included (Nakato 2023 Methods: "others (including control)"). A grouping derived from perturbation targets has
        # no such column (the classes are the vocabulary's): it keeps the one comparison class, as before.
        treated, comparison = list(std["treated"]), ([OTHERS_SIDE] if not derived else list(std["comparison"]))
        supplied["treated_groups"], supplied["comparison_groups"] = treated, comparison
        generated.update(("treated_groups", "comparison_groups"))
    # The side option "one group against all the others, controls included" (NL-3c): comparison_groups=[OTHERS] is every value of the
    # grouping column the treated side does not name and that holds at least one sample once the reference map is set apart.
    if treated and list(comparison or []) == [OTHERS_SIDE]:
        comparison = [v for v, members in held.items() if v not in treated and members]
        supplied["comparison_groups"] = comparison
        others_side = True
        if applied:     # the standard's own comparison side is then this one: the record and the role changes say it so
            std = dict(std, comparison={v: held[v] for v in comparison}, neither={},
                       units=[m for v in [*treated, *comparison] for m in held[v]])
    else:
        others_side = False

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
        merged = [m for members in sides.values() for m in members
                  if str(dataset.samples[m].get("map_kind") or "") == "merged"]
        named = set(treated) | set(comparison)
        return {"column": column, "source": "registry", "registered": counts, **({"derived": True} if derived else {}),
                **({"reference_apart": apart} if apart else {}), **({"others_side": True} if others_side else {}),
                "treated": {v: held[v] for v in treated}, "comparison": {side_comparison: sides[side_comparison]},
                "merged_maps": merged, "neither": {v: n for v, n in counts.items() if v not in named},
                **standard_note()}
    if given:
        chosen = {m for members in given.values() for m in members}
        values = {g: [v for v, members in held.items() if any(m in members for m in group)] for g, group in given.items()}
        used = {v for vs in values.values() for v in vs}
        return {"column": column, "source": "caller", "registered": counts, **({"derived": True} if derived else {}), "members": held,
                **({"reference_apart": apart} if apart else {}),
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


def reference_apart_of_conditions(dataset, supplied, generated, aliases):
    """A selection by condition (no groups) that holds the DRF reference map (reference_samples), as in a call that gives
    reference_condition and conditions: the groups of those conditions as registered, the reference map left out, set as
    the call's groups (generated); returns {sample: condition} of what was set apart, {} when nothing was. The matrices,
    the sides and the interval units then hold every other registered member; the record says what was left out."""
    reference = set(supplied.get("reference_samples") or [])
    if not reference or supplied.get("confirmed_groups") or supplied.get("groups"):
        return {}
    named = lambda c: aliases.get(c, c)
    control = named(supplied.get("reference_condition", dataset.defaults.get("reference_condition")))
    compared = [named(c) for c in supplied.get("conditions") or []] or [
        c for c in dataset.conditions if c != control and not dataset.derived_only(c)]
    held = selected_groups(dataset, {"reference_condition": control, "conditions": compared,
                                     "exclude_samples": supplied.get("exclude_samples")})
    apart = {m: c for c, members in held.items() for m in members if m in reference}
    if apart:
        supplied["groups"] = {c: [m for m in members if m not in reference] for c, members in held.items()}
        generated.add("groups")
    return apart


def sides_name_the_reference(supplied, reference, given):
    """Errors for a call that names the DRF reference map as a member of a side (groups) or as an interval unit
    (the script's treated and control groups): the reference is not compared with itself, and a sample the call named is
    never dropped without saying so, so the call is asked to take it out."""
    out = []
    for group, members in (given or {}).items():
        for m in members:
            if m in reference:
                out.append({"where": f"params.groups.{group}", "what": "the reference map is on a side", "got": m,
                            "hint": f"{m} is the DRF reference map (reference_samples); every other map is read against it, "
                                    f"so it is on neither side. Take it out of groups.{group}, or name another reference map."})
    return out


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


def _compile_query(dataset, store, params, provide, accept, base, lowering, delivery_errors, earlier=None, profile=None,
                   *, batch_off_reason=None, compose_resolution=False, excluded_conversions=frozenset(), parts=None):
    plan = Plan()
    plan.update(accept=accept, base=base, batch_off_reason=batch_off_reason, compose_resolution=compose_resolution,
                dataset=dataset, delivery_errors=delivery_errors, earlier=earlier,
                excluded_conversions=excluded_conversions, params=params, profile=profile,
                # what the compose stage (planner/compose/lower.py) made of the measure includes: the planner reads it from the plan
                library=lowering.library, query=lowering.query, resolution_slots=lowering.resolution_slots,
                measure_checks=lowering.checks, ports=lowering.ports, contexts=lowering.contexts, fixed_params=lowering.fixed_params,
                provide=provide, store=store, parts=parts or [], part_targets=[])
    early = normalise(plan)
    if early is not None:
        return early
    bind(plan)
    expand_fragments(plan)
    prune_depth(plan)
    bind_provided(plan)
    prune_outputs(plan)
    resolve_inputs(plan)
    replan_reason = batch_check(plan)
    if replan_reason:
        # Re-expand with the switch off so liveness, table delivery and receipts agree.
        return _compile_query(dataset, store, params, plan.provide, plan.accept, base, lowering, delivery_errors, earlier,
                              profile, batch_off_reason=replan_reason, compose_resolution=compose_resolution,
                              excluded_conversions=excluded_conversions, parts=parts)
    check_inputs(plan)
    pool_inputs(plan)
    prepare(plan)
    convert(plan)
    run_steps(plan)
    # Precondition skips are resolved after insertion. Replan when one removes a conversion reader.
    skipped_conversions = skipped_readers(plan)
    if skipped_conversions and not (plan.errors or plan.needs or excluded_conversions):
        return _compile_query(dataset, store, params, plan.provide, plan.accept, base, lowering, delivery_errors, earlier,
                              profile, batch_off_reason=batch_off_reason, compose_resolution=compose_resolution,
                              excluded_conversions=skipped_conversions, parts=parts)
    return report(plan)
