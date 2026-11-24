"""The composing set's files for the composer: its measures, vocabulary, fragments, variants, comparisons and its composition.yaml, read from the set that declares `composition:`.

Moved from the asset composer (sets/core/tools/render.py, stage 2.4-b). The bodies are its text with `SET` read as
`self.root`, the module tables as attributes of the composer, and the functions as methods."""
import copy

from pathlib import Path
import yaml

from .. import rules


_YAML = {}


def load(path):
    """A YAML file, parsed once per content version (path, size, mtime) and handed out as a fresh copy: the catalog and
    composing read the same fragment files many times over (each measure's family); a file changed on disk is read
    again, so a long-running server sees edits. The one cache the composer keeps across calls; it holds file content only."""
    path = Path(path)
    st = path.stat()
    key = (str(path), st.st_size, st.st_mtime_ns)
    if key not in _YAML:
        _YAML[key] = yaml.load(path.read_text(), Loader=getattr(yaml, 'CSafeLoader', yaml.SafeLoader))
    return copy.deepcopy(_YAML[key])


def flow(value):
    # dumped inside a list: a bare scalar would end with the document marker '...'
    return yaml.safe_dump([value], default_flow_style=True, allow_unicode=True, sort_keys=False,
                          width=10 ** 6).strip()[1:-1]


def composition_of(library):
    """The parsed composition.yaml of the library's composing set (assetset.yaml `composition:`), or None without one."""
    role = (getattr(library, 'manifest', None) or {}).get('composition')
    return load((library.root / role).resolve()) if role else None


def switch_parameters(library, names):
    """The parameter names among `names` that stand for a vocabulary switch: a concept of unit `switch` (given [enabled] it is
    on), by the concept's name or list name, or either behind a family's prefix (`<family>_<concept>`, the names `combine` gives).
    The vocabulary is the library's; a library without one has none."""
    from ...measure_schema import _concepts
    concepts = _concepts(library.root)
    switches = {n for n, c in concepts.items() if c.get('unit') == 'switch'}
    prefixes = [c['family'].removesuffix('-family') + '_' for c in concepts.values() if c.get('family')]
    return {n for n in names if n in switches or any(n.startswith(p) and n[len(p):] in switches for p in prefixes)}


