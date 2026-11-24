"""Lower registered measures and comparisons to ordinary query steps: the compose stage of a plan.

Moved from `hicagent/measure_plan.py` (stage 2.4-f). `lower_measure_plan` returns the `Lowering`; the planner reads what the composer
filled in it (resolution slots, measure checks, ports, contexts, fixed values) from the `Plan` (compiler._compile_query sets them)."""

from dataclasses import dataclass, field

from ...candidate_measures import expand_candidates
from ...composing import errors
from ...delivers import merge_measure_delivers
from ...param_use import refs, rename_default
from ...schema import sha256_json
from ...value_expansion import available_name, included_name, replace_parameters, slot_kinds, walk_steps
from .. import rules
from . import Composer


@dataclass
class Lowering:
    """The effective query and the bindings that give its generated steps meaning.

    Candidates are keyed by authored script step id, ports by logical alias.port,
    checks by generated fragment name, and contexts and fixed values by lifted
    parameter name. own_delivers is the authored list before delivery expansion.
    """

    library: object
    query: dict
    candidates: dict = field(default_factory=dict)
    ports: dict = field(default_factory=dict)
    checks: dict = field(default_factory=dict)
    contexts: dict = field(default_factory=dict)
    fixed_params: dict = field(default_factory=dict)
    own_delivers: list | None = None
    delivered: dict = field(default_factory=dict)
    resolution_slots: dict = field(default_factory=dict)
    measure_bindings: dict = field(default_factory=dict)


def _map_references(value, names):
    if isinstance(value, dict):
        return {**value, "from": _map_references(value["from"], names)}
    if isinstance(value, list):
        return [_map_references(item, names) for item in value]
    return names.get(value, value)


def _parameter_bindings(plan, declarations, given, authored, prefix, settings):
    parameters = plan.query["parameters"]
    # Defaults may read an explicitly bound parameter declared later in the fragment.
    fixed = {"measures": declarations["measures"].get("default")} if "measures" in declarations else {}
    renamed = {}
    for key, value in {**fixed, **given}.items():
        if isinstance(value, str) and value.startswith("$"):
            renamed[key] = value[1:]
            continue
        name = available_name(f"{prefix}_{key}", parameters, prefix)
        parameters[name] = {**declarations[key], "default": value, "dataset_default": False}
        plan.fixed_params[name] = value
        renamed[key] = name
    for key, spec in declarations.items():
        if key in renamed:
            continue
        reads = rules.all_reads_for(spec, plan.library) | refs(spec.get("requires"))
        dependencies = {p: renamed[p] for p in reads if p in renamed and renamed[p] != p}
        signature = (key, sha256_json([spec, dependencies]))
        if key in authored and not dependencies:
            name = key
        elif signature in settings:
            name = settings[signature]
        else:
            name = available_name(key, parameters, prefix)
            parameters[name] = dict(spec)
            if name != key:
                parameters[name]["dataset_key"] = spec.get("dataset_key", key)
            settings[signature] = name
        renamed[key] = name
    expressions = {key: "$" + name for key, name in renamed.items()}
    changed = {key for key, name in renamed.items() if key != name}
    for key, name in renamed.items():
        if key in given or name in authored:
            continue
        spec = parameters[name]
        if "requires" in spec:
            spec["requires"] = replace_parameters(declarations[key]["requires"], expressions)
        if "logbin_ranges" in spec:
            spec["logbin_ranges"] = replace_parameters(declarations[key]["logbin_ranges"], expressions)
        if "default_from" in spec:
            spec["default_from"] = rename_default(declarations[key]["default_from"], renamed)
            if rules.all_reads_for(declarations[key], plan.library) & changed:
                plan.contexts[name] = renamed
    return expressions, renamed


def _input_bindings(inputs, authored, declarations, bound, expressions, path):
    bindings = dict(bound)
    for slot, spec in declarations.items():
        if slot in bound:
            continue
        if slot in authored and slot_kinds(inputs[slot]["type"]) <= slot_kinds(spec["type"]):
            name = slot
        else:
            lifted = replace_parameters(spec, expressions)
            if "replaces" in lifted:
                lifted["replaces"] = ".".join((*path, lifted["replaces"]))
            name = slot if inputs.get(slot) == lifted else next(
                (k for k, v in inputs.items() if v == lifted), available_name(slot, inputs, "_".join(path)))
            inputs.setdefault(name, lifted)
        if "replaces" not in spec:
            bindings[slot] = name
    return bindings


