"""Datasets: a registration YAML (samples, conditions, files and their recorded facts) read as is, never edited.

The design facts a comparison needs come from here: condition, the independent biological unit (`unit`, else
`biological_unit`, else a donor field, else `study_sample`; a member of a registered pair is its own unit; else each
library is its own unit, and `unit_basis` says the unit was not registered so n counts libraries), the stratum
(`cohort`, `batch` or `series`), and registered pairs (`paired_control`).

Why libraries by default when no unit is registered: the registry does not say whether a condition's replicate
libraries are independent biological replicates or technical repeats of one source. Pooling them into one unit turns that
unknown into "one biological unit", and no test can be made; counting libraries gives the smallest p the design
allows. Libraries are counted by default, and every call's result and measure card says that n counts libraries (and that technical repeats would overstate n); units='pooled' pools them."""
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from hicrun import config

STRATUM_FIELDS = ('cohort', 'batch', 'series')


@dataclass
class Sample:
    name: str
    record: dict
    dataset: 'Dataset' = field(repr=False, default=None)

    @property
    def condition(self):
        return str(self.record.get('condition', ''))

    def map_normalization(self):
        """How the registration says the stored map values are normalized (e.g. NONE: use them as they are), or None:
        the sample's `map_normalization`, else the registration's `defaults.map_normalization`. hicrun passes it to the
        measure's jobs (job field map_normalization); a recipe that reads it (e1.py) then does not rebalance."""
        value = self.record.get('map_normalization')
        if value in (None, '') and self.dataset is not None:
            value = (self.dataset.record.get('defaults') or {}).get('map_normalization')
        return None if value in (None, '') else str(value)

    UNIT_FIELDS = ('unit', 'biological_unit', 'donor_id', 'donor', 'patient_id', 'study_sample')

    def _registered_unit(self):
        # a donor (patient, animal) is the independent unit: cultures or tissues of one donor are not independent
        for key in self.UNIT_FIELDS:
            if self.record.get(key) not in (None, ''):
                return key, str(self.record[key])
        return None, None

    def _in_pair(self):
        return bool(self.pair_with or (self.dataset is not None
                                       and any(o.pair_with == self.name for o in self.dataset.samples())))

    @property
    def unit(self):
        """The independent unit: the registered unit field, else the library itself (a registered pair member, or a
        library with no unit registered: see unit_basis)."""
        key, value = self._registered_unit()
        return value if key else self.name

    @property
    def unit_basis(self):
        """What one unit of this sample is: 'registered <field>', 'registered pair' (a pair member with no unit field:
        each member is a distinct source), or 'library (no unit registered)'."""
        key, _ = self._registered_unit()
        if key:
            return f'registered {key}'
        if self._in_pair():
            return 'registered pair'
        return 'library (no unit registered)'

    @property
    def unit_registered(self):
        return not self.unit_basis.startswith('library')

    @property
    def pooled_unit(self):
        """units='pooled': the replicate libraries of one condition with no registered unit (and not in a registered
        pair) form one unit, for when they are technical repeats of one source. A library without a replicate number stays
        its own unit."""
        if self.unit_registered or self.record.get('replicate') in (None, ''):
            return self.unit
        return f'{self.condition} (pooled libraries)'

    def unit_for(self, units='registry'):
        """The unit this sample counts as under a call's units=: 'registry' (unit), 'pooled' (pooled_unit), 'samples'
        (every library its own unit, registered unit fields ignored), or a registry field (a sample without it is its
        own unit)."""
        if units == 'registry':
            return self.unit
        if units == 'pooled':
            return self.pooled_unit
        if units == 'samples':
            return self.name
        return self.stratum(units) or self.name

    def unit_basis_for(self, units='registry'):
        """What one unit of this sample is under units= (unit_basis for 'registry')."""
        if units == 'registry':
            return self.unit_basis
        if units == 'pooled':
            return self.unit_basis if self.pooled_unit == self.unit else 'pooled libraries (units=pooled)'
        if units == 'samples':
            return 'library (units=samples)'
        return f'registry field {units}' if self.stratum(units) else 'library (no value in that field)'

    @property
    def pair_with(self):
        return str(self.record.get('paired_control') or '')

    def stratum(self, field_name):
        value = self.record.get(field_name)
        return '' if value is None else str(value)

    def map_record(self):
        files = self.record.get('files', {})
        for kind in ('mcool', 'cool', 'hic'):
            if kind in files:
                return kind, files[kind]
        raise ValueError(f'sample {self.name} has no contact map (mcool, cool or hic) in the registry (files: {list(files)})')

    def map_kind(self):
        return self.map_record()[0]

    def map_files(self):
        """The file records of the sample's map, as registered: the map's own, else each layer's that names a path."""
        record = self.map_record()[1]
        return [record] if record.get('path') else [r for r in (record.get('resolutions') or {}).values()
                                                     if r and r.get('path')]

    @staticmethod
    def _layers(record):
        layers = record.get('resolutions') or {}
        sizes = dict.fromkeys(map(int, layers))
        if isinstance(layers, dict):
            return {size: layers.get(size) or layers.get(str(size)) for size in sizes}
        return sizes

    def resolutions(self):
        return sorted(self._layers(self.map_record()[1]))

    def has_layer(self, resolution):
        try:
            _, record = self.map_record()
        except ValueError:
            return False
        layers = self._layers(record)
        # An empty registry listing leaves the file to say whether it has this layer.
        return not layers or int(resolution) in layers

    def map_uri(self, resolution):
        """The cooler URI of the map at `resolution`. A .hic has none: hicrun.measure converts it (hic_to_cool)."""
        kind, rec = self.map_record()
        path = rec.get('path')
        if kind == 'hic':
            raise ValueError(f'sample {self.name} is a .hic ({path}); hicrun.measure converts it with hic_to_cool, '
                             'or run hic_to_cool yourself')
        if kind == 'cool':
            return path
        layers = self._layers(rec)
        if layers and int(resolution) not in layers:
            raise ValueError(f'sample {self.name}: no {resolution} bp layer in {path}; it has {sorted(layers)}')
        entry = layers.get(int(resolution)) or {}
        if entry.get('uri'):
            return entry['uri']
        if entry.get('path'):          # a single-resolution file registered per layer
            return entry['path']
        if not path:
            raise ValueError(f'sample {self.name}: the mcool record has no path and no file for {resolution} bp')
        return f'{path}::/resolutions/{int(resolution)}'

    def weight_notes(self, resolution, weight='weight'):
        """Registered weight facts at a resolution: missing column, unconverged chromosomes."""
        kind, rec = self.map_record()
        if kind == 'hic':
            return []
        entry = self._layers(rec).get(int(resolution)) or {}
        cols = entry.get('weight_columns')
        notes = []
        if str(weight).upper() == 'NONE':
            return notes        # raw contacts asked: no weight column is read, so none is checked
        if cols is not None and weight not in cols:
            notes.append(f'{self.name}: no {weight!r} column registered at {resolution} bp (has {cols})')
        attrs = (entry.get('weight_attributes') or {}).get(weight) or {}
        conv = attrs.get('converged')
        if isinstance(conv, list) and not all(conv):
            notes.append(f'{self.name}: the stored balancing reports {conv.count(False)} of {len(conv)} convergence flags '
                         f'False at {resolution} bp (registered fact; the measure\'s own facts say which weights it read)')
        elif conv is False:
            notes.append(f'{self.name}: the registry records balancing as not converged at {resolution} bp (the measure\'s own '
                         'facts say which weights it read)')
        return notes

    def alignment_stats(self):
        """The path of the sample's registered pipeline QC (alignment_stats: a file record, or a list whose first
        entry is read), relative to the registration's folder when not absolute; None when none is registered."""
        entry = self.record.get('alignment_stats')
        entry = entry[0] if isinstance(entry, list) and entry else entry
        path = entry.get('path') if isinstance(entry, dict) else entry if isinstance(entry, str) else None
        if not path:
            return None
        base = self.dataset.path.parent if self.dataset is not None else Path('.')
        return str((base / path).absolute())

    def facts(self):
        out = {k: v for k, v in self.record.items() if k != 'files'}
        out['sample'] = self.name
        out['unit'] = self.unit
        out['unit_basis'] = self.unit_basis
        return out


