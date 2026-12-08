"""A bin size without a GC table reads GC from the assembly's genome.fa in the references root; a registration's own
genome_fasta wins."""
import yaml

from hicrun import config, data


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
