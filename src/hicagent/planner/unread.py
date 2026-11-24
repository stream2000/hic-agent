"""Inputs the plan leaves unread (stage 2.3b-g, DESIGN-2.3B §3.4; widened by M1/M2):
- empty_slot: for each asked measure, an empty optional set slot that a registered or call-declared set of an accepted
  type could fill;
- not_selected (M2): for each asked measure's partly-filled slot (some sets selected, room for more), the other
  registered or call-declared sets of an accepted type that are not selected;
- no_reader (M1): for every registered or call-declared external set that no step of the plan reads (and no asked
  measure's slot above accepts), the library measures (kind measure, not unimplemented) with an input slot whose type
  accepts the set's type, in fixed (family, name) order, with what this dataset lacks (same missing logic as the find
  listing, sets/core/tools/listing.py).

Information only: no value changes and no target needed, so it holds when the caller gives no `parts`."""
import re

from .coverage import _optional, _slot, caller_inputs
from .part_targets import set_types

MAX_PAGE_MEASURES = 6
MAX_PAGE_SETS = 6


def unread_inputs(plan):
    """Rows for sets the plan leaves unread, sorted by set name; [] when nothing is unread.

    Row shapes:
    - empty_slot:   {set, type, could_fill: [<measure>.<param>], kind: "empty_slot"}
    - not_selected: {set, type, could_fill: [<measure>.<param>], kind: "not_selected", selected: n, total: m}
    - no_reader:    {set, type, measures_not_in_plan: [<measure>.<param>], kind: "no_reader"[, missing: {<m>: [...]}]}
    """
    from ..compiler import ASKED, measure_registry
    query, concepts, values = plan.query, plan.concepts, plan.values
    sets = getattr(plan.dataset, 'external_sets', None) or {}
    if not sets:
        return []
    outputs = query.get('measure_outputs') or {}
    named = plan.supplied.get(ASKED) if plan.supplied.get(ASKED) is not None else (plan.declarations.get(ASKED) or {}).get('default')
    asked = [m for m in (named or outputs) if m in outputs]
    registry = measure_registry(plan.library)
    slots = caller_inputs(query)
    read = {name for refs in slots.values() for ref in refs for name in _names(values.get(ref))}
    index = _library_index(plan.library)
    aliases = query.get('parameter_aliases') or {}
    found = {}

    # M2: slots with some sets selected and room for more
    for slot, refs in slots.items():
        spec = _slot(query['inputs'][slot])
        selected = [name for ref in refs for name in _names(values.get(ref))]
        if not selected:
            continue
        count = spec.get('count')
        max_count = count.get('max') if isinstance(count, dict) else (count if isinstance(count, int) else None)
        if max_count is not None and len(selected) >= max_count:
            continue
        accepted = spec.get('type') if isinstance(spec.get('type'), list) else [spec.get('type')]
        fills = sorted({f'{m}.{ref}' for ref in refs for m in asked
                        if _reads(registry.get(m) or {}, ref, plan.library.root, concepts)
                        or _uses_param(index, m, ref, aliases)})
        if not fills:
            continue
        for name, record in sets.items():
            types = set_types(record)
            if name not in read and set(types) & set(accepted):
                set_type = next(t for t in types if t in accepted)
                n_sel = sum(1 for s in selected if set_type in set_types(sets.get(s))) or len(selected)
                m_tot = sum(1 for r in sets.values() if set_type in set_types(r))
                row = found.setdefault(name, {
                    'set': name, 'type': set_type, 'could_fill': [],
                    'kind': 'not_selected', 'selected': n_sel, 'total': m_tot,
                })
                if row['kind'] == 'not_selected':
                    row['could_fill'] = sorted({*row['could_fill'], *fills})

    # Existing case: empty optional set slots of asked measures
    for slot, refs in slots.items():
        spec = _slot(query['inputs'][slot])
        if not _optional(spec) or any(_names(values.get(ref)) for ref in refs):
            continue
        accepted = spec.get('type') if isinstance(spec.get('type'), list) else [spec.get('type')]
        fills = sorted({f'{m}.{ref}' for ref in refs for m in asked if _reads(registry.get(m) or {}, ref, plan.library.root, concepts)})
        if not fills:
            continue
        for name, record in sets.items():
            types = set_types(record)
            if name not in read and set(types) & set(accepted):
                if name in found and found[name]['kind'] != 'empty_slot':
                    continue
                row = found.setdefault(name, {
                    'set': name, 'type': next(t for t in types if t in accepted),
                    'could_fill': [], 'kind': 'empty_slot',
                })
                row['could_fill'] = sorted({*row['could_fill'], *fills})

    # M1: every registered or call-declared external set read by no step of the plan (and not covered above)
    if index:
        dataset_types = {t for r in sets.values() for t in set_types(r)}
        asked_set = set(asked)
        missing_cache = {}
        for name, record in sets.items():
            if name in read or name in found:
                continue
            types = set_types(record)
            if not types:
                continue
            type_set = set(types)
            readers, missing, matched_types = [], {}, set()
            for _, m_name, m_entry, switch, params in index['measures']:
                if m_name in asked_set:
                    continue
                hit_params = [p for p, p_types in params if type_set & set(p_types)]
                if not hit_params:
                    continue
                for _, p_types in params:
                    matched_types.update(type_set & set(p_types))
                for p in hit_params:
                    readers.append(f'{m_name}.{p}')
                if m_name not in missing_cache:
                    missing_cache[m_name] = _missing_for(m_name, m_entry, switch, plan.dataset, index['param_types'], dataset_types)
                if missing_cache[m_name]:
                    missing[m_name] = list(missing_cache[m_name])
            if readers:
                set_type = next((t for t in types if t in matched_types), types[0])
                row = {'set': name, 'type': set_type, 'measures_not_in_plan': readers, 'kind': 'no_reader'}
                if missing:
                    row['missing'] = missing
                found[name] = row

    return [found[name] for name in sorted(found)]


