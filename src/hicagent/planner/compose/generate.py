"""The delivery and limits text of a composition, the basis texts of its parameters, the plot steps, and compose.

Moved from the asset composer (sets/core/tools/render.py, stage 2.4-b). The bodies are its text with `SET` read as
`self.root`, the module tables as attributes of the composer, and the functions as methods."""
from pathlib import Path
import yaml

from .assets import flow
from .consts import MARK


class Generate:
    def compose(self, request):
        """Generate the ordinary query fields and typed port targets for a group of measure includes."""
        measures = self.registry()
        out = self.measure_selection(request, measures)
        if out['problems']:
            return out
        head = out.pop('head')
        query = dict(head, bind=request.get('bind', ()), measure_bindings=out['measure_bindings'])
        ports = out['ports'] = {}
        text = self.generated(query, measures, ports=ports, resolution_slots=out.setdefault('resolution_slots', {}))
        rendered = yaml.load(self.render_parameters(request['name'], text, self.vocabulary()[1], out['problems']),
                             Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader))
        out['query'] = {**head, **rendered}
        params = out['query'].setdefault('parameters', {})
        if self.side_evidence not in params and any(measures[e['measure']].get('side_evidence') for e in out['entries']):
            # A caller who names the side measure explicitly can still give the switch.
            params.update(self.gate_added({'params': {}}, {self.side_evidence}, gate=False)['params'])
        # plots=["enabled"] is taken by every composition (COMPOSE_HOW): one whose measures register no plot still
        # declares it, so the call compiles and the plan lists plots as given but read by no step (nothing to draw)
        if 'plots' not in params:
            concept = next(c for c in self.vocab['concepts'] if c['name'] == 'plots')
            out['query']['parameters']['plots'] = {'type': concept['type'], 'default': concept['defaults']['default'],
                                                   'basis': concept['means']}
        return out

    def generated(self, query, measures, auto=(), ports=None, resolution_slots=None):
        wired, params = self.wiring(query, measures, ports, resolution_slots)
        items, limits = [], list(query.get('template_limits') or [])
        named = query['measures']
        qualifiers = [measures[q] for q in self.expansions(query, measures, self.vocab) if q in measures]
        if any(self._verdicts(measures[m['measure']].get('verdict')) for m in named):
            qualifiers.append(measures['replicate_rule'])
        for entry in named:
            m = measures[entry['measure']]
            for i, d in enumerate(m.get('delivers') or []):
                item = {'quantity': d['quantity'], 'table': d['table'], 'columns': d['columns']}
                if d.get('where'):
                    item['where'] = d['where']
                note = d.get('note', '')
                if entry.get('primary') and i == 0:
                    note = 'Primary quantity. ' + note
                if note:
                    item['note'] = note
                # a switch of the measure's own delivery under the name its family has in this template (qc_cluster_counts)
                own = ','.join(self.renamed.get(m['measure'], {}).get(w.strip(), w.strip())
                                for w in str(d.get('when') or '').split(',') if w.strip())
                # the entry's own switch too: the name its family gives the parameter when two families clash on it (boundary_peak_sets)
                named_when = self.renamed_when(m['measure'], entry.get('when'))
                gate = self.dependency_gate(m, query['measures'])
                membership = [f"{param.lstrip('$')} has {value}" for param, value in (x['contains'] for x in self._membership_gates(gate))]
                when = [w for w in (named_when, own, *membership) if w]
                if when:
                    item['when'] = ','.join(when)
                item['measure'] = m['measure']
                items.append(item)
            items += self.between_delivers(entry, m)
            items += [dict(d, when=self.renamed_when(m['measure'], d['when'])) for d in self.plot_delivers(entry, m)]
            items += [d for e, x, v in self.courses(query, measures) if e is entry
                      for d in self.course_delivers(e, x, v, self.comparison(query.get('comparison'))['readings'])]
            items += self.combine_delivers(query, measures, entry)
            # the , that joins several switches is syntax; the text says "a and b"
            switch = f"(when {' and '.join(str(entry['when']).split(','))} is given) " if entry.get('when') else ''
            limits += [switch + self.limit_text(x, params) for x in m.get('limits') or []]
        for q in qualifiers:
            for x in q.get('limits') or []:
                if x.get('per_family'):
                    limits += self.family_limits(query, measures, x, params)
                    continue
                limits.append(self.limit_text(x, params))
        for c in self.vocab['concepts']:
            if c['name'] in params:
                limits += [self.limit_text(x, params) for x in c.get('limits') or []]
        seen = set()
        limits = [x for x in limits if not (x in seen or seen.add(x))]
        lines = ['delivers:']
        for item in items:
            first = True
            for key, value in item.items():
                lines.append(('- ' if first else '  ') + f'{key}: {flow(value)}')
                first = False
        lines.append('limits:')
        lines += [f'- {flow(x)}' for x in limits]
        # a measure entry's switch under the name its family has in this template when two families clash on it (the
        # entry says peak_sets, the template's parameter is boundary_peak_sets): the library puts these in the entries on
        # load, so the engine reads the switch the template really has
        switches = {e['measure']: self.renamed_when(e['measure'], e['when']) for e in query['measures']
                    if e.get('when') and not e.get('auto')}
        switches = {m: w for m, w in switches.items()
                    if w != next(e['when'] for e in query['measures'] if e['measure'] == m)}
        if switches:
            lines.append('measure_switches: ' + flow(switches))
        if auto:
            # entries the template file does not list but the generator adds (the label check): the library joins them to
            # `measures` on load (hicagent.library), so every reader of the measure list sees them
            lines.append('auto_measures:')
            lines += [f'- {flow(e)}' for e in auto]
        return MARK + wired + '\n'.join(lines) + '\n'

    def between_delivers(self, entry, m):
        """The table of two conditions compared with each other (pair_contrast between.tsv, switch between_conditions) of a
        measure judged by pair_contrast: its rows of the measure's analysis, the verdict table's columns."""
        v = m.get('verdict')
        if not isinstance(v, dict) or v.get('by') != self.verdict_by or not v.get('result_key'):
            return []
        when = ','.join([self.between] + ([entry['when']] if entry.get('when') else []))
        return [{'quantity': f"{m['title']}: two conditions compared with each other",
                 'table': f'{self.verdict_by}/between.tsv',
                 'columns': ['branch', 'analysis', 'reference_condition', 'condition', 'across_min', 'margin', 'verdict', 'strength'],
                 'where': {'analysis': v['result_key']},
                 'note': 'Same judgment as against the control, for two non-control conditions (reference_condition = the first named in between_conditions).',
                 'when': when, 'measure': m['measure']}]

    def renamed_when(self, measure, when):
        """A `when` text (switches joined by ,) with each name the way the measure's family has it in this template."""
        return ','.join(self.renamed.get(measure, {}).get(w.strip(), w.strip()) for w in str(when or '').split(',') if w.strip())

    def combine_delivers(self, query, measures, entry):
        """Deliver the comparison recipe's declared decision tables (its combine `delivers`: quantity, columns, note per
        output table, under the combine operator's result directory) on its first course measure."""
        combine = self.comparison(query.get('comparison')).get('combine')
        if not combine:
            return []
        owner = self.combine_owner(query, measures)
        if not owner or owner[0] is not entry:
            return []
        return [{'quantity': combine['delivers'][t]['quantity'], 'table': f"{combine['operator']}/{t}.tsv",
                 'columns': combine['delivers'][t]['columns'], 'note': combine['delivers'][t]['note'],
                 'when': self.course, 'measure': owner[1]['measure']} for t in combine['outputs']]

    def combine_owner(self, query, measures):
        """(entry, measure, verdict) of the course measure the decision tables belong to: the first named one that has no
        switch of its own (always computed), else the first."""
        coursed = self.courses(query, measures)
        return next((c for c in coursed if not c[0].get('when')), coursed[0] if coursed else None)

    def course_delivers(self, entry, m, v, readings):
        """Describe the tables this comparison delivers for a quantity."""
        when = ','.join([self.course] + ([entry['when']] if entry.get('when') else []))
        where = {'analysis': v['result_key']}
        items = self._course_items(entry, m, v, when, where) + [
                {'quantity': f"{m['title']}: every sample's own value (definition, unit, the sample set)", 'table': 'trajectory_steps/sample_values.tsv',
                 'columns': self.sample_columns, 'where': where,
                 'note': 'One row per sample of the control and the conditions of condition_order: its own value of the quantity (quantity says what it '
                         'is, value_unit its unit), position in the order (0 = the control), and the set of samples the course reads.',
                 'when': when, 'measure': m['measure']},
                {'quantity': f"{m['title']}: effect of each time point against the control, on two scales", 'table': 'trajectory_steps/endpoints.tsv',
                 'columns': self.endpoint_columns, 'where': where,
                 'note': 'Two rows per time point, one per scale (scale, scale_unit): linear = the difference in the quantity\'s own unit, log2 = the '
                         'log2 ratio (only where every mean is positive); a conclusion about a count or a ratio near zero can flip with the scale, so '
                         'neither is chosen. effect = time point mean against the control mean on the scale (signed); effect_pairs = the mean pair '
                         'value between control and time-point samples on the same scale, ruler_min to ruler_max the control replicate pairs\' values on '
                         'that scale, effect_vs_ruler whether effect_pairs is larger than every control pair (the change and its ruler are always on '
                         'the same scale). fraction_of_endpoint = the ratio of effects on the scale, (effect of the time point) / (effect of the '
                         'endpoint) (linear: (t - control) / (endpoint - control); never a ratio of raw values), with fraction_min / fraction_max '
                         'over every combination of control, time-point and endpoint sample; fraction_status unreliable when the endpoint\'s effect is '
                         'itself within the control fluctuation (the number is given, not to be read). A single-sample time point is judged against the control\'s replicate pairs only '
                         '([single sample side]). A reading, not a verdict.',
                 'when': when, 'measure': m['measure']},
                {'quantity': f"{m['title']}: onset, fraction and last step, on two scales", 'table': 'trajectory_steps/endpoint_summary.tsv',
                 'columns': self.endpoint_summary_columns, 'where': where,
                 'note': 'Two rows per analysis, one per scale. onset = the first time point of condition_order whose effect_pairs is larger than '
                         'every control replicate pair (onset_threshold: the largest control pair on this scale; none: no time point is; no_ruler: the '
                         'control has no replicate pair); last_step is the last two time points, last_step_difference against ruler_max '
                         '(last_step_vs_ruler: beyond_ruler_pairs = still moving, within_ruler_pairs = within the control fluctuation, levelled off as '
                         'far as the control replicates can tell); fractions lists each time point\'s fraction of the endpoint. onset_agreement, '
                         'fraction_agreement, last_step_agreement: same when the two scales conclude alike, depends_on_scale when they do not (read '
                         'both rows, the answer depends on the scale), one_scale_only when log2 does not exist for this quantity.',
                 'when': when, 'measure': m['measure']}]
        return [item for item in items if Path(item['table']).stem in readings]

    def _course_items(self, entry, m, v, when, where):
        """The steps and overall course tables of a measure's time course."""
        return [
            {'quantity': f"{m['title']}: course of each step in condition order", 'table': 'trajectory_steps/steps.tsv',
             'columns': self.course_step_columns, 'where': where,
             'note': 'Decided step by step between adjacent conditions of condition_order (trajectory_steps, with the previous condition '
                     'as baseline, by the same replicate-against-replicate rule): beyond variation is up or down by the change of the '
                     'replicate means, within variation is coded flat (no clear change); mean_from and mean_to are the replicate means of the two conditions (change: their '
                     'difference in the quantity\'s own unit, change_log2: their log2 ratio). Beside each step, on the scale difference_unit names: '
                     'step_difference (mean difference of the sample pairs across the two conditions) and the control\'s replicate-pair '
                     'differences ruler_min to ruler_max (n_ruler_pairs of them), so a step is read against the control replicates even where '
                     'its own conditions have one sample and no verdict; step_vs_ruler says whether the step is larger than every control pair. '
                     'Read the branch the card head names (chosen by the depth rule of the plan, receipt depth_reads).',
             'when': when, 'measure': m['measure']},
            {'quantity': f"{m['title']}: overall course in condition order", 'table': 'trajectory_steps/summary.tsv',
             'columns': self.course_summary_columns, 'where': where,
             'note': 'course is increasing, decreasing (all non-flat steps of the same sign), flat (all steps within variation), not_monotonic or not_evaluable. '
                     'shape: monotonic (every step moves, one way), plateau (the moving steps one way, some step flat), '
                     'non_monotonic (steps move both ways), no_clear_change (all steps within variation) or not_evaluable; strength: clear, '
                     'marginal (a step deciding the shape is marginal), weak (a deciding step is weak), or not_clear (no clear change or not evaluable).',
             'when': when, 'measure': m['measure']}]

    def family_limits(self, query, measures, limit, params):
        """A qualifier limit marked per_family (same_depth: no same-depth check), once per family of the template with a
        same-depth block: its condition read on that family's own seeds parameter (family_seeds), {measures} the titles of
        the family's measures with a same-depth reading."""
        out = []
        for family, entries in self.families_of(query, measures).items():
            named = [measures[e['measure']]['title'] for e in entries if self.depth_reading(measures[e['measure']])]
            lists = self.expansions(dict(query, measures=entries), measures, self.vocab)
            if named and 'same_depth' in lists:
                own = self.family_seeds(family, lists['same_depth'])
                when = {own: value for value in (limit.get('when') or {}).values()}
                out.append(self.limit_text({**limit, 'when': when}, params).replace('{measures}', '; '.join(named)))
        return out

    def limit_text(self, limit, parameters):
        """A registry limit as one line; tied to a parameter value, the condition goes in front."""
        cond = [f'{k} is {flow(v)}' for k, v in (limit.get('when') or {}).items() if k in parameters]
        return (f"(when {', '.join(cond)}) " if cond else '') + limit['text']

    def _steps(self, steps, indent):
        lines = []
        for s in steps:
            if 'steps' not in s:
                lines.append(f'{indent}- {flow(s)}')
                continue
            lines += [f'{indent}- id: {s["id"]}', f'{indent}  for_values: {flow(s["for_values"])}', f'{indent}  steps:']
            lines += self._steps(s['steps'], indent + '  ')
            lines.append(f'{indent}  outputs: {flow(s["outputs"])}')
        return lines

    def render_parameters(self, path, text, means, problems):
        """Each `  name: {...}` line under `parameters:`: basis starts with the vocabulary's means."""
        out, inside = [], False
        for line in text.splitlines(keepends=True):
            if not line.startswith(' '):
                inside = line.startswith('parameters:')
            if inside and line.startswith('  ') and not line.startswith('   ') and ': {' in line:
                name, spec = line.strip().split(': ', 1)
                if name not in means:   # <family>_<concept> (combine()): the concept, for that family
                    name = next((name.removeprefix(p) for p in self.family_prefixes if name.removeprefix(p) in means), name)
                if name not in means:
                    problems.append(f'{path}: parameter {name} is not in the vocabulary')
                else:
                    spec = yaml.safe_load(spec)
                    basis = spec.get('basis') or ''
                    if not basis.startswith(means[name]):
                        spec['basis'] = means[name]
                        line = f'  {line.strip().split(": ", 1)[0]}: {flow(spec)}\n'
            out.append(line)
        return ''.join(out)

    def plot_figures(self, entry, m):
        """[(step id, plot entry)] of a named measure."""
        out = []
        for k, p in enumerate(m.get('plots') or []):
            sid = f"plot_{m['measure']}" + (f"_{p.get('name') or p['operator'].removeprefix('plot_')}" if k else '')
            out.append((sid, p))
        return out

    def plot_verdict_params(self, m):
        """The pair_contrast keys the figure redraws, its result key, and the parameter naming its reference condition
        (a combined verdict's to_treated half compares against its own baseline condition, as render.py's contrast step)."""
        v = m['verdict']
        if isinstance(v.get('to_treated'), dict):   # a combined verdict (render.combined)
            return v['to_treated'], v['result_key'], v['to_treated']['reference']
        return v, v['result_key'], 'reference_condition'

    def plot_steps(self, query, measures, refs):
        """The plot steps of the named measures. refs(fragment, output, depth) -> the references of that output at full
        depth and (depth true, when the template has a depth block) in it."""
        out = []
        for e in query['measures']:
            m = measures[e['measure']]
            for sid, p in self.plot_figures(e, m):
                params = dict(p.get('params') or {})
                output = p.get('output')
                if p['operator'] == self.plots_pairs_verb:
                    v, key, reference = self.plot_verdict_params(m)
                    params.update({k: v[k] for k in self.verdict_keys if k in v}, reference_condition=f'${reference}',
                                  result_key=key, title=m['title'], value_label=m['pair_value'])
                    output = output or v.get('output', m['output'])
                when = ['$plots'] + [f'${w}' for w in str(e.get('when') or '').split(',') if w]
                if p.get('when'):
                    name, _, member = p['when'].partition(' has ')
                    when.append({'contains': ['$' + name, member]})
                slots = p.get('inputs') or {self.plots_slots[p['operator']]: output or m['output']}
                out.append({'id': sid, 'operator': p['operator'], 'when': when if len(when) > 1 else when[0],
                            'in': {slot: refs(m['fragment'], o, p.get('depth', True)) for slot, o in slots.items()},
                            'params': dict(params, name=sid)})
        return out

    def plot_delivers(self, entry, m):
        """Delivers items of a named measure's figures: the table drawn (plots/<step>.tsv), the image beside it."""
        items = []
        for sid, p in self.plot_figures(entry, m):
            columns = self.plots_columns.get(p['operator']) or [p['params']['x'], p['params']['y']]
            when = ','.join([w for w in (entry.get('when'),) if w] + ['plots'] + ([p['when']] if p.get('when') else []))
            items.append({'quantity': f"{m['title']}: {self.plots_kinds[p['operator']]}", 'table': f'plots/{sid}.tsv',
                          'columns': columns,
                          'note': (f"{p['says'][0].upper()}{p['says'][1:]}. " if p.get('says') else '') + f'The image is {sid}.png in the same directory (add pdf to {sid}.formats in params for a pdf as well); the table holds every number drawn. Drawn only with plots: [enabled].',
                          'when': when, 'measure': m['measure']})
        return items
