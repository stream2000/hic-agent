"""Contact-map registration through the normal CLI."""
import struct
from pathlib import Path

import pytest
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


def test_a_pipeline_s_same_named_files_are_named_by_their_sample_folders_and_read_as_replicates(tmp_path, monkeypatch):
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
    assert main(['register', 'huvec_b', *map(str, files), '--replicates', 'biological']) == 0
    assert main(['register', 'huvec_t', *map(str, files), '--replicates', 'technical']) == 0
    assert {s.unit for s in data.dataset('huvec_t').samples()} == {'Control', 'TNF_1h'}
    dataset = data.dataset('huvec_b')
    assert [s.name for s in dataset.samples()] == ['Control_rep1', 'Control_rep2', 'TNF_1h_rep1', 'TNF_1h_rep2']
    assert dataset.conditions == ['Control', 'TNF_1h']
    assert [s.record['replicate'] for s in dataset.samples()] == [1, 2, 1, 2]
    assert all(s.unit_registered and s.unit == s.name for s in dataset.samples())     # each its own unit
    config.config.cache_clear()


def test_pairs_and_batches_are_registered_from_the_command_line_and_kept_on_an_update(tmp_path, monkeypatch, capsys):
    # a remote agent registers through hic_run (argv): it cannot edit the registry file, as an agent with a shell does
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    _fake_inspect(monkeypatch)
    files = []
    for sample in ('Control_1', 'Control_2', 'Rad21KD_1', 'Rad21KD_2'):
        files.append(tmp_path / f'{sample}.mcool')
        files[-1].write_bytes(b'synthetic')
    pairs = ['--paired-control', 'Rad21KD_1=Control_1', '--paired-control', 'Rad21KD_2=Control_2']
    batches = [x for s in ('Control_1', 'Rad21KD_1') for x in ('--batch', f'{s}=B1')]
    assert main(['register', 'rpe', *map(str, files), '--condition', 'Control_1=Control', '--condition',
                 'Control_2=Control', '--condition', 'Rad21KD_1=Rad21KD', '--condition', 'Rad21KD_2=Rad21KD',
                 *pairs, *batches]) == 0
    samples = {s.name: s for s in data.dataset('rpe').samples()}
    assert samples['Rad21KD_1'].pair_with == 'Control_1' and samples['Rad21KD_2'].pair_with == 'Control_2'
    assert samples['Control_1'].stratum('batch') == 'B1' and samples['Control_2'].stratum('batch') == ''
    capsys.readouterr()
    assert main(['register', 'rpe', '--batch', 'Control_2=B2']) == 0                  # an update: only what is given
    samples = {s.name: s for s in data.dataset('rpe').samples()}
    assert samples['Rad21KD_1'].pair_with == 'Control_1' and samples['Control_2'].stratum('batch') == 'B2'
    assert 'Control_2 batch None -> B2' in capsys.readouterr().err
    assert main(['register', 'rpe', '--paired-control', 'Rad21KD_1=Nobody']) == 2      # not a sample of the dataset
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
    from hicrun import fetch
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    monkeypatch.setenv('HICRUN_DATA', str(tmp_path / 'hicagent' / 'data'))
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


