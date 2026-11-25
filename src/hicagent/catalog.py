"""The set's measure catalog and call helpers: the find / describe pages (names, name_page, the measure catalog and its family
index), the parameter sets and the switch and preset readings of a call.

Moved from the asset composer (sets/core/tools/render.py, stage 2.4-c). A `Catalog` is a `Composer` that also answers the
catalog: it reads the same composition.yaml, measures, vocabulary and variants, for one library and one call. A set with no
`composition:` has no catalog (the module functions return {} or [] for the lists and raise for a page)."""
import json
import re
from pathlib import Path
from types import SimpleNamespace

import yaml

from .planner.compose import Composer
from .planner.compose.assets import load
from .planner.compose.consts import MARK, NO_FAMILY, SWITCH_ON, UNIMPLEMENTED

QUESTION = 'in_question'   # vocabulary: a parameter users state in the question itself (its text explains it)

# The measure catalog: every implemented measure one line (name | title: user_says), grouped by family. One level while it
# fits the engine's page budget (planning.PAGE_BUDGET); measure_index and measure_catalog(family) are only the fallback of a
# catalog over it.
COMPOSE_HOW = ('Compose by measure name: compose(measures=[name, ...]); the position sets or intermediates a family needs and the '
               'main verdict a combined verdict needs are added automatically. A measure under a parameter counts only when that '
               'parameter is given: a switch as ["enabled"] (true also reads as on), peak sets, samples, thresholds, condition '
               'order and the like as a list of names or values. For plots add plots=["enabled"] (each named measure that registers '
               'a default plot draws it; the plan lists the plot tables, and says when no measure has one).')

_HEADS = {}


def presentation():
    """The engine's presentation key (config `presentation`, env HICAGENT_PRESENTATION): `classic`, today's replies, or `layered`.
    Under classic nothing of the same-quantity declaration shows on a page; find, describe and the lists are byte-equal."""
    from hicagent_config import Config
    return Config().presentation




def _head(path):
    """A template's hand-written part (above MARK), parsed once per file version (path, size, mtime); read only."""
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _HEADS:
        _HEADS[key] = yaml.safe_load(path.read_text().split(MARK)[0]) or {}
    return _HEADS[key]


