"""Read the existing registry; build matrix identities without opening matrices."""
import os
from pathlib import Path
import yaml

from hicagent_config import registry_file

from hicagent.schema import make_object_id, sha256_json


def matrix_chroms(dataset):
    """{name: length} of the chromosomes every sample's matrix has, as the registry spells them ({} when none are
    listed): the spelling a run writes chromosome names in (hicagent/chromnames)."""
    names = None
    for record in getattr(dataset, "samples", {}).values():
        for kind in ("mcool", "juicer_dense", "hic"):
            file = record.get("files", {}).get(kind, {})
            sizes = file.get("chromsizes") or next(
                (r.get("chromsizes") for r in file.get("resolutions", {}).values() if isinstance(r, dict)
                 and r.get("chromsizes")), None) if file else None
            if sizes:
                names = dict(sizes) if names is None else {n: l for n, l in names.items() if n in sizes}
                break
    return {str(n): int(l) for n, l in (names or {}).items()}


# A sample's contact map can be registered in three formats (data/registry/FIELDS.md): files.mcool (cooler), files.juicer_dense
# (Juicer's dense intra-chromosomal text matrices, one file per chromosome) or files.hic (Juicer .hic). A matrix object
# is made from the first of them that has the asked resolution, in this order, so a registry that already had an mcool
# gives the objects it always gave.
MATRIX_FORMATS = ('mcool', 'juicer_dense', 'hic')


def sample_resolutions(sample):
    """{format: sorted resolutions} a sample registers a contact map at."""
    out = {}
    files = (sample or {}).get('files') or {}
    for kind in ('mcool', 'juicer_dense'):
        if kind in files:
            out[kind] = sorted(int(r) for r in (files[kind].get('resolutions') or {}))
    if 'hic' in files:
        out['hic'] = sorted(int(r) for r in files['hic'].get('resolutions') or [])
    return out


def matrix_format(sample, bin_size):
    """The format a sample's matrix at bin_size is read from (the first of MATRIX_FORMATS that has it), or None."""
    have = sample_resolutions(sample)
    return next((kind for kind in MATRIX_FORMATS if int(bin_size) in have.get(kind, ())), None)


def library_facts(sample):
    """A sample's optional library facts, as declared facts: alignment_stats (the alignment / pair statistics
    reports of its library: a path, a file record {path, size, mtime_ns, sha256} or a list of either, as a list of
    records) and batch (its sequencing or library batch: one value or a list). Absent fields give nothing, so the
    object id of a sample registered without them does not change."""
    out = {}
    stats = sample.get('alignment_stats')
    if stats:
        out['alignment_stats'] = [{'path': f} if isinstance(f, str) else dict(f)
                                  for f in (stats if isinstance(stats, list) else [stats])]
    if sample.get('batch') not in (None, '', []):
        out['batch'] = sample['batch']
    return out


def identity_content(declared):
    """The declared facts as the object id takes them: registered stats files by content (size, sha256), not by path."""
    content = dict(declared)
    if 'alignment_stats' in content:
        content['alignment_stats'] = [{k: f[k] for k in ('size', 'sha256') if k in f} or f['path']
                                      for f in content['alignment_stats']]
    return content


def registered_files(sample, field):
    """The paths a sample registers under `field` (a path, a file record {path, ...} or a list of either)."""
    value = sample.get(field)
    return [f if isinstance(f, str) else f['path'] for f in (value if isinstance(value, list) else [value] if value else [])
            if isinstance(f, str) or (isinstance(f, dict) and f.get('path'))]


def unreadable(path):
    """Whether a registered file is missing here (not at its path, or not readable by this process)."""
    return not os.access(path, os.R_OK)


PARAM = '\0param\0'


