"""Expand explicit parameter sweeps into ordinary steps before compilation."""
from copy import deepcopy
from itertools import product, repeat


def walk_steps(steps):
    for step in steps:
        yield step
        yield from walk_steps(step.get('steps', ()))


def included_name(step, kind):
    include = step.get('include')
    return include.get(kind) if isinstance(include, dict) else None


def available_name(name, used, prefix=None):
    if name not in used:
        return name
    stem = f'{prefix}_{name}' if prefix else name
    candidate = stem
    index = 2
    while candidate in used:
        candidate = f'{stem}_{index}'
        index += 1
    return candidate


def parameter_refs(value):
    """The exact names read as dollar-prefixed parameter references."""
    if isinstance(value, str):
        return {value[1:]} if value.startswith("$") else set()
    if isinstance(value, dict):
        return set().union(*(parameter_refs(v) for v in value.values()))
    if isinstance(value, list):
        return set().union(*(parameter_refs(v) for v in value))
    return set()


def replace_parameters(value, names):
    """Substitute parameter references, splicing a list parameter inside a list."""
    if isinstance(value, str) and value.startswith("$"):
        return names.get(value[1:], value)
    if isinstance(value, list):
        result = []
        for v in value:
            item = replace_parameters(v, names)
            if isinstance(v, str) and v.startswith("$") and isinstance(item, list):
                result.extend(item)
            else:
                result.append(item)
        return result
    if isinstance(value, dict):
        return {k: replace_parameters(v, names) for k, v in value.items()}
    return value


def slot_kinds(kind):
    """An input accepts any of its declared types. An output has one type."""
    return set(kind) if isinstance(kind, list) else {kind}


def _draws(axes, aligned, issue, where):
    if not aligned:
        return product(*(enumerate(values) for values in axes.values()))
    if not all(axes.values()):
        if any(axes.values()):
            issue(where, 'supply each paired list together')
        return ()
    size = max(map(len, axes.values()))
    if any(len(values) not in (1, size) for values in axes.values()):
        issue(where, 'paired lists must have equal lengths or contain one shared value')
        return ()
    return zip(*(repeat((0, values[0]), size) if len(values) == 1 else enumerate(values)
                 for values in axes.values()), strict=True)