class Catalog(Composer):
    """The catalog of one library's composing set (see the module text)."""

    NO_FAMILY = NO_FAMILY
    UNIMPLEMENTED = UNIMPLEMENTED

    def names(self):
        """{name: kind} of the names this set registers beyond the engine's (templates, fragments, operators, types):
        every measures/ entry (kind measure, qualifier or verdict_rule) and every vocabulary parameter set
        (kind parameter_set). describe(names=[name]) answers each with name_page(name)."""
        out = {n: m.get('kind', 'measure') for n, m in self.registry().items()}
        out.update({p.stem: 'comparison' for p in (self.root / 'comparisons').glob('*.yaml')})
        out.update({s['name']: 'parameter_set' for s in self.load_variants()})
        return out

    def name_page(self, name):
        """describe(names=[name])'s page for a name in names(): a measure (what it is, how a user asks for it, what can be
        set, its limits, the templates that name it and under which switch, and the compose call); a qualifier or a
        verdict rule (its registry entry); a parameter set (its values with their sources, and how to apply it)."""
        kinds = self.names()
        if kinds.get(name) == 'comparison':
            return dict(name=name, kind='comparison', **self.comparison(name))
        if kinds.get(name) == 'parameter_set':
            return {'name': name, 'kind': 'parameter_set', **next(s for s in self.parameter_sets() if s['name'] == name)}
        m = self.registry()[name]
        if m.get('kind') != 'measure':
            return {'name': name, 'kind': m.get('kind'), **{k: v for k, v in m.items() if k not in ('kind',)}}
        vocab = self.load_vocabulary()
        concepts = {c['name']: c for c in vocab['concepts']}
        family = self._family_of_measure(name, self.registry())
        switch = self._switch_of(m, family + '-family') if family != NO_FAMILY else None
        page = {'name': name, 'kind': 'measure', 'family': family,
                **{k: m[k] for k in ('title', 'says', 'user_says', 'unit', 'primary', 'secondary', 'fixed', 'bias',
                                      'baselines', 'qualifiers', 'catalog_note', 'notes', 'applies') if m.get(k)},
                'status': m.get('status', 'implemented'),
                'depth': self.depth_statement(m),
                'settable': {p: concepts.get(p, {}).get('means', '') for p in self.settable(m)},
                'limits': [x['text'] for x in m.get('limits') or []],
                'delivers': [{'quantity': d.get('quantity'), 'table': d.get('table')} for d in m.get('delivers') or []],
                'templates': [{'template': t, **({'switch': e['when']} if e.get('when') else {}),
                               **({'primary': True} if e.get('primary') else {})} for t, e in self._templates_naming(name)]}
        if taken := self.takes_targets(m, concepts):
            page['takes_targets'] = taken
        if same := (self.same_quantity(name) if presentation() == 'layered' else None):
            titles = {n: (info.get('title') or '') for n, info in self.registry().items()}
            page['same_quantity'] = [{'asked_quantity': q, 'other_methods': [{'measure': n, 'method': meth, 'title': titles[n]} for n, meth in others],
                                      'order': 'by name; the page ranks and recommends none of them'} for q, others in same]
        if m.get('answers'):
            page['answers_targets'] = {'types': list(m['answers']), **({'cost': m['cost']} if m.get('cost') else {})}
        if m.get('status') == UNIMPLEMENTED:
            page['compose'] = 'not implemented: cannot be composed yet (see the registry entry for what it lacks)'
            return page
        if family != NO_FAMILY:
            result = self.compose({'name': name, 'question': name, 'measures': [name]})
            template = result['query']
            if not m.get('applies') and (inherited := self.applies_of(m, template)):
                page['applies'] = inherited      # from the inputs the measure reads (vocabulary/inputs/<slot>.yaml)
            if bindings := self.external_inputs(template['inputs']):
                page['external_inputs'] = bindings
                if hint := count_matrix_hint(bindings):
                    page['count_matrix'] = hint
                # how each of those files is matched to the Hi-C side, derived from the compiled flow (input_matching.py)
                from . import input_matching
                if matched := input_matching.lines(self.lib, template):
                    page['inputs_matched'] = [row['line'] for row in matched]
            slots = {n: spec['type'] for n, spec in template['inputs'].items()}
            family_inputs = load(self.root / 'fragments' / (family + '-family') / 'fragment.yaml')['inputs']
            for feeder in self.registry().values():
                for slot in feeder.get('feeds', {}):
                    if slot in family_inputs:
                        slots[slot] = family_inputs[slot]['type']
            page['slots'] = slots
            page['ports'] = {port: template['outputs'][out]['type'] for port, out in result['ports'][name].items()}
        call = f'compose(measures=["{name}"], plan_only=true)'
        if switch:
            unit = concepts.get(switch, {}).get('unit')
            value = '["enabled"]' if unit == 'switch' else '[...]'
            call = f'compose(measures=["{name}"], params={{"{switch}": {value}}}, plan_only=true)'
            page['switch'] = {'name': switch, 'means': concepts.get(switch, {}).get('means', ''),
                              'give': 'an on/off switch: ["enabled"]' if unit == 'switch' else f'a list of {unit or "values"}'}
        page['compose'] = call + '; drop plan_only to run. Other measures can be named in the same list.'
        return page

    def takes_targets(self, m, concepts):
        """{target type: [parameters of this measure that take it]}: the parameters a call may set whose concept declares
        `takes: {<type>: <form>}` (a part's `target` of that type fills them). {} when none."""
        from .measure_schema import takes_of
        lists = {c['list']: c for c in concepts.values() if c.get('list')}
        out = {}
        for p in self.settable(m):
            for kind in takes_of(concepts.get(p) or lists.get(p)):
                out.setdefault(kind, []).append(p)
        return out

    def input_kinds(self):
        """File kinds with a separate declaration recipe, indexed by their describe name."""
        return {entry['name']: entry for entry in self.vocab.get('input_kinds', [])}

    def input_applies(self, query):
        """{slot: applies} for the slots of the query whose vocabulary input carries an `applies` (what a measure that reads
        that input need not match, said once on the input class) and that select external sets. A measure's own `applies`
        overrides it (see applies_of)."""
        from .input_matching import external_parameter
        slots = (query or {}).get('inputs') or {}
        return {e['name']: e['applies'] for e in (self.vocab or self.load_vocabulary())['inputs']
                if e.get('applies') and external_parameter(slots.get(e['name']))}

    def applies_of(self, m, query):
        """The `applies` page of a measure: its own, else the one map of the `applies` of the inputs it reads (when: the
        sentences joined; not_needed: their premises in slot order), else None."""
        if m.get('applies'):
            return m['applies']
        found = list(self.input_applies(query).values())
        if not found:
            return None
        out = {}
        if whens := [a['when'] for a in found if a.get('when')]:
            out['when'] = ' '.join(whens)
        if premises := [x for a in found for x in a.get('not_needed') or []]:
            out['not_needed'] = premises
        return out

    def external_inputs(self, slots=None):
        """Caller-facing bindings for slots selected by an external-set parameter."""
        bindings = {}
        for entry in self.vocab['inputs']:
            slot = entry['name']
            spec = entry['spec'] if slots is None else slots.get(slot, {})
            parameter = (spec.get('select') or {}).get('external_sets')
            if not isinstance(parameter, str) or not parameter.startswith('$'):
                continue
            binding = {'type': spec['type'], 'parameter': parameter[1:], 'accepts': entry['means']}
            if entry.get('role'):
                binding['role'] = str(entry['role']).strip().lower()
            if entry.get('count_matrix'):      # `declares`: the sheet of a count matrix; `instead`: a count matrix can stand in
                binding['count_matrix'] = entry['count_matrix']
            if kind := entry.get('file_kind'):
                binding.update(file_kind=kind, accepts=self.input_kinds()[kind]['title'] + '. ' + entry['means'])
            bindings[slot] = binding
        return bindings

    def parameter_sets(self):
        """Every registered parameter set with its values (concept, family, value, basis, only_with) and what the
        set's original pipeline does that this set cannot."""
        return [{'name': s['name'], 'means': s.get('means', ''), 'values': s.get('values') or [],
                 'not_available': s.get('not_available') or [],
                 'use': f'compose(measures=[...], preset="{s["name"]}", plan_only=true); params given in the same call win'}
                for s in self.load_variants()]

    def measure_units(self, names):
        """{measure: {unit, sample_unit, pair_value}} as the registry states them, for the plan draft's "read in" column
        (composing.measure_units): what scale a number is on before it is read (K5 of the v4 time course read a log2
        pair value as a linear fraction)."""
        measures = self.registry()
        return {n: {k: measures[n][k] for k in ('unit', 'sample_unit', 'pair_value') if measures[n].get(k)}
                for n in names if n in measures}

    def measure_texts(self):
        """{measure: the texts it goes by (name, title, aliases, user_says)}: what a page ranks measures by (find_short)."""
        groups, _, measures = self._catalog_groups()
        return {n: ' \n '.join([n, measures[n].get('title') or '', *(measures[n].get('aliases') or []), *self.user_says(measures[n])])
                for ns in groups.values() for n in ns}

    def measure_catalog(self, family=None):
        """The registered measures for an agent choosing what to compose: one line per implemented measure
        (name | title: what the user asks) under a heading per family; the measures registered as not implemented are named
        on one closing line. family: only that family's lines (the engine asks for one when the whole catalog is over its
        page budget, composing.catalog; an unknown family is an error naming the families)."""
        groups, unimplemented, measures = self._catalog_groups(cross_listed=True)
        if family is not None and family not in groups:
            raise ValueError(f'Unknown measure family {family!r}; families: ' + ', '.join(groups))
        shown = {family: groups[family]} if family is not None else groups
        lines = ['Measures that can be composed, by family (name | what it is: how the user says it). ' + COMPOSE_HOW]
        named = list(dict.fromkeys(p for names in shown.values() for n in names for p in self.asked_in_question(measures[n])))
        if named:
            said = self.question_concepts()
            lines.append('Set in the question (named in [...] on a measure\'s line; pass them in params): '
                         + '; '.join(f'{p}: {said[p]}' for p in named) + '.')
        for f, names in shown.items():
            lines += [f'[{f}]'] + [self._described(n, measures) for n in names]
        if unimplemented and family is None:
            lines.append(f"[not implemented, cannot be composed; what is missing is in measures/<name>.yaml] {', '.join(unimplemented)}")
        return '\n'.join(lines)

    def measure_index(self, names=True):
        """The catalog's first level, for when the whole catalog is over the engine's page budget (composing.catalog):
        each family with its count and, with names, its measure names (no description; measures(family=…) gives the
        family's lines, describe(names=[measure]) one measure in full)."""
        groups, unimplemented, _ = self._catalog_groups(cross_listed=True)
        lines = [f'[{f}] {len(ns)} measures' + (': ' + ', '.join(ns) if names else '') for f, ns in groups.items()]
        if unimplemented:
            lines.append(f'[not implemented] {len(unimplemented)}' + (': ' + ', '.join(unimplemented) if names else ''))
        return '\n'.join(lines)

    def _catalog_groups(self, cross_listed=False):
        """({family: [measure names]}, [unimplemented names], registry) over the implemented measures. A measure is in its own
        family; with `cross_listed` it is also in the groups the set's composition.yaml `also_in:` names for it (a measure
        whose question belongs to another group, e.g. a boundary-class method of another family). The lists a reader
        browses ask for it; the planner's own-family reads (unread.py) do not."""
        global VOCAB
        self.vocab = self.load_vocabulary()
        measures = self.registry()
        groups, unimplemented = {}, []
        for name, m in measures.items():
            if m.get('kind') != 'measure':
                continue
            if m.get('status') == UNIMPLEMENTED:
                unimplemented.append(name)
                continue
            groups.setdefault(self._family_of_measure(name, measures), []).append(name)
        also = (self.composition or {}).get('also_in') or {} if cross_listed else {}
        for name, targets in also.items():
            for group in targets:
                if name not in measures or group not in groups:
                    raise ValueError(f'composition.yaml also_in: {name} -> {group}: no such implemented measure or group')
                if name not in groups[group]:
                    groups[group].append(name)
        if also:   # registry order inside each group, as without cross-listing
            order = {n: i for i, n in enumerate(measures)}
            groups = {f: sorted(ns, key=order.__getitem__) for f, ns in groups.items()}
        return groups, unimplemented, measures

    def quantities(self):
        """{asked quantity: {measure: method}} from the set's composition.yaml `same_quantity:`, members in name order. A phrase
        with two or more measures names different methods for one asked quantity, each with its method in a few words; a
        measure alone under its phrase has no other method (its method may be null). The order is the name's, never a rank:
        the lists stay in a fixed order and nothing is recommended (decision F1). Read by library.tsv and the layered find;
        nothing of it shows under presentation classic."""
        declared = (self.composition or {}).get('same_quantity') or {}
        measures = self.registry()
        out = {}
        for quantity, members in declared.items():
            if not isinstance(members, dict) or not members:
                raise ValueError(f'composition.yaml same_quantity: {quantity!r} needs a map of measure: method')
            for name, method in members.items():
                m = measures.get(name) or {}
                if m.get('kind') != 'measure' or m.get('status') == UNIMPLEMENTED:
                    raise ValueError(f'composition.yaml same_quantity: {quantity!r} -> {name}: no such implemented measure')
                if len(members) > 1 and (not isinstance(method, str) or not method.strip()):
                    raise ValueError(f'composition.yaml same_quantity: {quantity!r} -> {name}: say its method in a few words')
            out[quantity] = dict(sorted(members.items()))
        return out

    def same_quantity(self, name):
        """[(asked quantity, [(other measure, its method)])] for each phrase the measure is under, others in name order."""
        return [(q, [(n, m) for n, m in members.items() if n != name])
                for q, members in self.quantities().items() if name in members]

    def no_quantity(self):
        """{measure: why it answers no asked quantity} from composition.yaml `no_quantity:` ({reason: [measures]})."""
        return {n: reason for reason, names in ((self.composition or {}).get('no_quantity') or {}).items() for n in names}

    def _described(self, name, measures):
        """A measure's catalog line: name | title: its first user_says (the English one), then the registry's catalog_note
        (e.g. which switch turns it on)."""
        m = measures[name]
        # a measure without a verdict (verdict none or absent) only describes; a judged one (pair_contrast, a combined verdict,
        # a written rule) says nothing extra
        notes = [x for x in ('descriptive only' if not isinstance(m.get('verdict'), dict) else None, m.get('catalog_note')) if x]
        asked = self.asked_in_question(m)
        return (f"{name} | {m['title']}: {(self.user_says(m) or [''])[0]}" + ''.join(f' ({x})' for x in notes)
                + (f" [{', '.join(asked)}]" if asked else ''))

    def question_concepts(self):
        """{the name a caller writes (a concept's list name when it has one): its in_question text}."""
        return {c.get('list', c['name']): c[QUESTION] for c in self.vocab['concepts'] if QUESTION in c}

    def asked_in_question(self, m):
        """The parameters of a measure that change the question itself (vocabulary in_question): those among its
        `open` parameters, and condition_order when it gets the generic time course (has_course)."""
        said = self.question_concepts()
        names = [p for p in self.own_parameters(m) if p in said]
        if self.course in said and self.course not in names and self.has_course(m):
            names.append(self.course)
        return names

    def switch_values(self, params):
        """(params, notes, problems) for a composed call: a vocabulary switch given true or false reads as [enabled] or
        []; a list of names (peak_sets, anchor_sets, condition_order…) given true or false is a problem, with what to write
        (the agent wrote a list switch as true, Sonnet self-test 2026-11-14)."""
        global VOCAB
        self.vocab = self.load_vocabulary()
        switches = {c['name'] for c in self.vocab['concepts'] if c.get('switch')}
        lists = {c['list']: c for c in self.vocab['concepts'] if c.get('list')}
        out, notes, problems = dict(params or {}), [], []
        for name, value in (params or {}).items():
            if not isinstance(value, bool):
                continue
            if name in switches:
                out[name] = SWITCH_ON if value else []
                notes.append(f'{name}={str(value).lower()} read as a switch: {json.dumps(out[name])}')
            elif name in lists:
                c = lists[name]
                problems.append({'where': f'params.{name}', 'what': f'{name} is a list of {c.get("unit", "names")}, not the switch value {str(value).lower()}',
                                 'hint': f'{c["means"]} To use it give a list of names (like [name]); to leave it off give [].'})
        return out, notes, problems

    def preset_values(self, name, parameters, families):
        """(values, notes, problems) of a named parameter set (vocabulary `parameter_sets` by name or one of its `aliases`,
        e.g. custardpy_defaults, also called lab pipeline) for one composed
        template: parameters = its parameters, families = {family: named measures} (composer's `families`). Each value
        of the set names a concept and its family; it goes to the template parameter that concept is called there:
        a family's scale is bin_size in a one-family template and <family>_bin_size with several (the scale's own name);
        another concept is <family>_<concept> when two families' specs clashed, else its own name. Values of families the
        template does not have, and values `only_with` measures none of which is named, are left out (said in notes). The caller's own params win over these (the engine merges)."""
        sets = {s['name']: s for s in self.load_variants()}
        aliases = {a: s['name'] for s in sets.values() for a in s.get('aliases') or []}
        name = aliases.get(name, name)
        if name not in sets:
            known = [f"{n} ({s['title']}" + ''.join(f', also called {a}' for a in s.get('aliases') or []) + ')' if s.get('title') else n
                     for n, s in sets.items()]
            return {}, [], [{'where': 'preset', 'what': f'no parameter set {name}',
                             'hint': 'parameter sets: ' + '; '.join(known) if sets else 'this asset library registers no parameter set'}]
        shown = f"{sets[name]['title']} ({name})" if sets[name].get('title') else name
        have = {f.removesuffix('-family') for f in families}
        named = {n for names in (families.values() if isinstance(families, dict) else []) for n in names}
        scales = {c['name']: c['family'].removesuffix('-family') for c in self.vocab['scales']}
        values, used, skipped = {}, [], []
        for v in sets[name]['values']:
            family = v['family'].removesuffix('-family')
            if family not in have or (v.get('only_with') and not set(v['only_with']) & named):
                skipped.append(v['concept'])
                continue
            if v['concept'] in scales:
                # bin_size alone, or beside a family added only for the label check (the template keeps its own name)
                candidates = ['bin_size'] if len(have) == 1 else [v['concept'], 'bin_size']
            else:
                candidates = [f"{family}_{v['concept']}", v['concept']]
            target = next((c for c in candidates if c in parameters), None)
            if target is None:
                skipped.append(v['concept'])
                continue
            values[target] = v['value']
            used.append(f"{target}={json.dumps(v['value'], ensure_ascii=False)} ({v['basis']})")
        notes = [f'parameter set {shown}: ' + '; '.join(used)] if used else [f'parameter set {shown}: none of its values applies to these measures']
        if skipped:
            notes.append(f'parameter set {shown}, not used here (the template lacks the family or parameter, or no measure using it is named): ' + ', '.join(dict.fromkeys(skipped)))
        gaps = sets[name].get('not_available') or []
        if gaps:
            notes.append(f'parameter set {shown}, not available in the new library: ' + '; '.join(g['what'] for g in gaps))
        return values, notes, []

    def settable(self, m):
        """The parameters a call may set for a measure. A legacy measure lists them (`open`). A measure that declares
        `parameters` (D95) has its runtime slots and conventional parameters, under their list names, and the fragment parameters it does not
        declare, which the engine's load check allows only for selections, switches and the depth seeds."""
        entries = m.get('parameters')
        if not isinstance(entries, dict):
            return list(m.get('open') or [])
        lists = {c['name']: c['list'] for c in self.vocab['concepts'] if c.get('list')}
        names = {c['name'] for c in self.vocab['concepts']} | set(lists.values())
        out = self.own_parameters(m)
        out += [lists.get(k, k) for k, entry in entries.items() if entry.get('level') == 'profile_overridable']
        frags = [m.get('fragment'), *[o.get('fragment') for o in m.get('secondary_outputs') or []]]
        reads = sorted(set().union(*(self._fragment_reads(f) for f in frags if f)))
        declared = set(entries) | {lists.get(k, k) for k in entries}
        for ref in reads:
            ref = 'depth_seeds' if ref == 'depth_seed' else ref
            if ref not in declared and ref in names | {'depth_seeds'} and ref not in out:
                out.append(ref)
        return out

    def _fragment_reads(self, name, seen=None):
        """The `$parameters` the steps of fragment `name` and of the fragments it includes read."""
        seen = set() if seen is None else seen
        path = self.root / 'fragments' / str(name) / 'fragment.yaml'
        if name in seen or not path.is_file():
            return set()
        seen.add(name)
        steps = load(path).get('steps') or []
        found = set(re.findall(r'\$([A-Za-z_]\w*)', json.dumps(steps)))
        for step in steps:
            if isinstance(step.get('include'), str):
                found |= self._fragment_reads(step['include'], seen)
        return found

    def _templates_naming(self, name):
        """[(template, its entry for the measure)] for the question templates that name a measure."""
        out = []
        for path in sorted((self.root / 'queries').glob('*/query.yaml')):
            head = _head(path)
            for e in head.get('measures') or []:
                if e.get('measure') == name:
                    out.append((path.parent.name, e))
        return out

    def family_depth_seeds(self, name, params, measures=None):
        """The seeds a measure's same-depth block ran with: its family's own seeds parameter when the template has one
        (family_seeds), else the template's depth_seeds; None for a measure without a same-depth reading."""
        measures = measures or self.registry()
        if not self.depth_reading(measures[name]):
            return None
        own = self.family_seeds(self._family_of_measure(name, measures) + '-family', 'depth_seeds')
        return params.get(own, params.get('depth_seeds'))

    def depth_off_limits(self, name, params, measures=None):
        """The per-family same-depth limits (same_depth `per_family`) of a measure whose family's same-depth block was off
        in a run (family_depth_seeds is []), with {measures} its title: what its card says."""
        measures = measures or self.registry()
        if self.family_depth_seeds(name, params, measures) != []:
            return []
        if not self.depth_declared(measures[name])['sensitive']:
            # its expected value does not move with depth: no limit that depth may show in the conclusion (the card head
            # says which branch it read and why: receipt depth_reads)
            return []
        return [x['text'].replace('{measures}', measures[name]['title'])
                for x in measures['same_depth'].get('limits') or [] if x.get('per_family')]

    def depth_statement(self, m):
        """The one sentence on depth of a measure, from its registry (equal_depth_definition or depth_sensitive): where it
        is computed and how a comparison controls depth. The catalog page and the cards print it; nothing else words it."""
        d = m.get('equal_depth_definition')
        if d:
            on = {'genome': 'whole-map downsampling, trans kept', 'chromosome_cis': 'per-chromosome cis downsampling'}.get(d.get('scope'), d.get('scope'))
            return (f"computed at equal depth, as the measure is defined ({on}, {d['seeds']} draw{'s' if d['seeds'] > 1 else ''}"
                    + (f", the draw of {d['reads']}" if d.get('reads') else '') + f"): {d['basis']}; whatever the depths, not "
                    "switched by the depth rule or a call; the original-depth number beside it where the tables have one")
        x = m.get('depth_sensitive')
        if x:
            return ('compared across conditions on full depth, or on same depth when the plan\'s depth rule finds the depth '
                    'differences of the compared pairs beyond those of the replicates and an asked measure of the family is '
                    'declared depth-sensitive; this one is ' + ('' if x['sensitive'] else 'not ') + f"declared depth-sensitive: {x['basis']}")
        return 'computed at full depth only (no same-depth reading)'

    def named_in(self, text):
        """The registered measures a whole request names, in registry order: the rules of resolve() applied to a text
        rather than to one name. A measure is named when its name (any case; spaces or hyphens for underscores) or one
        of its said_names (title, aliases, user_says, in whatever language they are written) appears in the text, or
        when every word of its name is among the text's words ("does loop strength drop" names loop_strength). No
        partial or similarity match."""
        import re
        low = text.lower()
        flat = re.sub(r'[\s-]+', '_', low)
        words = self._words(text)
        found = []
        for n, m in self.registry().items():
            if m.get('kind') != 'measure':
                continue
            if n in flat or any(t.lower() in low for t in self.said_names(m)) or self._words(n) <= words:
                found.append(n)
        return found

    def measure_phrases(self, names):
        """Each named measure's title and user_says (how a user asks for it): what a saved composition of these measures
        answers, in the registry's own words (engine: saved_compose.describe)."""
        measures = self.registry()
        return [t for n in names for t in (measures[n].get('title'), *self.user_says(measures[n])) if t]

    def measure_names(self):
        return [n for n, m in self.registry().items() if m.get('kind') == 'measure']

    def combined_verdicts(self):
        """{operator: glossary entry} of the combined verdicts (combined()) the library registers: the glossary entries
        verdict.<operator> with `classes`. Their words for the cards (`classes`, `legend`, `short_legend`) and for the
        listing (`reads`, `filter`, `judged`, `switch_words`); the one reader of them (cards.py and listing.py)."""
        out = {}
        for path in sorted((self.root / 'glossary').glob('verdict.*.yaml')):
            entry = load(path) or {}
            if entry.get('classes'):
                out[path.stem.removeprefix('verdict.')] = entry
        return out