class UnbalancedLayer(ValueError):
    """A selected matrix layer whose registered balancing did not converge; its text names the sizes that work and the
    parameter that chooses them, `bin_size` unless the caller knows the name the request uses (`naming`)."""

    def __init__(self, text):
        self.text = text
        super().__init__(text.replace(PARAM, 'bin_size'))

    def naming(self, param):
        """The text with the parameter that selects this layer in the request (a composed query's decay_bin_size)."""
        return self.text.replace(PARAM, param)


class RegistryError(ValueError):
    """A registry that cannot be read as a dataset: which field of which sample is missing (data/registry/FIELDS.md)."""


def _nan(value):
    return isinstance(value, float) and value != value


def unbalanced_layers(samples):
    """{(sample, bin_size): [weight columns]} whose registered balancing cannot be used: NaN scalar attributes such as
    scale or var. The NaN attributes are set to None in place: they are facts of a matrix written as JSON, and JSON has
    no NaN.

    A scalar converged: false with finite attributes does not flag the layer (D114, 11-20): cooler balance's default
    --convergence-policy store_final stores the final weights with an error log, and cooltools reads them without
    looking at converged, so the run goes on and says it (unconverged_notes), as for one chromosome below.

    A cis-only balance (cooler balance --cis-only, as nf-core/hic writes it) stores converged, scale and var as one
    value per chromosome, in the file's chromosome order (asset-test B6, GSE246947). A NaN inside such a list is set to
    None too; it is not a sign of non-convergence there: cooler leaves the scale of a chromosome with too few valid
    bins NaN (chrY of a female line), the other chromosomes converged. A False in that converged list does not flag the
    layer either (coordinator 11-20, D110): cooler balance --convergence-policy store_final stores such weights with a
    warning and cooltools uses them without checking, so the run goes on and says which chromosomes did not converge
    (unconverged_notes)."""
    out = {}
    for name, sample in samples.items():
        for size, layer in ((sample.get('files') or {}).get('mcool') or {}).get('resolutions', {}).items():
            for column, attrs in ((layer or {}).get('weight_attributes') or {}).items():
                bad = any(_nan(v) for v in attrs.values())
                for key, value in attrs.items():
                    if _nan(value):
                        attrs[key] = None
                    elif isinstance(value, list):
                        attrs[key] = [None if _nan(v) else v for v in value]
                if bad:
                    out.setdefault((name, int(size)), []).append(column)
    return out


def unconverged_notes(store, object_ids, chroms=None):
    """One line per selected matrix whose per-chromosome balancing did not converge on some chromosomes (a False in a
    weight column's converged list, in the order of the matrix's chromosomes): which sample, bin size, column and
    chromosomes. The run goes on (cooler store_final, cooltools: unbalanced_layers). When every chromosome the request
    reads (chroms) is one of them, the line starts by saying so."""
    lines, asked = [], [str(c) for c in chroms or []]
    for object_id in dict.fromkeys(object_ids):
        try:
            facts = (store.get(object_id) or {}).get('facts') or {}
        except Exception:
            continue
        names = [c for c, _ in (facts.get('reference') or {}).get('value', {}).get('chroms') or []]
        for column, attrs in ((facts.get('weights') or {}).get('value') or {}).items():
            converged = (attrs or {}).get('converged')
            sample = (facts.get('sample') or {}).get('value', object_id)
            size = (facts.get('binning') or {}).get('value', {}).get('bin_size')
            where = f'for sample {sample}' + (f' at {size} bp' if size else '')
            if converged is False:
                # one balance over the whole genome (D114): it covers every chromosome the request reads
                lines.append(f'EVERY CHROMOSOME THIS REQUEST READS IS AMONG THEM: balancing did not converge {where} '
                             f'(weight column {column}, one balance over the whole genome: converged false); the run '
                             'uses the stored weights, as cooler (--convergence-policy store_final) and cooltools do, so '
                             'read every result of this sample with that in mind, or use another bin size or leave '
                             f'{sample} out (exclude_samples)')
                continue
            if not isinstance(converged, list) or False not in converged:
                continue
            labels = names if len(names) == len(converged) else [f'#{i + 1}' for i in range(len(converged))]
            bad = [c for c, v in zip(labels, converged) if v is False]
            only = asked and all(c in bad for c in asked)
            lines.append(('EVERY CHROMOSOME THIS REQUEST READS IS AMONG THEM: ' if only else '')
                         + f'balancing did not converge on {", ".join(bad)} {where}'
                         + f' (weight column {column}, cis-only balance: converged '
                         'false for these chromosomes); the run uses the stored weights there, as cooler '
                         '(--convergence-policy store_final) and cooltools do, so read results on these chromosomes '
                         'with that in mind, or leave them out (chroms=[...])')
    return lines