def _library_index(library):
    """Cached library-wide map of implemented measures -> external-set parameters and accepted types, in fixed
    (family, name) order. None when the library has no composition."""
    from ..catalog import Catalog, composes
    if not composes(library):
        return None
    cache = getattr(library, '__dict__', None)
    if cache is not None and '_unread_library_index' in cache:
        return cache['_unread_library_index']
    cat = Catalog(library)
    groups, _, reg = cat._catalog_groups()
    vocab = cat.load_vocabulary()
    vocab_ext, param_types = {}, {}
    for item in vocab.get('inputs') or []:
        spec = item.get('spec') or {}
        sel = (spec.get('select') or {}).get('external_sets')
        if isinstance(sel, str) and sel.startswith('$'):
            t = spec.get('type')
            types = tuple(t if isinstance(t, list) else [t])
            vocab_ext[item['name']] = (sel[1:], types)
            param_types.setdefault(sel[1:], set()).update(types)
    concept_defaults, onoff_switches = {}, set()
    for c in vocab.get('concepts') or []:
        defaults_map = c.get('defaults') or {}
        if 'default' in defaults_map:
            concept_defaults[c['name']] = defaults_map['default']
            if c.get('list'):
                concept_defaults[c['list']] = defaults_map['default']
        if c.get('unit') == 'switch':
            onoff_switches.add(c['name'])
    feeds_slot = {slot: m for m, entry in reg.items() for slot in (entry.get('feeds') or {})}
    measures, by_measure, family_of = [], {}, {}
    ordered_families = sorted(groups, key=lambda f: (f == cat.NO_FAMILY, f))
    for family in ordered_families:
        for m_name in sorted(groups[family]):
            m_entry = reg[m_name]
            switch = None
            if family != cat.NO_FAMILY:
                try:
                    switch = cat._switch_of(m_entry, family + '-family')
                except (KeyError, FileNotFoundError, StopIteration):
                    switch = None
            slots = _measure_ext_slots(cat, reg, vocab_ext, concept_defaults, onoff_switches, feeds_slot, m_name, family, switch)
            param_map = {}
            for slot in slots:
                p_name, p_types = vocab_ext[slot]
                param_map.setdefault(p_name, set()).update(p_types)
            params = [(p, tuple(sorted(ts))) for p, ts in sorted(param_map.items())]
            measures.append((family, m_name, m_entry, switch, params))
            by_measure[m_name] = {p for p, _ in params}
            family_of[m_name] = family
    built = {'measures': measures, 'by_measure': by_measure, 'family_of': family_of, 'param_types': param_types}
    if cache is not None:
        cache['_unread_library_index'] = built
    return built


