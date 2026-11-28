"""Datasets: a registration YAML (samples, conditions, files and their recorded facts) read as is, never edited.

The design facts a comparison needs come from here: condition, the independent biological unit (`unit`, else
`biological_unit`, else a donor field, else `study_sample`; a member of a registered pair is its own unit; else each
library is its own unit, and `unit_basis` says the unit was not registered so n counts libraries), the stratum
(`cohort`, `batch` or `series`), and registered pairs (`paired_control`).

Why libraries by default when no unit is registered: the registry does not say whether a condition's replicate
libraries are independent biological replicates or technical repeats of one source. Pooling them into one unit (the
light runtime until 11-27) turned that unknown into "one biological unit", and no test was made; the old engine counted
libraries and gave the smallest p the design allows. Counting libraries is the old baseline, and every run log entry
and measure card says that n counts libraries (and that technical repeats would overstate n); units='pooled' pools them."""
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
        pair) form one unit, for when they are technical repeats of one source (the light runtime's default until
        11-27). A library without a replicate number stays its own unit, as before."""
        if self.unit_registered or self.record.get('replicate') in (None, ''):
            return self.unit
        return f'{self.condition} (pooled libraries)'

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

    def resolutions(self):
        _, rec = self.map_record()
        return sorted(int(r) for r in (rec.get('resolutions') or {}))

    def has_layer(self, resolution):
        try:
            kind, rec = self.map_record()
        except ValueError:
            return False
        res = rec.get('resolutions') or {}
        # a registry that lists no layers does not say which it has: treat it as having one (map_uri, or the read,
        # fails with the file's own message if it does not)
        return not res or int(resolution) in {int(r) for r in res}

    def map_uri(self, resolution):
        """The cooler URI of the map at `resolution`. A .hic has none: hicrun.measure converts it (hic_to_cool)."""
        kind, rec = self.map_record()
        path = rec.get('path')
        if kind == 'hic':
            raise ValueError(f'sample {self.name} is a .hic ({path}); hicrun.measure converts it with hic_to_cool, '
                             'or run hic_to_cool yourself')
        if kind == 'cool':
            return path
        res = rec.get('resolutions') or {}
        if res and int(resolution) not in {int(r) for r in res}:
            raise ValueError(f'sample {self.name}: no {resolution} bp layer in {path}; it has {sorted(int(r) for r in res)}')
        entry = res.get(int(resolution)) or res.get(str(resolution)) or {}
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
        if kind == 'hic' or not isinstance(rec.get('resolutions'), dict):
            return []
        res = rec.get('resolutions') or {}
        entry = res.get(int(resolution)) or res.get(str(resolution)) or {}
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

    def facts(self):
        out = {k: v for k, v in self.record.items() if k != 'files'}
        out['sample'] = self.name
        out['unit'] = self.unit
        out['unit_basis'] = self.unit_basis
        return out


class Dataset:
    def __init__(self, name, path):
        self.name, self.path = name, Path(path)
        self.record = yaml.safe_load(self.path.read_text())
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
        """The registry field that splits these samples into strata (cohort, batch or series), if any."""
        for key in STRATUM_FIELDS:
            values = {s.stratum(key) for s in samples} - {''}
            if len(values) >= 2:
                return key
        return None

    def fasta(self):
        """The assembly's genome FASTA with its .fai index, or None: the registration's `genome_fasta` (or `fasta`),
        else the FASTA input named in the references root's manifest.json for this assembly. Read for GC when the GC
        table of a bin size is missing (the recipe computes GC from the sequence)."""
        candidates = [self.record.get('genome_fasta'), self.record.get('fasta')]
        manifest = config.references() / str(self.assembly) / 'manifest.json'
        if manifest.is_file():
            import json
            try:
                inputs = json.loads(manifest.read_text()).get('inputs') or []
            except ValueError:
                inputs = []
            candidates += [x.get('path') for x in inputs if isinstance(x, dict)]
        for c in candidates:
            if c and str(c).endswith(('.fa', '.fasta', '.fna', '.fa.gz', '.fasta.gz')) and Path(c).is_file() \
                    and Path(f'{c}.fai').is_file():
                return Path(c).resolve()
        return None

    def nuclear_chromosomes(self):
        """The assembly's nuclear chromosomes, or None: the registration's `nuclear_chromosomes:` list, else the same
        field of <references>/<assembly>/reference.yaml (at its top or under the assembly's name). hicrun passes it to
        each job of a measure (job field nuclear_chromosomes): a chromosome scope that selects nothing on a map whose
        chromosomes are not numbered (Neurospora LGI..LGVII) falls back to it, with a note."""
        listed = self.record.get('nuclear_chromosomes')
        ref = config.references() / str(self.assembly) / 'reference.yaml'
        if not listed and self.assembly and ref.is_file():
            try:
                doc = yaml.safe_load(ref.read_text()) or {}
            except yaml.YAMLError:
                doc = {}
            inner = doc.get(str(self.assembly)) if isinstance(doc, dict) else None
            listed = (doc.get('nuclear_chromosomes') if isinstance(doc, dict) else None) or \
                (inner.get('nuclear_chromosomes') if isinstance(inner, dict) else None)
        return [str(c) for c in listed] if listed else None

    def reference_file(self, kind, resolution=None):
        if kind == 'fasta':
            found = self.fasta()
            if found is None:
                raise FileNotFoundError(f'no genome FASTA (with .fai) for assembly {self.assembly}: give genome_fasta in the '
                                        'registration or list it in the references manifest')
            return found
        if kind not in ('gc', 'arms'):
            raise ValueError(f'unknown reference kind {kind!r} (gc, arms, fasta)')
        root = config.references() / str(self.assembly)
        path = root / (f'gc.{int(resolution)}.parquet' if kind == 'gc' else 'arms.tsv')
        if not path.exists():
            have = sorted(p.name for p in root.glob('*')) if root.exists() else []
            raise FileNotFoundError(f'no {kind} reference for assembly {self.assembly} at {resolution} bp: {path} '
                                    f'(the references root has {have or "nothing for this assembly"})')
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
            rows.append(row)
        return rows


def _registry_files():
    for root in config.registry_roots():
        if root.is_file():
            yield root
        elif root.is_dir():
            yield from sorted(root.glob('*.yaml'))


def datasets():
    return {p.stem: p for p in _registry_files()}


def dataset(name):
    found = datasets()
    if name in found:
        return Dataset(name, found[name])
    if Path(name).is_file():
        return Dataset(Path(name).stem, name)
    raise KeyError(f'no dataset {name!r}; registered: {", ".join(found) or "none"} (HICRUN_REGISTRY)')
