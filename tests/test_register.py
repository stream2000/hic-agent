"""Contact-map registration through the normal CLI."""
import struct

import yaml

from hicrun import config, data, register
from hicrun.cli import main


def test_registration_parses_file_assignments_and_accepts_two_conditions(tmp_path, monkeypatch):
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    for stem in ('before', 'after'):
        (tmp_path / f'{stem}.cool').write_bytes(b'synthetic')

    def inspect(path):
        return 'cool', {'path': str(path), 'resolutions': {
            1000: {'chromsizes': {'chr1': 248956422, 'chr2': 242193529}, 'weight_columns': ['weight']},
        }}, ['unknown']

    monkeypatch.setattr(register, 'inspect_map', inspect)
    assert main(['register', 'experiment', str(tmp_path / 'before.cool'), str(tmp_path / 'after.cool'),
                 '--condition', 'before.cool=Control', '--condition', 'after.cool=Treatment',
                 '--replicate', 'before.cool=1', '--replicate', 'after.cool=2',
                 '--url', 'after.cool=https://example.org/download?accession=123']) == 0
    dataset = data.dataset('experiment')
    assert dataset.assembly == 'hg38'
    assert dataset.conditions == ['Control', 'Treatment']
    assert dataset.sample('after').resolutions() == [1000]
    assert dataset.sample('after').record['replicate'] == 2
    assert dataset.sample('after').map_record()[1]['url'] == 'https://example.org/download?accession=123'
    assert main(['register', '--check', 'experiment']) == 0
    assert main(['register', 'experiment', str(tmp_path / 'before.cool')]) == 2
    assert yaml.safe_load(dataset.path.read_text())['samples']['after']['condition'] == 'Treatment'
    config.config.cache_clear()


def test_juicer_v9_header_reads_sizes_layers_and_normalization_index(tmp_path):
    def integer(value):
        return struct.pack('<i', value)

    def long(value):
        return struct.pack('<q', value)

    chroms = integer(2) + b'1\0' + long(248956422) + b'2\0' + long(242193529)
    resolution = integer(1) + integer(100000) + integer(0)
    header = b'HIC\0' + integer(9) + long(0) + b'GRCh38\0'
    tail = integer(0) + chroms + resolution
    norm = integer(1) + b'KR\0' + integer(1) + b'BP\0' + integer(100000) + long(451) + long(60)
    path = tmp_path / 'map.hic'
    path.write_bytes(header + long(len(header) + 16 + len(tail)) + long(len(norm)) + tail + norm)
    kind, record, builds = register.inspect_map(path)
    assert kind == 'hic'
    assert record['resolutions'] == [100000]
    assert record['normalizations'] == ['KR']
    assert register.infer_assembly(kind, record, builds) == 'hg38'
    assert len(record['sha256']) == 64