def _uses_param(index, measure, ref, aliases):
    """Whether `measure` reads external-set parameter `ref` (accounting for family prefixes and aliases)."""
    if not index:
        return False
    params = index['by_measure'].get(measure) or set()
    if not params:
        return False
    if ref in params:
        return True
    if any(alias in params for alias, target in aliases.items() if target == ref):
        return True
    family = index['family_of'].get(measure)
    if family and ref.startswith(family + '_') and ref[len(family) + 1:] in params:
        return True
    return False


def _when_ok(when, defaults, active_switches, onoff_switches):
    """False when `when` requires a mode different from `defaults` (`equals`) or an off-by-default on/off switch
    not turned on by the measure itself."""
    if when is None:
        return True
    if isinstance(when, list):
        return all(_when_ok(w, defaults, active_switches, onoff_switches) for w in when)
    if isinstance(when, dict):
        if 'equals' in when:
            a, b = when['equals']
            if isinstance(a, str) and a.startswith('$'):
                p = a[1:]
                if p in defaults and defaults[p] != b:
                    return False
        return True
    if isinstance(when, str) and when.startswith('$'):
        p = when[1:]
        if p in onoff_switches and p not in active_switches and defaults.get(p) == []:
            return False
    return True


def _frag_defaults(fd, concept_defaults):
    out = dict(concept_defaults)
    for k, v in (fd.get('parameters') or {}).items():
        if isinstance(v, dict) and 'default' in v:
            out[k] = v['default']
    return out


def _step_sources(step, defaults, active_switches, onoff_switches):
    srcs = set()
    for field in ('bind', 'in'):
        val = step.get(field)
        items = val.values() if isinstance(val, dict) else (val if isinstance(val, list) else [])
        for v in items:
            for x in (v if isinstance(v, list) else [v]):
                if isinstance(x, dict) and 'from' in x:
                    if not _when_ok(x.get('when'), defaults, active_switches, onoff_switches):
                        continue
                    x = x['from']
                if isinstance(x, str):
                    srcs.add(x)
    for sub in step.get('steps') or []:
        if _when_ok(sub.get('when'), defaults, active_switches, onoff_switches):
            srcs |= _step_sources(sub, defaults, active_switches, onoff_switches)
    return srcs


def _active_frag_inputs(root, frag_name, concept_defaults, onoff_switches, active_switches, seen=None):
    """Inputs of fragment `frag_name` read by at least one active step (not gated off by a non-default mode/switch)."""
    from .compose.assets import load
    seen = set() if seen is None else seen
    if frag_name in seen:
        return set()
    seen.add(frag_name)
    path = root / 'fragments' / frag_name / 'fragment.yaml'
    if not path.is_file():
        return set()
    fd = load(path)
    defaults = _frag_defaults(fd, concept_defaults)
    finps = set(fd.get('inputs') or {})
    used = set()
    for s in fd.get('steps') or []:
        if not _when_ok(s.get('when'), defaults, active_switches, onoff_switches):
            continue
        if 'include' in s:
            sub_active = _active_frag_inputs(root, s['include'], concept_defaults, onoff_switches, active_switches, set(seen))
            bind = s.get('bind') or {}
            for k, v in (bind.items() if isinstance(bind, dict) else []):
                if k not in sub_active:
                    continue
                for x in (v if isinstance(v, list) else [v]):
                    if isinstance(x, dict) and 'from' in x:
                        if not _when_ok(x.get('when'), defaults, active_switches, onoff_switches):
                            continue
                        x = x['from']
                    if isinstance(x, str) and x.split('.', 1)[0] in finps:
                        used.add(x.split('.', 1)[0])
        else:
            for src in _step_sources(s, defaults, active_switches, onoff_switches):
                head = src.split('.', 1)[0]
                if head in finps:
                    used.add(head)
    return used