def _lower_group(plan, authored, compose, fragments, settings, path, members, references, resolved, comparison, caller):
    first = members[0]
    alias = first["as"]
    group_path = (*path, alias)
    full = [step for step in members if step["include"].get("deliver")]
    names = list(dict.fromkeys(included_name(step, 'measure') for step in members))
    bound = first.get("bind") or {}
    fragment_name = "_measure_" + sha256_json([authored.get("name"), group_path, names])[:16]
    request = {"name": fragment_name, "question": authored.get("question") or ", ".join(names), "measures": names}
    if full:
        if path or bound or first.get("params") or "when" in first:
            raise ValueError("Full measure delivery uses top-level includes with default bindings. "
                             "Export ports from a bound or conditional measure include.")
        entries = [step["include"].get("entry", included_name(step, 'measure')) for step in full]
        request = {**request, **authored, **caller, "measures": entries}
    if comparison:
        request["comparison"] = comparison
    if bound:
        request["bind"] = list(bound)
    result = compose(request)
    if result["problems"]:
        raise ValueError("; ".join(row["where"] + ": " + row["what"] + (". " + row["hint"] if row.get("hint") else "")
                                   for row in errors(result)))

    fragment = result["query"]
    if full:
        # The full delivery's steps supply the flow's top-level selections,
        # declarations and tables. Port consumers read these same steps.
        if plan.delivered:
            raise ValueError("Full delivery requires one group with a common comparison. Export bound ports separately.")
        plan.delivered = fragment
        plan.resolution_slots = result.get("resolution_slots") or {}
        plan.measure_bindings = result.get("measure_bindings") or {}
        for field in ("parameters", "parameter_aliases", "inputs", "depth_rule"):
            plan.query[field] = {**(fragment.get(field) or {}), **plan.query[field]}
        for key, spec in fragment["parameters"].items():
            settings[(key, sha256_json([spec, {}]))] = key
        additional = []
        for step in members:
            logical, name = step["as"], included_name(step, 'measure')
            name = result["resolved"].get(name, name)
            if name not in result["ports"]:
                if step in full:
                    raise ValueError(f"{logical}: full delivery did not resolve ports for {name}")
                additional.append(step)
                continue
            targets = result["ports"][name]
            resolved[logical] = (name, logical, targets.keys())
            for port, output in targets.items():
                source = f"{logical}.{port}"
                spec = fragment["outputs"][output]
                references[source] = spec["from"]
                plan.ports[source] = {"measure": name, "type": spec["type"], "from": spec["from"], "output": output}
        return fragment["steps"], additional

    fragment["kind"] = "fragment"
    fragments[fragment_name] = fragment
    aliases = fragment.get("parameter_aliases", {})
    given = {aliases.get(k, k): v for k, v in (first.get("params") or {}).items()}
    unknown = given.keys() - fragment["parameters"].keys()
    if unknown:
        raise ValueError(f'{alias}: unknown measure parameter {", ".join(sorted(unknown))}')
    values, renamed = _parameter_bindings(plan, fragment["parameters"], given, authored.get("parameters") or {},
                                          "_".join(group_path), settings)
    bindings = _input_bindings(plan.query["inputs"], authored.get("inputs") or {}, fragment["inputs"], bound,
                               values, group_path)
    for key, rule in (fragment.get("depth_rule") or {}).items():
        name = renamed[key]
        if name not in plan.fixed_params:
            plan.query["depth_rule"].setdefault(name, {}).update(rule)
            plan.contexts[name] = renamed

    auto = [entry for entry in result["entries"] if entry.get("auto")]
    measures = plan.query["measures"]
    measures.extend(entry for entry in auto if entry not in measures)
    output_types = {name: spec["type"] for name, spec in fragment["outputs"].items()}
    plan.checks[fragment_name] = {output: output_types[output] for entry in auto
                                  for output in fragment["measure_outputs"][entry["measure"]]}
    for step in members:
        logical, name = step["as"], included_name(step, 'measure')
        name = result["resolved"].get(name, name)
        targets = result["ports"][name]
        resolved[logical] = (name, logical, targets.keys())
        for port, output in targets.items():
            source = f"{logical}.{port}"
            target = f"{alias}.{output}"
            references[source] = target
            plan.ports[".".join((*path, source))] = {
                "measure": name, "type": output_types[output], "from": ".".join((*path, target))}
        for key, param in renamed.items():
            plan.query["parameter_aliases"][".".join((*path, logical, key))] = param
    return [{**first, "include": fragment_name, "bind": bindings, "params": values}], []


def _rewrite_bindings(step, references):
    if "bind" in step:
        step["bind"] = {k: _map_references(v, references) for k, v in step["bind"].items()}
    if "in" in step:
        incoming = step["in"]
        step["in"] = ({k: _map_references(v, references) for k, v in incoming.items()} if isinstance(incoming, dict)
                      else _map_references(incoming, references))
    for key in ("for_each", "passthrough_single"):
        if step.get(key):
            step[key] = _map_references(step[key], references)
    return step


def _lower_comparison(step, name, asset, resolved, references):
    alias = step["as"]
    measures = step["bind"]["measures"]
    for measure in measures:
        if measure not in resolved:
            raise ValueError(f"{alias}: unknown measure alias {measure}")
    recipe = asset.comparison_steps(name, [resolved[m] for m in measures], step.get("params") or {})
    return {"id": alias, "steps": [_rewrite_bindings(dict(child), references) for child in recipe["steps"]],
            "outputs": recipe["outputs"]}