class Assets:
    """The composer's view of one library's composing set: `root` is the directory of the set that declares `composition:`
    (the composer reads that set's measures, fragments and vocabulary only), `composition` its composition.yaml, `vocab` the
    vocabulary read at the start of the call. A composer lives for one call: it holds no state a later call reads."""

    def __init__(self, library):
        role = library.manifest.get('composition')
        if not role:
            raise ValueError(f'asset set {library.name} registers no composition for composing by measure name '
                             '(composition in assetset.yaml); use run(query=template name).')
        self.lib = library
        path = (library.root / role).resolve()
        self.root = path.parent
        self.composition = c = composition_of(library)
        slots = c['matrix_slots']
        self.matrices, self.reference_matrices = slots['maps'], slots['reference']
        self.halves_matrices, self.trans_matrices, self.native_slot = slots['halves'], slots['trans'], slots['native']
        self.trans_draw = dict(c['trans_draw'])
        self.sample_scope = tuple(c['sample_scope'])
        self.halves_on = '$' + c['split_halves']['switch']
        self.halves_families = tuple(c['split_halves']['families'])
        self.halves_operator, self.halves_input = c['split_halves']['operator'], c['split_halves']['input_port']
        self.half_param, self.halves_chroms = c['split_halves']['half_param'], c['split_halves']['chroms_param']
        self.same_depth_seeds = c['same_depth']['seeds_param']
        depth = c['same_depth']
        self.draw_include, self.draw_target_port, self.draw_target_slot = depth['include'], depth['target_port'], depth['target_slot']
        self.draw_target_samples, self.draw_maps, self.draw_draws = depth['target_samples'], depth['maps_output'], depth['draws_output']
        self.default_comparison = c['comparisons']['default']
        self.label_check = c['checks']['label']['switch']
        self.label_check_measures = tuple(c['checks']['label']['measures'])
        self.batch_check = c['checks']['batch']['switch']
        self.batch_check_measures = tuple(c['checks']['batch']['measures'])
        self.side_evidence = c['checks']['side_evidence']
        self.course = c['course']['order_param']
        self.course_suffix = c['course']['suffix']
        self.course_step_columns = c['course']['step_columns']
        self.course_summary_columns = c['course']['summary_columns']
        self.sample_columns = c['course']['sample_columns']
        self.endpoint_columns = c['endpoint']['columns']
        self.endpoint_summary_columns = c['endpoint']['summary_columns']
        self.verdict_by = c['verdicts']['by']
        self.verdict_keys = tuple(c['verdicts']['keys'])
        self.between = c['verdicts']['between_switch']
        # a measure's `summary:` (stage 3): the operator that writes it, the suffix of its step, the operator's slots and parameters,
        # and the template parameters it reads; None for a set that declares none (no measure of it can then declare `summary:`)
        self.summaries = c.get('summaries')
        self.plots_pairs_verb = c['plots']['pairs_verb']
        self.plots_slots, self.plots_columns, self.plots_kinds = c['plots']['slots'], c['plots']['columns'], c['plots']['kinds']
        self.vocab = self.load_vocabulary()
        self.renamed = {}   # {measure: {parameter: its name in the template}} of the last wiring() (combine's renames)

    @property
    def family_prefixes(self):
        return [c['family'].removesuffix('-family') + '_' for c in self.vocab['scales']]

    def _reads_of(self):
        """What a parameter's default reads, from the rules' declared reads (planner/rules.py and the library's rules)."""
        return lambda spec: rules.all_reads_for(spec, self.lib)

    def entries(self, rel, root=None):
        """The entries of one entity directory of the set (one YAML file per entry), in file-name order."""
        return [load(p) for p in sorted(((root or self.root) / rel).glob('*.yaml'))]

    def load_vocabulary(self, root=None):
        """The vocabulary as {section: [entries]} from vocabulary/<section>/<name>.yaml (applies_to: {fragments: [...]})."""
        root = root or self.root
        out = {d.name: self.entries(d.relative_to(root), root) for d in sorted((root / 'vocabulary').iterdir()) if d.is_dir()}
        if 'applies_to' in out:
            out['applies_to'] = {'fragments': [e['name'] for e in out['applies_to']]}
        return out

    def load_variants(self, root=None):
        """The registered variants (variants/<name>.yaml, kind variant; D95 rule 4) in the shape the preset path reads:
        {name, title, aliases, means, values: [{concept, family, value, basis, only_with}], not_available}. A block names
        its fragment group (group:) and, optionally, the measures it is limited to (measures: -> only_with)."""
        out = []
        for v in self.entries(Path('variants'), root or self.root) if ((root or self.root) / 'variants').is_dir() else []:
            values = []
            for block in v.get('extends') or []:
                for concept, spec in (block.get('overrides') or {}).items():
                    sources = spec.get('source') or {}
                    basis = '; '.join(filter(None, (src.get('where') or src.get('paper') or src.get('library') or ''
                                                    for src in (sources if isinstance(sources, list) else [sources]))))
                    values.append({'concept': concept, 'family': block.get('group', ''), 'value': spec.get('default'),
                                   'basis': basis, **({'only_with': block['measures']} if block.get('measures') else {})})
            out.append({**{k: v[k] for k in ('name', 'title', 'aliases', 'means', 'not_available') if k in v},
                        'values': values})
        return out

    def registry(self):
        return {m['measure']: m for m in (load(p) for p in sorted((self.root / 'measures').glob('*.yaml')))}

    def vocabulary(self):
        v = self.load_vocabulary()
        means = {}
        for c in v['concepts'] + v.get('labels', []) + v.get('scales', []):
            means[c['name']] = c['means']
            if c.get('list'):
                means[c['list']] = c['means']
        return v, means

    def _fragments(self):
        return {d.name: load(d / 'fragment.yaml') for d in sorted((self.root / 'fragments').iterdir())
                if (d / 'fragment.yaml').exists()}

    def includes_of(self, name):
        return [s for s in load(self.root / 'fragments' / name / 'fragment.yaml')['steps'] if 'include' in s]

    def comparison(self, name=None):
        """Resolve the registered comparison, including the settings it inherits."""
        name = name or self.default_comparison
        path = self.root / 'comparisons' / f'{name}.yaml'
        if path.parent != self.root / 'comparisons' or not path.is_file():
            raise ValueError(f'unknown comparison: {name}')
        spec = load(path)
        base = spec.pop('extends', None)
        return {**(self.comparison(base) if base else {}), **spec}

    def outputs_of(self, m):
        """(fragment, output, when) of everything a measure delivers: `fragment`/`output`, then `secondary_outputs`."""
        return [(m['fragment'], m['output'], None)] + [(o['fragment'], o['output'], o.get('when'))
                                                      for o in m.get('secondary_outputs') or []]

    def addon_outputs(self, m):
        """{(fragment, output)} a measure marks `needs_control: optional` in its `secondary_outputs`: add-ons that need the
        control condition (a change against it) and whose absence leaves the measure's reading intact. The engine plans the
        measure without the control when only these outputs need it (compiler.absent_control), and names them as left out."""
        return {(o['fragment'], o['output']) for o in m.get('secondary_outputs') or [] if o.get('needs_control') == 'optional'}

    def qualifier_names(self, m):
        """A measure's registry qualifiers by name, and same_depth when it has a same-depth reading (depth_reading): the
        qualifier is not written in the registry, it follows the measure's depth_sensitive."""
        names = [next(iter(q)) if isinstance(q, dict) else q for q in m.get('qualifiers') or []]
        return names + ['same_depth'] if self.depth_reading(m) else names

    def depth_reading(self, m):
        """Whether a measure has a same-depth reading wired by the same_depth qualifier: it declares depth_sensitive (the
        comparison control, read by the plan's depth rule only). Which branch its main number reads is the plan's choice
        (rules/hic.py depth_seeds, receipt depth_reads), not the registry's. A measure computed at equal depth as part of its
        definition (equal_depth_definition) has its own draw in its fragment, not this one."""
        return bool(m.get('depth_sensitive'))

    def own_parameters(self, m):
        """The parameters a measure itself names: a legacy measure's `open` list, a D95 measure's declared runtime slots
        (under a list concept's list name) and its `switches`. The composer reads these (the measure's own switch, the parameters its question
        states), not the selections and switches its fragment merely reads."""
        entries = m.get('parameters')
        if not isinstance(entries, dict):
            return list(m.get('open') or [])
        lists = {c['name']: c['list'] for c in self.vocab['concepts'] if c.get('list')}
        # the switches naming the measure turns on (`switches`, a legacy measure's switch in `open`): never parameters
        return [*(lists.get(k, k) for k, e in entries.items() if '.' not in k and e.get('level') == 'runtime_slot'),
                *(m.get('switches') or [])]