def _measure_ext_slots(cat, reg, vocab_ext, concept_defaults, onoff_switches, feeds_slot, name, family, switch):
    """External-set vocabulary input slots read by library measure `name`."""
    from .compose.assets import load
    m = reg[name]
    if family == cat.NO_FAMILY or m.get('derived'):
        return []
    active_switches = {p for p in (switch or '').split(',') if p} | set(m.get('switches') or [])
    own_outs = [(f, o) for f, o, _ in cat.outputs_of(m) if f]
    if m.get('feeds'):
        used = set()
        for f, _ in own_outs:
            for inp in _active_frag_inputs(cat.root, f, concept_defaults, onoff_switches, active_switches):
                mapped = (m.get('inputs') or {}).get(inp, inp)
                if mapped in vocab_ext:
                    used.add(mapped)
        return sorted(used)
    frag_path = cat.root / 'fragments' / (family + '-family') / 'fragment.yaml'
    if not frag_path.is_file():
        return []
    frag = load(frag_path)
    defaults = _frag_defaults(frag, concept_defaults)
    for k, v in (m.get('parameters') or {}).items():
        if isinstance(v, dict) and 'default' in v:
            defaults[k] = v['default']
    steps = frag.get('steps') or []
    by_alias = {s.get('as') or s.get('id'): s for s in steps if s.get('as') or s.get('id')}
    own_frags = {f for f, _ in own_outs}
    exported_aliases = set()
    for o in (frag.get('outputs') or {}).values():
        head, _, out_name = str(o.get('from') or '').partition('.')
        step = by_alias.get(head)
        if step and (step.get('include'), out_name) in own_outs and _when_ok(o.get('when'), defaults, active_switches, onoff_switches):
            exported_aliases.add(head)
    queue = [by_alias[a] for a in exported_aliases] if exported_aliases else [s for s in steps if s.get('include') in own_frags]
    seen_steps, used_inputs = set(), set()
    frag_inputs = set(frag.get('inputs') or {})
    while queue:
        s = queue.pop()
        key = s.get('as') or s.get('id') or id(s)
        if key in seen_steps:
            continue
        seen_steps.add(key)
        if 'include' in s:
            sub_active = _active_frag_inputs(cat.root, s['include'], concept_defaults, onoff_switches, active_switches)
            bind = s.get('bind') or {}
            for k, v in (bind.items() if isinstance(bind, dict) else []):
                if k not in sub_active:
                    continue
                for x in (v if isinstance(v, list) else [v]):
                    if isinstance(x, dict) and 'from' in x:
                        if not _when_ok(x.get('when'), defaults, active_switches, onoff_switches):
                            continue
                        x = x['from']
                    if isinstance(x, str):
                        head = x.split('.', 1)[0]
                        if head in frag_inputs:
                            used_inputs.add(head)
                        if head in by_alias:
                            queue.append(by_alias[head])
        else:
            for src in _step_sources(s, defaults, active_switches, onoff_switches):
                head = src.split('.', 1)[0]
                if head in frag_inputs:
                    used_inputs.add(head)
                if head in by_alias:
                    queue.append(by_alias[head])
    ext = set()
    for inp in used_inputs:
        if inp in vocab_ext:
            ext.add(inp)
        elif inp in feeds_slot:
            feeder = reg[feeds_slot[inp]]
            for f, _, _ in cat.outputs_of(feeder):
                if f:
                    for fi in _active_frag_inputs(cat.root, f, concept_defaults, onoff_switches, active_switches):
                        mapped = (feeder.get('inputs') or {}).get(fi, fi)
                        if mapped in vocab_ext:
                            ext.add(mapped)
    return sorted(ext)


def _missing_for(name, m, switch, dataset, param_types, dataset_types):
    """What `dataset` lacks for library measure `name` (same rules as sets/core/tools/listing.py)."""
    from ..compiler import unreadable_row
    missing = []
    for param in (switch or '').split(','):
        if param and param in param_types and not (param_types[param] & dataset_types):
            missing.append(param)
    need = m.get('needs') or {}
    if need.get('samples') and len(getattr(dataset, 'samples', {}) or {}) < int(need['samples']):
        missing.append('samples')
    if need.get('conditions') == 'annotated' and not getattr(dataset, 'condition_annotated', True):
        missing.append('conditions')
    if need.get('files'):
        gone = unreadable_row(dataset, list(getattr(dataset, 'samples', {}) or {}), name, need)
        if gone and gone.get('total'):
            missing.append('files')
    return missing