def test_a_custardpy_sample_folder_s_qc_and_loop_calls_are_registered_with_its_map(tmp_path, monkeypatch):
    # the lab pipeline leaves pairtools QC and three callers' loops beside each map: register records them, so
    # library_batches reads the QC and a loop measure takes a list without the user asking for it again
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    _fake_inspect(monkeypatch)
    files = []
    for sample in ('WT_rep1', 'KO_rep1'):
        folder = tmp_path / 'Cooler_hg38' / sample
        (folder / 'cool').mkdir(parents=True)
        files.append(folder / 'cool' / 'contact.bwa.q30.mcool')
        files[-1].write_bytes(b'synthetic')
        (folder / 'qc_report').mkdir()
        (folder / 'qc_report' / 'mapping_stats.txt').write_text('Total Read Pairs  10  100%\n')
        for sub in ('loops/SCALE', 'loops/fithic/25000', 'loops/mustache'):
            (folder / sub).mkdir(parents=True)
        (folder / 'loops/SCALE/merged_loops.bedpe').write_text('chr1\t0\t5000\tchr1\t50000\t55000\n')
        for size in (5000, 25000):
            (folder / f'loops/SCALE/postprocessed_pixels_{size}.bedpe').write_text('')
        (folder / f'loops/fithic/25000/{sample}_25000.merged.gz').write_bytes(b'\x1f\x8b')
        (folder / 'loops/mustache/loop.cool.5kb.tsv').write_text('BIN1_CHR\n' if sample == 'WT_rep1' else '')
    # a dedup stats file the pipeline left empty is passed over for the table made from the same counts
    (tmp_path / 'Cooler_hg38/WT_rep1/qc_report/pairtools_dedup.stats.txt').write_text('')
    (tmp_path / 'Cooler_hg38/KO_rep1/qc_report/pairtools_dedup.stats.txt').write_text('total\t10\n')
    assert main(['register', 'lab', *map(str, files)]) == 0
    wt, ko = data.dataset('lab').sample('WT_rep1'), data.dataset('lab').sample('KO_rep1')
    assert wt.alignment_stats().endswith('WT_rep1/qc_report/mapping_stats.txt')
    assert ko.alignment_stats().endswith('KO_rep1/qc_report/pairtools_dedup.stats.txt')
    assert list(data.dataset('lab').features(wt)) == ['hiccups_SCALE', 'fithic_contacts_25000', 'mustache_5kb']
    assert list(data.dataset('lab').features(ko)) == ['hiccups_SCALE', 'fithic_contacts_25000']   # an empty file is no list
    hiccups = data.dataset('lab').features(wt)['hiccups_SCALE']
    assert hiccups['resolution'] == [5000, 25000] and hiccups['normalization'] == 'SCALE'
    assert len(hiccups['sha256']) == 64
    assert data.dataset('lab').features(wt)['fithic_contacts_25000']['resolution'] == 25000
    # such lists given as they are, one a sample: a measure whose readings follow depth reads their maps' depth, and
    # where the maps differ it says the ratio and the library call that makes the same calls at equal depth
    from hicrun import api, maps
    from hicrun.cli import features_text
    ds = data.dataset('lab')
    calls = {s: ds.features(ds.sample(s))['hiccups_SCALE']['path'] for s in ('WT_rep1', 'KO_rep1')}
    record = {'methods': ['depth_dependent_readings'], 'depth_sensitive': {'draws': 1}}
    given = api._given_lists(record, {'calls': calls, 'loops': 'set.bedpe'}, ds)
    assert given == {'calls': (['WT_rep1', 'KO_rep1'], 'loop_calls caller=hiccups', True)}
    assert api._given_lists({'methods': []}, {'calls': calls}, ds) == {}          # a reading that does not follow depth
    depth = {'WT_rep1': {'cis_contacts': '100'}, 'KO_rep1': {'cis_contacts': '150'}}
    problem = maps.given_calls_problem('loop_retention', 'calls', *given['calls'][:1],
                                       maps.depth_status(depth, None, ['WT_rep1', 'KO_rep1'])[1], *given['calls'][1:])
    assert problem['kind'] == 'depth' and 'depth ratio 1.5' in problem['text']
    assert 'loop_calls caller=hiccups' in problem['action'] and problem['items'] == ['WT_rep1', 'KO_rep1']
    assert 'depth ratio 1.5' in features_text(ds, depth=depth) and 'depth ratio' not in features_text(ds)
    assert 'depth ratio' not in features_text(ds, depth={n: {'cis_contacts': '100'} for n in depth})   # equal depth
    # a map outside a pipeline's map folder has nothing beside it, whatever sits in its folder
    (tmp_path / 'loose').mkdir()
    (tmp_path / 'loose' / 'qc_report').mkdir()
    (tmp_path / 'loose' / 'qc_report' / 'mapping_stats.txt').write_text('x')
    assert register.beside(tmp_path / 'loose' / 'a.mcool') == (None, None, {})
    config.config.cache_clear()


