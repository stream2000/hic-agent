"""Contact-map registration through the normal CLI."""
import struct
from pathlib import Path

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


def _fake_inspect(monkeypatch):
    def inspect(path):
        return 'mcool', {'path': str(path), 'resolutions': {
            5000: {'chromsizes': {'chr1': 248956422, 'chr2': 242193529}, 'weight_columns': ['weight']},
        }}, ['unknown']
    monkeypatch.setattr(register, 'inspect_map', inspect)


def test_a_pipeline_s_same_named_files_are_named_by_their_sample_folders_and_read_as_replicates(tmp_path, monkeypatch,
                                                                                                capsys):
    # CustardPy writes <sample>/cool/contact.bwa.q30.mcool: the agent of a 12-10 trial copied 1.4 GB to rename them
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    _fake_inspect(monkeypatch)
    files = []
    for sample in ('Control_rep1', 'Control_rep2', 'TNF_1h_rep1', 'TNF_1h_rep2'):
        (tmp_path / 'maps' / sample / 'cool').mkdir(parents=True)
        files.append(tmp_path / 'maps' / sample / 'cool' / 'contact.bwa.q30.mcool')
        files[-1].write_bytes(b'synthetic')
    assert main(['register', 'huvec', *map(str, files)]) == 0
    assert not any(s.unit_registered for s in data.dataset('huvec').samples())     # not said: the units stay unknown
    assert 'not said to be biological or technical' in capsys.readouterr().err
    assert main(['register', 'huvec_b', *map(str, files), '--replicates', 'biological']) == 0
    assert main(['register', 'huvec_t', *map(str, files), '--replicates', 'technical']) == 0
    assert {s.unit for s in data.dataset('huvec_t').samples()} == {'Control', 'TNF_1h'}
    dataset = data.dataset('huvec_b')
    assert [s.name for s in dataset.samples()] == ['Control_rep1', 'Control_rep2', 'TNF_1h_rep1', 'TNF_1h_rep2']
    assert dataset.conditions == ['Control', 'TNF_1h']
    assert [s.record['replicate'] for s in dataset.samples()] == [1, 2, 1, 2]
    assert all(s.unit_registered and s.unit == s.name for s in dataset.samples())     # each its own unit
    said = capsys.readouterr().err
    assert 'sample names from the folders' in said and 'TNF_1h_rep2 TNF_1h 2' in said and 'as biological' in said
    config.config.cache_clear()


def test_a_link_is_named_by_its_own_name_and_an_assignment_takes_the_sample_name(tmp_path, monkeypatch):
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    _fake_inspect(monkeypatch)
    (tmp_path / 'a').mkdir(); (tmp_path / 'b').mkdir(); (tmp_path / 'links').mkdir()
    for folder, name in (('a', 'wt'), ('b', 'ko')):
        (tmp_path / folder / 'map.mcool').write_bytes(b'synthetic')
        (tmp_path / 'links' / f'{name}.mcool').symlink_to(tmp_path / folder / 'map.mcool')
    assert main(['register', 'pair', str(tmp_path / 'links' / 'wt.mcool'), str(tmp_path / 'links' / 'ko.mcool'),
                 '--condition', 'wt=WT', '--condition', 'ko=KO']) == 0
    dataset = data.dataset('pair')
    assert [(s.name, s.condition) for s in dataset.samples()] == [('wt', 'WT'), ('ko', 'KO')]
    assert dataset.sample('wt').map_record()[1]['path'] == str(tmp_path / 'a' / 'map.mcool')
    assert not dataset.sample('wt').unit_registered            # no replicate number: no unit is claimed
    config.config.cache_clear()


def test_names_that_nothing_tells_apart_are_refused_before_any_file_is_read(tmp_path, monkeypatch):
    def unread(path):
        raise AssertionError('read before the names were checked')
    monkeypatch.setattr(register, 'inspect_map', unread)
    one = tmp_path / 'x' / 'map.mcool'
    one.parent.mkdir(); one.write_bytes(b'1')
    try:
        register.register('d', [one, tmp_path / 'x' / '..' / 'x' / 'map.mcool'], registry=tmp_path / 'r')
    except ValueError as exc:
        assert 'distinct' in str(exc)
    assert register.sample_names([Path('/d/a/cool/m.mcool'), Path('/d/b/cool/m.mcool')]) == ['a', 'b']
    try:
        register.sample_names([Path('/d/a/m.mcool'), Path('/e/a/m.mcool'), Path('/e/b/m.mcool')])
    except ValueError as exc:
        assert 'share the name' in str(exc)
    else:
        raise AssertionError('names that nothing tells apart were accepted')


def test_a_public_url_is_downloaded_once_and_recorded(tmp_path, monkeypatch):
    from hicrun import fetch, setup
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    monkeypatch.setattr(setup, 'home', lambda: tmp_path / 'hicagent')
    _fake_inspect(monkeypatch)
    got = []

    def download(url, dest, **kwargs):
        got.append(url)
        dest.write_bytes(b'synthetic')
        return dest
    monkeypatch.setattr(fetch, 'download', download)
    urls = ['https://example.org/geo/GSM1_wt_rep1.mcool', 'https://example.org/geo/GSM2_wt_rep2.mcool']
    assert main(['register', 'public', *urls]) == 0
    dataset = data.dataset('public')
    first = dataset.sample('GSM1_wt_rep1').map_record()[1]
    assert first['url'] == urls[0] and first['path'] == str(tmp_path / 'hicagent' / 'data' / 'public' / 'GSM1_wt_rep1.mcool')
    assert dataset.conditions == ['GSM1_wt', 'GSM2_wt']                          # read from the names, and printed
    assert got == urls
    assert register.download_map('public', urls[0]) == Path(first['path']) and got == urls   # there: not again
    try:
        register.download_map('x', 'https://example.org/download?id=3')
    except ValueError as exc:
        assert 'file name' in str(exc)
    config.config.cache_clear()


def test_wait_takes_several_calls_as_its_own_hint_names_them(tmp_path, monkeypatch, capsys):
    from hicrun import calls
    seen = []
    monkeypatch.setattr(calls, 'wait', lambda key, most, every: seen.append(key) or 0)
    assert calls.main(['wait', 'abc123', 'def456']) == 0 and seen == [['abc123', 'def456']]
    assert calls.main(['wait']) == 0 and seen[-1] is None
