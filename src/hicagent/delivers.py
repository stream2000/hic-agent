"""A template's statement of the quantities it delivers (query.yaml `delivers:`), with what its includes deliver.

Each item names one quantity in the domain's words and where a caller reads it:

    delivers:
    - quantity: per-sample cis fraction
      table: matrix_qc/qc_metrics.tsv        # inside this run's folder result/<run>/
      columns: [value, numerator, denominator]
      where: {metric: cis_fraction}          # plain equality filters (a list: any of these values)
      note: from this run's matrix files, not alignment statistics   # optional; begins with what to combine when the caller has to combine
      when: depth_seeds                      # optional; the switch(es) that must be on, comma-separated
      measure: boundary_retention            # optional; the measure's name in the asset set's measure registry

An included template's items come along: its switches are named through the include alias (qc.ps_distances,
as the delivery's not_produced names them), with the include's own switch in front. The table path stays as
it is, since a step delivers into the folder its operator names whatever template includes it. The including
template's own item with the same quantity replaces an inherited one; `{quantity: ..., drop: true}` removes one.
The same quantity inherited from several includes (the main result and a depth branch, or the two arms of a
when/not pair) is one item, needing only the switches all of them need.

Metadata only: none of this reaches a step, a reuse key or the template's version."""

FIELDS = ('quantity', 'table', 'columns', 'where', 'note', 'when', 'measure', 'shared_by')
REQUIRED = ('quantity', 'table', 'columns')


def _switches(value):
    """The switch names in a step's `when` ($x, {not: $x}, or a list of them), as not_produced writes them."""
    if isinstance(value, list):
        return [name for item in value for name in _switches(item)]
    if isinstance(value, dict):
        if 'equals' in value:
            return [f"{str(value['equals'][0]).lstrip('$')} is {value['equals'][1]}"]
        if 'contains' in value:
            name, member = value['contains']
            return [f"{str(name).lstrip('$')} has {member}"]
        return ['not ' + name for name in _switches(value['not'])]
    return [str(value).lstrip('$')]


def _tokens(item):
    when = item.get('when')  # a when that is not a string is reported by check
    return [t.strip() for t in when.split(',') if t.strip()] if isinstance(when, str) else []


def sources(item):
    """Measure names and their individual switches for one delivery declaration."""
    return item.get('shared_by') or {item.get('measure'): item.get('when')}


def delivered_measures(items):
    """The distinct named measures represented by the delivery items, in order."""
    return list(dict.fromkeys(name for item in items for name in sources(item) if name))


def merge_measure_delivers(items):
    """Coalesce deliveries from distinct measures before checking the template's own list."""
    merged, by_quantity = [], {}
    for item in items:
        quantity, table, measure = item['quantity'], item['table'], item['measure']
        # One physical table can hold several quantities (different columns or rows): those stay separate items.
        same_quantity = by_quantity.get(quantity)
        if same_quantity is None:
            entry = dict(item)
            merged.append(entry)
            by_quantity[quantity] = entry
            continue
        owners = sources(same_quantity)
        if measure in owners:
            merged.append(item)  # the template duplicate check reports it
            continue
        describe = f"Delivery {quantity!r} in {', '.join(owners)} and {measure}"
        if same_quantity['table'] != table:
            raise ValueError(f"{describe} names different tables ({same_quantity['table']!r} and {table!r})")
        if (same_quantity.get('where') or {}) != (item.get('where') or {}):
            raise ValueError(f"{describe} selects different rows of {table!r}")
        previous, incoming = set(same_quantity['columns']), set(item['columns'])
        if not (previous <= incoming or incoming <= previous):
            raise ValueError(f"{describe} declares incompatible columns for {table!r} "
                             f"({same_quantity['columns']!r} and {item['columns']!r})")
        if previous < incoming:
            same_quantity['columns'] = item['columns']
        same_quantity['shared_by'] = {**owners, measure: item.get('when')}
    return merged


def check(query, own):
    """Field errors of a template's own `delivers:` list, all of them at once."""
    errors = []
    parameters = query.get('parameters', {})
    if own is None:
        return errors
    # shapes the expansion below relies on: without them one bad item stops the whole library from loading
    if not isinstance(own, list):
        return [{'where': 'delivers', 'what': 'delivers must be a list of items'}]
    seen = set()
    for index, item in enumerate(own):
        where = f'delivers[{index}]'
        if not isinstance(item, dict):
            errors.append({'where': where, 'what': 'item must be a mapping', 'got': item})
            continue
        if item.get('drop') is True:
            extra = sorted(item.keys() - {'quantity', 'drop'})
            if extra or not isinstance(item.get('quantity'), str):
                errors.append({'where': where, 'what': 'a drop item has only quantity and drop: true', 'got': extra})
            continue
        unknown = sorted(item.keys() - set(FIELDS))
        if unknown:
            errors.append({'where': where, 'what': 'unknown fields', 'got': unknown,
                           'hint': f"Fields: {', '.join(FIELDS)}; to drop an inherited quantity write {{quantity: <quantity>, drop: true}}."})
        missing = [k for k in REQUIRED if k not in item]
        if missing:
            errors.append({'where': where, 'what': 'missing fields', 'missing': missing})
        if 'quantity' in item:
            if not isinstance(item['quantity'], str) or not item['quantity'].strip():
                errors.append({'where': where + '.quantity', 'what': 'quantity must be a non-empty string'})
            else:
                if item['quantity'] in seen:
                    errors.append({'where': where + '.quantity', 'what': 'duplicate quantity', 'got': item['quantity']})
                seen.add(item['quantity'])
        if 'table' in item and not isinstance(item['table'], str):
            errors.append({'where': where + '.table', 'what': 'table is a path inside the run folder', 'got': item['table']})
        if 'when' in item and not isinstance(item['when'], str):
            errors.append({'where': where + '.when', 'what': 'when is a switch name (several: comma-separated)',
                           'got': item['when']})
        elif isinstance(item.get('when'), str):
            undeclared = [t for t in _tokens(item) if t.removeprefix('not ').partition(' has ')[0] not in parameters]
            if undeclared:
                errors.append({'where': where + '.when', 'what': 'unknown switch', 'got': undeclared,
                               'hint': 'Write a switch name from the parameters of this template.'})
    return errors