def _lower_steps(plan, authored, asset, fragments, settings, steps, outputs, caller, path=()):
    groups, replacements, references, resolved = {}, {}, {}, {}
    comparisons = {}
    for step in steps:
        if name := included_name(step, 'comparison'):
            for alias in step['bind']['measures']:
                if comparisons.setdefault(alias, name) != name:
                    raise ValueError(f"{alias}: use a separate measure alias for each comparison")
    for step in steps:
        if included_name(step, 'measure'):
            signature = sha256_json([step.get("params") or {}, step.get("bind") or {}, step.get("when"), comparisons.get(step["as"])])
            groups.setdefault(signature, []).append(step)
    for members in groups.values():
        comparison = comparisons.get(members[0]["as"])
        steps_for_group, additional = _lower_group(plan, authored, asset.compose, fragments, settings,
                                                    path, members, references, resolved, comparison, caller)
        replacements.update({step["as"]: [] for step in members})
        replacements[members[0]["as"]] = steps_for_group
        if additional:
            remaining, _ = _lower_group(plan, authored, asset.compose, fragments, settings,
                                         path, additional, references, resolved, comparison, caller)
            replacements[additional[0]["as"]].extend(remaining)

    lowered = []
    for original in steps:
        if name := included_name(original, 'comparison'):
            lowered.append(_lower_comparison(original, name, asset, resolved, references))
            continue
        for step in replacements.get(original.get("as"), [original]):
            step = dict(step)
            if "steps" in step and original.get("as") not in replacements:
                step["steps"], step["outputs"] = _lower_steps(
                    plan, authored, asset, fragments, settings, step["steps"], step.get("outputs", {}),
                    caller, (*path, step["id"]))
            lowered.append(_rewrite_bindings(step, references))
    return lowered, {k: _map_references(v, references) for k, v in outputs.items()}


def lower_measure_plan(library, query, *, params=None, provide=None):
    """Make the one lowering used to compile, version and deliver a request.

    Explicit caller selectors and provided inputs take precedence over composed port bindings.
    """
    query, candidates = expand_candidates(library, query)
    if not any(included_name(s, "measure") or included_name(s, "comparison") for s in walk_steps(query.get("steps", ()))):
        return Lowering(library, query, candidates=candidates)

    inputs = dict(query.get("inputs") or {})
    lowered = {**query, "inputs": inputs, "parameters": dict(query.get("parameters") or {}),
               "parameter_aliases": dict(query.get("parameter_aliases") or {}),
               "measures": list(query.get("measures") or []),
               "depth_rule": {name: dict(rule) for name, rule in (query.get("depth_rule") or {}).items()}}
    own_delivers = (library.own_delivers[query["name"]] if query is library.queries.get(query.get("name"))
                    else query.get("delivers"))
    plan = Lowering(library, lowered, candidates=candidates, own_delivers=own_delivers)
    fragments = {}
    caller = {"selected": list(params or {}), "provided": list(provide or {})}
    lowered["steps"], lowered["outputs"] = _lower_steps(plan, query, Composer(library), fragments, {},
                                                         query["steps"], query.get("outputs", {}), caller)
    if full := plan.delivered:
        outputs = lowered["outputs"]
        lowered["outputs"] = dict(full["outputs"])
        named = lowered["measure_outputs"] = {name: list(ports) for name, ports in full["measure_outputs"].items()}
        if full.get("control_addons"):
            lowered["control_addons"] = {name: list(ports) for name, ports in full["control_addons"].items()}
        for name, spec in outputs.items():
            alias, _, port = spec["from"].partition(".")
            if name in lowered["outputs"]:
                name = available_name(f"{alias}_{port}", lowered["outputs"])
            lowered["outputs"][name] = spec
            if alias in candidates:
                named.setdefault(candidates[alias]["name"], []).append(name)
        if candidates:
            declaration = lowered["parameters"]["measures"]
            asked = declaration.get("default") or list(full["measure_outputs"])
            declaration["default"] = list(dict.fromkeys([*asked, *(c["name"] for c in candidates.values())]))
        lowered["measures"] = [*full["measures"], *lowered["measures"]]
        lowered["limits"] = full["limits"]
        shared = merge_measure_delivers(full.get("delivers") or [])
        plan.own_delivers = lowered["delivers"] = [*shared, *(plan.own_delivers or [])]

    inputs = lowered["inputs"]
    for name, spec in inputs.items():
        if spec.get("replaces") in plan.ports:
            inputs[name] = {**spec, "replaces": plan.ports[spec["replaces"]]["from"]}
    if fragments:
        plan.library = library.with_fragments(fragments)
    return plan