def test_juicer_s_statistics_beside_a_map_in_aligned_are_its_pipeline_qc(tmp_path):
    # Juicer writes inter.txt beside inter.hic and inter_30.txt beside inter_30.hic (the MAPQ >= 30 map): each map gets
    # its own file; a CustardPy qc_report/ of the same sample folder comes first, and an empty file is passed over
    aligned = tmp_path / 'Juicer_hg38' / 'WT' / 'aligned'
    aligned.mkdir(parents=True)
    for stem in ('inter', 'inter_30'):
        (aligned / f'{stem}.hic').write_bytes(b'synthetic')
        (aligned / f'{stem}.txt').write_text(f'Sequenced Read Pairs:  10 ({stem})\n')
    folder, qc, _ = register.beside(aligned / 'inter_30.hic')
    assert folder == aligned.parent and qc['path'] == str(aligned / 'inter_30.txt')
    assert register.beside(aligned / 'inter.hic')[1]['path'] == str(aligned / 'inter.txt')
    (aligned / 'inter.txt').write_text('')
    assert register.beside(aligned / 'inter.hic')[1] is None
    (aligned.parent / 'qc_report').mkdir()
    (aligned.parent / 'qc_report' / 'pairtools_dedup.stats.txt').write_text('total\t10\n')
    assert register.beside(aligned / 'inter_30.hic')[1]['path'].endswith('qc_report/pairtools_dedup.stats.txt')


def test_only_a_measure_that_reads_the_pipeline_qc_gets_it_in_its_group_items(tmp_path):
    from hicrun import design
    registry = tmp_path / 'd.yaml'
    registry.write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': {
        'a': {'condition': 'A', 'replicate': 1, 'alignment_stats': {'path': 'qc/a.txt'}},
        'b': {'condition': 'B', 'replicate': 1}}}))
    a, b = data.Dataset('d', registry).samples()
    none = lambda s: {}
    reads = design.alignment_stats_of({'alignment_stats': True})
    assert design.group_item(a, '/m.cool', 'registry', none, reads)['alignment_stats'] == str(tmp_path / 'qc' / 'a.txt')
    assert 'alignment_stats' not in design.group_item(b, '/m.cool', 'registry', none, reads)
    assert 'alignment_stats' not in design.group_item(a, '/m.cool', 'registry', none, design.alignment_stats_of({}))


def test_a_map_that_does_not_say_its_assembly_is_said_last_with_the_fix_and_registering_again_updates(
        tmp_path, monkeypatch, capsys):
    # 12-10 trial: the demo maps (chr1 and chr12 only) were registered as assembly unknown with exit 0; the first query
    # failed two calls later, and registering the name again was refused, which left a dead dataset behind
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()

    def inspect(path):
        return 'mcool', {'path': str(path), 'resolutions': {
            5000: {'chromsizes': {'chr1': 195471971, 'chr12': 120129022}, 'weight_columns': ['weight']}}}, ['']
    monkeypatch.setattr(register, 'inspect_map', inspect)
    files = []
    for stem in ('dRAD21_UT.mm10.mapq_30', 'dRAD21_IAA.mm10.mapq_30'):
        files.append(tmp_path / f'{stem}.mcool')
        files[-1].write_bytes(b'synthetic')
    args = ['register', 'rad21', *map(str, files), '--condition', f'{files[0].stem}=UT',
            '--condition', f'{files[1].stem}=IAA']
    assert main(args) == 0
    assert data.dataset('rad21').assembly == 'unknown'                  # not guessed silently
    assert 'hic register rad21 --assembly mm10' in capsys.readouterr().err        # the fix, where the agent reads it
    assert main(['register', 'rad21', '--assembly', 'mm10']) == 0          # the fix, as printed: the files it holds
    dataset = data.dataset('rad21')
    assert dataset.assembly == 'mm10' and dataset.conditions == ['UT', 'IAA']               # conditions kept
    before = dataset.path.read_text()
    assert main(['register', 'rad21', *map(str, files), '--assembly', 'mm10']) == 0
    assert dataset.path.read_text() == before                                               # nothing changed
    assert main(['register', 'rad21', str(files[0])]) == 2                                  # other files: refused
    config.config.cache_clear()


def _four(tmp_path, monkeypatch, sizes=None):
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    sizes = sizes or {'chr1': 248956422, 'chr2': 242193529, 'chrX': 156040895}

    def inspect(path):
        return 'mcool', {'path': str(path), 'resolutions': {5000: {'chromsizes': sizes, 'weight_columns': ['weight']}}}, ['']
    monkeypatch.setattr(register, 'inspect_map', inspect)


