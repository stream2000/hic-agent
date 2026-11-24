"""Stage A of the planner: the request is normalised (aliases, bin size, list/scalar names, profile, groups, switches).

Moved out of `compiler._compile_query` unchanged (phase 2.1-a of the stage-2 split); CHANGELOG-S2.md maps the
old line ranges to the functions here."""

import json

from . import rules

# the names a caller gives once for a composed template, whose families each have their own <family>_<name>
PLAIN_NAMES = ("chroms", "reference_condition")


def normalise(plan):
    """Normalise the request (B01-B12 of the former `_compile_query`; CHANGELOG-S2.md).

    Reads its inputs from `plan` and writes what later code uses back to it; the body is the old code unchanged."""
    from ..compiler import (
        ASKED, REGION_FORMS, _refused, _typed, lab_standard, reference_apart_of_conditions,
        registered_sides, slot_kinds)
    accept, compose_resolution, dataset = plan.accept, plan.compose_resolution, plan.dataset
    delivery_errors, params = plan.delivery_errors, plan.params
    profile, provide = plan.profile, plan.provide
    library, query = plan.library, plan.query
    errors, needs, checks = list(delivery_errors), [], []
    # what the caller's parts point at (DESIGN-2.3B): typed targets resolved against the dataset; nothing else here reads them
    if plan.parts:
        from . import part_targets
        plan.part_targets = part_targets.resolve(plan.parts, dataset)
    # the checks the dataset's registry lets through by default (defaults.accept), with the call's own accept: said as
    # such where they matter (receipt default_accept, the top of the answer, the plan page)
    supplied, provide, accept = params or {}, provide or {}, set(accept or []) | set(dataset.defaults.get("accept") or [])
    declarations = query.get("parameters", {})
    values, sources, pending = {}, {}, {}
    parameter_basis = {}
    # where a value in `supplied` came from when it was not the caller's: {name: record row (origin, inputs, ...)}; written
    # at the place that sets the value, read by bind when it binds the name. `alternatives`: what a rule did not apply to a
    # parameter it left alone ({name: [{value, origin, why}]}).
    origins, alternatives = {}, {}
    aliases = {alias: name for name, spec in dataset.conditions.items() for alias in spec.get("aliases", [])}
    # The user's wording and the registered name are the same condition: a group keyed by a
    # registered alias is renamed to the registered name (Control) once, here.
    supplied = dict(supplied)
    # a common `bin_size` over a composed template goes to the families' resolution slots (rules.common_bin_size); the
    # composer gives each family's slots with what its fragment declares of them
    families, alone = rules.bin_size_families(plan.resolution_slots if compose_resolution else {}, declarations)
    map_bin_size = bool(families) and "bin_size" in supplied
    if map_bin_size:
        shared_bin = supplied.pop("bin_size")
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
    # A plain `chroms` or `reference_condition` over a composed template that has none of its own (each family renamed it
    # <family>_<name>) goes to every family's parameter of that name; a family-specific name the call gives wins (I-full B2,
    # code audit row 14: four sessions were refused `chroms` as unknown and retyped 23 chromosomes under the new names).
    if str(query.get("name", "")).startswith("composed-") and any(n in supplied and n not in declarations for n in PLAIN_NAMES):
        from .compose import Composer
        prefixes = Composer(library).family_prefixes
        for plain in [n for n in PLAIN_NAMES if n in supplied and n not in declarations]:
            reached = [d for d in declarations if any(d == prefix + plain for prefix in prefixes) and d not in supplied]
            if reached:
                value = supplied.pop(plain)
                for name in reached:
                    supplied[name] = value
                    given_as[name] = f"{plain}, applied to: {', '.join(reached)}"
    bin_size_mapping = None
    if map_bin_size:
        mapped = rules.apply("common_bin_size", {}, size=shared_bin, supplied=supplied, declarations=declarations,
                             families=families, alone=alone)
        if mapped.get("error"):
            errors.append(mapped["error"])
        else:
            bin_size_mapping = mapped["mapping"]
            for row in mapped["rows"]:
                supplied[row["name"]], given_as[row["name"]] = row["value"], row["given_as"]
                origins[row["name"]] = {"origin": "rule:common_bin_size", "inputs": row["inputs"]}
            alternatives.update(mapped["alternatives"])
    # A list concept is one parameter under two names (window / windows): measure pages write the concept's name, a
    # flow's block variable its list name. A call may give either; the template's own name gets the value (a single
    # value becomes a one-element list for the list name, a one-element list a single value for a scalar name).
    from ..measure_schema import CONVENTION, _concepts, call_value, check_call, parameter_levels
    concepts = _concepts(library.root)
    levels = parameter_levels(library, query)
    reasons = {}
    for name in [n for n in supplied if n not in declarations]:
        concept = concepts.get(name) or {}
        pair = {concept.get("name"), concept.get("list")} - {None, name}
        other = next(iter(pair), None)
        if not other or other not in declarations or other in supplied:
            continue
        value = supplied.pop(name)
        if levels.get(other, (None,))[0] == CONVENTION:
            value, reasons[other] = call_value(value)
        if other == concept.get("list"):
            value = value if isinstance(value, list) else [value]
        elif isinstance(value, list) and len(value) == 1 and "list" not in str(declarations[other].get("type", "")):
            value = value[0]
        supplied[other] = value
        given_as[other] = name
    # a concept that lists its values (type list[string]) and says `accepts_scalar: true` also takes one value as a one-element list
    # (domains_from: each_condition as before the parameter became a list of readings): never a type error for the older form
    for name, value in list(supplied.items()):
        if (isinstance(value, str) and (concepts.get(name) or {}).get("accepts_scalar")
                and str((declarations.get(name) or {}).get("type")) == "list[string]"):
            supplied[name] = [value]
    for name in supplied:
        if name not in reasons and levels.get(name, (None,))[0] == CONVENTION:
            supplied[name], reasons[name] = call_value(supplied[name])
    profile_values = (profile or {}).get("values") or {}
    for name in profile_values:
        if name not in supplied:
            origins[name] = {"origin": f"preset:{profile['name']}", "inputs": {"params": {"preset": profile["name"]}}}
    supplied = {**profile_values, **supplied}
    fixed = plan.fixed_params
    errors.extend(check_call(library, query, supplied))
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
    # A switch the template marks `enabled_by: [names]` (parameters or inputs) is turned on when the call gives one of them
    # and leaves the switch itself out (rules.enabled_by); done before the registry roles fill anything.
    for row in rules.apply("enabled_by", supplied, supplied=supplied, provide=provide, declarations=declarations)["rows"]:
        supplied[row["name"]] = row["value"]
        parameter_basis[row["name"]] = row["why"]
        origins[row["name"]] = {"origin": "rule:enabled_by", "inputs": row["inputs"]}
    # the lab standard's PC1 representatives are chosen only when the switch whose branch reads pc1_samples is on
    select_pc1 = all("enabled" in (supplied.get(name) or [])
                     for name, spec in declarations.items() if "pc1_samples" in (spec.get("enabled_by") or []))
    # a template with two sides (treated_groups) takes them from the registry's own grouping
    before = set(generated)
    sides = registered_sides(dataset, supplied, errors, needs, generated, lab_standard(library, query),
                             provided_tracks=bool(provide.get("drf_tracks")),
                             select_pc1=select_pc1) if "treated_groups" in declarations else None
    for name in set(generated) - before:
        origins[name] = {"origin": "rule:registered_sides", "inputs": {"facts": ["registry.roles"]}}
    # A registered time axis with several times inside one condition: the default grouping is
    # condition x time (group names generated from the facts); the caller's groups win.
    if "groups" in declarations and not (supplied.get("confirmed_groups") or supplied.get("groups")):
        timed = rules.apply("time_groups", supplied, dataset=dataset, aliases=aliases)
        if timed["value"]:
            supplied["groups"] = timed["value"]
            generated.add("groups")
            origins["groups"] = {"origin": "rule:time_groups", "inputs": timed["inputs"]}
            if timed["narrowed"]:
                narrowed.update(("groups", "conditions"))
            if "conditions" in timed:
                supplied["conditions"] = timed["conditions"]["value"]
                origins["conditions"] = {"origin": "rule:time_groups", "inputs": {
                    "params": {"conditions": timed["conditions"]["was"]}, "facts": ["registry.time_axis"]},
                    "changed_from": {"value": timed["conditions"]["was"], "origin": "caller", "by": "rule:time_groups"}}
    # only a pipeline that takes groups gets generated ones (another may use reference_samples for something else)
    if "reference_samples" in declarations and "groups" in declarations:
        before = set(generated)
        apart = reference_apart_of_conditions(dataset, supplied, generated, aliases)
        for name in set(generated) - before:
            origins[name] = {"origin": "rule:reference_apart", "inputs": {"facts": ["registry.roles"]}}
        if apart:
            sides = {**(sides or {}), "reference_apart": apart}
    groups = supplied.get("confirmed_groups") or supplied.get("groups") or {}
    # The confirmed grouping is the single source: treated conditions follow from it.
    if groups and "conditions" in declarations and "conditions" not in supplied:
        found = rules.apply("conditions_from_groups", supplied, dataset=dataset, aliases=aliases)
        if found["value"] is not None:
            supplied["conditions"] = found["value"]
            (generated or derived).add("conditions")
            origins["conditions"] = {"origin": "rule:conditions_from_groups", "inputs": found["inputs"]}

    outside_assembly = {}   # {(chroms parameter, assembly): names every input matrix has that the assembly table lacks}

    def issue(where, what, **extra):
        if "options" in extra and "hint" not in extra:
            extra["hint"] = f"{where}={extra.get('got')!r} matches nothing; values allowed: {extra['options']!r}."
        errors.append({"where": where, "what": what, **extra})

    def unsupported_value(where, name, value, choices):
        details = {"got": value, "options": choices}
        if name == "signal_track" and "registered" in choices and isinstance(value, str):
            record = getattr(dataset, "external_sets", {}).get(value, {})
            if record.get("type") == "signal_track":
                from .coverage import caller_inputs
                slots = [slot for slot, spec in query["inputs"].items() if "signal_track" in slot_kinds(spec["type"])]
                selectors = caller_inputs(query)
                parameters = {"signal_track": "registered"}
                if len(slots) == 1 and len(selection := selectors.get(slots[0], [])) == 1:
                    parameters[selection[0]] = [value]
                    binding = f"params={json.dumps(parameters)}"
                elif len(slots) == 1:
                    binding = f"params={json.dumps(parameters)}, provide={json.dumps({slots[0]: value})}"
                else:
                    binding = f"params={json.dumps(parameters)} and bind {value!r} to the signal input"
                kind = "BigWig set" if record.get("adapter") == "signal_bigwig" else "signal set"
                details["hint"] = (f"{value!r} is a registered {kind}. Accepted values for {name} are "
                                   f"{', '.join(map(str, choices))}. To bind the set, use {binding}.")
        issue(where, "unsupported parameter value", **details)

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

    def list_sibling(where, value):
        """For a list given to a scalar caller parameter: the template's list parameter that holds values of the same
        concept (the concept's own list name, window -> windows, or a list concept whose `of` is it: scale_windows of
        window), as a hint sentence; '' when there is none."""
        name = where.removeprefix("params.")
        if not isinstance(value, list) or not where.startswith("params.") or "." in name:
            return ""
        concept = concepts.get(name) or {}
        own = {name, concept.get("name")} - {None}
        found = [p for p, spec in declarations.items()
                 if p not in own and isinstance(spec, dict) and str(spec.get("type", "")).startswith("list")
                 and (p == concept.get("list") or (concepts.get(p) or {}).get("of") in own)]
        if not found:
            return ""
        means = (concepts.get(found[0]) or {}).get("means") or ""
        return (f" A list of {name} values goes in {found[0]}" + (f" ({means.rstrip('.')})" if means else "")
                + f": give {name} one value and {found[0]}={json.dumps(value)}.")

    def normalize(value, kind, where, condition_list=False):
        valid = _typed(value, kind)
        if valid is None:
            issue(where, "unknown parameter type", got=kind)
            return value
        if not valid:
            form = REGION_FORMS.get(kind) if isinstance(kind, str) else None
            issue(where, "wrong parameter type", got=value, expected=kind,
                  got_type=type(value).__name__,
                  hint=(f"{where} should be {kind!r}: {form}; got {type(value).__name__} {value!r}." if form else
                        f"{where} should be {kind!r}; it is {type(value).__name__}: {value!r}. Change this parameter."
                        + list_sibling(where, value)))
            return value
        if isinstance(kind, str) and kind.startswith("list["):
            return [normalize(v, kind[5:-1], where, condition_list=True) for v in value]
        if kind == "condition":
            if value in groups:
                return value
            canonical = aliases.get(value, value)
            if canonical in (groups or dataset.conditions):
                return canonical
            registered = list(dataset.conditions)
            options = list(groups) if groups else registered
            names = options or ["<condition name>"]
            example = names[:2] if condition_list else names[0]
            arg = json.dumps({where.rpartition(".")[2]: example}, ensure_ascii=False)
            choices = (f"Available groups: {json.dumps(options, ensure_ascii=False)}. "
                       if options != registered else "")
            issue(where, "unknown condition", got=value, options=options,
                  hint=f"{value!r} is unknown. Dataset conditions: {json.dumps(registered, ensure_ascii=False)}. {choices}"
                       f"Use {'a list of names' if condition_list else 'one name'} in {where}, e.g. {arg}."
                       + sample_as_condition(where, value))
            return value if groups else canonical
        if kind == "sample" and value not in dataset.samples:
            issue(where, "unknown sample", got=value, options=dataset.options("sample"))
        return value
    plan.update(accept=accept, bin_size_mapping=bin_size_mapping, checks=checks, concepts=concepts,
                declarations=declarations, derived=derived, errors=errors, fixed=fixed, generated=generated,
                given_as=given_as, groups=groups, issue=issue, library=library, narrowed=narrowed, needs=needs,
                normalize=normalize, outside_assembly=outside_assembly, parameter_basis=parameter_basis,
                pending=pending, provide=provide, query=query, reasons=reasons, sides=sides, sources=sources,
                supplied=supplied, unsupported_value=unsupported_value, values=values,
                record={}, supplied_origin=origins, alternatives=alternatives, readings=[], reading_options={})
