"""A sample registered with only a .hic carries its declared library facts (alignment_stats, batch) on its matrix object
as the cooler path does, so library_stats and the pair-report values reach it. Synthetic registry."""
import yaml

from hicagent.dataset import Dataset


class Store:
    def register(self, identity):
        return identity


def dataset(tmp_path, with_stats):
    hic = tmp_path / 'raw.hic'
    hic.write_bytes(b'x')
    stats = tmp_path / 'inter.txt'
    stats.write_text('Sequenced Read Pairs:  10\n')

    def sample(name, extra):
        files = {'hic': {'path': str(hic), 'sha256': 'b' * 64, 'size': 1, 'mtime_ns': hic.stat().st_mtime_ns,
                         'resolutions': [25000], 'normalizations': ['SCALE'], 'chromsizes': {'chr1': 100000}}}
        return {'condition': 'C0', 'replicate': 1, 'files': files, **extra}
    (tmp_path / 'toy.yaml').write_text(yaml.safe_dump({'assembly': 'hg38', 'samples': {
        'H01': sample('H01', {'alignment_stats': str(stats), 'batch': 'b1'} if with_stats else {}),
        'H02': sample('H02', {})}}))
    return Dataset('toy', tmp_path)


def test_a_hic_matrix_carries_the_samples_declared_alignment_stats_and_batch(tmp_path):
    data = dataset(tmp_path, with_stats=True)
    with_stats, without = (data.matrix(name, 25000, Store())['facts'] for name in ('H01', 'H02'))
    assert with_stats['matrix_format']['value'] == 'juicer_hic'
    assert [f['path'] for f in with_stats['alignment_stats']['value']] == [str(tmp_path / 'inter.txt')]
    assert with_stats['batch'] == {'value': 'b1', 'source': 'declared'}
    assert 'alignment_stats' not in without and 'batch' not in without