# a registration is a large YAML file and the pages read every one on each rebuild: libyaml's loader reads the same
# language about ten times faster
YAML_LOADER = getattr(yaml, 'CSafeLoader', yaml.SafeLoader)


class Dataset:
    def __init__(self, name, path):
        self.name, self.path = name, Path(path)
        self.record = yaml.load(self.path.read_text(), Loader=YAML_LOADER)
        self.assembly = self.record.get('assembly')
        self._samples = {name: Sample(name, rec, self) for name, rec in (self.record.get('samples') or {}).items()}

    def __repr__(self):
        return f'Dataset({self.name!r}, {len(self._samples)} samples, assembly {self.assembly})'

    @property
    def conditions(self):
        seen = []
        for s in self._samples.values():
            if s.condition not in seen:
                seen.append(s.condition)
        return seen

    def check_conditions(self, who, **given):
        """Refuse names that are not conditions of the registry (given as param=name or param=[names]): the message
        lists every condition with its samples, so a condition named apart from its samples (ΔDXZ4i, RPE1_delXi) is
        found from either."""
        bad = [f'{k}={v!r}' for k, vs in given.items() for v in ([] if vs is None else [vs] if isinstance(vs, str) else vs)
               if v not in self.conditions]
        if bad:
            from hicrun.definitions import MeasureError
            raise MeasureError(f'{who}: {", ".join(bad)} ' + ('is not a condition' if len(bad) == 1 else
                                                                'are not conditions') + f' of {self.name}; conditions '
                               '(their samples): ' + '; '.join(
                                   f'{c} ({", ".join(x.name for x in self._samples.values() if x.condition == c)})'
                                   for c in self.conditions))

    def sample(self, name):
        if name not in self._samples:
            raise KeyError(f'no sample {name!r} in {self.name}; samples: {", ".join(self._samples)}')
        return self._samples[name]

    def samples(self, names=None, **where):
        """Samples by name, or by registry fields (condition='Normal colon', cohort=1; a list matches any value)."""
        if names:
            names = [names] if isinstance(names, str) else list(names)
            return [self.sample(n) for n in names]
        out = []
        for s in self._samples.values():
            ok = True
            for key, value in where.items():
                have = s.record.get(key)
                values = value if isinstance(value, (list, tuple, set)) else [value]
                if str(have) not in {str(v) for v in values}:
                    ok = False
            if ok:
                out.append(s)
        return out

    def stratum_field(self, samples):
        """The registry field that splits these samples into strata (cohort, batch or series), if any: the first with
        two values; else the first with one value and some samples that have none (their stratum is unknown, so the
        field may still split them)."""
        given = {key: [s.stratum(key) for s in samples] for key in STRATUM_FIELDS}
        values = {key: set(v) - {''} for key, v in given.items()}
        return (next((k for k in STRATUM_FIELDS if len(values[k]) >= 2), None)
                or next((k for k in STRATUM_FIELDS if values[k] and '' in given[k]), None))

    def fasta(self, *, registered_only=False):
        """The assembly's genome FASTA with its .fai index, or None: the registration's `genome_fasta` (or `fasta`),
        else <references>/<assembly>/genome.fa. Read for GC when the GC table of a bin size is missing (the recipe
        computes GC from the sequence). With registered_only, consider only the registration."""
        candidates = [self.record.get('genome_fasta'), self.record.get('fasta')]
        if self.assembly and not registered_only:
            candidates.append(config.reference_path(self.assembly, 'genome.fa'))
        for c in candidates:
            if c and str(c).endswith(('.fa', '.fasta', '.fna', '.fa.gz', '.fasta.gz')) and Path(c).is_file() \
                    and Path(f'{c}.fai').is_file():
                return Path(c).resolve()
        return None

    def missing_map(self):
        """First missing local map, including registrations with one file per resolution."""
        for sample in self.samples():
            if not {'mcool', 'cool', 'hic'}.intersection(sample.record.get('files') or {}):
                continue
            for item in sample.map_files():
                path = str(item['path']).split('::', 1)[0]
                if '://' not in path and not Path(path).expanduser().is_file():
                    return path
        return ''

    def nuclear_chromosomes(self):
        """The assembly's nuclear chromosomes, or None: the registration's `nuclear_chromosomes:` list, else the same
        field of <references>/<assembly>/reference.yaml (at its top or under the assembly's name). hicrun passes it to
        each job of a measure (job field nuclear_chromosomes): a chromosome scope that selects nothing on a map whose
        chromosomes are not numbered (Neurospora LGI..LGVII) falls back to it, with a note."""
        listed = self.record.get('nuclear_chromosomes')
        ref = config.reference_path(self.assembly, 'reference.yaml')
        if not listed and self.assembly and ref.is_file():
            try:
                doc = yaml.safe_load(ref.read_text()) or {}
            except yaml.YAMLError:
                doc = {}
            inner = doc.get(str(self.assembly)) if isinstance(doc, dict) else None
            listed = (doc.get('nuclear_chromosomes') if isinstance(doc, dict) else None) or \
                (inner.get('nuclear_chromosomes') if isinstance(inner, dict) else None)
        return [str(c) for c in listed] if listed else None

    def contig_base(self):
        """The registered assembly chromosome for each phased contig, when supplied."""
        mapping = self.record.get('contig_base')
        return {str(contig): str(base) for contig, base in mapping.items()} if mapping else None

    def _unknown(self):
        """For a failure about the references of a registration made without its assembly: the line that gives it."""
        if str(self.assembly) != 'unknown':
            return ''
        from hicrun.register import assembly_fix
        return '. ' + assembly_fix(self)

    def reference_file(self, kind, resolution=None):
        if kind == 'fasta':
            found = self.fasta()
            if found is None:
                raise FileNotFoundError(f'no genome FASTA (with .fai) for assembly {self.assembly}: give genome_fasta in the '
                                        'registration or put genome.fa (with .fai) in the references root under the '
                                        'assembly' + self._unknown())
            return found
        if kind not in ('gc', 'arms'):
            raise ValueError(f'unknown reference kind {kind!r} (gc, arms, fasta)')
        path = config.reference_path(self.assembly, f'gc.{int(resolution)}.parquet' if kind == 'gc' else 'arms.tsv')
        if not path.is_file():
            root = path.parent
            have = sorted(p.name for p in root.glob('*')) if root.exists() else []
            raise FileNotFoundError(f'no {kind} reference for assembly {self.assembly} at {resolution} bp: {path} '
                                    f'(the references root has {have or "nothing for this assembly"})' + self._unknown())
        return path.resolve()

    def table(self):
        rows = []
        for s in self._samples.values():
            row = {'sample': s.name, 'condition': s.condition, 'unit': s.unit, 'unit_basis': s.unit_basis}
            for key in ('replicate', 'cohort', 'batch', 'series', 'paired_control'):
                if s.record.get(key) not in (None, ''):
                    row[key] = s.record[key]
            try:
                row['resolutions'] = ','.join(str(r) for r in s.resolutions())
            except ValueError as exc:
                row['resolutions'] = str(exc)
            row['features'] = ','.join(self.features(s))
            rows.append(row)
        return rows

    def external_sets(self, kind, role):
        """Paths of the registered sets with this type and role on the dataset's declared assembly."""
        found = {}
        for name, entry in (self.record.get('external_sets') or {}).items():
            declared = entry.get('declare') or {}
            path = entry.get('path') or (entry.get('file') or {}).get('path')
            declared_role = str(declared.get('role', '')).replace(' ', '_')
            if self.assembly and declared.get('assembly') == self.assembly and entry.get('type') == kind \
                    and declared_role == role and path:
                found[name] = str(self.path.parent.absolute() / path)
        return found

    def pipeline_outputs(self, sample):
        """{folder name: path} of the pipeline's own analyses registered beside a sample's map (pipeline_outputs:
        CustardPy's Eigen/, InsulationScore/, TAD/): the lab's results, read as files; no measure reads them."""
        found = sample.record.get('pipeline_outputs') or {}
        return {k: str(v) for k, v in found.items() if v} if isinstance(found, dict) else {}

    def features(self, sample):
        """{role: file record} of a sample's registered feature files (files.features: a loop list, peaks ...): results of
        another run, given to the measures that read such a file."""
        return {k: v for k, v in ((sample.record.get('files') or {}).get('features') or {}).items()
                if isinstance(v, dict) and v.get('path')}


def _registry_files():
    for root in config.registry_roots():
        if root.is_file():
            yield root
        elif root.is_dir():
            yield from sorted(root.glob('*.yaml'))


def datasets():
    """{name: registration file} of every registered dataset."""
    return {p.stem: p for p in _registry_files()}


def dataset(name):
    """The Dataset of a registered name (or a registration file's path): its samples, conditions and registry fields."""
    found = datasets()
    if name in found:
        return Dataset(name, found[name])
    if Path(name).is_file():
        return Dataset(Path(name).stem, name)
    raise KeyError(f'no dataset {name!r}; registered: {", ".join(found) or "none"} (HICRUN_REGISTRY). Maps not '
                   f'registered yet: hic register {name} <files or URLs> first')