# ---- what the engine's pages and the listing hook call: by library (or by the root of a set) ----
def composes(lib):
    """Whether the library's set declares a composition (assetset.yaml `composition:`): composing by measure name and the catalog."""
    return bool(lib.manifest.get('composition'))


def of_root(root):
    """The Catalog of the set at `root` (a directory with its assetset.yaml), for the listing hook that has no library."""
    root = Path(root)
    manifest = yaml.safe_load((root / 'assetset.yaml').read_text())
    return Catalog(SimpleNamespace(root=root, manifest=manifest, name=manifest.get('name', root.name)))


def _of(lib):
    return Catalog(lib) if composes(lib) else None


def set_names(lib):
    """{name: kind} the asset set registers beyond templates, fragments, operators and types ({} without a composition)."""
    cat = _of(lib)
    return cat.names() if cat else {}


COUNT_MATRIX_HINT = ('Have a count matrix rather than a gene table? Declare it with no sheet: external_sets={{"rna": {{"type": '
                     '"metric_table", "adapter": "processed_table", "declare": {{"count_matrix": {{"path": "<matrix>"}}}}}}}} '
                     'and give {param}=["rna"]; the engine drafts the sample sheet from the column names for you to check.')


def count_matrix_param(bindings):
    """The parameter that takes the sample sheet of a count matrix (its input declares it: vocabulary `count_matrix: declares`),
    among the external-input bindings of one measure or plan ({slot: {parameter, count_matrix, ...}}); None when there is none."""
    return next((b['parameter'] for b in bindings.values() if b.get('count_matrix') == 'declares'), None)


