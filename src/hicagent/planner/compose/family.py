"""One family's template: the wiring of the family fragment and its upstream and beside includes, the same-depth and split-half blocks, the verdict, course and plot steps, what each measure serves.

Moved from the asset composer (sets/core/tools/render.py, stage 2.4-b). The bodies are its text with `SET` read as
`self.root`, the module tables as attributes of the composer, and the functions as methods."""
import json

from ...value_expansion import slot_kinds
from ... import param_use
from .assets import load, flow
from .consts import READ, SWITCH_ON


class Family:
    def besides(self, query, measures, family):
        """[(fragment, short, bind, names)] of the named measures' `beside` entries on this family, each fragment once.
        A beside fragment belongs to the set of the measure that names it, not to the family: it runs next to the family
        include on every branch (full depth, each same-depth draw, the split halves), reading that branch's family outputs
        (`bind`: {its input: family output}), and its outputs join the family's under the names `as` gives
        ({family-level name: its output}, default the same names). So a reading another set adds to a family's quantity
        (computed on each branch like the family's own steps) needs no switch in the family fragment."""
        found = {}
        for e in query['measures']:
            for b in measures[e['measure']].get('beside') or []:
                if b['family'] == family and b['fragment'] not in found:
                    frag = load(self.root / 'fragments' / b['fragment'] / 'fragment.yaml')
                    names = b.get('as') or {o: o for o in frag['outputs']}
                    found[b['fragment']] = (b['fragment'], b['fragment'].replace('-', '_'), b['bind'], names, frag)
        return list(found.values())

    def family_statement(self, query, measures, window):
        """{include, bind, upstream} of the family: each feeding measure's fragment upstream (as the first family input
        it feeds; its inputs bound by name to the template inputs, or as its registry `inputs` says; `window: $window`
        when the measure carries the window qualifier and there is a window block), the family's inputs bound to the
        feeders' outputs, to a named measure's port, or by name to the template inputs (vocabulary `inputs`)."""
        family = self.family_of(query, measures, self.vocab)
        upstream, fed = [], {}
        for m, frag in self.feeders(query, measures):
            alias = next(iter(m['feeds']))
            names = load(self.root / 'fragments' / frag / 'fragment.yaml')['inputs']
            step = {'include': frag, 'as': alias, 'bind': {i: (m.get('inputs') or {}).get(i, i) for i in names}}
            if window and 'window' in self.qualifier_names(m):
                step['params'] = {'window': '$window'}
            if gate := self.dependency_gate(m, query['measures']):
                step['when'] = gate
            upstream.append(step)
            fed.update({i: f'{alias}.{o}' for i, o in m['feeds'].items()})
        template_inputs = {i['name'] for i in self.vocab['inputs']}
        bind = {}
        for name, spec in load(self.root / 'fragments' / family / 'fragment.yaml')['inputs'].items():
            if name == self.matrices:
                # Each branch supplies its own maps, including draws of explicitly bound matrices.
                continue
            if name in query.get('bind', ()):
                bind[name] = name
                continue
            if name in query.get('measure_bindings', {}):
                bind[name] = READ + query['measure_bindings'][name]['from']
                continue
            if name not in fed and self.unused_family_input(spec, query['measures']):
                bind[name] = []
                continue
            if name == self.trans_matrices:
                bind[name] = self.matrices
                continue
            if name not in fed and name not in template_inputs:
                raise ValueError(f'input {name} of family fragment {family} is provided by no named measure (name the measure whose registry entry feeds it)')
            bind[name] = fed.get(name, name)
        for step in upstream:
            if step.get('when'):
                for name, source in bind.items():
                    if isinstance(source, str) and source.startswith(step['as'] + '.'):
                        bind[name] = [{'from': source, 'when': step['when']}]
        return {'include': family, 'bind': bind, 'upstream': upstream}

    def family_seeds(self, family, depth):
        """The seeds parameter of one family's same-depth block (loop-family, depth_seeds -> loop_depth_seeds): given, it acts
        on that family's block only; by default it is the template's depth_seeds, so a template-level value still sets every
        family."""
        return family.removesuffix('-family') + '_' + depth

    def gate_added(self, built, switches, gate=True):
        """A family present only for the measures the generator adds (the label check): every top-level step and output
        of it under the entries' switch, and the switch a parameter of the template (vocabulary spec), so [] computes
        none of it and the plan says so."""
        concepts = {c['name']: c for c in self.vocab['concepts']}
        params = {}
        for name in sorted(switches):
            c = concepts[name]
            params[name] = {'type': c['type'], **(c.get('defaults') or {}), 'basis': c['means']}
        if not gate:
            return dict(built, params={**params, **built['params']})
        steps, outputs = [], {}
        for step in built['steps']:
            step = dict(step)
            step['when'] = self._and_any(step.get('when'), switches)
            steps.append(step)
        for k, v in built['outputs'].items():
            v = dict(v)
            v['when'] = self._and_any(v.get('when'), switches)
            outputs[k] = v
        return dict(built, params={**params, **built['params']}, steps=steps, outputs=outputs)

    def _renamed_ref(self, when, old, new):
        """A `when` with `$old` read as `$new` (nested lists and {not: ...} included)."""
        if isinstance(when, list):
            return [self._renamed_ref(w, old, new) for w in when]
        if isinstance(when, dict):
            return {k: self._renamed_ref(v, old, new) for k, v in when.items()}
        return f'${new}' if when == f'${old}' else when

    def _on_branch(self, when, depth):
        """A family output's `when` as the template sees it on one branch: `$depth_branch` (on only in the depth block) is
        read off, so `{not: [$x, $depth_branch]}` is always on at full depth and `{not: $x}` at same depth."""
        def item(w):
            if isinstance(w, dict) and 'not' not in w:
                return w   # {equals: [$param, value]}: a value switch, not a branch condition
            if isinstance(w, dict):
                inner = w['not'] if isinstance(w['not'], list) else [w['not']]
                if '$depth_branch' in inner:
                    if not depth:
                        return None   # not (x and off): always on
                    rest = [x for x in inner if x != '$depth_branch']
                    return {'not': rest[0] if len(rest) == 1 else rest}
                return w
            return None if w == '$depth_branch' and depth else w
        if when is None:
            return None
        if isinstance(when, list):
            kept = [x for x in (item(w) for w in when) if x is not None]
            return (kept[0] if len(kept) == 1 else kept) or None
        return item(when)

    def _full_only(self, when):
        """A family output that is off on every resampled branch: its `when` has a bare `{not: $depth_branch}` (a step
        the family runs at full depth only, whatever the switches, e.g. the merged-map loop calls)."""
        items = when if isinstance(when, list) else [when]
        return any(isinstance(w, dict) and (w.get('not') == '$depth_branch' or w.get('not') == ['$depth_branch'])
                   for w in items)

    def _and_when(self, when, switch):
        """A step's or output's `when` with one more switch that must be on."""
        have = [] if when is None else when if isinstance(when, list) else [when]
        return [f'${switch}'] + [w for w in have if w != f'${switch}'] if have else f'${switch}'

    def _and_any(self, when, switches):
        """A step's or output's `when` with the added entries' switches: all of them when there is one; when several
        families of added entries share the family (the label check and the batch check), any one of them on is enough
        ({not: [{not: $a}, {not: $b}]}: not (a off and b off)), the entries' own measures being gated inside the family."""
        names = sorted(switches)
        if len(names) == 1:
            return self._and_when(when, names[0])
        either = {'not': [{'not': f'${n}'} for n in names]}
        have = [] if when is None else when if isinstance(when, list) else [when]
        return [either] + [w for w in have if w != either]

    def wiring(self, query, measures, ports=None, resolution_slots=None):
        """(text, parameters) of the generated wiring: one family as _one_family() builds it; several families each
        built alone and put together by combine()."""
        parts = self.families_of(query, measures)
        # a family a derived measure runs in goes after the families it reads (its step reads their outputs)
        hosts = {measures[e['measure']]['derived']['runs_in'] for es in parts.values() for e in es
                 if measures[e['measure']].get('derived')}
        bindings = query.get('measure_bindings', {})
        # a family whose every entry is side evidence (entry `side: true`: P(s) beside the loop measures) goes after the
        # others and takes their names as they are (combine `side`)
        side = {f for f, es in parts.items() if all(e.get('side') for e in es)}
        parts = dict(sorted(parts.items(), key=lambda kv: (kv[0] in side, kv[0] in hosts)))
        built = {f: self._one_family(dict(query, measures=entries, measure_bindings={
            slot: spec for slot, spec in bindings.items() if any(e['measure'] == spec['consumer'] for e in entries)
        }), measures) for f, entries in parts.items()}
        # names taken inside a host family's blocks: another family's top-level step of that name is renamed, or the
        # derived step there would read the block's own (e.g. full)
        taken = {c.get(k) for f in hosts for s in built[f]['steps'] for c in s.get('steps') or [] for k in ('id', 'as')}
        # families present only for the measures the generator adds (label_check_entries): renamed alone on a clash,
        # and computed only under the added entries' switch
        guests = {f for f, entries in parts.items() if entries and all(e.get('auto') for e in entries)}
        # a family the caller named measures of too keeps its steps (the added checks read the same SCC); the switch is
        # still a template parameter, so [] leaves the added measures out
        for f, entries in parts.items():
            switches = {e['when'] for e in entries if e.get('auto')}
            if switches:
                built[f] = self.gate_added(built[f], switches, gate=f in guests)
            side_names = {e['measure'] for e in entries if e.get('side')}
            if f in side:
                built[f] = self.gate_added(built[f], {self.side_evidence})
            elif side_names:
                # Keep the shared work when this family also has a directly requested measure.
                built[f] = self.gate_added(built[f], {self.side_evidence}, gate=False)
                serves = built[f]['serves']
                shared = {name for m, names in serves.items() if m not in side_names for name in names}
                exclusive = {name for m in side_names for name in serves[m]} - shared
                for name in exclusive:
                    output = built[f]['outputs'][name]
                    output['when'] = self._and_when(output.get('when'), self.side_evidence)
        one = next(iter(built.values())) if len(built) == 1 else self.combine(built, taken - {None}, side if len(side) < len(built) else set(), guests)
        unknown = [n for n in query.get('parameter_overrides') or {} if not any(n in b['params'] for b in built.values())]
        if unknown:
            raise ValueError(f"{unknown} in parameter_overrides is not a parameter of any family of this template")
        names = one.get('names') or {f: {} for f in built}
        # the parameters each measure's family renamed (generated() renames its delivered tables' switches alike)
        self.renamed.clear()
        self.renamed.update({e['measure']: (one.get('passed') or {}).get(f) or {} for f, es in parts.items() for e in es})
        port_sources = {spec['from'] for spec in bindings.values()}

        def read(value):
            if isinstance(value, str) and value.startswith(READ):
                if value[1:] in port_sources:
                    producer, port = value[1:].split('.', 1)
                    output = one['ports'][producer][port]
                    return one['outputs'][output]['from']
                family, name = value[1:].split('.', 1)
                if family not in built or name not in built[family]['exports']:
                    raise ValueError(f'a derived measure reads {value[1:]}, but no measure of {family} is named (or it does not export {name})')
                return self._rename(built[family]['exports'][name], names[family], {}, True)
            if isinstance(value, list):
                return [read(v) for v in value]
            if isinstance(value, dict):
                return {k: read(v) for k, v in value.items()}
            return value
        one['steps'] = read(one['steps'])
        design = self.comparison(query.get('comparison'))
        if combine_spec := design.get('combine'):
            self.combine_courses(one, query, measures, parts, names, combine_spec)
        if ports is not None:
            ports.update(one['ports'])
        if resolution_slots is not None:
            native_scales = {scale['family'] for scale in self.vocab['scales'] if scale.get('matrix_resolution')}
            for family, part in built.items():
                # A matrix selection declares which parameter chooses its data layer.
                selected = {name for spec in part['inputs'].values()
                            if 'matrix' in slot_kinds(spec['type'])
                            for name in self._refs((spec.get('select') or {}).get('bin_size'))}
                if family in native_scales:
                    selected.add('bin_size')
                renamed = (one.get('passed') or {}).get(family, {})
                slots = [renamed.get(name, name) for name in part['params'] if name in selected]
                if slots:
                    resolution_slots[family.removesuffix('-family')] = {'slots': slots, **part['resolution'](family)}
        lines = ['parameters:'] + [f'  {k}: {flow(v)}' for k, v in one['params'].items()]
        aliases = self.parameter_aliases(built, one)
        lines += [f'parameter_aliases: {flow(aliases)}'] if aliases else []
        lines += ['inputs:'] + [f'  {k}: {flow(v)}' for k, v in one['inputs'].items()]
        lines += ['steps:'] + self._steps(one['steps'], '')
        lines += ['outputs:'] + [f'  {k}: {flow(v)}' for k, v in one['outputs'].items()]
        # which outputs each named measure is read from: a call naming some measures in `measures` gets only those
        lines += ['measure_outputs:'] + [f'  {k}: {flow(v)}' for k, v in one['serves'].items()]
        # the outputs of a measure that need the control and that its reading does without (`needs_control: optional`)
        lines += (['control_addons:'] + [f'  {k}: {flow(v)}' for k, v in one['addons'].items()]) if one['addons'] else []
        # per family seeds parameter: its measures with a same-depth reading, true when declared depth-sensitive
        if one['depth_rule']:
            lines += ['depth_rule:']
            for k, v in one['depth_rule'].items():
                lines += [f'  {k}:'] + [f'    {m}: {flow(d)}' for m, d in v.items()]
        return '\n'.join(lines) + '\n', one['params']

    def _one_family(self, query, measures):
        """parameters, inputs, steps and outputs of a thin template whose measures belong to one family.

        Found, not written: the family fragment (family_of: it computes every measure on one window and one depth
        branch), the qualifier blocks (expansions: same_depth over depth_seeds, window over windows) and the steps each
        window block runs before the family with the family's bindings (family_statement: the named reference objects,
        registry `feeds`). Generated:
        - inputs: the vocabulary `inputs` bound by name (matrices, and those the family and upstream bind) +
          depth_reference_matrix (qualifier same_depth; without a target the draw reads matrices whole, same-depth);
        - a window block (qualifier window: for_values over its parameter), holding upstream, the family at full
          depth (as full) and a depth block (qualifier same_depth: for_values seed, same-depth then the family as
          m with depth_seed $seed). A measure whose registry qualifiers lack same_depth is done at full depth only:
          its template switch (`when`) is [] in the depth block and its family outputs are not exported from it.
          Whether same depth is the primary reading (`same_depth`) or a check (`{same_depth: check}`) does not change
          the wiring, only the limits (generated()). A switch of the family's includes under which no named measure
          sits is [] in both branches and its outputs are not exported (a composition naming part of a family);
        - one verdict step per measure (registry `verdict`): pair_contrast on the measure's output at full depth
          and in the depth block (registry fragment + output, found in the family fragment by its include alias),
          or a combined verdict (combined()) over two such verdicts. A further pair_contrast nested in a pair_contrast verdict
          (e.g. loop_strength.verdict.union) is its own step, named by its result_key, on its `output`. A verdict's
          `filter` goes to pair_contrast as is;
        - outputs: every family output at full depth and (unless full depth only) in the depth block as depth_<name>,
          the depth draws, and each verdict step; besides, each registered output (`fragment`/`output` and
          `secondary_outputs`) of a named measure whose fragment is an upstream include, as <alias>_<output>
          (<alias> when the names agree), with that fragment output's `when` (or the measure's switch)."""
        qualifiers = self.expansions(query, measures, self.vocab)
        depth, window = qualifiers.get('same_depth'), qualifiers.get('window')
        fam = self.family_statement(query, measures, window)
        fragment = load(self.root / 'fragments' / fam['include'] / 'fragment.yaml')
        alias = {s['include']: s['as'] for s in fragment['steps'] if 'include' in s}
        beside = self.besides(query, measures, fam['include'])
        via = {}   # family-level output name -> (the beside include's short name, its output)
        for frag, short, _, names, spec in beside:
            alias[frag] = short
            for name, out in names.items():
                fragment['outputs'][name] = {**spec['outputs'][out], 'from': f'{short}.{out}'}
                via[name] = (short, out)
        # a fragment the family includes more than once (feature-association, once per pair of quantities): its measure
        # is read from every copy (serving)
        copies = {}
        for s in fragment['steps']:
            if 'include' in s:
                copies.setdefault(s['include'], []).append(s['as'])
        for frag, short, *_ in beside:
            copies[frag] = [short]
        exported = {o['from']: name for name, o in fragment['outputs'].items()}
        # a measure without same_depth is done at full depth only (a reference object is computed upstream anyway)
        full_only = [e for e in query['measures'] if not self.depth_reading(measures[e['measure']]) and not measures[e['measure']].get('feeds')]
        # an added entry's switch (the label check) is the template's, not the family fragment's (gate_added)
        off = {w for e in full_only if not e.get('auto') for w in self._gates(e.get('when'))}
        # a switch that a measure done at both depths also sits under stays on in the depth block (sample_loop_calls:
        # the anchor peak fraction is full depth only, loop count is not)
        off -= {w for e in query['measures'] if e not in full_only for w in self._gates(e.get('when'))}
        # a switch of the family's includes that no named measure's include sits under (e.g. peak_sets of the loop
        # family when no anchor-peak measure is named): off in both branches, its outputs not exported
        named = {f for e in query['measures'] if not measures[e['measure']].get('derived')
                 for f, _, _ in self.outputs_of(measures[e['measure']])}
        gated = {s['include']: self._switch(s['when']) for s in fragment['steps'] if 'include' in s and self._switch(s.get('when'))}
        # every switch a named measure's include sits under stays, not only its first: loop-length-classes sits under
        # loop_length_classes and sample_loop_calls, and named alone it was turned off with the calls (scan of every
        # measure composed alone, 11-15: loop_length_retention computed nothing)
        unnamed = set(gated.values()) - {w for s in fragment['steps'] if s.get('include') in named for w in self._gates(s.get('when'))}
        # a switch a named measure's own fragment reads as a parameter (e.g. an order a fragment reads as data) is
        # data to it, not only a switch: it stays as the caller gives it
        unnamed -= {p for f in named if f in alias
                    for p in load(self.root / 'fragments' / f / 'fragment.yaml').get('parameters') or {}}
        # a switch that picks where a named measure's include reads an input ({from, when} items of its bind: the domain
        # family's fixed domains from the called boundaries or from the control's Arrowhead domains) is the caller's
        unnamed -= {w for s in fragment['steps'] if s.get('include') in named for v in (s.get('bind') or {}).values()
                    if isinstance(v, list) for item in v if isinstance(item, dict) for w in self._gates(item.get('when'))}
        off |= unnamed
        # An unexposed switch with an off default needs no explicit override.
        names = {e['measure'] for e in query['measures']}
        default_off = {k for k, spec in (fragment.get('parameters') or {}).items()
                       if k in unnamed and spec.get('default') == [] and not self.template_uses(spec, names)}
        # a family whose full-depth steps change when its same-depth block runs (boundary family: full depth is called
        # like the draws, the registered calls read beside, so full and same depth differ only in depth) reads the
        # family's seeds on its full include; the depth and halves blocks get [] (their outputs gated by it not exported)
        seeds_marked = bool(depth) and self.same_depth_seeds in (fragment.get('parameters') or {})
        if seeds_marked:
            off |= {self.same_depth_seeds}
        family_outputs = {name: o for name, o in fragment['outputs'].items()
                          if not self._gates(o.get('when')) & unnamed and o.get('export', True)}
        in_depth = {name: o for name, o in family_outputs.items()
                    if not self._gates(o.get('when')) & off and not self._full_only(o.get('when'))}
        # A family include can enable an auxiliary switch locally for an explicitly named output.
        local_switches = {s['include']: s['enable_for_named'] for s in fragment['steps'] if s.get('enable_for_named')}
        direct_gates = {f'{alias[frag]}.{output}': local_switches[frag] for e in query['measures'] if not e.get('auto')
                        for frag, output, _ in self.outputs_of(measures[e['measure']]) if frag in local_switches}
        for name, spec in family_outputs.items():
            if gate := direct_gates.get(spec['from']):
                family_outputs[name] = {**spec, 'when': [w for w in spec['when'] if w != f'${gate}']}

        # A family output as the steps after the blocks see it: exported by the window block as full_<name> /
        # depth_<name>, or (no window block) straight from the full include and the depth block.
        def src(include, name):
            """A family output as read on one branch: from the family include, or from the beside include next to it."""
            return f'{include}_{via[name][0]}.{via[name][1]}' if name in via else f'{include}.{name}'

        def beside_bind(include, source):
            """What a beside input reads: a family output (a name), or a template input ({input: name}); with full_only the
            input is read on the full-depth branch only (a depth draw has its own maps, which the template input is not)."""
            if isinstance(source, dict):
                return [] if source.get('full_only') and include != 'full' else source['input']
            return f'{include}.{source}'

        def beside_steps(include, params, when=None):
            """The beside includes of one branch, after its family include (`include` its alias)."""
            out = []
            for frag, short, bind, names, spec in beside:
                own = {k: v for k, v in (params or {}).items() if k in (spec.get('parameters') or {})}
                out.append({'include': frag, 'as': f'{include}_{short}', **({'when': when} if when else {}),
                            'bind': {k: beside_bind(include, v) for k, v in bind.items()}, **({'params': own} if own else {})})
            return out

        def ref(branch, name):
            if window:
                return f'per_window.{branch}_{name}'
            return src(branch, name) if branch in ('full', 'halves') else f'{branch}.{name}'

        def pairs(fragment_name, output):
            name = exported[f"{alias[fragment_name]}.{output}"]
            if not (depth and name in in_depth):
                return [ref('full', name)]
            # an output the depth block only gives under a condition the full branch does not have (the loop family's
            # call-based tables with registered loops): its depth reference is taken under that condition
            when = family_outputs[name].get('when')
            full_when, depth_when = self._on_branch(when, False), self._on_branch(when, True)
            later = ({'from': ref('depth', name), 'when': depth_when} if depth_when != full_when and depth_when
                     else ref('depth', name))
            return [ref('full', name), later]

        # Split-half pseudoreplicates (operator split_half, template parameter split_half_samples): the family once more on
        # the two random halves of each single sample, its pair tables read by every verdict as that sample's own noise
        # ruler (pair_contrast halves). The halves are resampled maps like a depth draw: the family's steps not redone at
        # same depth are not redone on them either (depth_branch), the switches off in the depth block are off here.
        verdicts = fam['include'] in self.halves_families and any(self.judged(measures[e['measure']].get('verdict'))
                                                             for e in query['measures'])
        halves_off = off if depth else unnamed
        in_halves = {name: o for name, o in family_outputs.items()
                     if not self._gates(o.get('when')) & halves_off and not self._full_only(o.get('when'))} if verdicts else {}
        branch_marked = 'depth_branch' in (fragment.get('parameters') or {})

        def halves(fragment_name, output, verdict):
            name = exported[f"{alias[fragment_name]}.{output}"]
            if name not in in_halves:
                return []
            when = self._on_branch(family_outputs[name].get('when'), True) if branch_marked else family_outputs[name].get('when')
            when = [] if when is None else when if isinstance(when, list) else [when]
            required = verdict.get('split_half_method')
            if required:
                parameter, value = next(iter(required.items()))
                when = [*when, {'equals': [f'${parameter}', value]}]
            return [{'from': ref('halves', name), 'when': [self.halves_on, *when]}]

        design = self.comparison(query.get('comparison'))
        def contrast(v, m, sid, when, reference):
            params = {k: v[k] for k in self.verdict_keys if k in v}
            params.update(reference_condition=f'${reference}', pairs='$paired_controls', pair_by='$pair_by',
                          between='$between_conditions', result_key=v['result_key'])
            params.update(design.get('contrast', {}))
            split = halves(m['fragment'], v.get('output', m['output']), v)
            output = v.get('output', m['output'])
            name = exported[f"{alias[m['fragment']]}.{output}"]
            gates = self._switch_ref(when) if when else None
            for gate in self._membership_gates(family_outputs[name].get('when')):
                gates = [*(gates if isinstance(gates, list) else [gates] if gates else []), gate]
            return dict(id=sid, operator=self.verdict_by, **({'when': gates} if gates else {}),
                        **{'in': {'pairs': pairs(m['fragment'], output),
                                  **({'halves': split} if split else {})}}, params=params)

        # template inputs: the vocabulary's `inputs` the family and its upstream bind by name, matrices first
        map_bind = {self.matrices: self.matrices} if self.matrices in fragment['inputs'] else {}
        bound = set(map_bind) | {v for v in fam['bind'].values() if isinstance(v, str)}
        bound |= {v for s in fam.get('upstream') or [] for v in (s.get('bind') or {}).values()}
        bound |= {v['input'] for _, _, bind, _, _ in beside for v in bind.values() if isinstance(v, dict)}   # a beside fragment's template inputs
        inputs = {i['name']: i['spec'] for i in self.vocab['inputs'] if i['name'] in bound}
        if (fragment['inputs'].get(self.matrices) or {}).get('require_balance') is False:
            inputs[self.matrices] = dict(inputs[self.matrices], select={**inputs[self.matrices]['select'], 'require_balance': False})
        # A parent flow binds these family slots to typed outputs of its own.
        for slot in query.get('bind', ()):
            if slot in fragment['inputs'] and slot not in inputs:
                inputs[slot] = fragment['inputs'][slot]
        if depth:
            inputs[self.draw_target_slot] = {'type': 'matrix', 'select': {
                'samples': f'${self.draw_target_samples}', 'bin_size': inputs[self.matrices]['select']['bin_size']},
                'count': {'min': 0, 'max': 1}}
        if in_halves:
            inputs[self.halves_matrices] = {'type': 'matrix', 'select': {
                'samples': self.halves_on, 'bin_size': inputs[self.matrices]['select']['bin_size']},
                'count': {'min': 0}}
        # The maps a measure reads when a merged map and the maps it was merged from are both registered (the engine's
        # map_units): a measure's `maps` (merged: one map per condition or factor; replicates: replicate statistics; or
        # {by: <parameter>, <value>: merged | replicates}) goes on the template's matrices; its measures must agree.
        units = {json.dumps(measures[e['measure']]['maps'], sort_keys=True) for e in query['measures']
                 if measures[e['measure']].get('maps') is not None}
        if len(units) > 1:
            raise ValueError(f"{query.get('name')}: its measures declare different maps ({', '.join(sorted(units))})")
        if units and self.matrices in inputs:
            unit = json.loads(units.pop())
            if isinstance(unit, dict):
                unit = {'by': f"${unit['by']}", **{k: v for k, v in unit.items() if k != 'by'}}
            inputs[self.matrices] = dict(inputs[self.matrices], select={**inputs[self.matrices]['select'], 'maps': unit})
        # The reference a measure pools or takes fixed positions from: a measure's `reference_maps: merged` makes the template's
        # reference_matrices hold one map per condition too (a registered merged map in place of the maps it was merged from, as
        # the pool takes them), so a fixed TAD set called on the merged control meets its reference_members.
        reference_units = {measures[e['measure']]['reference_maps'] for e in query['measures']
                           if measures[e['measure']].get('reference_maps') is not None}
        if len(reference_units) > 1:
            raise ValueError(f"{query.get('name')}: its measures declare different reference_maps ({', '.join(sorted(reference_units))})")
        if reference_units and self.reference_matrices in inputs:
            inputs[self.reference_matrices] = dict(inputs[self.reference_matrices], select={
                **inputs[self.reference_matrices]['select'], 'maps': reference_units.pop()})
        inner = list(fam.get('upstream') or [])
        # A registered output computed upstream (outside the family, at full depth once, e.g. the reference positions)
        # is exported by name <alias>_<output> (just <alias> when the output has the alias's name).
        upstream = {s['include']: s['as'] for s in inner if 'include' in s}
        upstream_when = {s['include']: s.get('when') for s in inner if 'include' in s}
        up_outputs = {}
        for frag, short in upstream.items():
            declared = load(self.root / 'fragments' / frag / 'fragment.yaml')['outputs']
            for name, spec in declared.items():
                if table := spec.get('deliver_if_kept'):
                    up_outputs[f'{short}_{name}'] = {'type': spec['type'], 'source': f'{short}.{name}',
                                                    'deliver_if_kept': table,
                                                    **({'when': spec['when']} if 'when' in spec else {})}
        for e in query['measures']:
            if measures[e['measure']].get('derived'):
                continue
            for frag, output, when in self.outputs_of(measures[e['measure']]):
                if frag in alias:
                    continue
                if frag not in upstream:
                    raise ValueError(f"{e['measure']}: fragment {frag} is neither in family fragment {fam['include']} nor the fragment of a named position set or intermediate (feeds)")
                o = load(self.root / 'fragments' / frag / 'fragment.yaml')['outputs'][output]
                when = o.get('when') or when or upstream_when[frag] or (self._switch_ref(e['when']) if e.get('when') else None)
                name = upstream[frag] if output == upstream[frag] else f'{upstream[frag]}_{output}'
                up_outputs[name] = dict(type=o['type'], source=f'{upstream[frag]}.{output}', **({'when': when} if when else {}))
        full_params = {**{switch: [] for switch in sorted(unnamed - default_off)},
                       **({self.same_depth_seeds: f'${self.family_seeds(fam["include"], depth)}'} if seeds_marked else {})}
        full_params.update({gate: SWITCH_ON for gate in direct_gates.values()})
        inner.append({'include': fam['include'], 'as': 'full', 'bind': {**map_bind, **fam.get('bind', {})},
                      **({'params': full_params} if full_params else {})})
        inner += beside_steps('full', full_params)
        derived_outputs, owner = {}, {}   # owner: {output or step name: the measure it serves}, for measure_outputs
        for e in query['measures']:
            m = measures[e['measure']]
            if m.get('derived'):
                step, outs_of = self.derived_step(m, fam, fragment, window)
                inner.append(step)
                derived_outputs.update(outs_of)
                owner.update({name: m['measure'] for name in outs_of})
        outs = {name: o['source'] for name, o in up_outputs.items()}
        outs.update({name: o['source'] for name, o in derived_outputs.items()})
        for name in family_outputs:
            outs[f'full_{name}'] = src('full', name)
            if depth and name in in_depth:
                outs[f'depth_{name}'] = f'depth.{name}'
        # the family's includes reading the trans-keeping maps, and whether any is on in the depth block
        readers = [s for s in fragment['steps'] if 'include' in s and self.trans_matrices in (s.get('bind') or {}).values()]
        trans_on = self.trans_matrices in (fam.get('bind') or {}) and any(not (self._gates(s.get('when')) & off) for s in readers)
        # the extra draw runs under the readers' switch (when they all have the same one)
        trans_when = {s.get('when') for s in readers}
        trans_when = {'when': trans_when.pop()} if len(trans_when) == 1 and None not in trans_when else {}
        if depth:
            params = {'depth_seed': '$seed', **{switch: [] for switch in sorted(off - default_off)}}
            if 'depth_branch' in (fragment.get('parameters') or {}):
                # the family's own steps that are not redone at same depth read it (loop family: registered loops)
                params['depth_branch'] = ['enabled']
            why = {'why': 'Full depth only: ' + ', '.join(measures[e['measure']]['title'] for e in full_only) + '.'} if full_only else {}
            draw_bind = {self.matrices: self.matrices, self.draw_target_port: self.draw_target_slot}
            bind = {self.matrices: f'draw.{self.draw_maps}', **fam.get('bind', {})}
            if self.native_slot in bind:
                bind[self.native_slot] = []   # the rebalanced draw has its own cooler counts, with no matching .hic
            # a family that takes no chroms (the locus family: its viewpoint may lie on any chromosome) draws and balances
            # only the chromosomes it looks at (the viewpoint's, vocabulary viewpoint_chroms); the draw would otherwise
            # inherit chroms from the template and offer it to the caller
            chroms_off = {} if 'chroms' in (fragment.get('parameters') or {}) else {'chroms': '$viewpoint_chroms'}
            draws = [{'include': self.draw_include, 'as': 'draw', 'bind': draw_bind, **({'params': chroms_off} if chroms_off else {})}]
            block_outs = {'draws': f'draw.{self.draw_draws}'}
            if self.trans_matrices in bind:
                bind[self.trans_matrices] = f'draw_trans.{self.draw_maps}' if trans_on else f'draw.{self.draw_maps}'
            if trans_on:
                draws.append({'include': self.draw_include, 'as': 'draw_trans', **trans_when, 'bind': draw_bind, 'params': {**self.trans_draw, **chroms_off},
                              'why': 'Trans measures need the trans contacts kept: whole-map downsampling to the same target, rebalanced genome-wide.'})
                block_outs['trans_draws'] = f'draw_trans.{self.draw_draws}'
            inner.append({'id': 'depth', 'for_values': {'seed': f'${self.family_seeds(fam["include"], depth)}'}, 'steps': [
                *draws, {'include': fam['include'], 'as': 'm', 'bind': bind, 'params': params, **why}, *beside_steps('m', params)],
                'outputs': {**{name: src('m', name) for name in in_depth}, **block_outs}})
            outs.update({name: f'depth.{name}' for name in block_outs})
        if in_halves:
            params = {switch: [] for switch in sorted(halves_off - default_off)}
            if branch_marked:
                params['depth_branch'] = ['enabled']
            # the halves beside every selected sample: a family step that needs the control (or another condition)
            # among its matrices runs as at full depth, and the samples' own steps are the full branch's (same reuse key)
            bind = {self.matrices: [self.matrices, 'halves_draw.matrices'], **fam.get('bind', {})}
            if self.native_slot in bind:
                bind[self.native_slot] = []   # a half is made here from a cooler: it has no .hic
            if self.trans_matrices in bind:
                bind[self.trans_matrices] = [bind[self.trans_matrices], 'halves_draw.matrices']   # the halves keep trans
            inner.append({'id': 'halves_draw', 'for_values': {self.half_param: [1, 2]}, 'steps': [
                {'id': 'split', 'operator': self.halves_operator, 'when': self.halves_on, 'for_each': self.halves_matrices,
                 'in': {self.halves_input: self.halves_matrices}, 'params': {self.half_param: f'${self.half_param}', self.halves_chroms: '$chroms'},
                 'why': f'Split-half pseudoreplicates of each single sample: the distance between its two halves is its own noise ruler ({self.verdict_by} halves).'}],
                'outputs': {'matrices': 'split'}})
            inner.append({'include': fam['include'], 'as': 'halves', 'when': self.halves_on, 'bind': bind,
                          **({'params': params} if params else {})})
            inner += beside_steps('halves', params, self.halves_on)
            outs.update({f'halves_{name}': src('halves', name) for name in in_halves})
        steps = [{'id': 'per_window', 'for_values': {'window': f'${window}'}, 'steps': inner, 'outputs': outs}] if window else inner
        outputs = {name: {'type': o['type'], 'from': f'per_window.{name}' if window else o['source'],
                          **({'deliver_if_kept': o['deliver_if_kept']} if 'deliver_if_kept' in o else {}),
                          **({'when': o['when']} if 'when' in o else {})} for name, o in {**up_outputs, **derived_outputs}.items()}
        for name, o in family_outputs.items():
            full_when, depth_when = self._on_branch(o.get('when'), False), self._on_branch(o.get('when'), True)
            if seeds_marked:
                # the template reads the family's own seeds parameter where the fragment reads same_depth_seeds
                full_when = self._renamed_ref(full_when, self.same_depth_seeds, self.family_seeds(fam['include'], depth))
            outputs[name] = {'type': o['type'], 'from': ref('full', name), **({'when': full_when} if full_when else {})}
            if table := o.get('deliver_if_kept'):
                outputs[name]['deliver_if_kept'] = table
            elif depth and name in in_depth:
                outputs[f'depth_{name}'] = {'type': o['type'], 'from': ref('depth', name),
                                            **({'when': depth_when} if depth_when else {})}
        if depth:
            outputs['depth_draws'] = {'type': 'depth_draw_table', 'from': 'per_window.draws' if window else 'depth.draws'}
            if trans_on:
                outputs['depth_trans_draws'] = {'type': 'depth_draw_table',
                                                'from': 'per_window.trans_draws' if window else 'depth.trans_draws', **trans_when}
        wired, by_key = len(steps), {}
        for e in query['measures']:
            m, when = measures[e['measure']], e.get('when')
            v = m.get('verdict')
            if not self.judged(v):
                continue
            # each verdict step serves its measure (a further verdict on another output, a combined verdict's two steps too)
            owned = len(steps)
            if v['by'] == self.verdict_by:
                steps.append(contrast(v, m, m['measure'], when, 'reference_condition'))
                by_key[v['result_key']] = m['measure']
                # a further verdict of the same measure on another of its outputs (e.g. loop strength on the union
                # positions): its own step, named by its result_key
                for key, sub in v.items():
                    if isinstance(sub, dict) and sub.get('by') == self.verdict_by:
                        # under the switches of the family output it reads (the union positions need each sample's own
                        # loops, sample_loop_calls); left out when that output is not exported (a switch no named
                        # measure turns on)
                        name = exported[f"{alias[m['fragment']]}.{sub['output']}"]
                        if name not in family_outputs:
                            continue
                        gates = [*self._switch_names(when), *[g for g in self._switch_names(family_outputs[name].get('when'))
                                                         if g not in self._switch_names(when)]]
                        steps.append(contrast(sub, m, sub['result_key'], ','.join(gates) or None, 'reference_condition'))
            else:
                t = v['to_treated']
                steps.append(contrast(t, m, m['measure'] + '_to_treated', when, t['reference']))
                steps.append(dict(id=m['measure'], operator=v['by'], **({'when': self._switch_ref(when)} if when else {}),
                                  **{'in': {'to_reference': by_key[v['to_reference']], 'to_treated': m['measure'] + '_to_treated'}},
                                  params={v['condition']: f"${v['condition']}", 'result_key': v['result_key']}))
            owner.update({step['id']: m['measure'] for step in steps[owned:]})
        for step in steps[wired:]:
            outputs[step['id']] = {'type': 'metric_table', 'from': step['id'], **({'when': step['when']} if step.get('when') else {})}
        # the time course of every named measure with one number per sample (courses()): trajectory_steps over the
        # pairs its verdict reads (full depth and the depth block), under condition_order and the measure's own switch
        for e, m, v in self.courses(query, measures):
            sid, when = m['measure'] + self.course_suffix, self.course_when(e)
            reads = pairs(m['fragment'], v.get('output', m['output']))
            if v.get('course_inputs'):
                reads = [{'from': pairs(m['fragment'], option['output']), 'when': option['when']}
                         for option in v['course_inputs']]
            steps.append(self.comparison_course(design, m, reads, sid, when, {}))
            for table in design['course']['outputs']:
                key = sid if table == 'summary' else f'{sid}_{table}'
                outputs[key] = {'type': 'metric_table', 'from': f'{sid}.{table}', 'when': when}
                owner[key] = m['measure']
        # the summary of every named measure that declares `summary:` (stage 3, DESIGN-IMPL §2.1): one step beside its verdict step,
        # reading the tables the measure serves and its verdict tables. Not in `owner`: its outputs are `summary_of` outputs, which
        # follow their measure in asked_outputs and are in no entry of measure_outputs.
        summary_steps = []
        if any(measures[e['measure']].get('summary') for e in query['measures']):
            ports_now = self.serving(query, measures, outputs, owner, exported, copies, upstream, depth)[1]
            for e in query['measures']:
                m = measures[e['measure']]
                if m.get('summary'):
                    step = self.summary_step(e, m, steps, outputs, owner, ports_now[m['measure']])
                    steps.append(step)
                    summary_steps.append((m['measure'], step))
                    for table in self.summaries['outputs']:
                        outputs[f"{step['id']}_{table}"] = {'type': 'metric_table', 'from': f"{step['id']}.{table}",
                                                           'summary_of': m['measure'],
                                                           **({'when': step['when']} if step.get('when') else {})}
        # the measures' figures (registry `plots:`, tools/plots.py): leaves under the switch `plots`
        def refs(fragment_name, output, in_depth_too):
            if fragment_name in alias:
                return pairs(fragment_name, output) if in_depth_too else pairs(fragment_name, output)[:1]
            name = upstream[fragment_name] if output == upstream[fragment_name] else f'{upstream[fragment_name]}_{output}'
            return [f'per_window.{name}' if window else up_outputs[name]['source']]
        for step in self.plot_steps(query, measures, refs):
            if step['operator'] == self.plots_pairs_verb:
                step = dict(step, params={**step['params'], **design.get('contrast', {})})
            steps.append(step)
            outputs[step['id']] = {'type': 'figure', 'from': step['id'], 'when': step['when']}
        owner.update({sid: e['measure'] for e in query['measures'] for sid, _ in self.plot_figures(e, measures[e['measure']])})
        fam['derived'] = [measures[e['measure']]['fragment'] for e in query['measures'] if measures[e['measure']].get('derived')]
        fam['derived'] += [frag for frag, *_ in beside]
        params = self.template_parameters(query, measures, fam, qualifiers, [inputs, steps, outputs])
        self.reading_values(query, summary_steps, params)
        # a parameter nothing reads is not offered: a caller who gave it got the same result, listed as used (variant
        # runs 11-15: chroms on the locus family, a switch the wiring sets to [] in every include)
        read, taken = param_use.reads('', {**self._fragments(), '': dict(parameters=params, inputs=inputs, steps=steps,
                                                                        outputs=outputs)}, reads_of=self._reads_of())
        params = {k: v for k, v in params.items() if k in read}
        # an input only switched-off steps take (deg sets of a family whose gene measure is not named) goes with them
        # A provided typed replacement substitutes a step output at compile time;
        # no included step needs to consume the replacement input directly.
        dropped = {k for k in inputs if k not in taken and not inputs[k].get('replaces')}
        inputs = {k: v for k, v in inputs.items() if k not in dropped}
        steps = self._unbind(steps, dropped)
        # each family output as the template's top level sees it (a derived measure of another family reads it)
        exports = {name: ref('full', name) for name in family_outputs}
        # the depth rule's input (rules/hic.py depth_seeds): per family seeds parameter, whether each measure with a same-depth
        # reading is declared depth-sensitive and why, in words a card reader follows (registry depth_sensitive)
        # and the sample pairs it compares beyond the reference ones (a verdict's `compares`, a time course, the agreement rule)
        # (a measure computed at equal depth as part of its definition, equal_depth_definition, has its own draw and is not
        # in the rule)
        coursed = {m['measure'] for _, m, _ in self.courses(query, measures)} | {
            e['measure'] for e in query['measures'] if measures[e['measure']].get('course_of')}
        rule = {self.family_seeds(fam['include'], depth): {e['measure']: self.depth_declared(measures[e['measure']], e['measure'] in coursed)
                                                      for e in query['measures'] if self.depth_reading(measures[e['measure']])}} if depth else {}
        serves, ports, addons = self.serving(query, measures, outputs, owner, exported, copies, upstream, depth)
        return dict(params=params, inputs=inputs, steps=steps, outputs=outputs, exports=exports, depth_rule=rule,
                    serves=serves, ports=ports, addons=addons, resolution=self.resolution_declaration(fragment))

    def summary_step(self, entry, m, steps, outputs, owner, ports):
        """The `measure_summary` step of a measure that declares `summary:` (composition.yaml `summaries:` names the operator, its
        slots and its parameters). It reads, as `tables`, the measure's served outputs of a type its slot takes (at full depth and in
        the depth block, each under its own conditions), and, as `contrast`, the measure's verdict steps. The planner adds the `judged`
        slot and the `requirements` after the checks are placed (planner/quality.py). The declaration goes in without its labels, so a
        wording change moves no reuse key."""
        c = self.summaries
        if c is None or c['by'] not in self.lib.operators:
            raise ValueError(f"{m['measure']} declares summary:, but composition.yaml of {self.lib.name} has no summaries: naming a registered operator")
        slots, names = c['inputs'], c['params']
        spec = self.lib.operators[c['by']].spec['inputs']
        taken = slot_kinds(spec[slots['tables']]['type'])
        # the `nulls` slot (S3-8): the measure's served outputs of a type it takes (the association_null tables), kept apart from
        # the tables the summary rows read
        null_taken = slot_kinds(spec[slots['nulls']]['type']) if slots.get('nulls') in spec else set()
        tables, nulls, seen = [], [], set()
        # the tables the summary reads (the row specs' and the positions'), as (delivery folder, file): the template outputs a step
        # writes them are read too, though a measure's registered outputs name what it is judged from and not every table it
        # delivers (loop strength is judged from its pair table; each sample's strengths are another output)
        declared_tables = {tuple(t.split('/', 1)) for t in
                           [r['table'] for r in m['summary'].get('rows') or []]
                           + [r['left_out']['table'] for r in m['summary'].get('rows') or [] if isinstance(r.get('left_out'), dict)]
                           + [(m['summary'].get('positions') or {}).get('table') or '']
                           if '/' in t}
        for target in dict.fromkeys([*ports.values(), *self.table_outputs(m, steps, outputs, taken, declared_tables)]):
            o = outputs[target]
            when = o.get('when')
            if '$plots' in (when if isinstance(when, list) else [when]):
                continue        # a table that exists only for a figure: the plots switch must not move the summary's key
            kind = tables if o['type'] in taken else nulls if o['type'] in null_taken else None
            if kind is not None and o['from'] not in seen:
                seen.add(o['from'])
                kind.append({'from': o['from'], 'when': o['when']} if o.get('when') else o['from'])
        contrast = [{'from': s['id'], 'when': s['when']} if s.get('when') else s['id']
                    for s in steps if owner.get(s.get('id')) == m['measure'] and s.get('operator') == self.verdict_by]
        gate = {'when': self._switch_ref(entry['when'])} if entry.get('when') else {}
        label = ('label', 'note')
        declared = {k: ([{f: v for f, v in row.items() if f not in label} for row in value] if k in ('rows', 'nulls') else
                        {f: v for f, v in value.items() if f not in label} if k == 'positions' else value)
                    for k, value in m['summary'].items()}
        # the control, the design and the test are read only by a measure that has verdict steps to compare conditions with (a
        # measure with none is summarized as its levels, and a dataset of one condition, which has no control to give, still gets
        # them: the step would otherwise be left out for lack of the control)
        compares = {names['reference']: '$' + c['reads']['reference'], names['design']: '$' + c['reads']['design'],
                    names['test']: '$' + c['reads']['test']} if contrast else {}
        params = {names['measure']: m['measure'], names['summary']: declared, **compares,
                  **({names['scopes']: '$' + c['reads']['scopes']} if 'scopes' in c['reads'] else {}),
                  **({names['unit']: m['sample_unit']} if m.get('sample_unit') else {})}
        return dict(id=m['measure'] + c['suffix'], operator=c['by'], **gate,
                    **{'in': {slots['tables']: tables, **({slots['contrast']: contrast} if contrast else {}),
                              **({slots['nulls']: nulls} if nulls else {})}}, params=params,
                    why=f"The numbers of {m['title']} as two long tables: each condition's level and each condition against the reference, "
                        "with the test, its unit, p and its floor.")

    def table_outputs(self, m, steps, outputs, taken, declared):
        """The template outputs of a type the summary takes that an operator step writes as one of the `declared` tables ((delivery
        folder, file)), in output order: a measure's registered outputs name what it is judged from, not every table it delivers
        (loop strength is judged from its pair table; each sample's strengths are another output of the fragments it is made of),
        and the engine keeps and delivers those tables (compiler.table_outputs), so the summary reads them. An output is the table
        when the step writes it (compiler.writes), the output is the one named as the file (`measure.summary` is summary.tsv; a
        step named alone has one) and it comes through the measure's own fragment: the tables of another measure's fragments that
        happen to share the operator (the fixed loops' strengths beside the strengths of the anchor pairs) are not its."""
        from ...compiler import writes
        found = []
        for key, o in outputs.items():
            if o.get('type') not in taken or o.get('summary_of'):
                continue
            made = self.producer(steps, str(o['from']))
            if made and m['fragment'] in made[2] and any(
                writes(self.lib, made[0], t) and (
                    made[1] in ('', t[1].rpartition('.')[0])
                    or len((self.lib.operators[made[0]['operator']].spec.get('outputs') or {})) == 1
                )
                for t in declared
            ):
                found.append(key)
        return found

    def producer(self, steps, ref, seen=()):
        """(the operator step, the name of its output, [the fragments passed through]) that a step reference `alias.output` of these
        steps comes from, following the outputs of the included fragments and of a block of steps (`for_values`, its `outputs`)
        down to an operator step; None when it has none."""
        alias, _, rest = ref.partition('.')
        for step in steps:
            if step.get('as') == alias and 'include' in step:
                inner = ((self.lib.queries.get(step['include']) or {}).get('outputs') or {}).get(rest)
                if inner and ref not in seen:
                    got = self.producer(self.lib.queries[step['include']]['steps'], inner['from'], (*seen, ref))
                    return (got[0], got[1], [step['include'], *got[2]]) if got else None
            elif step.get('id') == alias and 'steps' in step and rest in (step.get('outputs') or {}) and ref not in seen:
                return self.producer(step['steps'], step['outputs'][rest], (*seen, ref))
            elif step.get('id') == alias and step.get('operator'):
                return step, rest, []
        return None

    def reading_values(self, query, summary_steps, params):
        """The template parameters a measure's reading axes set, on its summary step (`reading_values`: {parameter: $parameter}), so that
        a changed primary or companion moves the step's key (DESIGN-READINGS §4.1). `params`: the template's parameters, which say
        the name each axis parameter has here."""
        if not summary_steps:
            return
        from ...measure_schema import reading_axes
        axes = reading_axes(self.lib, {'measures': query['measures'], 'parameters': params})
        key = self.summaries['params']['readings']
        for name, step in summary_steps:
            values = {p: f'${p}' for row in axes if row['measure'] == name for p in row['params'].values()}
            if values:
                step['params'][key] = dict(sorted(values.items()))

    def serving(self, query, measures, outputs, owner, exported, copies, upstream, depth):
        """{measure: the template outputs it is read from} of one family, in output order: its registered outputs
        (`fragment`/`output`, `secondary_outputs`) at full depth and in the depth block, the position sets or intermediates
        it feeds, its verdict, time-course and plot steps, its derived outputs, and the depth draws of a measure with a
        same-depth reading. The engine keeps, for the measures a call asks for, these outputs and the steps they read
        (their judgment against replicates is read from the same per-sample tables, so it stays with them)."""
        names, ports, addons = {}, {}, {}
        # a reference object's checks of the lists it reads (secondary_outputs marked readers: true, e.g. the loop list
        # check of the fixed positions) serve every measure of the template: whoever reads the positions sees them
        checks = [upstream[o['fragment']] if o['output'] == upstream[o['fragment']] else f"{upstream[o['fragment']]}_{o['output']}"
                  for e in query['measures'] for o in measures[e['measure']].get('secondary_outputs') or []
                  if o.get('readers') and o['fragment'] in upstream]
        for e in query['measures']:
            m = measures[e['measure']]
            mine = [n for n, who in owner.items() if who == m['measure']] + checks
            exposed, optional = {}, []
            marked = self.addon_outputs(m)
            for frag, output, _ in self.outputs_of(m):
                if m.get('derived'):
                    targets = [output]
                elif frag in upstream:
                    alias = upstream[frag]
                    targets = [alias if output == alias else f'{alias}_{output}']
                else:
                    targets = [exported.get(f'{alias}.{output}') for alias in copies.get(frag, [])]
                for target in targets:
                    if target not in outputs:
                        continue
                    # Repeated uses of a fragment (e.g. association of several pairs
                    # of quantities) have separately named family outputs.
                    port = output if len(targets) == 1 else target
                    exposed[port] = target
                    mine.append(target)
                    if (frag, output) in marked:
                        optional.append(target)
                    if f'depth_{target}' in outputs:
                        exposed[f'depth_{port}'] = f'depth_{target}'
                        mine.append(f'depth_{target}')
                        if (frag, output) in marked:
                            optional.append(f'depth_{target}')
            ports[m['measure']] = exposed
            if optional:
                addons[m['measure']] = [o for o in outputs if o in optional]
            if depth and self.depth_reading(m):
                mine += ['depth_draws', 'depth_trans_draws']
            names[m['measure']] = [o for o in outputs if o in mine]
        return names, ports, addons

    def courses(self, query, measures):
        """(entry, measure, verdict) of the named measures that get a generic time course: judged by pair_contrast on
        value `difference` (sample pair tables with one number per sample, value_a / value_b: counts, lengths,
        strengths, the P(s) slope), the course the comparison recipe's operator reads. Position-wise measures (retention, new, A/B labels, insulation, PC1 correlation) have no number
        per sample, so no direction. A measure whose course is registered on its own (a named measure with
        `course_of: <it>`) is left to that one."""
        own = {measures[e['measure']].get('course_of') for e in query['measures']}
        return [(e, measures[e['measure']], measures[e['measure']]['verdict']) for e in query['measures']
                if self.has_course(measures[e['measure']]) and e['measure'] not in own]

    def has_course(self, m):
        """A measure gets the generic time course under condition_order (courses()): judged by pair_contrast on one
        number per sample (value difference). Not a measure judged per log distance bin (registry `runs`, decay_ratio):
        one course per bin would be dozens of lines; its card reads each condition against the control by distance range."""
        v = m.get('verdict')
        return (isinstance(v, dict) and v.get('by') == self.verdict_by and v.get('value') == 'difference'
                and not m.get('runs'))

    def course_when(self, entry):
        return [f'${self.course}'] + ([f"${entry['when']}"] if entry.get('when') else [])

    def derived_step(self, m, fam, fragment, window):
        """(the include of a derived measure's fragment, {output name: {type, source}}). It runs in its family's window
        block (or at the top without one) after the family at full depth, which it reads as `full`: a read of this
        family's output is full.<output>, of this family's input is bound as the family binds it; a read of another
        family is left as @<family>.<output> for wiring() to resolve. Full depth only (the families draw their depths
        on their own scales)."""
        d = m['derived']
        bind = {}
        for key, value in d['reads'].items():
            family, name = value.split('.', 1)
            if family != fam['include']:
                bind[key] = READ + value
            elif name in fragment['outputs']:
                bind[key] = f'full.{name}'
            elif name in fragment['inputs']:
                bind[key] = self.matrices if name == self.matrices else (fam.get('bind') or {}).get(name, name)
            else:
                raise ValueError(f"{m['measure']}: {value} it reads is neither an output nor an input of family fragment {family}")
        step = {'include': m['fragment'], 'as': m['measure'], 'bind': bind}
        if window and 'window' in self.qualifier_names(m):
            step['params'] = {'window': '$window'}
        own = load(self.root / 'fragments' / m['fragment'] / 'fragment.yaml')['outputs']
        return step, {name: {'type': o['type'], 'source': f"{m['measure']}.{name}"} for name, o in own.items()}

    def resolution_declaration(self, fragment):
        """What a family fragment says of a common `bin_size` (the engine's rule common_bin_size reads it): `bin_size: follows`,
        or `bin_size: {own: <why>}` (with `unless_alone: true` when a request of that family alone takes the common size).
        Read only for a family that has a resolution slot, so the call comes back with the family's name."""
        def declared(family):
            said = fragment.get('bin_size')
            if said == 'follows':
                return {'bin_size': 'follows'}
            if isinstance(said, dict) and set(said) == {'own'} and said['own']:
                return {'bin_size': 'own', 'why': said['own'], **({'unless_alone': True} if fragment.get('unless_alone') else {})}
            raise ValueError(f"{family}: bin_size must be `follows` or `{{own: <why>}}`, got {said!r}")
        return declared

    def depth_declared(self, m, course=False):
        """{sensitive, basis, compares?} of a measure's registry depth_sensitive, as the template's depth_rule carries it
        (the basis is read on the card: receipt depth_reads; `source`, where the basis comes from, stays in the registry).
        compares: the sample pairs its verdict compares besides the reference replicates and the reference against each
        other condition, for the rule's coverage (depth_rule.pairs). Entries are data (depth_rule.KINDS), the engine names
        no parameter: `replicates` (registry depth_sensitive.pairs: the agreement rule, every condition's replicate pairs),
        the entries a verdict declares in its own `compares` (a second baseline: which parameters name its two conditions
        and the switch), and for a time course (the conditions adjacent in COURSE, the order parameter) an ordered_steps
        entry."""
        d = m.get('depth_sensitive') or {}
        v = m.get('verdict')
        compares = ([d['pairs']] if d.get('pairs') else []) + \
            (list(v.get('compares') or []) if isinstance(v, dict) else []) + \
            ([{'kind': 'ordered_steps', 'order': self.course}] if course else [])
        return {'sensitive': bool(d.get('sensitive')), 'basis': d.get('basis'),
                **({'default_draws': d['default_draws']} if 'default_draws' in d else {}),
                **({'compares': compares} if compares else {})}

    def _unbind(self, steps, slots):
        """steps with each include's binding of a dropped template input set to [] (an input that may stay empty)."""
        out = []
        for step in steps:
            step = dict(step)
            if 'steps' in step:
                step['steps'] = self._unbind(step['steps'], slots)
            if 'bind' in step:
                step['bind'] = {k: [] if isinstance(v, str) and v in slots else v for k, v in step['bind'].items()}
            out.append(step)
        return out
