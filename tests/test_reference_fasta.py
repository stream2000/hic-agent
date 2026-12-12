"""A bin size without a GC table reads GC from the assembly's genome.fa in the references root; a registration's own
genome_fasta wins."""
import pytest
import yaml

from hicrun import measure_inputs, config, data, fetch


def _dataset(tmp_path, name, **record):
    path = tmp_path / f'{name}.yaml'
    path.write_text(yaml.safe_dump({'schema_version': 1, 'samples': {}, **record}))
    return data.Dataset(name, path)


def _fasta(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text('>chr1\nACGT\n')
    path.with_name(path.name + '.fai').write_text('chr1\t4\t6\t4\t5\n')
    return path


def test_genome_fa_under_the_assembly_is_found(tmp_path, monkeypatch):
    refs = tmp_path / 'refs'
    monkeypatch.setattr(config, 'references', lambda: refs)
    found = _fasta(refs / 'hg38' / 'genome.fa')
    assert _dataset(tmp_path, 'a', assembly='hg38').fasta() == found.resolve()
    own = _fasta(tmp_path / 'own.fa')
    assert _dataset(tmp_path, 'b', assembly='hg38', genome_fasta=str(own)).fasta() == own.resolve()
    assert _dataset(tmp_path, 'c', assembly='mm10').fasta() is None


@pytest.fixture
def roots(tmp_path, monkeypatch):
    monkeypatch.setenv('HOME', str(tmp_path))
    custom = tmp_path / 'custom'
    configured = tmp_path / 'configured'
    cfg = tmp_path / 'settings.yaml'
    cfg.write_text(yaml.safe_dump({'references': str(configured)}))
    monkeypatch.setenv('HICRUN_CONFIG', str(cfg))
    monkeypatch.setenv('HICRUN_REFERENCES', str(custom))
    config.config.cache_clear()
    return custom / 'hg38', configured / 'hg38', tmp_path / '.hicagent/references/hg38'


def test_environment_overlays_configured_and_default_assemblies(tmp_path, roots):
    custom, configured, default = roots
    ds = _dataset(tmp_path, 'd', assembly='hg38')
    genome = _fasta(default / 'genome.fa')
    assert ds.fasta() == genome
    configured.mkdir(parents=True)
    arms = configured / 'arms.tsv'
    arms.touch()
    assert fetch.prepare_references('hg38', ['arms']) == []
    assert not custom.exists() and ds.reference_file('arms') == arms
    assert ds.fasta() is None
    custom.mkdir(parents=True)
    (custom / 'genome.fa').touch()
    assert ds.fasta() is None
    with pytest.raises(FileNotFoundError, match='no arms reference'):
        ds.reference_file('arms')


def test_missing_fallback_gc_prepares_one_primary_assembly(tmp_path, monkeypatch, roots):
    primary, fallback, default = roots
    ds = _dataset(tmp_path, 'd', assembly='hg38')
    fallback.mkdir(parents=True)
    for name in ('arms.tsv', 'gc.100000.parquet'):
        (fallback / name).touch()
    default.mkdir(parents=True)
    (default / 'gc.50000.parquet').touch()  # another assembly folder must not supply this file
    record = {'references': ['gc', 'arms']}
    assert measure_inputs.references(ds, record, 100000) == (
        {'gc': fallback / 'gc.100000.parquet', 'arms': fallback / 'arms.tsv'}, [])
    assert not primary.exists()

    def prepare(assembly, progress):
        root = config.references() / assembly
        _fasta(root / 'genome.fa')
        for name in ('arms.tsv', 'chrom.tsv'):
            (root / name).touch()
        (root / 'reference.yaml').write_text(yaml.safe_dump({assembly: {'made_by': fetch.MADE_BY}}))
        return root

    def compute(assembly, resolution, progress):
        (config.references() / assembly / f'gc.{resolution}.parquet').touch()

    monkeypatch.setattr(fetch, 'ensure_references', prepare)
    monkeypatch.setattr(fetch, 'ensure_gc', compute)
    bound, notes = measure_inputs.references(ds, record, 50000)
    assert bound == {'gc': primary / 'gc.50000.parquet', 'arms': primary / 'arms.tsv'}
    assert ds.fasta() == primary / 'genome.fa'
    assert any(f'{fallback} is no longer read for hg38' in note for note in notes), notes
    assert any('50000 bp' in note for note in notes)
    assert measure_inputs.references(ds, record, 50000) == (bound, [])
    assert sorted(p.name for p in fallback.iterdir()) == ['arms.tsv', 'gc.100000.parquet']


def test_hicrun_managed_fallback_computes_missing_gc_from_its_fasta(tmp_path, monkeypatch, roots):
    primary, fallback, _ = roots
    ds = _dataset(tmp_path, 'd', assembly='hg38')
    _fasta(fallback / 'genome.fa')
    for name in ('arms.tsv', 'chrom.tsv', 'gc.100000.parquet'):
        (fallback / name).touch()
    (fallback / 'reference.yaml').write_text(yaml.safe_dump({'hg38': {'made_by': fetch.MADE_BY}}))
    record = {'references': ['gc', 'arms']}
    seen = []

    def fail_download(*a, **kw):
        raise AssertionError('should not prepare primary folder when managed fallback has genome.fa')

    def compute(assembly, resolution, progress=True, *, root=None):
        seen.append((assembly, resolution, root))
        target = root or (config.references() / assembly)
        (target / f'gc.{resolution}.parquet').touch()
        return target / f'gc.{resolution}.parquet'

    monkeypatch.setattr(fetch, 'ensure_references', fail_download)
    monkeypatch.setattr(fetch, 'ensure_gc', compute)
    bound, notes = measure_inputs.references(ds, record, 50000)
    assert seen == [('hg38', 50000, fallback)], seen
    assert not primary.exists()
    assert bound == {'gc': fallback / 'gc.50000.parquet', 'arms': fallback / 'arms.tsv'}
    assert any(str(fallback / 'genome.fa') in note and str(fallback) in note for note in notes), notes
    assert not any('no longer read' in note for note in notes), notes
    assert measure_inputs.references(ds, record, 50000) == (bound, [])


def test_readonly_managed_fallback_prepares_primary_and_notes_shadowing(tmp_path, monkeypatch, roots):
    primary, fallback, _ = roots
    ds = _dataset(tmp_path, 'd', assembly='hg38')
    _fasta(fallback / 'genome.fa')
    (fallback / 'arms.tsv').touch()
    (fallback / 'reference.yaml').write_text(yaml.safe_dump({'hg38': {'made_by': fetch.MADE_BY}}))
    record = {'references': ['gc', 'arms']}

    def prepare(assembly, progress=True):
        root = config.references() / assembly
        _fasta(root / 'genome.fa')
        for name in ('arms.tsv', 'chrom.tsv'):
            (root / name).touch()
        (root / 'reference.yaml').write_text(yaml.safe_dump({assembly: {'made_by': fetch.MADE_BY}}))
        return root

    def compute(assembly, resolution, progress=True, *, root=None):
        target = root or (config.references() / assembly)
        (target / f'gc.{resolution}.parquet').touch()
        return target / f'gc.{resolution}.parquet'

    monkeypatch.setattr(fetch.os, 'access', lambda p, m: False if p == fallback else True)
    monkeypatch.setattr(fetch, 'ensure_references', prepare)
    monkeypatch.setattr(fetch, 'ensure_gc', compute)
    bound, notes = measure_inputs.references(ds, record, 50000)
    assert bound == {'gc': primary / 'gc.50000.parquet', 'arms': primary / 'arms.tsv'}
    assert any(f'{fallback} is no longer read for hg38' in note for note in notes), notes
    assert not (fallback / 'gc.50000.parquet').exists()


def test_ensure_gc_with_explicit_root_runs_without_preparing_primary(tmp_path, monkeypatch, roots):
    primary, fallback, _ = roots
    _fasta(fallback / 'genome.fa')
    ran = []

    def fail_ensure(*a, **kw):
        raise AssertionError('ensure_references must not run when root is given')

    def fake_run(argv, capture_output=True, text=True):
        ran.append(argv)
        (fallback / 'gc.50000.parquet').touch()
        return type('R', (), {'returncode': 0, 'stderr': ''})()

    monkeypatch.setattr(fetch, 'ensure_references', fail_ensure)
    monkeypatch.setattr(fetch, 'ensure_image', lambda img, progress=True: img)
    monkeypatch.setattr(fetch, 'record', lambda img: {'python': '/usr/bin/python3'})
    monkeypatch.setattr(fetch.engine, 'run_argv', lambda img, cmd, **kw: [img, *map(str, cmd)])
    monkeypatch.setattr(fetch.subprocess, 'run', fake_run)
    got = fetch.ensure_gc('hg38', 50000, progress=False, root=fallback)
    assert got == fallback / 'gc.50000.parquet' and got.is_file()
    assert not primary.exists() and len(ran) == 1 and str(fallback / 'genome.fa') in ran[0]
