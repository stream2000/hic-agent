"""Several families in one template: renames of clashing parameters, inputs, steps and outputs; the template's parameters with their defaults; the shared runtime slots; the comparison recipes.

Moved from the asset composer (sets/core/tools/render.py, stage 2.4-b). The bodies are its text with `SET` read as
`self.root`, the module tables as attributes of the composer, and the functions as methods."""
import json

from ...param_use import default_view, rename_default
from .assets import load
from .consts import ASKED, DEFAULT_KEYS, MARK_KEYS


class Combine:
    def combine(self, built, taken=(), side=(), guests=()):
        """One template from several families' wiring. A name two families both use for different things is renamed
        in each to <family>_<name> (boundary_, compartment_, loop_): a parameter with different specs (the scale
        bin_size always; then passed to the includes that declare it), a template input with different specs (those
        selecting by the scale), a top-level step or include alias (full, depth), an output. Names the families use
        alike stay one: the sample scope, depth_seeds, peaks, the switches. A family's parameter that another family's
        include would inherit by name (leaking) is renamed in the family that has it too. Steps keep the families' order. `taken`: names
        used inside a block of a family a derived measure runs in; a top-level step of that name is renamed too.
        `side`: families added only as side evidence of one main family (the template's other family): a name they share
        with it is renamed in the side family alone, so the main family's parameters, inputs, steps and outputs are
        called as in its template alone (an agent's bin_size to a loop template stays bin_size), and the side family
        reads the main family's scale (P(s) beside the loops at the loops' bin size).

        `guests`: families present only for measures the generator adds (the label check): a name a guest shares with
        another family is renamed in the guest alone, so the template keeps the parameter, input and output names it has
        without them (a caller's bin_size stays bin_size)."""
        prefix = {f: f.removesuffix('-family') + '_' for f in built}
        guests = set(guests)
        # side evidence is judged among the families the caller named (the added label check is not a main family)
        side = set(side) - guests if len([f for f in built if f not in side and f not in guests]) == 1 else set()
        keep = lambda f, n: bool(side) and (f not in side or n == 'bin_size')   # names not renamed in host family f
        scales = {c['family']: c for c in self.vocab['scales']}

        def clashing(get, alike_ok=True):
            seen = {}
            for f, b in built.items():
                for k, v in get(b).items():
                    seen.setdefault(k, []).append(v)
            return {k for k, vs in seen.items() if len(vs) > 1 and (not alike_ok or any(v != vs[0] for v in vs))}

        renamed = {}
        # One analysis view (wrap-up W1): where families differ on `view` only in that one family's default
        # follows its recipe (assembly.view:<recipe parameter>:..., the compartment family: CustardPy's Juicer PC1 is per
        # whole chromosome) and the others take the assembly's view, the template keeps one `view` with the recipe-following
        # default. A cooler call still gets the assembly's view everywhere; a call whose recipe needs whole chromosomes
        # runs every family on whole chromosomes instead of being refused.
        views = {f: b['params']['view'] for f, b in built.items() if 'view' in b['params']}
        independent_views = {f for f in views if scales[f].get('independent_view')}
        views = {f: v for f, v in views.items() if f not in independent_views}
        following = {json.dumps(v, sort_keys=True): v for v in views.values()
                     if str(v.get('default_from') or '').startswith('assembly.view:')}
        if len(following) == 1 and all({k: x for k, x in v.items() if k != 'default_from'} ==
                                        {k: x for k, x in next(iter(following.values())).items() if k != 'default_from'}
                                        and str(v.get('default_from') or '').split(':')[0] == 'assembly.view' for v in views.values()):
            shared = next(iter(following.values()))
            built = {f: ({**b, 'params': {**b['params'], 'view': shared}} if f in views else b) for f, b in built.items()}
        hosts = {f: b for f, b in built.items() if f not in guests}
        clash_all = clashing(lambda b: b['params']) | self.leaking(built)
        seen_host = {}
        for b in hosts.values():
            for k, v in b['params'].items():
                seen_host.setdefault(k, []).append(v)
        clash_host = {k for k, vs in seen_host.items() if len(vs) > 1 and any(v != vs[0] for v in vs)} | self.leaking(hosts)
        host_names = {n for b in hosts.values() for n in b['params']}
        # Keep the shared view when those families agree, and namespace the independent views.
        shared_views = [built[f]['params']['view'] for f in views]
        separate_views = independent_views and shared_views and all(v == shared_views[0] for v in shared_views)
        family_params = {}
        for f, b in built.items():
            # a guest's parameter the template does not have takes the prefix too (qc_h, qc_similarity): the template's
            # parameter list gains no short name that acts only in the added check (a viewpoint template takes no chroms);
            # one the template has alike stays shared (the boundary family's chroms), and the added switch keeps its name
            # (a name already prefixed, or whose prefixed form the family has itself, qc_weight and weight, stays)
            own = {n for n in set(b['params']) - host_names - {self.label_check, self.batch_check}
                   if not n.startswith(prefix[f]) and prefix[f] + n not in b['params']}
            clash = clash_all | own if f in guests else clash_host
            passed = {n: prefix[f] + n for n in b['params'] if n in clash and (f in guests or not keep(f, n))}
            if separate_views:
                if f in independent_views:
                    passed['view'] = prefix[f] + 'view'
                else:
                    passed.pop('view', None)
            family_params[f] = passed

        # Two families can declare identical caller rules but read different view slots.
        # Keep the common name for the caller override and bind the other defaults to their own views.
        view_users = {}
        for f, b in built.items():
            for name, spec in b['params'].items():
                if view := default_view(str(spec.get('default_from') or '')):
                    view_users.setdefault(name, {})[f] = family_params[f].get(view, view)
        shared_view_defaults = {}
        for name, users in view_users.items():
            if len(set(users.values())) > 1 and all(name not in family_params[f] for f in users):
                primary = next((f for f, view in users.items() if view == 'view'), next(iter(users)))
                for f, view in users.items():
                    if view != users[primary]:
                        family_params[f][name] = prefix[f] + name
                        shared_view_defaults[f, prefix[f] + name] = name

        for f, b in built.items():
            passed = family_params[f]
            # a renamed parameter wins over one already named so: depth_seeds clashing (the depth family declares its own)
            # becomes <family>_depth_seeds, the name of the family's own seeds parameter (family_seeds), whose default
            # reads the template's depth_seeds that the clash removes; the family's depth_seeds spec stands in for both
            params = {passed.get(n, n): spec for n, spec in b['params'].items() if n in passed or n not in passed.values()}
            # a renamed parameter whose default comes from the data still reads the dataset's convention by its own
            # name (qc_chroms reads the dataset's chroms, not the assembly's: self-test 2, compose of the qc and depth
            # families); one with a literal family default keeps it (boundary 1, loop 0 peak flank bins), except a condition
            # the family allows to be absent (reference_condition: [condition, null], default null): null is no value, so
            # the dataset's declared control still fills it (integration beside compartment: integration_reference_condition)
            # and a dataset without one leaves it null
            for n, new in passed.items():
                spec = params[new]
                kinds = spec.get('type') if isinstance(spec.get('type'), list) else [spec.get('type')]
                optional_condition = 'default' in spec and spec['default'] is None and 'condition' in kinds
                if ('dataset_key' not in spec and ('default' not in spec or optional_condition)
                        and spec.get('dataset_default', True)):
                    params[new] = {**params[new], 'dataset_key': n}
            # a default that reads the family's bin size by name (dataset.matrix_format_choice:<bin parameter>:...) reads it
            # under the name the template gives it (compartment_bin_size beside other families)
            for new, spec in list(params.items()):
                origin = str(spec.get('default_from') or '')
                if origin.startswith('dataset.matrix_format_choice:') or default_view(origin):
                    rule = rename_default(origin, passed)
                    if shared := shared_view_defaults.get((f, new)):
                        rule = f'param_or:{shared}:{rule}'
                    params[new] = {**spec, 'default_from': rule}
                if 'logbin_ranges' in spec:
                    params[new] = {**params[new], 'logbin_ranges': self._rename(spec['logbin_ranges'], {}, passed, False)}
            if 'bin_size' in passed:
                scale = scales[f]
                params[passed['bin_size']] = {**params[passed['bin_size']], 'basis': scale['means'] + scale['basis']}
            if side and f in side and 'bin_size' in params:
                params.pop('bin_size')   # the main family's scale, declared there
            inputs = {k: self._rename(v, {}, passed, False) for k, v in b['inputs'].items()}
            renamed[f] = dict(passed=passed, params=params, inputs=inputs)
        def clashes(families):
            seen_inputs = {}
            for f in families:
                for k, v in renamed[f]['inputs'].items():
                    seen_inputs.setdefault(k, []).append(v)
            clash_in = {k for k, vs in seen_inputs.items() if len(vs) > 1 and any(v != vs[0] for v in vs)}
            top = {}
            for f in families:
                for step in built[f]['steps']:
                    for key in ('id', 'as'):
                        if key in step:
                            top.setdefault(step[key], set()).add(f)
            clash_ids = {k for k, fs in top.items() if len(fs) > 1 or k in taken}
            seen_out = {}
            for f in families:
                for k in built[f]['outputs']:
                    seen_out.setdefault(k, []).append(f)
            return clash_in, clash_ids, top, {k for k, fs in seen_out.items() if len(fs) > 1}
        every, among_hosts = clashes(list(built)), clashes(list(hosts))
        out = dict(params={}, inputs={}, steps=[], outputs={}, names={}, serves={}, ports={}, addons={}, depth_rule={})
        for f, b in built.items():
            r = renamed[f]
            clash_in, clash_ids, top, clash_out = every if f in guests else among_hosts
            top = every[2]
            names = {n: prefix[f] + n for n in clash_in | clash_ids if (n in r['inputs'] or n in top and f in top[n])
                     and not (side and f in hosts and f not in side)}
            out['names'][f] = names
            for k, v in r['params'].items():
                out['params'].setdefault(k, v)
            for k, v in r['inputs'].items():
                out['inputs'][names.get(k, k)] = v
            out['steps'] += self._rename_steps(b['steps'], names, r['passed'], r['passed'])
            out_name = lambda k: prefix[f] + k if k in clash_out and not (side and f in hosts and f not in side) else k
            for k, v in b['outputs'].items():
                out['outputs'][out_name(k)] = self._rename(v, names, r['passed'], True)
            # a family's own seeds parameter renamed in the clash (quality checks' depth_seeds -> qc_depth_seeds)
            out['depth_rule'].update({r['passed'].get(k, k): v for k, v in b['depth_rule'].items()})
            for measure, outs in b['serves'].items():
                out['serves'][measure] = [out_name(k) for k in outs]
                out['ports'][measure] = {port: out_name(k) for port, k in b['ports'][measure].items()}
            for measure, outs in b['addons'].items():
                out['addons'][measure] = [out_name(k) for k in outs]
        out['passed'] = {f: r['passed'] for f, r in renamed.items()}
        return out

    def leaking(self, built):
        """A family's template parameter that would reach another family's step: some include of the other family
        declares a parameter of that name and the other family does not have it itself (so on its own it takes the
        fragment's default). Left as one template parameter it would flow into the other family's include by name
        (compose of the qc family, whose depth_seed defaults to 0, and a family with a same-depth block: the full-depth
        include took seed 0, its rows were labelled branch=depth and judged together with the same-depth ones;
        card-compact 11-15). Such a name is renamed <family>_<name> in the family that has it and passed only to its own
        includes: a family's parameters act in its own part of the template."""
        reach = {f: self._included_parameters(b['steps']) for f, b in built.items()}
        return {n for f, b in built.items() for n in b['params']
                if any(n in reach[g] and n not in built[g]['params'] for g in built if g != f)}

    def _included_parameters(self, steps):
        """The parameters the includes among steps (blocks too) declare: the names an include takes from the template by
        name when its step does not pass them (the engine's include rule: a same-named template parameter is inherited)."""
        names = set()
        for step in steps:
            if 'include' in step:
                names |= set(load(self.root / 'fragments' / step['include'] / 'fragment.yaml').get('parameters') or {})
            names |= self._included_parameters(step.get('steps') or [])
        return names

    def _rename(self, value, names, params, refs):
        """A copy of a generated value with `$<parameter>` renamed (params) and, where it is a reference (refs: a bind,
        in, from or block output value), a template input or top-level step renamed (names; `<id>.<output>` too)."""
        if isinstance(value, str):
            if value.startswith('$') and value[1:] in params:
                return '$' + params[value[1:]]
            head, dot, rest = value.partition('.')
            return names[head] + dot + rest if refs and head in names else value
        if isinstance(value, list):
            return [self._rename(v, names, params, refs) for v in value]
        if isinstance(value, dict):
            return {k: self._rename(v, names, params, refs) for k, v in value.items()}
        return value

    def _rename_steps(self, steps, names, params, passed):
        out = []
        for step in steps:
            step = dict(step)
            for key in ('id', 'as'):
                if step.get(key) in names:
                    step[key] = names[step[key]]
            for key in ('bind', 'in', 'outputs', 'for_each'):
                if key in step:
                    step[key] = self._rename(step[key], names, params, True)
            for key in ('params', 'for_values', 'when'):
                if key in step:
                    step[key] = self._rename(step[key], names, params, False)
            if 'steps' in step:
                step['steps'] = self._rename_steps(step['steps'], names, params, passed)
            if 'include' in step:
                # a renamed parameter no longer flows into the include by name: pass it
                declared = load(self.root / 'fragments' / step['include'] / 'fragment.yaml').get('parameters') or {}
                given = {old: f'${new}' for old, new in passed.items() if old in declared and old not in (step.get('params') or {})}
                if given:
                    step['params'] = {**(step.get('params') or {}), **given}
            out.append(step)
        return out

    def parameter_aliases(self, built, one):
        """{<family>_<name>: the template's name} for every family parameter the template does not call that way. combine()
        renames a name two families both use to <family>_<name>, so one quantity's parameter is decay_slope_ranges when
        the quality family is composed too and slope_ranges when it is not; an agent that copied the name from one plan
        page into the next composition was told it is not a parameter (node 1, 11-15). With these the <family>_<name>
        form is accepted wherever that family is in the template (compiler: parameter_aliases), and a name a plan page
        shows keeps working in a composition of fewer or more measures. The sample scope is never renamed."""
        passed = one.get('passed') or {}
        aliases = {}
        for f, b in built.items():
            prefix = f.removesuffix('-family') + '_'
            for n in b['params']:
                final, alias = (passed.get(f) or {}).get(n, n), prefix + n
                if n in self.sample_scope or alias == final or alias in one['params'] or final not in one['params']:
                    continue
                aliases.setdefault(alias, final)
        return aliases

    def combine_courses(self, one, query, measures, parts, names, spec):
        """Collect the always-enabled readings after family aliases have been assigned."""
        family = {e['measure']: f for f, es in parts.items() for e in es}
        always = [c for c in self.courses(query, measures) if not c[0].get('when')]
        if not always:
            return
        owner = self.combine_owner(query, measures)[1]['measure']
        reads = []
        for _, m, _ in always:
            step = m['measure'] + self.course_suffix
            reads.append(f"{names.get(family[m['measure']], {}).get(step, step)}.{spec['input']}")
        when = [f'${self.course}']
        one['steps'].append(self.comparison_combiner(spec, reads, when, {}))
        for table in spec['outputs']:
            key = f"{spec['id']}_{table}"
            one['outputs'][key] = {'type': 'metric_table', 'from': f"{spec['id']}.{table}", 'when': when}
            one['serves'][owner] = [*one['serves'].get(owner, []), key]
        for param in spec.get('parameters', []):
            concept = next(c for c in self.vocab['concepts'] if c['name'] == param)
            one['params'][param] = {'type': concept['type'], **concept['defaults'], 'basis': concept['means']}

    def comparison_course(self, design, measure, ref, sid, when, params):
        course = design['course']
        values = {**params, 'analysis': measure['verdict']['result_key'],
                  'quantity': measure.get('sample_quantity') or measure['title'], 'unit': measure.get('sample_unit', '')}
        knobs = {k: values.get(v[1:], v) for k, v in course['params'].items()}
        return dict(id=sid, operator=course['operator'], **{'in': {'pairs': ref}}, when=when, params=knobs)

    def comparison_combiner(self, spec, reads, when, params):
        knobs = {k: params.get(v[1:], v) if v.startswith('$') else v for k, v in spec['params'].items()}
        return dict(id=spec['id'], operator=spec['operator'], when=when, **{'in': {spec['input']: reads}}, params=knobs)

    def comparison_steps(self, name, bindings, params):
        """An authored comparison block. Its inputs are the registered measures' typed pair-value ports."""
        design, measures = self.comparison(name), self.registry()
        values = {**{p: None for p in (design.get('combine') or {}).get('parameters') or []}, **params}
        when = [values.get('condition_order', '$condition_order')]
        steps, outputs, reads = [], {}, []
        for measure, alias, ports in bindings:
            m = measures[measure]
            if not self.has_course(m):
                raise ValueError(f'{measure} has no per-sample pair values for {name}')
            port = m['verdict'].get('output', m['output'])
            sid = alias + self.course_suffix
            reads_pairs = [alias + '.' + p for p in (port, 'depth_' + port) if p in ports]
            steps.append(self.comparison_course(design, m, reads_pairs, sid, when, values))
            outputs.update({alias + '_' + table: sid + '.' + table for table in design['course']['outputs']})
            if 'combine' in design:
                reads.append(sid + '.' + design['combine']['input'])
        if spec := design.get('combine'):
            steps.append(self.comparison_combiner(spec, reads, when, values))
            outputs.update({t: spec['id'] + '.' + t for t in spec['outputs']})
        return dict(steps=steps, outputs=outputs)

    def template_parameters(self, query, measures, fam, qualifiers, wired):
        """The template's parameters, in this order: the sample scope, the scale, the parameters of the family fragment
        and of the upstream fragments (a block variable replaced by its list: window -> windows, depth_seed ->
        depth_seeds and the qualifier's other parameters), every `$name` the generated wiring reads, the parameters a
        switch requires. Each spec: type from the vocabulary (list[type] for a list name); default from the family
        fragment, else the vocabulary concept's `defaults`, else an upstream fragment; for a list name, the family
        parameter's `list_default` or the qualifier registry's `parameters` (a default of null adds null to the type); the
        scale from vocabulary `scales`
        (dataset_key: the dataset convention it reads). The template's `parameter_overrides` win.

        A fragment group whose measures all declare their parameters (D95; strict_members) has no other source: the
        default of a parameter a member declares is read from the members (family consistency makes them equal), before
        anything the fragment, the vocabulary or the scale says."""
        concepts = {}
        for c in self.vocab['concepts']:
            concepts[c['name']] = (c, False)
            if c.get('list'):
                concepts[c['list']] = (c, True)
        blocks = {c['name']: c['list'] for c in self.vocab['concepts'] if c.get('list') in qualifiers.values()}
        labels = {c['name'] for c in self.vocab['labels']}
        family = load(self.root / 'fragments' / fam['include'] / 'fragment.yaml').get('parameters') or {}
        names = {e['measure'] for e in query['measures']}
        family = {k: v for k, v in family.items() if self.template_uses(v, names)}
        upstream = [load(self.root / 'fragments' / s['include'] / 'fragment.yaml').get('parameters') or {}
                    for s in fam['upstream'] + [{'include': f} for f in fam.get('derived') or []]]
        extra = {}   # a qualifier's own parameters (same_depth: depth_seeds, depth_reference)
        for q in qualifiers:
            extra.update((measures[q].get('parameters') or {}) if q in measures else {})
        names = [*self.sample_scope, 'bin_size', 'chroms']
        for spec in [family] + upstream:
            for name in spec:
                if name in blocks:
                    names += [blocks[name]] + [n for n in extra if n != blocks[name]]
                elif name not in labels:
                    names.append(name)
        # the family's own seeds parameter of its same-depth block (family_seeds) comes right after the template's
        own_lists = {self.family_seeds(fam['include'], v): v for q, v in qualifiers.items() if q == 'same_depth'}
        names += [r for r in self._refs(wired) if r not in labels and r not in blocks and r not in own_lists]
        for name in list(names):
            c = concepts.get(name, ({}, False))[0]
            names += c.get('requires') or []
        names = list(dict.fromkeys(names))
        for own, base in own_lists.items():
            names.insert(names.index(base) + 1, own)
        names.append(ASKED)
        scale = next(c for c in self.vocab['scales'] if c['family'] == fam['include'])
        declared = self.member_defaults(self.strict_members(fam['include'], measures))
        params = {}
        for name in names:
            if name == 'bin_size':
                if name not in declared and 'default_from' not in scale:
                    raise ValueError(f"vocabulary scale {scale['name']} has no default_from and a measure of {fam['include']} "
                                     'declares no parameters to give one: the group is not fully migrated')
                spec = {'type': scale['type'], **(declared.get(name) or {'default_from': scale['default_from']})}
                spec.update({'dataset_key': scale['dataset_key']} if scale.get('dataset_key') else {'dataset_default': False})
                spec['basis'] = concepts['bin_size'][0]['means'] + scale['basis']
                if str(spec.get('default_from', '')).startswith('dataset.shared_resolution_for_log_bins:'):
                    spec['logbin_ranges'] = []
                    for row in query['measures']:
                        measure = measures[row['measure']]
                        entries = measure.get('parameters') or {}
                        if band := (entries.get('bin_size') or {}).get('logbin_range'):
                            density = entries['contact_decay.bins_per_decade']['default']
                            gates = ['$' + w.strip() for w in row.get('when', '').split(',') if w.strip()]
                            spec['logbin_ranges'].append(dict(measure=row['measure'], range='$' + band,
                                                              bins_per_decade=density, when=gates))
                params[name] = spec
                continue
            if name in own_lists:
                base = own_lists[name]
                short = fam['include'].removesuffix('-family')
                params[name] = {'type': params[base]['type'], 'default_from': f'param:{base}',
                                **({'depth_match': True} if params[base].get('depth_match') else {}),
                                'basis': concepts[base][0]['means'] + f' For the {short} family only (its same-depth block); '
                                         f'Give this parameter to override {base} for this family.'}
                continue
            c, is_list = concepts[name]
            spec = {'type': f"list[{c['type']}]" if is_list else c['type']}
            own = {k: v for k, v in (family.get(name) or {}).items() if k in DEFAULT_KEYS}
            if is_list and c['name'] in family and 'list_default' in family[c['name']]:
                own = {'default': family[c['name']]['list_default']}
            sources = [declared.get(name) or {}, own, extra.get(name) or {}, c.get('defaults') or {}]
            sources += [{k: v for k, v in u.get(name, {}).items() if k in DEFAULT_KEYS} for u in upstream]
            spec.update(next((x for x in sources if x), {}))
            # a default a vocabulary concept declares once (default_from: concept:<name>) is the literal the concept holds
            if str(spec.get('default_from') or '').startswith('concept:') and 'default' not in spec:
                spec['default'] = self.concept_default(spec.pop('default_from').split(':', 1)[1])
            # the family fragment's equal-depth switch marker reaches every template and composition of the family
            # (compiler.single_sample_switches turns such a switch off when one sample is selected)
            spec.update({k: v for k, v in {**c, **(family.get(name) or {})}.items() if k in MARK_KEYS})
            if 'default' in spec and spec['default'] is None:
                # a parameter left empty by default takes null too: a block variable whose block this template does not
                # have (no named measure carries its qualifier) is a plain parameter, depth_seed int or null with null =
                # full depth (the decay curves or the registered TAD count composed alone)
                kinds = spec['type'] if isinstance(spec['type'], list) else [spec['type']]
                spec['type'] = kinds if 'null' in kinds else kinds + ['null']
            # a sentence that holds in this family only (what its pooling step does with the value) follows the means
            spec['basis'] = ' '.join([c['means'], *([c['family_notes'][fam['include']]] if fam['include'] in c.get('family_notes', {}) else [])])
            params[name] = spec
        # an override of a parameter this family does not have belongs to another family of the template (a switch
        # only one family reads, e.g. decay_curves); wiring() checks that some family has it
        for name, override in (query.get('parameter_overrides') or {}).items():
            if name in params:
                # an override that names where the default comes from replaces the default the vocabulary gave
                keep = {k: v for k, v in params[name].items() if not ('default_from' in override and k in DEFAULT_KEYS)}
                params[name] = {**keep, **override}
        return params

    def _refs(self, value):
        if isinstance(value, str):
            return [value[1:]] if value.startswith('$') else []
        items = value.values() if isinstance(value, dict) else value if isinstance(value, list) else []
        return [r for v in items for r in self._refs(v)]

    def strict_members(self, fragment, measures):
        """The measures of the fragment group `fragment` (those whose fragment it includes) when every one of them declares
        its parameters (D95), else []. A group with a legacy member keeps reading its fragment and vocabulary defaults."""
        held = {s['include'] for s in self.includes_of(fragment)}
        members = [m for m in measures.values() if m.get('fragment') in held and m.get('kind') in (None, 'measure')
                   and m.get('status') != 'not_implemented']
        return members if members and all(isinstance(m.get('parameters'), dict) for m in members) else []

    def member_defaults(self, members):
        """{template parameter name: {default | default_from}} of the entries the strict members declare (a list concept's
        value is also given under its list name: window -> windows). The first member that declares an entry gives it;
        the load check's family consistency and default_mismatches see to it that the others say the same."""
        lists = {c['name']: c['list'] for c in self.vocab['concepts'] if c.get('list')}
        out = {}
        split = set(self.shared_choices(members))   # members that differ on a runtime slot: the family fragment gives the group's
        for m in members:
            for key, entry in m['parameters'].items():
                value = {k: entry[k] for k in ('default', 'default_from') if k in entry}
                if '.' in key or not value or key in split:
                    continue
                for name in (key, lists.get(key)):
                    if name:
                        # a list concept's plain name (window) is a template parameter only where no named measure
                        # sweeps it (no window block): it runs at the first of the declared values, the one the compiler
                        # keeps when a sweep does not apply
                        one = (name == key and lists.get(key) and isinstance(value.get('default'), list)
                               and value['default'])
                        out.setdefault(name, {'default': value['default'][0]} if one else value)
        return out

    def shared_choices(self, members):
        """{parameter: {value: [measures]}} of the runtime slots on which the members of one fragment group declare different
        defaults (D109: reference_drf_script_segments is CustardPy's own segment table, segment_calling=custardpy_script,
        while the other DRF measures default to native). The group's default for such a slot is the family fragment's own;
        a composition that names measures which agree on another value takes theirs (choice_overrides)."""
        values = {}
        for m in members:
            for key, entry in (m.get('parameters') or {}).items():
                if '.' in key or entry.get('level') != 'runtime_slot' or 'default' not in entry:
                    continue
                values.setdefault(key, {}).setdefault(json.dumps(entry['default'], sort_keys=True), []).append(m['measure'])
        return {k: {json.loads(v): sorted(ms) for v, ms in sorted(byv.items())} for k, byv in sorted(values.items()) if len(byv) > 1}

    def group_default(self, fragment, key):
        """The family fragment's own default of a parameter (the group's default where its members differ), else None."""
        entry = (load(self.root / 'fragments' / fragment / 'fragment.yaml').get('parameters') or {}).get(key) or {}
        if 'default' in entry:
            return entry['default']
        origin = str(entry.get('default_from') or '')
        if origin.startswith('concept:'):
            return self.concept_default(origin.split(':', 1)[1])
        return None

    def concept_default(self, name):
        """The single-sourced default a vocabulary concept declares (defaults.default); a concept without one is an error."""
        found = [c for c in self.vocab['concepts'] if c['name'] == name]
        if not found or 'default' not in (found[0].get('defaults') or {}):
            raise ValueError(f'vocabulary concept {name!r} declares no defaults.default')
        return found[0]['defaults']['default']

    def choice_overrides(self, families, measures, asked, given):
        """(overrides, notes, problems) for the shared runtime slots of the composed families (shared_choices): the named
        measures of a family that declare such a slot agree on a value other than the group's default -> that value, with a
        note the delivery carries as it carries switched_on; they disagree -> a refusal naming both values (one name, one
        meaning: one parameter cannot hold two values in one plan), which the call raises unless it gives the slot itself
        (api.compose; the composer does not see the call's params). A slot the request gives itself is left alone."""
        overrides, notes, problems = {}, [], []
        for fam, part in families.items():
            members = self.strict_members(fam, measures)
            for key, by_value in self.shared_choices(members).items():
                if key in given:
                    continue
                named = {m: (measures[m].get('parameters') or {})[key]['default'] for m in
                         sorted({e['measure'] for e in part} & asked) if key in (measures[m].get('parameters') or {})}
                values = {json.dumps(v, sort_keys=True): v for v in named.values()}
                if len(values) > 1:
                    said = '; '.join(f"{', '.join(m for m, v in named.items() if v == value)} {key}={value}"
                                     for value in values.values())
                    problems.append({'param': key, 'what': f'the named measures declare different {key}',
                                     'hint': f'{said}. One plan takes one {key}: give {key} to choose one, or compose the '
                                             'measures separately.'})
                    continue
                if not values:
                    continue
                value = next(iter(values.values()))
                if value == self.group_default(fam, key):
                    continue
                # the group's other declared values (the members that default the slot otherwise), for the plan record's alternatives
                others = [{'value': other, 'by': ms[0], 'source': measures[ms[0]]['parameters'][key].get('source')}
                          for other, ms in by_value.items() if other != value]
                overrides[key] = {'default': value, 'declared_by': sorted(named),
                                  **({'declared_others': others} if others else {})}
                notes.append({'switch': key, 'measures': sorted(named),
                              'note': f"{key}={value} for the named {', '.join(sorted(named))}, as the measure declares "
                                      f"(the family default is {self.group_default(fam, key)}; give {key} to choose another)"})
        return overrides, notes, problems
