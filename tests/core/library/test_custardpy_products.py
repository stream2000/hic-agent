"""C-LIB-1 CustardPy product identity: a registered product is read by column name, checked against its sha256 and
kept byte for byte; the library's own eigendecomposition gives the same bytes for the same map."""
import cooler
import numpy as np
import pandas as pd
import pytest

from assets.operators import eigs_cis
from assets.operators._common import COORDS, read_table
from assets.operators._custardpy import bedpe_product, eigen_product
from hicagent.schema import StepContext, StepInput, sha256_file
from tests.helpers.library import ROOT, defaults, shipped

MAP = ROOT / 'tests/fixtures/lc-loop-pileup-diff/control.cool'


def toy_input():
    return StepInput('test', 'matrix', MAP, None, {'sample': 'test', 'reference': {'assembly': 'toy'}})


def gc_track(tmp_path, values):
    frame = cooler.Cooler(str(MAP)).bins()[:][COORDS].astype({'chrom': str})
    frame['GC'] = values(frame)
    path = tmp_path / 'gc.tsv'
    frame.to_csv(path, sep='\t', index=False)
    return path


def test_registered_products_are_read_by_name_checked_by_hash_and_kept_as_given(tmp_path):
    lib = shipped()
    source = tmp_path / 'eigs.cis.vecs.tsv.gz'
    # the fifth column is VC: a positional read would take it for E1
    pd.DataFrame({'chrom': ['chr1'], 'start': [0], 'end': [100000], 'KR': [7.], 'VC': [11.], 'weight': [13.], 'E1': [-.4]}).to_csv(source, sep='\t', index=False)
    product = {'path': str(source), 'sha256': sha256_file(source)}
    frame, provenance = eigen_product(product, 1)
    assert frame.E1.tolist() == [-.4] and provenance['producer_image_sha256'] is None
    with pytest.raises(ValueError, match='registered sha256'):
        eigen_product(dict(product, sha256='0' * 64), 1)
    with pytest.raises(FileNotFoundError):
        eigen_product(dict(product, path=str(tmp_path / 'missing.tsv')), 1)
    pd.DataFrame({'chrom': ['chr1'], 'start': [0], 'end': [100000], 'VC': [11.]}).to_csv(source, sep='\t', index=False)
    with pytest.raises(ValueError, match='named columns'):
        eigen_product(dict(product, sha256=sha256_file(source)), 1)
    loops = tmp_path / 'loops.bedpe'
    loops.write_text('#chr1\ty1\tx1\tx2\tchr2\ty2\n# juicer_tools version 1.22.01\nchr1\t500\t0\t100\tchr1\t600\n')
    assert bedpe_product(loops).iloc[0].tolist() == ['chr1', 0, 100, 'chr1', 500, 600]
    loops.write_text('#chr1\twrong\tx1\tx2\tchr2\ty2\nchr1\t500\t0\t100\tchr1\t600\n')
    with pytest.raises(ValueError, match='named columns'):
        bedpe_product(loops)
    # the compartment_call backend that takes a product returns it unchanged, and refuses a view it cannot honour
    track = cooler.Cooler(str(MAP)).bins()[:][COORDS].astype({'chrom': str})
    track['E1'] = np.sin(np.arange(len(track)))
    track['E2'] = -track.E1
    track['E3'] = .0
    eigs = tmp_path / 'eigs2.cis.vecs.tsv.gz'
    track.to_csv(eigs, sep='\t', index=False)
    gc = gc_track(tmp_path, lambda f: .5 + .1 * track.E1)
    ctx = StepContext(tmp_path / 'out', tmp_path, 1, {'toy': {'gc': {10000: str(gc)}}})
    params = defaults(lib, 'compartment_call', backend='custardpy_product', view='chrom', chroms=['chrToy'],
                      custardpy_product={'path': str(eigs), 'sha256': sha256_file(eigs)})
    result = eigs_cis.run(ctx, {'matrix': [toy_input()]}, params)
    pd.testing.assert_frame_equal(read_table(result.files['track'])[0], track, check_dtype=False)
    assert result.facts['track']['random_seed'] is None
    with pytest.raises(ValueError, match='requires view=chrom'):
        eigs_cis.run(ctx, {'matrix': [toy_input()]}, dict(params, view='arms'))


def test_the_library_eigendecomposition_gives_the_same_bytes_for_the_same_map(tmp_path):
    # scipy eigsh drew a fresh start vector from OS entropy: E1 moved in the last bits and every track got a new object id
    gc = gc_track(tmp_path, lambda f: .5 + .1 * np.sin(np.arange(len(f))))
    params = defaults(shipped(), 'compartment_call', view='chrom', chroms=['chrToy'])
    files = [eigs_cis.run(StepContext(tmp_path / name, tmp_path, 1, {'toy': {'gc': {10000: str(gc)}}}), {'matrix': [toy_input()]}, params).files['track']
             for name in ('a', 'b')]
    assert sha256_file(files[0]) == sha256_file(files[1])