def test_registering_again_changes_only_what_is_given(tmp_path, monkeypatch):
    """The reviewer's cases (Fable, 12-10): hand-written units of a paired design, samples registered through links
    whose files sit in pipeline folders, and a hand-added feature file all survive an update that gives only the
    assembly; the printout names only what changed."""
    _four(tmp_path, monkeypatch)
    runs, links = tmp_path / 'runs', tmp_path / 'maps'
    links.mkdir()
    files = []
    for i, name in enumerate(('ctrl_rep1', 'ctrl_rep2', 'trt_rep1', 'trt_rep2')):
        real = runs / f'run{i}_sample' / 'cool' / 'contact.mcool'
        real.parent.mkdir(parents=True)
        real.write_bytes(b'synthetic')
        (links / f'{name}.mcool').symlink_to(real)
        files.append(links / f'{name}.mcool')
    assert main(['register', 'p', *map(str, files)]) == 0
    record = yaml.safe_load((tmp_path / 'registry' / 'p.yaml').read_text())
    for sample, donor in (('ctrl_rep1', 'donor1'), ('trt_rep1', 'donor1'), ('ctrl_rep2', 'donor2'), ('trt_rep2', 'donor2')):
        record['samples'][sample]['biological_unit'] = donor                      # a paired design, by hand
    record['samples']['ctrl_rep1']['note'] = 'resequenced'
    record['samples']['ctrl_rep1']['cohort'] = 'c1'
    record['notes'] = ['written by hand']
    peaks = tmp_path / 'peaks.bed'
    peaks.write_text('chr1\t1\t2\n')
    record['samples']['ctrl_rep1']['files']['features'] = {'ctcf_peaks': {'path': str(peaks)}}
    (tmp_path / 'registry' / 'p.yaml').write_text(yaml.safe_dump(record, sort_keys=False))
    real_paths = [str(f.resolve()) for f in files]
    assert main(['register', 'p', *real_paths, '--assembly', 'hg38']) == 0          # the resolved paths, as printed
    after = yaml.safe_load((tmp_path / 'registry' / 'p.yaml').read_text())['samples']
    assert list(after) == ['ctrl_rep1', 'ctrl_rep2', 'trt_rep1', 'trt_rep2']          # names from the registration
    assert after['trt_rep2']['biological_unit'] == 'donor2' and after['ctrl_rep1']['note'] == 'resequenced'
    assert after['ctrl_rep1']['files']['features']['ctcf_peaks']['path'] == str(peaks)
    assert after['ctrl_rep1']['cohort'] == 'c1'
    assert yaml.safe_load((tmp_path / 'registry' / 'p.yaml').read_text())['notes'] == ['written by hand']
    assert main(['register', 'p', '--replicates', 'technical']) == 0                 # given: written
    after = yaml.safe_load((tmp_path / 'registry' / 'p.yaml').read_text())['samples']
    assert after['ctrl_rep1']['biological_unit'] != 'donor1'
    config.config.cache_clear()


def test_an_assembly_the_maps_sizes_contradict_is_refused(tmp_path, monkeypatch):
    _four(tmp_path, monkeypatch)                                       # hg38's chr1, chr2 and chrX
    (tmp_path / 'a.mcool').write_bytes(b'x')
    assert main(['register', 'x', str(tmp_path / 'a.mcool'), '--assembly', 'hg19']) == 2
    assert main(['register', 'x', str(tmp_path / 'a.mcool'), '--assembly', 'GRCh38']) == 0
    config.config.cache_clear()


