"""Names to entries: which measures a request names, what they need, the switches a call asked for, the shared choices (measure_selection).

Moved from the asset composer (sets/core/tools/render.py, stage 2.4-b). The bodies are its text with `SET` read as
`self.root`, the module tables as attributes of the composer, and the functions as methods."""
import difflib
import re

import yaml

from .assets import load
from .consts import MARK, ASKED, SWITCH_ON, UNIMPLEMENTED, NO_FAMILY


class Select:
    def part_measures(self, request, measures):
        """(request, rows): the request with the measures its `parts` add (DESIGN-2.3B §3.2, rule `part_measures`). A part adds
        the registered measures it names that the request does not, and, for a typed target that none of its measures takes
        (a concept of one of their parameters declares `takes: {<type>: ...}`) or scopes (a delivered table with chrom, start,
        end), the measures that declare `answers: [<type>]` and whose `cost` is cheap or moderate; a dearer one is left for the
        coverage give. A part whose target the call could not resolve (`unresolved`, set by compose) adds none of those: the plan gives the field to supply. A part that only names measures the request already asks for adds nothing. rows: [{part, type, added}]."""
        from ...measure_schema import SCOPED_TYPES, takes_of
        texts = [e if isinstance(e, str) else e['measure'] for e in request['measures']]
        said = self.resolve([t for t in texts if t not in measures])
        have = {t for t in texts if t in measures} | {m for m in said.values() if m}
        concepts = {}
        for c in self.vocab['concepts']:
            concepts[c['name']] = c
            if c.get('list'):
                concepts[c['list']] = c

        def answers(m, kind):
            entry = measures.get(m) or {}
            if kind in {k for key in (entry.get('parameters') or {}) for k in takes_of(concepts.get(key))}:
                return True
            return kind in SCOPED_TYPES and any({'chrom', 'start', 'end'} <= set(d.get('columns') or []) for d in entry.get('delivers') or [])

        added, rows = [], []
        for part in request.get('parts') or []:
            new = [m for m in part.get('measures') or [] if m in measures and m not in have
                   and measures[m].get('status') != UNIMPLEMENTED and measures[m].get('kind') in (None, 'measure')]
            kind = (part.get('target') or {}).get('type')
            if kind and not part.get('unresolved') and not any(answers(m, kind) for m in [*(part.get('measures') or []), *new]):
                new += [m for m, e in measures.items() if kind in (e.get('answers') or []) and e.get('cost') in ('cheap', 'moderate')
                        and m not in have and m not in new and e.get('status') != UNIMPLEMENTED]
            new = list(dict.fromkeys(new))
            if new:
                have.update(new)
                added += new
                rows.append({'part': part['part'], 'type': kind, 'added': new})
        return ({**request, 'measures': [*request['measures'], *added]} if added else request), rows

    def measure_selection(self, request, measures=None):
        """Complete a measure list and read its switches without generating steps."""
        self.vocab = self.load_vocabulary()
        measures = self.registry() if measures is None else measures
        # the lowering of a plan asks again with the measures its flow names; the flow carries what the parts added (`part_measures`)
        request, part_rows = self.part_measures(request, measures) if request.get('parts') else (request, request.get('part_measures') or [])
        texts = [e if isinstance(e, str) else e['measure'] for e in request['measures']]
        said = self.resolve([t for t in texts if t not in measures])
        given = set(request.get('selected', ())) | (request.get('parameter_overrides') or {}).keys()
        entries, added, problems = self.complete(request['measures'], measures, request.get('bind', ()), given)
        out = {'entries': entries, 'added': added, 'problems': problems, 'families': {},
               'resolved': {t: m for t, m in said.items() if m}, 'switched_on': []}
        if part_rows:
            out['part_measures'] = part_rows
        if problems:
            return out
        # the label check a cross-condition comparison carries (label_check_entries), before the switches and the
        # equal-depth rule below read the entries
        entries += self.label_check_entries({'measures': entries}, measures) + self.batch_check_entries({'measures': entries}, measures)
        head = {'format': 1, 'kind': 'query', 'name': request['name'],
                'title': request.get('title') or request['question'], 'question': request['question'], 'requires': []}
        head.update({k: request[k] for k in ('qualifiers', 'parameter_overrides', 'template_limits', 'comparison', 'implementation', 'run_help') if request.get(k)})
        bindings = out['measure_bindings'] = {}
        requested = {out['resolved'].get(name, name) for name in texts}
        selected = given
        explicit = set(request.get('bind', ())) | set(request.get('provided', ()))
        for consumer in dict.fromkeys(e['measure'] for e in entries if e['measure'] in requested):
            for slot, spec in (measures[consumer].get('bind_inputs') or {}).items():
                selector = spec['selector']
                source = spec['from']
                # `add_source`: the measure the slot is bound from was added for it (complete), not named by the caller
                named = source.split('.', 1)[0] in requested or (spec.get('add_source') and source.split('.', 1)[0] in added)
                if named and slot not in explicit and selector not in selected:
                    bindings[slot] = {'consumer': consumer, 'from': source, 'label': spec['label']}
                # A binding supplies the intervals directly. Some consumers use their external selector
                # as the gate for interval analysis too.
                if spec.get('enable_selector') and (slot in explicit or slot in bindings):
                    head['parameter_overrides'] = {**(head.get('parameter_overrides') or {})}
                    head['parameter_overrides'].setdefault(selector, {'default': SWITCH_ON, 'dataset_default': False, 'asked_by': [consumer]})
        # a measure the caller names asks for itself: the on/off switch it sits under defaults to on in the composed
        # template (named alone with the switch off, it delivered nothing: 2026-11-15, lead). Measures a template file
        # names stay under switches off by default, and so does an entry that carries its own switch (`when`: a
        # template's measure list composed again); a list switch (peak_sets, condition_order…) takes names, not on.
        # Only an on/off switch (vocabulary unit switch) is turned on; a switch that takes values (threshold
        # numbers, merge_samples sample names, cluster_counts) was set to ["enabled"] here and every such compose
        # failed to compile (match-exp out-ae620e2: 14 of C's 50); its measures get a note saying what to give.
        switches = {c['name'] for c in self.vocab['concepts'] if c.get('switch') and c.get('unit') == 'switch'}
        valued = {c['name']: c for c in self.vocab['concepts'] if c.get('switch') and c.get('unit') != 'switch'}
        asked = {e if isinstance(e, str) else e['measure'] for e in request['measures']
                 if isinstance(e, str) or 'when' not in e} | set(out['resolved'].values())
        on, give = {}, {}
        for e in entries:
            for gate in sorted(self._gates(e.get('when'))):   # a set: the notes' order changed with the hash seed
                if e['measure'] in asked and gate not in (request.get('parameter_overrides') or {}):
                    if gate in switches:
                        on.setdefault(gate, []).append(e['measure'])
                    elif gate in valued:
                        give.setdefault(gate, []).append(e['measure'])
        if on:
            head['parameter_overrides'] = {**(head.get('parameter_overrides') or {}),
                                           **{gate: {'default': SWITCH_ON, 'asked_by': list(names)}
                                              for gate, names in on.items()}}
        out['switched_on'] = [{'switch': gate, 'measures': names,
                               'note': f"switch {gate} turned on for the named {', '.join(names)} (give {gate}=[] to leave it off)"}
                              for gate, names in on.items()] + \
                             [{'switch': gate, 'measures': names,
                               'note': f"the named {', '.join(names)} count only when {gate}=[{valued[gate]['unit'].removesuffix(' list')}...] is given"
                                       f" ({valued[gate]['means'].removeprefix('Switch: ')})"}
                              for gate, names in give.items()]
        find_notes = {c['name']: c['find_note'] for c in self.vocab['concepts'] if c.get('find_note')}
        # asked holds the caller's texts too; a registered wording is counted by the measure it resolved to
        for name in sorted(n for n in asked if n in measures):
            for switch in measures[name].get('find_notes', []):
                out['switched_on'].append({'switch': switch, 'measures': [name], 'note': find_notes[switch]})
        # what the caller named is what is asked: the measures added for them (a position set, a combined verdict's main
        # verdict) are computed only as far as the named ones read them (ASKED; the plan lists the rest with its time),
        # and so are the family's other measures the generated steps would compute too (flow review 11-15: domain count
        # alone composed 109 steps, the domain strength's included, against 61 through the template's measures=). A
        # template's measure list (entries, not names) with nothing added composes to that template, every measure asked.
        if added or any(isinstance(e, str) for e in request['measures']):
            head['parameter_overrides'] = {**(head.get('parameter_overrides') or {}),
                                           ASKED: {'default': [e['measure'] for e in entries if e['measure'] not in added],
                                                   'asked_by': [], **({'part_measures': part_rows} if part_rows else {})}}
        head['measures'] = entries
        query = dict(head, bind=request.get('bind', ()), measure_bindings=bindings)
        out['families'] = {f.removesuffix('-family'): [e['measure'] for e in part]
                           for f, part in self.families_of(query, measures).items()}
        named = [x for f, part in self.families_of(query, measures).items()
                 for x in self.switch_problems(dict(query, measures=part), measures, f)]
        chosen, choice_notes, refused = self.choice_overrides(self.families_of(query, measures), measures, asked,
                                                         set(request.get('parameter_overrides') or {}))
        if named:
            out['problems'] = [{'measure': None, 'what': x} for x in named]
            return out
        out['choices_refused'] = refused
        if chosen:
            head['parameter_overrides'] = {**(head.get('parameter_overrides') or {}), **chosen}
            out['switched_on'] += choice_notes
        out['head'] = head
        return out

    def complete(self, names, measures, bound=(), given=()):
        """A caller's measure list as template entries: (entries, added, problems). An entry is a name or
        {measure, primary?}; a name may also be what resolve() reads (title, user_says, "boundary retention"). Each problem names the measure: not registered (with the closest registered names) or
        registered as not implemented (with what it lacks). Added, before the measures that need them: the reference
        object a named family reads (registry `feeds`), the verdict a combined verdict combines with (`to_reference`),
        and for a family a derived measure reads but no named measure is in, the measure registered on the fragment that
        holds the output it reads (provider()); the measures a named one lists `alongside` are entries too, but not `added`
        (they count as asked: computed and carded).
        A measure's `bind_inputs` slot with `add_source: true` adds the measure it is bound from (not for a slot the caller
        bound, `bound`, nor one whose selector the caller gave, `given`): the default of a slot with no dataset rule is the
        measure that computes it.
        Each entry's switch (`when`) is the one its family puts it under (_switch_of)."""
        entries = [dict(e) if isinstance(e, dict) else {'measure': e} for e in names]
        said = self.resolve([e['measure'] for e in entries if e['measure'] not in measures])
        for e in entries:
            if said.get(e['measure']):
                e['measure'] = said[e['measure']]
        known = [n for n, m in measures.items() if m.get('kind') == 'measure']
        problems = []
        for e in entries:
            m = measures.get(e['measure'])
            if m is None or m.get('kind') != 'measure':
                problems.append({'measure': e['measure'], 'what': 'not registered', 'closest': self.nearest(e['measure'], known)})
            elif m.get('status') == UNIMPLEMENTED:
                problems.append({'measure': e['measure'], 'what': 'registered as not implemented', 'missing': m.get('missing') or []})
            elif self._family_of_measure(e['measure'], measures) == NO_FAMILY:
                # computed by a template written by hand only (arrowhead-call): a composition has no family for it
                problems.append({'measure': e['measure'], 'what': 'computed by a template, not composed by name',
                                 'templates': self.hand_templates(m)})
        if problems:
            return entries, [], problems
        added = []
        def put(name, before, move=False, dependency=False):
            at = next((i for i, e in enumerate(entries) if e['measure'] == name), None)
            if at is None:
                entries.insert(entries.index(before), {'measure': name, **({'dependency': True} if dependency else {})})
                added.append(name)
            elif move and at > entries.index(before):
                # named after the measure that combines it: the combined verdict reads it, so it goes first
                entries.insert(entries.index(before), entries.pop(at))
        by_key = {m['verdict']['result_key']: n for n, m in measures.items()
                  if isinstance(m.get('verdict'), dict) and m['verdict'].get('result_key')}
        for e in list(entries):
            v = measures[e['measure']].get('verdict')
            if self.combined(v):
                put(by_key[v['to_reference']], e, move=True)
        for e in list(entries):
            d = measures[e['measure']].get('derived')
            for value in (d or {}).get('reads', {}).values():
                family, name = value.split('.', 1)
                if family == d['runs_in'] or family in self.families_of({'measures': entries}, measures):
                    continue
                put(self.provider(family, name, measures), e)
        template_inputs = {i['name'] for i in self.vocab['inputs']} | {self.matrices}
        feeds = {i: n for n, m in measures.items() for i in (m.get('feeds') or {})}
        for family, part in self.families_of({'measures': list(entries)}, measures).items():
            for i, spec in load(self.root / 'fragments' / family / 'fragment.yaml')['inputs'].items():
                if self.unused_family_input(spec, part):
                    continue
                if i not in template_inputs and i not in bound and i in feeds:
                    feeder = measures[feeds[i]]
                    put(feeder['measure'], part[0], dependency=feeder.get('feed_as_dependency', False))
        for e in list(entries):
            for slot, spec in (measures[e['measure']].get('bind_inputs') or {}).items():
                source = spec['from'].split('.', 1)[0]
                if spec.get('add_source') and slot not in bound and spec['selector'] not in given and source in measures \
                        and measures[source].get('status') != UNIMPLEMENTED:
                    put(source, e)
        # `alongside`: a measure listed beside this one by default (the dataset's own TAD annotations beside any domain
        # measure); it sits under its family's switch, which the dataset's registry turns on or leaves off
        for e in list(entries):
            for other in measures[e['measure']].get('alongside') or []:
                if all(x['measure'] != other for x in entries) and measures[other].get('status') != UNIMPLEMENTED:
                    # not in `added`: it is asked for by default, like a named measure; `alongside` marks it as not
                    # named by the caller (its switch left off by the dataset is no reason to stop, compiler.silent_measures)
                    entries.append({'measure': other, 'alongside': e['measure']})
        # Keep the optional side family wired so switching it on preserves its inputs and parameter names.
        for e in list(entries):
            for other in measures[e['measure']].get('side_evidence') or []:
                if all(x['measure'] != other for x in entries) and measures[other].get('status') != UNIMPLEMENTED:
                    entries.append({'measure': other, 'side': True})
        for family, part in self.families_of({'measures': entries}, measures).items():
            for e in part:
                when = self._switch_of(measures[e['measure']], family)
                if e.get('side'):
                    when = ','.join(filter(None, (self.side_evidence, when)))
                if when:
                    e['when'] = when
                else:
                    e.pop('when', None)
        return entries, added, problems

    def resolve(self, names):
        """{name: the registered measure it names, or None}. A name names a measure when it is the measure's name (any
        case; spaces or hyphens for underscores) or one of its said_names (title, aliases, user_says; any case); else
        when one measure's said_names contain it or are contained in it; else when every word of a measure's name is
        among its words (the measure with the most such words; a tie names none): "boundary insulation change" ->
        boundary_insulation_change."""
        measures = {n: m for n, m in self.registry().items() if m.get('kind') == 'measure'}
        found = {}
        for name in names:
            text = name.strip()
            low = text.lower()
            key = low.replace(' ', '_').replace('-', '_')
            exact = [n for n, m in measures.items() if key == n or low in (s.lower() for s in self.said_names(m))]
            loose = [n for n, m in measures.items() if any(low in s.lower() or s.lower() in low for s in self.said_names(m))]
            words = self._words(text)
            wordy = sorted((-len(self._words(n)), n) for n in measures if self._words(n) <= words)
            if len(wordy) > 1 and wordy[0][0] == wordy[1][0]:
                wordy = []
            found[name] = exact[0] if exact else loose[0] if len(loose) == 1 else wordy[0][1] if wordy else None
        return found

    def nearest(self, name, names):
        """Up to three registered measure names for a name that names none: most words of the name shared, then most
        words shared with the said_names (title, aliases, user_says), then closest spelling."""
        import difflib
        measures = self.registry()
        words = self._words(name)
        key = name.strip().lower().replace(' ', '_').replace('-', '_')

        def said(n):
            m = measures.get(n) or {}
            return self._words(' '.join(self.said_names(m)))
        return [n for *_, n in sorted((-len(self._words(n) & words), -len(said(n) & words),
                                       -difflib.SequenceMatcher(None, key, n).ratio(), n) for n in names)[:3]]

    def hand_templates(self, m):
        """The templates written by hand (no generated part) whose steps include the measure's fragment."""
        found = []
        for path in sorted((self.root / 'queries').glob('*/query.yaml')):
            text = path.read_text()
            if MARK in text:
                continue
            if any(s.get('include') == m['fragment'] for s in yaml.safe_load(text).get('steps') or []):
                found.append(path.parent.name)
        return found

    def provider(self, family, output, measures):
        """The one measure registered on the family include that makes `output` (compartment-family.tracks ->
        compartment_sign): what a composition adds so that a derived measure's other family is there."""
        fragment = load(self.root / 'fragments' / family / 'fragment.yaml')
        head = fragment['outputs'][output]['from'].split('.')[0]
        include = next(s['include'] for s in fragment['steps'] if s.get('as') == head)
        found = [n for n, m in measures.items() if m.get('kind') == 'measure' and m.get('fragment') == include
                 and not m.get('derived') and not m.get('feeds')]
        if len(found) != 1:
            raise ValueError(f'{family}.{output}: not exactly one measure is registered on fragment {include} ({found}), cannot add it')
        return found[0]

    def _words(self, text):
        """Lower-case words, plural -s dropped (boundaries -> boundary, peaks -> peak)."""
        import re
        out = set()
        for w in re.split(r'[^0-9a-z]+', text.lower()):
            if w.endswith('ies') and len(w) > 4:
                w = w[:-3] + 'y'
            elif w.endswith('s') and not w.endswith('ss') and len(w) > 3:
                w = w[:-1]
            if w:
                out.add(w)
        return out

    def user_says(self, m):
        """A measure's phrasings as users ask for it: user_says is one text or a list of English phrasings."""
        said = m.get('user_says') or []
        return [said] if isinstance(said, str) else list(said)

    def said_names(self, m):
        """English measure title, aliases and user phrasings."""
        return [x for x in [m.get('title'), *(m.get('aliases') or []), *self.user_says(m)] if x]

    def _family_of_measure(self, name, measures):
        try:
            return next(iter(self.families_of({'measures': [{'measure': name}]}, measures))).removesuffix('-family')
        except (ValueError, StopIteration, KeyError, FileNotFoundError):
            return NO_FAMILY

    def _switch_of(self, m, family):
        """The family switch a measure sits under: the `when` of the family output that exports its output, else of the
        family's include of its fragment (e.g. boundary_peak_fraction -> peak_sets), else the vocabulary switch among its
        `open` parameters (a verdict over the family's tables, e.g. a combined verdict)."""
        fragment = load(self.root / 'fragments' / family / 'fragment.yaml')
        includes = {s['include']: s for s in fragment['steps'] if 'include' in s}
        include = includes.get(m['fragment'])
        switches = {c['name'] for c in self.vocab['concepts'] if c.get('switch')}
        spec = m.get('verdict')
        secondary = {gate for v in (spec.values() if isinstance(spec, dict) else ())
                     if isinstance(v, dict) and v.get('output') for gate in self._gates(v.get('when'))}
        # ID-part cases select a recipe for the same measure. Naming the measure must leave those selectors at their defaults.
        recipe_selectors = {param for part in (m.get('id_parts') or {}).values()
                            for case in part['cases'] for param in (case.get('when') or {})}
        verdict_switches = switches - secondary - (recipe_selectors - set(m.get('switches') or []))
        verdict = next((p for p in self.own_parameters(m) if p in verdict_switches), None)
        def with_verdict(own):
            # a combined verdict on a measure under its own switch needs both
            return f'{own},{verdict}' if self.combined(m.get('verdict')) and verdict and verdict != own else own
        for o in fragment['outputs'].values():
            if include and o['from'] == f"{include['as']}.{m['output']}" and self._switch(o.get('when')):
                # several switches: the first is the family's include of the fragment; an on/off switch after it that
                # the output also needs (replicate_differences: similarity and same_depth) is named too, so naming the
                # measure turns both on
                names = list(self._switch_names(o['when']))
                onoff = {c['name'] for c in self.vocab['concepts'] if c.get('switch') and c.get('unit') == 'switch'}
                return with_verdict(','.join([names[0], *[n for n in names[1:] if n in onoff and n != include.get('enable_for_named')]]))
        own = next((self._switch(s.get('when')) for s in fragment['steps'] if s.get('include') == m['fragment']), None)
        return with_verdict(own) if own else verdict

    def label_check_entries(self, query, measures):
        """The entries a query gains for the label check: none when no named measure is judged across conditions
        (a pair_contrast verdict); else those of sample_grouping and condition_separation it does not name itself (a
        composition naming condition_separation alone still gets the labels line of sample_grouping)."""
        named = {e['measure'] for e in query['measures']}
        if not any(self._verdicts(measures[e['measure']].get('verdict')) for e in query['measures']):
            return []
        return [{'measure': m, 'when': self.label_check, 'auto': self.label_check} for m in self.label_check_measures if m not in named]

    def batch_check_entries(self, query, measures):
        """The entries a query gains for the batch check, on the same condition as the label check: a named measure is
        judged across conditions (a pair_contrast verdict). Its own switch, so a plan whose label check is off (a
        condition with one sample) still looks at the library composition."""
        named = {e['measure'] for e in query['measures']}
        if not any(self._verdicts(measures[e['measure']].get('verdict')) for e in query['measures']):
            return []
        return [{'measure': m, 'when': self.batch_check, 'auto': self.batch_check} for m in self.batch_check_measures if m not in named]

    def switch_problems(self, query, measures, family):
        """A named measure's `when` is the switch of the family's include of its fragment (when that include has one),
        and an include under a switch is named under the same switch."""
        problems = []
        switch = {s['include']: self._switch(s.get('when')) for s in self.includes_of(family)}
        params = load(self.root / 'fragments' / family / 'fragment.yaml').get('parameters') or {}
        for e in query['measures']:
            if e.get('auto'):
                continue   # wired by the generator, which gates the family's include on the entry's switch (gate_added)
            m, when = measures[e['measure']], e.get('when')
            own = switch.get(m['fragment'])
            if own and own not in self._switch_names(when):
                problems.append(f"{m['measure']}: its fragment {m['fragment']} sits under switch {own} in family fragment {family}, but the template says {when}")
            if when and not self.depth_reading(m) and not self._gates(when) <= set(params):
                problems.append(f"{m['measure']} is done at full depth only, so its switch {when} must be a parameter of family fragment {family} (turned off in the depth block)")
        return problems

    def families_of(self, query, measures):
        """{family fragment: the entries of `measures` it computes}. The families are the fragments the vocabulary gives a
        scale; a measure belongs to the family whose includes hold its fragments, a reference object (feeds) to the
        family with the inputs it feeds, a derived measure to the family it runs in (derived: runs_in)."""
        holds = {c['family']: {s['include'] for s in self.includes_of(c['family'])} for c in self.vocab['scales']}
        inputs = {f: set(load(self.root / 'fragments' / f / 'fragment.yaml')['inputs']) for f in holds}
        parts = {}
        for e in query['measures']:
            m = measures[e['measure']]
            if m.get('derived'):
                # a derived measure reads several families' outputs; it runs in one of them (derived()).
                parts.setdefault(m['derived']['runs_in'], []).append(e)
                continue
            frags = {f for f, _, _ in self.outputs_of(m) if f} - {b['fragment'] for b in m.get('beside') or []}
            found = [f for f in holds if (set(m['feeds']) <= inputs[f] if m.get('feeds') else frags <= holds[f])
                     and all(b['family'] == f for b in m.get('beside') or [])]
            if len(found) != 1:
                raise ValueError(f"{m['measure']}: no single family fragment computes it (found {found})")
            parts.setdefault(found[0], []).append(e)
        return parts

    def family_of(self, query, measures, vocab=None):
        """The family fragment of a template whose measures all belong to one family."""
        parts = self.families_of(query, measures)
        if len(parts) != 1:
            raise ValueError(f'the named measures belong to {len(parts)} families: {sorted(parts)}')
        return next(iter(parts))

    def feeders(self, query, measures):
        """(measure, fragment) of each named measure with `feeds: {<family input>: <its output>}`: a reference object
        computed upstream of the family (once, at full depth) whose outputs the family reads (e.g. the reference
        positions). The fragment is the one of its registered outputs that holds those outputs."""
        found = []
        for e in query['measures']:
            m = measures[e['measure']]
            if m.get('feeds'):
                frags = {f for f, o, _ in self.outputs_of(m) if o in m['feeds'].values()}
                if len(frags) != 1:
                    raise ValueError(f"{m['measure']}: the outputs it feeds must come from the one fragment it is registered on (found {sorted(frags)})")
                found.append((m, frags.pop()))
        return found

    def dependency_gate(self, measure, entries):
        """A feeder can gate its output when it was added for particular measures."""
        rule = measure.get('dependency_gate')
        if rule and any(e['measure'] == measure['measure'] and e.get('dependency') for e in entries):
            names = {e['measure'] for e in entries}
            if names.intersection(rule['with']) and not names.intersection(rule.get('unless', [])):
                return rule['when']

    def unused_family_input(self, spec, entries):
        """An unbound input can be left empty for a registered selection of measures."""
        names = {e['measure'] for e in entries}
        return any(rule['measure'] in names and names <= {rule['measure'], *rule.get('alongside', [])}
                   for rule in spec.get('omit_for', []))

    def template_uses(self, spec, names):
        """Whether the family parameter is exposed for these named measures."""
        return 'template_measures' not in spec or bool(names.intersection(spec['template_measures']))

    def expansions(self, query, measures, vocab):
        """{qualifier: the list parameter it expands over}: a qualifier of any named measure that is a vocabulary concept
        with a `list` name (window -> windows), or a registered qualifier whose `parameter` is one (same_depth ->
        depth_seed -> depth_seeds). The template's `qualifiers` only overrides: another parameter name, or `off`."""
        lists = {c['name']: c['list'] for c in vocab['concepts'] if c.get('list')}
        found = {}
        for e in query['measures']:
            for q in self.qualifier_names(measures[e['measure']]):
                concept = measures[q].get('parameter') if q in measures else q
                if concept in lists:
                    found.setdefault(q, lists[concept])
        for q, value in (query.get('qualifiers') or {}).items():
            if value in (False, 'off'):
                found.pop(q, None)
            else:
                found[q] = value
        return found

    def _membership_gates(self, when):
        items = when if isinstance(when, list) else [when]
        return [item for item in items if isinstance(item, dict) and 'contains' in item]

    def _gates(self, when):
        """The switch names of a `when` that must be on: one `$name` or a list of them (all must be on); a measure entry's
        `when` may name several switches as one text, a,b (a combined verdict on a measure that sits under its own switch
        needs both). A `{not: ...}` part (e.g. the loop family's 'not at
        same depth with registered loops') names no switch that turns it on."""
        return set(self._switch_names(when))

    def _switch_names(self, when):
        """The switch names of a `when` in order (see _gates); `{not: ...}` parts are left out."""
        names = when if isinstance(when, list) else [when] if when else []
        return [n.strip().lstrip('$') for w in names if isinstance(w, str) for n in w.split(',') if n.strip()]

    def _switch_ref(self, when):
        """A measure entry's `when` as a step's: '$a', or ['$a', '$b'] for several."""
        names = ['$' + n for n in self._switch_names(when)]
        return names[0] if len(names) == 1 else names

    def _switch(self, when):
        """The first switch a `when` needs on (its `$name`, the first of a list), or None."""
        return next(iter(self._switch_names(when)), None)

    def _verdicts(self, v):
        if not isinstance(v, dict):
            return []
        found = [v] if v.get('by') == self.verdict_by else []
        for value in v.values():
            found += self._verdicts(value)
        return found

    def judged(self, v):
        """A verdict read against replicate variation: pair_contrast, or a combined verdict over pair_contrasts."""
        return isinstance(v, dict) and (v.get('by') == self.verdict_by or self.combined(v))

    def combined(self, v):
        """A verdict that combines the measure's verdict against the reference (`to_reference`, another measure's
        pair_contrast) with a pair_contrast against a second baseline (`to_treated`) through the operator `by`, which
        writes `<by>/status.tsv`; its class words are the glossary entry `verdict.<by>` (`classes`)."""
        return isinstance(v, dict) and isinstance(v.get('to_treated'), dict)
