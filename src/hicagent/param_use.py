"""Which template parameters are read, statically (whole asset set) and in one compiled plan.

A parameter declared by a template and read by nothing is a silent no-op: a caller who gives it gets the same
result and a reply that lists the value as used. Two views:

- `unread(templates)`: for every template and fragment, the declared parameters no step can read. A parameter is
  read when its `$name` appears in a step that can run (its params, `when`, `for_values`), in the select of an input
  such a step takes, in an output's `when` or in `requires`; when a `delivers:` item's `when` names it; when a read
  parameter's default reads it (`param:<name>`, `param_or:<name>:<rule>`, `chroms_of:<name>`, `min_items:<n>:<name>`; a default taken from the dataset or the
  external sets reads the selected conditions); when an include inherits it (the child declares the same name, the
  include does not set it) and the child reads it; or when the engine reads it by name (ENGINE_READ). A step can
  run unless its `when` is off whatever the caller gives: a switch an including template fixes to a literal
  (`params: {deg_sets: []}`) is that value inside the include. tests/core/engine/test_parameter_checks.py holds the asset sets
  to none.
- In one plan (compiler.unused_parameters, the receipt's `unused_params`): the top parameters that no live step,
  used input select, evaluated switch or sweep reads; for example a parameter only a switched-off branch reads.
"""
import json

# Read by the engine itself, by name: every selection (compiler.selected_groups, dataset.select) and the measures asked.
ENGINE_READ = {"groups", "confirmed_groups", "exclude_samples", "rebalance_samples", "converted_balance", "measures",
               "group_column", "treated_groups", "comparison_groups"}  # measures: compiler.asked_outputs; the three: compiler.registered_sides
LOOP_DEFAULT_OPERANDS = {"loops.reference_caller": ("view",),
                         "loops.hiccups_cooler_calls": ("view", "bin_size")}


def loop_default_operands(origin):
    """Resolve the names of the view and, for cooler HiCCUPS, the analysis resolution."""
    rule, *bound = origin.split(":")
    defaults = LOOP_DEFAULT_OPERANDS.get(rule, ())
    return dict(zip(defaults, [*bound, *defaults[len(bound):]]))


def default_view(origin):
    """The view parameter read by a view-dependent default rule."""
    if origin.startswith("param_or:"):
        return default_view(origin.split(":", 2)[2])
    return loop_default_operands(origin).get("view")


def rename_default(origin, names):
    """Rename the parameter operands in a registered default expression."""
    if origin.startswith("dataset.matrix_format_choice:"):
        head, bin_name, mapping = origin.split(":", 2)
        return ":".join([head, names.get(bin_name, bin_name), mapping])
    if origin.startswith("assembly.view:"):
        head, recipe, mapping = origin.split(":", 2)
        return ":".join([head, names.get(recipe, recipe), mapping])
    if origin.startswith("param_or:"):
        head, name, rule = origin.split(":", 2)
        return ":".join([head, names.get(name, name), rename_default(rule, names)])
    if operands := loop_default_operands(origin):
        renamed = [names.get(param, param) for param in operands.values()]
        rule = origin.partition(":")[0]
        return rule if tuple(renamed) == LOOP_DEFAULT_OPERANDS[rule] else ":".join([rule, *renamed])
    if origin.startswith("dataset.shared_resolution_near:") and "?" in origin:
        rule, condition = origin.split("?", 1)
        name, target = condition.split(":", 1)
        return f"{rule}?{names.get(name, name)}:{target}"
    parts = origin.split(":")
    if parts[0] in ("param", "chroms_of", "min_items", "dataset.registered_boundaries") and len(parts) > 1:
        start = 2 if parts[0] == "min_items" else 1
        parts[start:] = [names.get(name, name) for name in parts[start:]]
    return ":".join(parts)