def check_registry(name, raw):
    """What a dataset needs of its registry entry (data/registry/FIELDS.md), said by field and sample: samples, each
    with a replicate field, and a condition on every sample or on none (a sample without a matrix is a selection
    error later, naming the sample, so it is not refused here). None annotated
    is allowed: each sample then stands for itself (Dataset.condition_annotated is False)."""
    samples = raw.get('samples') if isinstance(raw, dict) else None
    if not isinstance(samples, dict) or not samples:
        raise RegistryError(f'registry {name} has no samples (one entry per sample: files.mcool resolutions or '
                            'files.hic, condition the experimental condition); fields: data/registry/FIELDS.md')
    problems = []
    for sample, record in samples.items():
        if 'replicate' not in (record or {}):
            problems.append(f'sample {sample} has no replicate field (the replicate number; null when it is not a '
                            'numbered replicate)')
    labelled = [s for s, record in samples.items() if (record or {}).get('condition')]
    if labelled and len(labelled) < len(samples):
        problems.append('these samples have no condition: ' + ', '.join(s for s in samples if s not in labelled)
                        + ' (the other samples have one; give every sample a condition, or none)')
    if problems:
        raise RegistryError(f'registry {name} cannot be read: ' + '; '.join(problems)
                            + '. Fields: data/registry/FIELDS.md')