def test_a_folder_is_the_maps_under_it_one_a_sample_and_says_what_it_took(tmp_path, monkeypatch, capsys):
    # the agents' first sentence names a folder ("my maps are in ~/data/hic"); CustardPy writes .mcool, a 5 kb .cool
    # and a .hic for each sample
    monkeypatch.setenv('HICRUN_REGISTRY', str(tmp_path / 'registry'))
    config.config.cache_clear()
    _fake_inspect(monkeypatch)
    root = tmp_path / 'Cooler_hg38'
    for sample in ('Control_rep1', 'Control_rep2', 'TNF_1h_rep1'):
        for part in ('cool/contact.bwa.q30.mcool', 'cool/contact.bwa.q30.5000.cool', 'hic/contact.bwa.q30.hic',
                     'qc_report/mapping_stats.txt'):
            (root / sample / part).parent.mkdir(parents=True, exist_ok=True)
            (root / sample / part).write_bytes(b'synthetic')
    (tmp_path / 'more').mkdir()
    (tmp_path / 'more' / 'again').symlink_to(root, target_is_directory=True)       # reached twice: read once
    (tmp_path / 'more' / 'TNF_1h_rep2.cool').write_bytes(b'synthetic')               # a .cool alone is its sample's map
    (tmp_path / 'more' / 'TNF_1h_rep2.hic').write_bytes(b'synthetic')
    assert main(['register', 'huvec', str(root)]) == 0
    said = capsys.readouterr().err
    assert f'{root}: took 3 map(s): Control_rep1/cool/contact.bwa.q30.mcool, Control_rep2/cool/' in said
    assert 'left 6 other map(s) of the same samples (one map a sample: .mcool, else .cool, else .hic' in said
    assert 'left 3 file(s) that are not contact maps' in said
    dataset = data.dataset('huvec')
    assert [s.name for s in dataset.samples()] == ['Control_rep1', 'Control_rep2', 'TNF_1h_rep1']
    assert dataset.conditions == ['Control', 'TNF_1h'] and all(s.record.get('alignment_stats') for s in dataset.samples())
    files = register.expand([str(tmp_path / 'more'), str(root / 'Control_rep1' / 'hic' / 'contact.bwa.q30.hic')],
                            out=lambda line: None)                                   # folders and files mixed
    assert files[0] == str(tmp_path / 'more' / 'TNF_1h_rep2.cool')          # a folder's own files before its folders
    assert files[-1] == str(root / 'Control_rep1' / 'hic' / 'contact.bwa.q30.hic')
    assert len(files) == 5                       # the three samples through the link once, the .cool, the file given
    (tmp_path / 'empty').mkdir()
    with pytest.raises(ValueError, match=f'{tmp_path / "empty"}: no .mcool, .cool or .hic file in it or under it'):
        register.expand([str(tmp_path / 'empty')])
    config.config.cache_clear()


def test_names_that_read_as_replicates_get_a_proposed_line_never_applied():
    line = register.replicate_proposal('h', ['Hap1-A', 'Hap1-C', 'WaplKO_3.3-A', 'WaplKO_3.3-B', 'SCC4KO-A'])
    assert '--condition Hap1-A=Hap1' in line and '--condition WaplKO_3.3-B=WaplKO_3.3' in line
    assert '--replicate Hap1-C=3' in line and '--replicate SCC4KO-A=1' in line       # a letter keeps its place
    assert 'Control_3=3' in register.replicate_proposal('r', ['Control_1', 'Control_3', 'KD_1'])
    assert register.replicate_proposal('x', ['WT', 'KO']) == ''                       # nothing to group
    assert register.replicate_proposal('x', ['A_1', 'B_2']) == ''                     # no two share a stem
    assert register.replicate_proposal('x', ['Control_1', 'CTCFKD_72h']) == ''        # one name reads no replicate


def test_a_readable_name_from_the_study_folder_made_unique(tmp_path, monkeypatch):
    study = tmp_path / 'GSE1_Study' / 'Hi-C' / 'CustardPyResults_3.5' / 'Cooler_hg38'
    maps = [study / s / 'cool' / 'contact.mcool' for s in ('WT_1', 'KO_1')]
    monkeypatch.setattr(register.data, 'datasets', lambda: {})
    assert register.readable_name(maps) == 'GSE1_Study'
    monkeypatch.setattr(register.data, 'datasets', lambda: {'GSE1_Study': 'x', 'GSE1_Study-2': 'y'})
    assert register.readable_name(maps) == 'GSE1_Study-3'


def test_a_juicer_sample_folder_gives_its_mapq30_map_and_the_pipeline_s_own_results(tmp_path):
    sample = tmp_path / 'Juicer_hg38' / 'Hap1-A'
    (sample / 'aligned').mkdir(parents=True)
    for name in ('inter.hic', 'inter_30.hic'):
        (sample / 'aligned' / name).write_bytes(b'x')
    for folder in ('Eigen/25000', 'TAD/SCALE'):
        (sample / folder).mkdir(parents=True)
        (sample / folder / 'x.bed').write_text('chr1\t0\t1\n')
    (sample / 'InsulationScore').mkdir()                   # empty: not recorded
    assert register.expand([str(sample)], out=lambda line: None) == [str(sample / 'aligned' / 'inter_30.hic')]
    assert register.pipeline_outputs(sample / 'aligned' / 'inter_30.hic') == {'Eigen': str(sample / 'Eigen'),
                                                                             'TAD': str(sample / 'TAD')}
    assert register.pipeline_outputs(tmp_path / 'loose.hic') == {}