def refs(value):
    """Names a value reads as `$name` (a dotted `$a.b` reads `a`)."""
    if isinstance(value, str):
        return {value[1:].split(".")[0]} if value.startswith("$") else set()
    if isinstance(value, dict):
        return set().union(set(), *(refs(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(set(), *(refs(v) for v in value))
    return set()


def _enabled(value):
    return bool(value) and all(not isinstance(item, list) or bool(item) for item in value)


def switch_value(when, fixed):
    """True / False when a `when` is on / off whatever the caller gives (compiler._when on the parameters fixed to
    literals), None when it depends on the caller."""
    if isinstance(when, dict):
        if "equals" in when:
            name, expected = when["equals"]
            name = str(name).removeprefix("$")
            return fixed[name] == expected if name in fixed else None
        if "contains" in when:
            param, member = when["contains"]
            name = str(param).removeprefix("$")
            return member in (fixed[name] or []) if name in fixed else None
        inner = switch_value(when["not"], fixed)
        return None if inner is None else not inner
    if isinstance(when, list):
        if not when:
            return False
        values = [switch_value(item, fixed) for item in when]
        return False if False in values else True if all(values) else None
    if isinstance(when, str) and when.startswith("$"):
        name = when[1:]
        return _enabled(fixed[name]) if name in fixed else None
    return _enabled(when)


def _slots(binding):
    items = binding if isinstance(binding, list) else [binding]
    return {str(i["from"] if isinstance(i, dict) else i).split(".")[0] for i in items}


def _key(fixed):
    return json.dumps(fixed, sort_keys=True, default=str)


def reads(name, templates, fixed=None, memo=None, stack=(), reads_of=None):
    """(declared parameters read, input slots read) of template `name` with `fixed` {parameter: literal}. `reads_of(spec)` is
    what a parameter's default reads (planner/rules.py `all_reads_for`, for the rules of one library): none when not given."""
    fixed = fixed or {}
    reads_of = reads_of or (lambda spec: set())
    memo = {} if memo is None else memo
    key = (name, _key(fixed))
    if key in memo:
        return memo[key]
    memo[key] = (set(), set())   # a recursive include reads nothing more
    template = templates[name]
    declared = template.get("parameters") or {}
    inputs = template.get("inputs") or {}
    found, slots = set(), set()

    def walk(steps):
        for step in steps or []:
            if "when" in step and switch_value(step["when"], fixed) is False:
                continue
            found.update(refs(step.get("when")) | refs(step.get("for_values")))
            if "steps" in step:
                walk(step["steps"])
                continue
            child = step.get("include")
            if isinstance(child, str) and child in templates:
                if child in stack:
                    continue
                spec = templates[child].get("parameters") or {}
                given = step.get("params") or {}
                passed = {k: v for k, v in given.items() if k in spec}
                inherited = [k for k in spec if k not in given and k in declared]
                child_fixed = {k: v for k, v in passed.items() if not refs(v)}
                child_fixed.update({k: fixed[v[1:]] for k, v in passed.items()
                                    if isinstance(v, str) and v.startswith("$") and v[1:] in fixed})
                child_fixed.update({k: fixed[k] for k in inherited if k in fixed})
                child_read, child_slots = reads(child, templates, child_fixed, memo, (*stack, name), reads_of)
                found.update(r for k, v in passed.items() if k in child_read for r in refs(v))
                found.update(k for k in inherited if k in child_read)
                bind = step.get("bind") or {}
                for slot in child_slots:
                    if slot in bind:
                        slots.update(_slots(bind[slot]) if bind[slot] != [] else set())
                    elif slot in inputs:
                        slots.add(slot)   # an unbound child input takes the same-named template input
                continue
            found.update(refs(step.get("params")))
            found.update(refs(step.get("in")))   # an input's own `when` ({from, when}) reads its switches
            for binding in (step.get("in") or {}).values() if isinstance(step.get("in"), dict) else step.get("in") or []:
                slots.update(_slots(binding))
            for k in ("for_each", "passthrough_single"):
                slots.update(_slots(step[k]) if step.get(k) else set())

    walk(template.get("steps"))
    slots &= inputs.keys()
    found |= refs([inputs[s].get("select") for s in slots])
    found |= refs([o.get("when") for o in (template.get("outputs") or {}).values()])
    found |= refs(template.get("requires"))
    for item in template.get("delivers") or []:
        for term in str(item.get("when") or "").split(","):
            found.add(term.strip().removeprefix("not ").strip().split(".")[0])
    found |= ENGINE_READ
    while True:   # a read parameter's default and requirements read others
        more = set().union(set(), *(reads_of(declared[n]) | refs({k: v for k, v in declared[n].items() if k != "default"})
                                    for n in found & declared.keys() if isinstance(declared[n], dict)))
        if more <= found:
            break
        found |= more
    memo[key] = (found & declared.keys(), slots)
    return memo[key]


def unread(templates, reads_of=None):
    """{template: [declared parameters nothing reads]} over a library's templates and fragments (library.queries)."""
    memo, out = {}, {}
    for name in sorted(templates):
        read = reads(name, templates, memo=memo, reads_of=reads_of)[0]
        missing = [p for p in (templates[name].get("parameters") or {}) if p not in read]
        if missing:
            out[name] = missing
    return out