class Dataset:
    def __init__(self, name, registry_dir):
        self.name = name
        self.path = registry_file(registry_dir, name)
        self.raw = yaml.safe_load(self.path.read_text())
        check_registry(name, self.raw)
        self.samples = self.raw['samples']
        self.notes = []
        # Conditions are not registered: each sample is its own group (the comparisons read "no replicates"), and a
        # check that needs to know which samples are replicates reads not evaluable.
        self.condition_annotated = any(s.get('condition') for s in self.samples.values()) or 'conditions' in self.raw
        if not self.condition_annotated:
            for sample, record in self.samples.items():
                record['condition'] = sample
            self.notes.append('the registry annotates no condition (samples.<name>.condition): each sample is its own '
                              'group, so nothing has replicates; give groups={group: [samples]} to name conditions')
        self.unbalanced = unbalanced_layers(self.samples)
        self.external_sets = self.raw.get('external_sets', {})
        self.conditions = self.raw.get('conditions', {s['condition']: {'aliases': []} for s in self.samples.values()})
        self.defaults = self.raw.get('defaults', {})
        # Optional experimental time axis: which sample field holds the time, and its unit.
        self.time_axis = self.raw.get('time_axis')

    def library_qc(self):
        """Whether any sample registers library-level statistics (alignment_stats) or a sequencing batch."""
        return any(library_facts(s) for s in self.samples.values())

    def unbalanced_text(self, name, bin_size):
        """One sentence for a selected layer whose balancing did not converge: which sample, which bin size, and the
        bin sizes every sample of the dataset has with converged weights."""
        columns = ', '.join(self.unbalanced[(name, bin_size)])
        shared = sorted(set.intersection(*(
            {int(r) for r in s['files'].get('mcool', {}).get('resolutions', {})} - {b for (n, b) in self.unbalanced if n == sample}
            for sample, s in self.samples.items())))
        return (f'the balancing of sample {name} at {bin_size} bp cannot be used (its registered weight {columns} '
                f'reads NaN attributes, as cooler leaves a balance it could not finish), so this layer cannot be used; '
                + (f'resolutions where every sample converged: {", ".join(map(str, shared))}: give {PARAM} one of them'
                   if shared else 'no resolution has converged weights for every sample')
                + f', or leave {name} out with exclude_samples')

    def time(self, name):
        return self.samples[name].get(self.time_axis['field']) if self.time_axis else None

    def group_times(self, groups):
        """Groups whose members all carry one registered time, as {group: time}."""
        times = {}
        for group, members in groups.items():
            values = {self.time(m) for m in members}
            if members and len(values) == 1 and None not in values:
                times[group] = values.pop()
        return times

    def time_groups(self, exclude=()):
        """Default grouping when a condition's members carry more than one registered time:
        {condition: untimed members, <condition>_<time><unit>: members at that time}, in registry
        order with times ascending. None when every condition has at most one time."""
        if not self.time_axis:
            return None
        groups, split = {}, False
        for condition in self.conditions:
            members = [m for m in self.members(condition) if m not in exclude]
            times = sorted({self.time(m) for m in members} - {None})
            split = split or len(times) > 1
            if len(times) <= 1:
                groups[condition] = members
                continue
            groups[condition] = [m for m in members if self.time(m) is None]
            for t in times:
                groups[f"{condition}_{t}{self.time_axis['unit']}"] = [m for m in members if self.time(m) == t]
        return {g: m for g, m in groups.items() if m} if split else None

    def time_order(self, exclude=()):
        """[(group, time)] in time order: the default groups (time_groups(), or the conditions when none splits)
        whose members share one registered time; untimed groups (e.g. a control) are not on the axis. [] without
        a time axis."""
        if not self.time_axis:
            return []
        groups = self.time_groups(exclude) or {c: [m for m in self.members(c) if m not in exclude] for c in self.conditions}
        times = self.group_times(groups)
        return sorted(times.items(), key=lambda kv: (kv[1], list(groups).index(kv[0])))

    def canonical_condition(self, value):
        for name, info in self.conditions.items():
            if value == name or value in info.get('aliases', []):
                return name
        raise ValueError(f'Unknown condition {value!r}; choices: {list(self.conditions)}')

    def members(self, condition):
        condition = self.canonical_condition(condition)
        return self.conditions[condition].get('members', [name for name, sample in self.samples.items()
                                                         if sample['condition'] == condition])

    def derived_only(self, condition):
        """True when every member of the condition is a registered pooled or derived map (pooled, or members /
        source_samples naming other samples): such a condition holds no biological measurement of its own, so it is
        not a default comparison condition."""
        def derived(name):
            sample = self.samples.get(name, {})
            return bool(sample.get('pooled')) or any(
                names and names != [name] for names in (sample.get('members') or [], sample.get('source_samples') or []))
        members = self.members(condition)
        return bool(members) and all(derived(m) for m in members)

    def grouping_columns(self):
        """{column: {value: [samples]}} for the columns of the registered sample table (samples.<name>.table.<column>)
        that split the samples into groups: at least two values among the samples that have one, fewer values than
        samples (a column of one value per sample is a label, not a grouping). Registry order."""
        columns = {}
        for sample, record in self.samples.items():
            for column, value in ((record or {}).get('table') or {}).items():
                if value is not None and str(value) != '':
                    columns.setdefault(column, {}).setdefault(str(value), []).append(sample)
        return {c: groups for c, groups in columns.items()
                if len(groups) >= 2 and len(groups) < sum(len(m) for m in groups.values())}

    def grouping(self, column=None):
        """(column, {value: [samples]}) of the registered grouping: the named column, else the only grouping column
        the registry has (None, {} when it has none or several and none is named). A named column that is not a
        grouping column raises ValueError naming the ones there are."""
        columns = self.grouping_columns()
        if column is None:
            return next(iter(columns.items())) if len(columns) == 1 else (None, {})
        if column not in columns:
            raise ValueError(f'group_column {column!r} is not a grouping column of the registry\'s sample table '
                             f'(samples.<name>.table.<column>); columns that split the samples: '
                             f'{", ".join(columns) or "none"}')
        return column, columns[column]

    def groups(self, params):
        names = [params['reference_condition'], *params['conditions']]
        return {name: [s for s in self.members(name) if s not in params.get('exclude_samples', [])]
                for name in dict.fromkeys(names)}

    def options(self, type):
        if type in ('condition', 'list[condition]'):
            return list(self.conditions)
        if type in ('sample', 'list[sample]'):
            return list(self.samples)
        if type in ('shared_bin_sizes', 'bin_size'):
            sizes = [{r for rs in sample_resolutions(s).values() for r in rs} for s in self.samples.values()]
            return sorted(set.intersection(*sizes))
        return []

    def select(self, spec, params, store):
        def resolve(value):
            if isinstance(value, str) and value.startswith('$'):
                return params[value[1:]]
            if isinstance(value, list):
                out = []
                for x in value:
                    x = resolve(x)
                    out.extend(x if isinstance(x, list) else [x])
                return out
            return value
        selection = {k: resolve(v) for k, v in spec['select'].items()}
        if 'external_sets' in selection:
            names = selection['external_sets']
            names = [names] if isinstance(names, str) else names
            return [self.external(name, store) for name in dict.fromkeys(names)]
        names = selection.get('samples')
        if names is None:
            conds = selection.get('conditions', list(self.conditions))
            conds = [conds] if isinstance(conds, str) else conds
            groups = params.get('confirmed_groups') or params.get('groups')
            names = list(dict.fromkeys(name for c in conds for name in (groups[c] if groups else self.members(c))))
        # A caller's grouping is the condition every verb reads: each member carries its group name.
        groups = params.get('confirmed_groups') or params.get('groups') or {}
        label = {member: group for group, members in groups.items() for member in members}
        names = [names] if isinstance(names, str) else names
        if selection.get('include_paired_controls'):
            names = [*names, *(self.samples[name]['paired_control'] for name in names
                              if self.samples[name].get('paired_control'))]
        excluded = selection.get('exclude_samples', params.get('exclude_samples', []))
        feature_roles = set(selection.get('feature_roles', []))
        if feature_roles:
            names = [name for name in names if
                     (feature_roles <= self.samples[name]['files'].get('features', {}).keys())
                     == selection.get('registered_features', True)]
        if selection.get('file') == 'hic':
            # Only the selected samples that registered a .hic (files.hic), as registered features are counted. With
            # `optional: true` (an input that is read only under some method, count min 0) none of them having one is an
            # empty selection, not an error.
            chosen = [name for name in dict.fromkeys(names) if name not in excluded]
            with_hic = [name for name in chosen if 'hic' in self.samples[name]['files']]
            if chosen and not with_hic and not selection.get('optional'):
                registered = [name for name, sample in self.samples.items() if 'hic' in sample['files']]
                raise ValueError(f'none of the selected samples {chosen} registers a .hic (data registry files.hic); '
                                 + (f'samples that register a .hic: {registered}' if registered else f'no sample of dataset {self.name} registers a .hic'))
            return [self.hic(name, store, label.get(name)) for name in with_hic]
        return [self.matrix(name, selection['bin_size'], store, label.get(name)) for name in dict.fromkeys(names)
                if name not in excluded]

    def hic(self, name, store, condition=None):
        """A sample's registered .hic file (files.hic), read-only, for operators that run Juicer tools."""
        sample = self.samples[name]
        file = sample['files']['hic']
        content_hash = 'sha256:' + file['sha256'].removeprefix('sha256:')
        declared = {k: sample[k] for k in ('condition', 'replicate')}
        declared['sample'] = name
        # Keep declared lineage for independent-unit analyses: a registered pool
        # must never masquerade as an additional biological replicate.
        for field in ('members', 'source_samples', 'pooled', 'biological_replicate_status'):
            if field in sample:
                declared[field] = sample[field]
        if condition is not None:
            declared['condition'] = condition
        elif not self.condition_annotated:
            declared['condition_annotated'] = False
        # By content (sha256, size), not by path or mtime, as for matrices.
        oid = make_object_id('hic_file', content_hash, {'size': file['size']}, declared)
        facts = {k: {'value': v, 'source': 'declared'} for k, v in declared.items()}
        facts.update(reference={'value': {'assembly': self.raw['assembly'], 'chroms': list(file['chromsizes'].items()),
                                          'lengths': 'exact'}, 'source': 'data'},
                     resolutions={'value': file['resolutions'], 'source': 'data'},
                     normalizations={'value': file['normalizations'], 'source': 'data'})
        identity = {'format': 1, 'object_id': oid, 'type': 'hic_file', 'content': {'hash': content_hash, 'files': [],
                    'external': {'path': file['path'], 'internal': None, 'size': file['size'], 'mtime_ns': file['mtime_ns']}},
                    'facts': facts, 'unknown': {}, 'provenance': {'kind': 'dataset', 'dataset': self.name},
                    'label': {'origin': 'dataset', 'checks': None}}
        return store.register(identity)

    def _lineage(self, name, sample, condition):
        """The facts every matrix object of a sample declares: condition, replicate, sample name and registered lineage."""
        declared = {k: sample[k] for k in ('condition', 'replicate')}
        declared['sample'] = name
        # map_kind (merged | single) and merged_from come from the dataset's samples table: a merged map registered as
        # a sample is the unit measured, not a pool the engine made (members / pooled would mark that).
        for field in ('members', 'source_samples', 'pooled', 'biological_replicate_status', 'map_kind', 'merged_from'):
            if field in sample:
                declared[field] = sample[field]
        if condition is not None:
            declared['condition'] = condition
        elif not self.condition_annotated:
            declared['condition_annotated'] = False
        return declared

    def juicer_matrix(self, name, bin_size, store, condition=None, kind='juicer_dense'):
        """A matrix object read from Juicer's own formats: `juicer_dense` (the dense intra-chromosomal text matrices
        <label>/Matrix/intrachromosomal/<res>/observed.<NORM>.<chr>.matrix.gz, one registered file per chromosome) or
        `hic` (the sample's .hic; its normalizations are the registered ones). The object has the type `matrix` and the
        fact matrix_format (juicer_dense | juicer_hic), so selection by condition and bin_size is the same as for a
        cooler; operators that read the format (the one insulation operator) read it, the cooler-only ones refuse it."""
        sample = self.samples[name]
        file = sample['files'][kind]
        declared = self._lineage(name, sample, condition)
        declared.update(library_facts(sample))  # alignment_stats and batch, as the cooler path declares them
        if kind == 'hic':
            if int(bin_size) not in {int(r) for r in file['resolutions']}:
                raise ValueError(f'{name} has no resolution {bin_size} in its .hic; registered: {file["resolutions"]}')
            content_hash = 'sha256:' + file['sha256'].removeprefix('sha256:')
            external = {'path': file['path'], 'internal': None, 'size': file['size'], 'mtime_ns': file['mtime_ns']}
            sizes = file['chromsizes']
            declared.update(matrix_format='juicer_hic', normalizations=list(file['normalizations']))
            internal = f'hic:{bin_size}'
        else:
            res = file['resolutions'].get(bin_size, file['resolutions'].get(str(bin_size)))
            if res is None:
                raise ValueError(f'{name} has no resolution {bin_size}')
            records = res['files']
            sizes = res['chromsizes']
            digests = sorted((chrom, r['sha256'].removeprefix('sha256:')) for chrom, r in records.items())
            content_hash = 'sha256:' + sha256_json([digests, file['normalization'], file.get('what', 'observed')])
            folders = {str(Path(r['path']).parent) for r in records.values()}
            if len(folders) != 1:
                raise ValueError(f'{name}: the Juicer dense matrices of one resolution must lie in one folder '
                                 f'(an operator finds each chromosome by its file name there); registered folders: {sorted(folders)}')
            external = {'path': folders.pop(), 'internal': None,
                        'size': sum(r['size'] for r in records.values()),
                        'mtime_ns': max(r['mtime_ns'] for r in records.values()),
                        'files': {chrom: {k: r[k] for k in ('path', 'size', 'mtime_ns')} for chrom, r in records.items()}}
            declared.update(matrix_format='juicer_dense', matrix_normalization=file['normalization'],
                            dense_what=file.get('what', 'observed'),
                            dense_names={chrom: Path(r['path']).name for chrom, r in records.items()})
            internal = f'juicer_dense:{bin_size}:{file["normalization"]}'
        oid = make_object_id('matrix', content_hash, {'internal': internal}, identity_content(declared))
        facts = {k: {'value': v, 'source': 'declared'} for k, v in declared.items()}
        facts.update(reference={'value': {'assembly': self.raw['assembly'], 'chroms': list(sizes.items()), 'lengths': 'exact'}, 'source': 'data'},
                     binning={'value': {'bin_size': bin_size, 'digest': sha256_json([sizes, bin_size])}, 'source': 'data'},
                     weights={'value': {}, 'source': 'data'})
        identity = {'format': 1, 'object_id': oid, 'type': 'matrix', 'content': {'hash': content_hash, 'files': [], 'external': external},
                    'facts': facts, 'unknown': {}, 'provenance': {'kind': 'dataset', 'dataset': self.name},
                    'label': {'origin': 'dataset', 'checks': None}}
        return store.register(identity)

    def matrix(self, name, bin_size, store, condition=None):
        sample = self.samples[name]
        kind = matrix_format(sample, bin_size)
        if kind in ('juicer_dense', 'hic'):
            return self.juicer_matrix(name, bin_size, store, condition, kind)
        file = sample['files']['mcool']
        res = file['resolutions'].get(bin_size, file['resolutions'].get(str(bin_size)))
        if res is None:
            raise ValueError(f'{name} has no resolution {bin_size}')
        if (name, int(bin_size)) in self.unbalanced:
            raise UnbalancedLayer(self.unbalanced_text(name, int(bin_size)))
        # Each layer can carry its own file record; legacy mcool layers inherit the file.
        # A single-resolution .cool registers its layer with a uri that names no group (`uri: <path>.cool`): it has no
        # /resolutions/<size> inside, and cooler reads it at its root.
        if 'internal' in res:
            internal = res['internal']
        elif res.get('uri') and '::' not in str(res['uri']) and str(res['uri']).endswith('.cool'):
            internal = None
        else:
            internal = f'/resolutions/{bin_size}'
        if 'path' in res:
            file = res
        content_hash = 'sha256:' + file['sha256'].removeprefix('sha256:')
        declared = {k: sample[k] for k in ('condition', 'replicate')}
        declared['sample'] = name
        # Retain source lineage on cooler pointers as on .hic pointers, so a
        # registered pooled map cannot count as an independent sample.
        for field in ('members', 'source_samples', 'pooled', 'biological_replicate_status'):
            if field in sample:
                declared[field] = sample[field]
        if condition is not None:
            declared['condition'] = condition
        elif not self.condition_annotated:
            declared['condition_annotated'] = False
        if any(s.get('paired_control') for s in self.samples.values()):
            declared['paired_control'] = sample.get('paired_control')
        declared.update(library_facts(sample))
        if 'features' in sample['files']:
            # the registered detector (e.g. HiCCUPS) is a fact for the verbs, not part of the object's identity
            declared['features'] = {role: {'path': f['path'], 'size_bytes': f['size'],
                                                   'mtime_ns': f['mtime_ns'], 'sha256': f['sha256'],
                                                   **({'algorithm': f['algorithm']} if f.get('algorithm') else {}),
                                                   **({'resolution': f['resolution']} if f.get('resolution') else {})}
                                    for role, f in sample['files']['features'].items()}
        # the lab pipeline's boundary calls registered at this bin size (files.boundaries: one file per insulation window),
        # read by registered_boundary_set in place of calling boundaries again
        own = [b for b in sample['files'].get('boundaries') or [] if str(b.get('resolution')) == str(bin_size) and b.get('window')]
        if own:
            declared['boundaries'] = [{'path': b['path'], 'window': int(b['window']), 'size_bytes': b['size'],
                                       'mtime_ns': b['mtime_ns'], 'sha256': b['sha256']} for b in own]
        # The object ID takes registered files by content (sha256, size), not by path or mtime.
        content = identity_content(declared)
        if 'boundaries' in content:
            content['boundaries'] = [{'window': b['window'], 'size_bytes': b['size_bytes'], 'sha256': b['sha256']}
                                     for b in content['boundaries']]
        if 'features' in content:
            content['features'] = {role: {'size_bytes': f['size_bytes'], 'sha256': f['sha256']}
                                   for role, f in content['features'].items()}
        oid = make_object_id('matrix', content_hash, {'internal': internal}, content)
        facts = {k: {'value': v, 'source': 'declared'} for k, v in declared.items()}
        facts.update(reference={'value': {'assembly': self.raw['assembly'], 'chroms': list(res['chromsizes'].items()), 'lengths': 'exact'}, 'source': 'data'},
                     binning={'value': {'bin_size': bin_size, 'digest': sha256_json([res['chromsizes'], bin_size])}, 'source': 'data'},
                     weights={'value': {k: res.get('weight_attributes', {}).get(k, {}) for k in res.get('weight_columns', [])}, 'source': 'data'})
        identity = {'format': 1, 'object_id': oid, 'type': 'matrix', 'content': {'hash': content_hash, 'files': [],
                    'external': {'path': file['path'], 'internal': internal, 'size': file['size'], 'mtime_ns': file['mtime_ns']}},
                    'facts': facts, 'unknown': {}, 'provenance': {'kind': 'dataset', 'dataset': self.name},
                    'label': {'origin': 'dataset', 'checks': None}}
        return store.register(identity)

    def external(self, name, store):
        from .importing import import_set
        return import_set(name, self.external_sets[name], store, dataset=self.name, spelling=matrix_chroms(self),
                          assembly=self.raw.get('assembly'), candidates=getattr(self, 'assembly_check', None))

    def file_errors(self, ids, store):
        errors, seen = [], set()
        for oid in ids:
            identity = store.get(oid)
            external = identity['content'].get('external')
            # a Juicer dense matrix is one file per chromosome: each is checked, not their folder
            files = list(external['files'].values()) if external and external.get('files') else [external]
            files.extend(identity.get('provenance', {}).get('source_files', []))
            files.extend(identity.get('facts', {}).get('features', {}).get('value', {}).values())
            for file in files:
                if not file or file['path'] in seen:
                    continue
                seen.add(file['path'])
                try:
                    stat = Path(file['path']).stat()
                except OSError as e:
                    errors.append({'where': f'dataset.{file["path"]}', 'what': str(e)})
                    continue
                now = {'size': stat.st_size, 'mtime_ns': stat.st_mtime_ns}
                registered = {'size': file.get('size', file.get('size_bytes')), 'mtime_ns': file['mtime_ns']}
                if now != registered:
                    errors.append({'where': f'dataset.{file["path"]}', 'what': 'file does not match its registration',
                                   'registered': registered, 'now': now})
        return errors