def count_matrix_hint(bindings, missing=None):
    """The line that says a count matrix declared with no sheet gets a drafted one, for a measure that has such a parameter;
    with `missing` (the parameters and slots a page says are missing), only when it is that parameter or the gene-table
    parameter a count matrix stands in for (`count_matrix: instead`) that is missing. None otherwise."""
    param = count_matrix_param(bindings)
    if param is None:
        return None
    if missing is not None:
        ours = {param} | {b['parameter'] for b in bindings.values() if b.get('count_matrix')}
        ours |= {slot for slot, b in bindings.items() if b.get('count_matrix')}
        if not set(missing) & ours:
            return None
    return COUNT_MATRIX_HINT.format(param=param)


def name_page(lib, name):
    if not composes(lib):
        raise ValueError(f'asset set {lib.name} registers no composition for composing by measure name (composition in assetset.yaml); '
                         'use run(query=template name).')
    page = Catalog(lib).name_page(name)
    if page.get('kind') == 'measure':
        from .measure_schema import registry
        from .method_choices import method_choice_lines
        if choices := list(method_choice_lines(lib.root, registry(lib.root).get(name, {}), {}, describe=True)):
            page['method_choices'] = choices
    return page


def input_kinds(lib):
    cat = _of(lib)
    return cat.input_kinds() if cat else {}