def expand_values(steps, parameters, bind_parameter, exported=None, later_copies=None, issue=None):
    # Kept outside the execution engine: every draw is a normal, reusable job.
    # `exported` collects this level's sweep outputs so an enclosing sweep can export them too.
    # `later_copies` {sweep parameter: {parameter: value}}: in every copy of a block over `$<sweep parameter>` but the
    # first, these parameters are bound too (a measure's own switch off where the sweep does not apply to it, so its
    # steps are built once; measure_schema.measures_not_applying). Only the template's own blocks get it.
    aliases = {} if exported is None else exported
    result = []

    def refs(value):
        if isinstance(value, dict):
            return {**value, 'from': refs(value['from'])}
        items = value if isinstance(value, list) else [value]
        # A list may mix plain references and switched ones ({from, when}).
        expanded = [refs(item) if isinstance(item, dict) else ref
                    for item in items for ref in ([item] if isinstance(item, dict) else aliases.get(item, [item]))]
        return expanded[0] if not isinstance(value, list) and len(expanded) == 1 else expanded

    for original in steps:
        if 'steps' not in original:
            step = deepcopy(original)
            if isinstance(step.get('in'), dict):
                step['in'] = {k: refs(v) for k, v in step['in'].items()}
            result.append(step)
            continue
        # A block without for_values is a named group: one copy, its id still in the step ids and labels.
        sweep = original.get('for_values', {})
        axes = {name: bind_parameter(replace_parameters(values, parameters), 'list',
                                    'steps.' + original['id'] + '.for_values.' + name)
                for name, values in sweep.items()}
        if any(parameter_refs(values) for values in axes.values()):
            # Named help expands one symbolic draw; real compilation binds the list.
            axes = {name: ['$' + name] if parameter_refs(values) else values for name, values in axes.items()}
        if any(not isinstance(values, list) for values in axes.values()):
            continue  # bind_parameter already reports the invalid axis type.
        exports = {key: [] for key in original.get('outputs', {})}
        names = [step.get('id', step.get('as')) for step in original['steps']]
        draws = _draws(axes, original.get('zip_values'), issue, 'steps.' + original['id'] + '.for_values')
        for index, draw in enumerate(draws):
            env = dict(zip(axes, (value for _, value in draw)))
            later = {}
            for (name, ref), position in zip(sweep.items(), (position for position, _ in draw)):
                swept = parameter_refs(ref) if isinstance(ref, str) else set()
                if position and len(swept) == 1 and next(iter(swept)) in (later_copies or {}):
                    later.update(later_copies[next(iter(swept))])
            later = {k: v for k, v in later.items() if k not in env}
            prefix = f"{original['id']}.v{index}." if sweep else original['id'] + '.'

            def local(ref):
                head = ref.split('.')[0]
                return prefix + ref if head in names else ref

            inner = {}
            children = expand_values(replace_parameters(_sweep_refs(original['steps'], sweep), {**env, **later}),
                                     {**parameters, **env, **later}, bind_parameter, inner, issue=issue)
            # a nested sweep's outputs, as a sibling of it reads them by bind (an include bound to the two split
            # halves inside a window sweep): spelled from this level, so the compiler resolves them like a top one
            aliases.update({prefix + key: [prefix + r for r in values] for key, values in inner.items()})
            for child in children:
                child = deepcopy(child)
                key = 'id' if 'id' in child else 'as'
                child[key] = prefix + child[key]
                incoming = child.get('in', [])
                def remap(value):
                    if isinstance(value, dict):
                        return {**value, 'from': remap(value['from'])}
                    return [remap(v) for v in value] if isinstance(value, list) else local(value)
                child['in'] = {k: remap(refs(v)) for k, v in incoming.items()} if isinstance(incoming, dict) else [local(v) for v in incoming]
                if child.get('for_each'):
                    child['for_each'] = local(child['for_each'])
                if 'bind' in child:
                    child['bind'] = {k: remap(v) for k, v in child['bind'].items()}
                # Where the copy sits (block ids, outer first) and the values its sweeps bound: an include
                # inside passes them on (same-named parameters), every step carries them as labels.
                child['_scope'] = [('block', original['id'])] + child.get('_scope', [])
                child['_bound'] = {**env, **child.get('_bound', {})}
                child['_bound_from'] = {**{k: sweep[k] for k in env}, **child.get('_bound_from', {})}
                if later:
                    # bound for the includes of this copy only, not a label of its steps (they are no sweep value)
                    child['_later'] = {**later, **child.get('_later', {})}
                result.append(child)
            for key, ref in original.get('outputs', {}).items():
                exports[key].extend(prefix + r for r in inner.get(ref, [ref]))
        aliases.update({original['id'] + '.' + key: values for key, values in exports.items()})
    return result


def _sweep_refs(steps, axes):
    """Record which list parameter a swept value came from ({window: $windows}) before the sweep
    replaces it, so the delivered parameters table can name its source. Steps of nested blocks are marked
    too: the sweep replaces the value there as well (a depth block inside a window sweep reads $window)."""
    marked = []
    for step in steps:
        if 'steps' in step:
            step = {**step, 'steps': _sweep_refs(step['steps'], axes)}
        params = step.get('params')
        if isinstance(params, dict):
            refs = {k: axes[v[1:]] for k, v in params.items()
                    if isinstance(v, str) and v.startswith('$') and v[1:] in axes and isinstance(axes[v[1:]], str)}
            if refs:
                step = {**step, 'param_refs': {**step.get('param_refs', {}), **refs}}
        marked.append(step)
    return marked