def _reads(entry, ref, root, concepts):
    """Whether a measure reads the list parameter `ref`: it declares it, its fragments (primary or secondary, with the fragments
    they include) read it, or a table it delivers says `when` it (the family template, not the measure, may own the slot)."""
    from ..measure_schema import _fragment_refs, template_names
    if any(ref in template_names(key, concepts) or ref == key for key in entry.get('parameters') or {}):
        return True
    fragments = [entry.get('fragment'), *[o.get('fragment') for o in entry.get('secondary_outputs') or []]]
    if any(ref in _fragment_refs(root, f) for f in fragments if f):
        return True
    return any(ref in re.findall(r'\w+', str(d.get('when') or '')) for d in entry.get('delivers') or [])


def _names(value):
    return [v for v in (value if isinstance(value, list) else [value]) if isinstance(v, str) and v]


def _format_not_selected(rows):
    """One line per parameter (M12): the parameters that take the same type's sets with the same count share the line.
    `rows`: the not_selected rows. At most MAX_PAGE_SETS sets are named, then `… and N more`."""
    groups = {}
    for row in rows:
        for slot in row['could_fill']:
            groups.setdefault((slot, row['type'], row.get('selected'), row.get('total')), []).append(row['set'])
    merged = {}
    for (slot, kind, selected, total), names in groups.items():
        merged.setdefault((kind, selected, total, tuple(names)), []).append(slot)
    lines = []
    for (kind, selected, total, names), slots in merged.items():
        takes = (f"takes {selected} of the {total} registered {kind} sets" if selected is not None and total is not None
                 else f"takes {kind} sets")
        if len(slots) > 1:
            takes = takes.replace('takes', 'take', 1)
        more = f", … and {len(names) - MAX_PAGE_SETS} more" if len(names) > MAX_PAGE_SETS else ''
        lines.append(f"Unread inputs: {', '.join(slots)} {takes}; not selected: {', '.join(names[:MAX_PAGE_SETS])}{more} "
                     "(add them to that parameter to read them).")
    return lines


def _format_no_reader(row):
    entries = row.get('measures_not_in_plan') or []
    missing = row.get('missing') or {}
    grouped = {}
    for item in entries:
        measure, _, param = item.partition('.')
        grouped.setdefault(measure, []).append(param)
    names = list(grouped.items())
    shown = []
    for measure, params in names[:MAX_PAGE_MEASURES]:
        detail = ', '.join(params)
        if lacking := missing.get(measure):
            detail += f"; also needs {', '.join(lacking)}, which this dataset lacks"
        shown.append(f'{measure} ({detail})')
    extra = len(names) - MAX_PAGE_MEASURES
    if extra > 0:
        shown.append(f'… and {extra} more: catalog(kind="measures", needs="{row["type"]}")')
    return (f"Unread inputs: {row['set']} ({row['type']}) is read by no step of this plan; "
            f"measures that read it, not in this plan: {', '.join(shown)}. "
            "Add one to measures=[…] if it serves the question.")


def unread_line(rows):
    """Plan-page lines for `unread_inputs` rows (empty_slot, not_selected, no_reader); None when there are none."""
    if not rows:
        return None
    empty = [r for r in rows if r.get('kind', 'empty_slot') == 'empty_slot']
    other = [r for r in rows if r.get('kind', 'empty_slot') != 'empty_slot']
    lines = []
    if empty:
        lines.append('Unread inputs: ' + '; '.join(f"{r['set']} could fill {', '.join(r['could_fill'])}" for r in empty))
    lines += _format_not_selected([r for r in other if r.get('kind') == 'not_selected'])
    for row in other:
        if row.get('kind') == 'no_reader':
            lines.append(_format_no_reader(row))
    return '\n'.join(lines) if lines else None