def external_inputs(lib):
    cat = _of(lib)
    return cat.external_inputs() if cat else {}


def parameter_sets(lib):
    cat = _of(lib)
    return cat.parameter_sets() if cat else []


def measure_units(lib, names):
    """{measure: {unit, sample_unit, pair_value}}, {} without a composition."""
    cat = _of(lib)
    return cat.measure_units(names) if cat else {}


def catalog(lib, family=None):
    """The set's measure catalog, or one family's part of it. Whole while it fits planning.PAGE_BUDGET; over it, the family
    index with a note saying how long the whole is and how to get each family."""
    from .planning import PAGE_BUDGET
    if not composes(lib):
        raise ValueError(f'asset set {lib.name} registers no composition for composing by measure name (composition in assetset.yaml); '
                         'use run(query=template name).')
    cat = Catalog(lib)
    if family is not None:
        return cat.measure_catalog(family)
    text = cat.measure_catalog()
    budget = PAGE_BUDGET
    if len(text) <= budget:
        return text
    index = cat.measure_index()
    if len(index) > budget:
        index = cat.measure_index(names=False)
    return (f'The whole measure catalog is {len(text):,} characters, over the {budget:,} a page holds, so here is '
            'its index: each family with its measures. catalog(kind="measures", family="<family>") gives one family\'s lines (what '
            'each measure is, how users ask for it); describe(names=[<measure>]) gives one measure in full.\n' + index)


def switch_values(lib, params):
    """(params, notes, problems): switch values written as true/false read as the switch's own value; the params unchanged
    without a composition."""
    cat = _of(lib)
    return cat.switch_values(params) if cat else (params, [], [])


def preset_values(lib, name, q, out):
    """(values, notes, problems) of a named parameter set for the composed template: the caller's own params are merged over these."""
    cat = _of(lib)
    if cat is None:
        return {}, [], [{'where': 'preset', 'what': f'asset set {lib.name} has no parameter sets', 'hint': 'leave out preset'}]
    return cat.preset_values(name, q.get('parameters') or {}, out.get('families') or {})
