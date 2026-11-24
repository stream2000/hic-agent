"""Stage C of the planner: fragments are expanded into a flat step list; provided objects replace declared inputs.

Moved out of `compiler._compile_query` unchanged (phase 2.1-a of the stage-2 split); CHANGELOG-S2.md maps the
old line ranges to the functions here."""

from copy import deepcopy
from pathlib import Path
import json


def _expand(library, query, base, errors, bind_parameter, default_parameter=None, prefix="", bindings=None, parameters=None, stack=(), exported=None, unbound=None, origins=None,
            scope=(), bound=None, overrides=None, notes=None, labels=None, switched_off=None, drawn=None, empty=None,
            scopes=None, read=None, measure_checks=None, later_copies=None, unapplied=None, inherited_switches=None,
            depth_scopes=None, seed_source=None):
    from ..compiler import (
        _count, _dependency_order, _empty_needed, _off, _optional, _origin, _override_paths, _refs, _slot,
        _unbound_input, _when, expand_values, include_bindings, input_refs, map_binding, replace_parameters,
        slot_kinds, when_switches)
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
    if depth_scopes is not None and query.get("measure_outputs"):
        for name, measures in (query.get("depth_rule") or {}).items():
            source = origins.get(name)
            if source in depth_scopes:
                depth_scopes[source].append((prefix, query, measures))
    for choices in query.get("exclusive_parameters", []):
        active = [name for name in choices if parameters.get(name) and not _refs(parameters[name])]
        if len(active) > 1:
            names = " or ".join(active)
            problem = {"where": "params", "what": f"Choose one of {names}.", "got": active}
            if problem not in errors:
                errors.append(problem)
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
    def sweep_error(where, what):
        errors.append({"where": where, "what": what})

    for original in expand_values(query["steps"], parameters, bind_parameter, sweeps,
                                  None if prefix else later_copies, issue=sweep_error):
        alias = original.get("as", original.get("id", "")).rsplit(".", 1)[-1]
        chain = (*scope, *original.get("_scope", ()), ("include" if "include" in original else "step", alias))
        here = {**bound, **original.get("_bound", {})}
        seed = seed_source
        if depth_scopes is not None:
            seed = _origin(original.get("_bound_from", {}).get("seed"), origins) or seed_source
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
        active_switches = dict(inherited_switches or {})
        for switch in when_switches(original.get("when")):
            origin = origins.get(switch)
            current = parameters.get(switch)
            if isinstance(origin, str) and origin.startswith("$") and isinstance(current, (str, list)):
                active_switches[origin[1:]] = [] if isinstance(current, list) else ""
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
                                 measure_checks=measure_checks, unapplied=unapplied, inherited_switches=active_switches,
                                 depth_scopes=depth_scopes, seed_source=seed,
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
                              "cost_switches": active_switches,
                              **({"seed_source": seed} if depth_scopes is not None and seed in depth_scopes else {}),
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
        from ..measure_schema import CONVENTION, call_value, convention_details, same_value
        for key, value in (overrides or {}).get("values", {}).items():
            path, _, param = key.rpartition(".")
            owned = overrides.get("owned", {}).get((step.get("operator"), param))
            conventional = owned and owned[0] == CONVENTION
            if path not in _override_paths(chain) and not (conventional and path == step.get("operator")):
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
            elif owned and owned[0] == "locked" and not same_value(value, owned[2].get("default")):
                from ..measure_schema import refusal
                errors.append({"where": "params." + key, "what": f"locked by the measure {owned[1]}",
                               "got": value, "hint": refusal(f"{step.get('operator')}.{param}", owned[0], owned[1],
                                                             owned[2], library.root)})
            elif not conventional and param in raw and not _refs(raw[param]):
                errors.append({"where": "params." + key, "what": "fixed by the template", "got": value, "fixed": raw[param],
                               "hint": f"{param} of step {step['id']} is fixed to {json.dumps(raw[param], ensure_ascii=False)}; "
                                       "this is a reviewed choice of the template and the caller cannot change it; for another value, use another template or compose a flow."})
            else:
                if conventional:
                    value, reason = call_value(value)
                    entry = owned[2]
                    default = entry.get("default")
                    details = {} if same_value(value, default) else convention_details(entry, value, default, reason)
                    overrides.setdefault("conventions", {})[key] = (value, f"{step['operator']}.{param}", details)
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


def expand_fragments(plan):
    """Expand the fragments into a flat step list (B29 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        _expand)
    base, bind_parameter, default_parameter = plan.base, plan.bind_parameter, plan.default_parameter
    depth, dotted, errors = plan.depth, plan.dotted, plan.errors
    later_copies, library = plan.later_copies, plan.library
    query, unapplied, values = plan.query, plan.unapplied, plan.values
    exported, unbound, notes, labels, switched_off, scopes, read = {}, {}, {}, {}, {}, {}, set()
    overrides = {"values": dotted, "used": set(), "paths": set(), "query_values": values} if dotted else None
    if overrides:
        from ..measure_schema import owned_operator_params
        overrides["owned"] = owned_operator_params(library, query)
    depth_scopes = {"$" + name: [] for name, plan in (depth or {}).items() if plan["automatic"]}
    steps = _expand(library, query, base, errors, bind_parameter, default_parameter, stack=(query.get("name"),),
                    exported=exported, unbound=unbound, overrides=overrides, notes=notes, labels=labels,
                    switched_off=switched_off, scopes=scopes, read=read, measure_checks=plan.measure_checks,
                    later_copies=later_copies, unapplied=unapplied, depth_scopes=depth_scopes or None)
    plan.update(depth_scopes=depth_scopes, exported=exported, labels=labels, notes=notes, overrides=overrides,
                read=read, scopes=scopes, steps=steps, switched_off=switched_off, unbound=unbound)


def bind_provided(plan):
    """Bind the objects the call provided (B31 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        replaced_output)
    exported, issue, library = plan.exported, plan.issue, plan.library
    provide, query, steps = plan.provide, plan.query, plan.steps
    typed_ref = plan.typed_ref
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
            replacements.update((typed_ref(ref, query["inputs"][slot]["type"]), slot)
                                for ref in exported.get(source, [source]))
    step_names = {s["id"] for s in steps}
    # A provided object may replace one named output of a step (step.output), e.g. the expected
    # table of contact_decay; the step itself is then dropped if nothing else uses it.
    for name in sorted(replacements.keys() - step_names):  # B23: sorted
        if name.rpartition(".")[0] in step_names:
            continue
        issue("inputs." + replacements[name] + ".replaces", "unknown replaced step", got=name)
    plan.update(replacements=replacements, step_inputs=step_inputs)
