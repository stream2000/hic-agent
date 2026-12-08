"""Cleanup follows runtime ownership and protects registered files and job results."""
import fcntl
from pathlib import Path

import yaml

from hicrun import clean, config, fetch
from hicrun.cli import main


def test_clean_preserves_registered_data_current_images_and_results(tmp_path, monkeypatch):
    def put(root, name, content='mock'):
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
        return path

    images, references, work, registry = (tmp_path / group for group in ('images', 'references', 'work', 'registry'))
    active = put(images, 'current.sif')
    obsolete = put(images, 'old.sif')
    receipt = put(images, 'old.sif.origin.json', '{}')          # fetch made it: its receipt beside it
    partial = put(images, 'current.sif.part')
    scratch = put(images, '.tmp/current.cache/blob')
    registered = put(images, 'registered.sif')
    output = put(work, 'jobs/finished/out/result.tsv')
    fasta = put(references, 'hg38/genome.fa')
    for name in fetch.REFERENCE_TABLES:
        put(fasta.parent, name, fetch.MADE_BY)
    put(fasta.parent, 'reference.yaml', yaml.safe_dump({'hg38': {'made_by': fetch.MADE_BY}}))
    gc = put(fasta.parent, 'gc.1000.parquet')
    put(fasta.parent, 'bins.1000.parquet')
    unprepared = put(references, 'mm10/genome.fa')
    record = {'samples': {'s': {'files': {'data': {'path': str(registered)}}}}}
    put(registry, 'registered.yaml', yaml.safe_dump(record))
    monkeypatch.setattr(clean.catalog, 'images', lambda: {'current': {'local': active.name}})
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'references', lambda: references)
    monkeypatch.setattr(config, 'work', lambda: work)
    monkeypatch.setattr(config, 'registry_roots', lambda: [registry])

    before = set(tmp_path.rglob('*'))
    assert main(['clean', '--dry-run']) == 0
    assert set(tmp_path.rglob('*')) == before
    with (images / '.clean.lock').open('a') as lock:
        fcntl.flock(lock, fcntl.LOCK_SH)
        clean.clean()
        assert all(path.is_file() for path in (obsolete, partial, scratch))
    assert main(['clean']) == 0
    assert all(path.is_file() for path in (active, registered, output, gc, unprepared))
    assert all(not path.exists() for path in (obsolete, receipt, partial, scratch, fasta))
    assert fetch.ensure_references('hg38') == Path(fasta.parent)


def test_clean_removes_only_the_images_fetch_made(tmp_path, monkeypatch, capsys):
    """An images folder shared with other projects: a SIF fetch did not make (no receipt), another tool's partial
    download and other temporary files are listed as not ours and kept."""
    images = tmp_path / 'images'
    (images / '.tmp' / 'current.cache').mkdir(parents=True)
    (images / '.tmp' / 'build-temp-1').mkdir()
    for name in ('current.sif', 'theirs.sif', 'theirs.sif.part', 'gone.sif.origin.json'):
        (images / name).write_text('x')
    monkeypatch.setattr(clean.catalog, 'images', lambda: {'current': {'local': 'current.sif'}})
    monkeypatch.setattr(config, 'images', lambda: images)
    monkeypatch.setattr(config, 'references', lambda: tmp_path / 'references')
    monkeypatch.setattr(config, 'work', lambda: tmp_path / 'work')
    monkeypatch.setattr(config, 'registry_roots', lambda: [])
    clean.clean()
    out = capsys.readouterr().out
    left = sorted(str(p.relative_to(images)) for p in images.rglob('*') if p.name != '.clean.lock')
    assert left == ['.tmp', '.tmp/build-temp-1', 'current.sif', 'theirs.sif', 'theirs.sif.part']
    assert 'Not made by hic, kept' in out and 'theirs.sif' in out and 'build-temp-1' in out