def _includes(steps):
    for step in steps:
        if 'steps' in step:
            yield from _includes(step['steps'])
        elif 'include' in step:
            yield step


def expand(library, query, own, stack=(), *, measure_fragments=()):
    """(items, errors): the template's own items followed by what its includes deliver, merged as described
    above. own is the template's own list as written; included templates' own lists come from the library."""
    errors = check(query, own)
    own = own if isinstance(own, list) else []  # another shape is reported by check
    items = {}
    for item in own:
        if isinstance(item, dict) and item.get('drop') is not True and isinstance(item.get('quantity'), str):
            items.setdefault(item['quantity'], {k: item[k] for k in FIELDS if k in item})
    drops = [item['quantity'] for item in own if isinstance(item, dict) and item.get('drop') is True
             and isinstance(item.get('quantity'), str)]
    inherited, conditions = {}, {}
    for step in _includes(query.get('steps', [])):
        name = step['include']
        if not isinstance(name, str) or name not in library.queries or name in stack:
            continue  # the compiler reports it
        if name in measure_fragments:
            continue  # A flow delivers the ports it exports, which can be a subset of the complete measure.
        child = library.queries[name]
        # A loaded library keeps each template's list as written (its `delivers` holds the merged one).
        child_own = library.own_delivers.get(name) if hasattr(library, 'own_delivers') else child.get('delivers')
        child_items, child_errors = expand(library, child, child_own, (*stack, name),
                                           measure_fragments=measure_fragments)
        errors += [dict(e, where=f"include {step['as']} ({name}): {e['where']}") for e in child_errors]
        gate = _switches(step['when']) if 'when' in step else []
        for item in child_items:
            needs = gate + [('not ' + step['as'] + '.' + t[4:]) if t.startswith('not ') else step['as'] + '.' + t
                            for t in _tokens(item)]
            quantity = item['quantity']
            if quantity not in inherited:
                inherited[quantity], conditions[quantity] = item, needs
            else:
                # Several includes deliver it: it needs only what every one of them needs.
                conditions[quantity] = [t for t in conditions[quantity] if t in needs]
    for quantity in drops:
        if quantity not in inherited:
            errors.append({'where': 'delivers', 'what': 'drop of a quantity no include delivers', 'got': quantity})
    for quantity, item in inherited.items():
        if quantity in items or quantity in drops:
            continue
        merged = {k: item[k] for k in FIELDS if k in item and k != 'when'}
        if conditions[quantity]:
            merged['when'] = ','.join(dict.fromkeys(conditions[quantity]))
        items[quantity] = merged
    return list(items.values()), errors


def expand_library(library):
    """Write each template's merged list back to its `delivers` (what cards and run replies read); field errors
    per template, reported when it compiles."""
    library.own_delivers = {name: q.get('delivers') for name, q in library.queries.items()}
    library.delivers_errors = {}
    merged = {}
    for name, q in library.queries.items():
        merged[name], library.delivers_errors[name] = expand(library, q, library.own_delivers[name], (name,))
    for name, q in library.queries.items():
        if merged[name] or 'delivers' in q:
            q['delivers'] = merged[name]


def held(item, values, scopes=None, *, measures=None):
    """Whether a delivered item's switches (`when`: `name`, `alias.name`, either with `not `) hold: a top-level name
    reads the run's values, an include's name the values that include expanded with (the compile's switch_scopes,
    on in any instance); an include that did not expand never holds (api.missing_delivers reads them the same way)."""
    return any(_held(_tokens({'when': when}), values, scopes) for measure, when in sources(item).items()
               if measures is None or measure in measures)


def _held(tokens, values, scopes):
    on = lambda v: v not in (None, False, '', [], {})
    for token in tokens:
        negated = token.startswith('not ')
        switch, _, member = token.removeprefix('not ').partition(' has ')
        path, _, name = switch.rpartition('.')
        instances = [values] if not path else (scopes or {}).get(path, [])
        def matches(value):
            return isinstance(value, list) and member in value if member else on(value)
        if not any(name in v and matches(v[name]) != negated for v in instances):
            return False
    return True


def method_claims(library, texts, operators):
    """[(text, phrase, verbs)] for each text naming a verb this plan does not run. A verb lists the words that name
    it in a template's text (operator spec `named_in_text`, e.g. call_loops: cooltools dots); a text that names
    them is only true when one of those verbs is in the plan."""
    named = {}
    for name, op in library.operators.items():
        for phrase in op.spec.get('named_in_text') or []:
            named.setdefault(phrase, set()).add(name)
    out = []
    for text in texts:
        for phrase, verbs in named.items():
            if phrase in str(text) and not verbs & set(operators):
                out.append((text, phrase, sorted(verbs)))
    return out

