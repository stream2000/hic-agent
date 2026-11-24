"""C-LIB-1 CustardPy product identity: a registered BEDPE product is read by its named columns; the library's own
eigendecomposition gives the same bytes for the same map. (The CustardPy eigenvector product that compartment_call
once read, backend=custardpy_product, was never used and is gone; an existing product is a data-entry matter.)"""
import cooler
import numpy as np
import pytest

from assets.operators import eigs_cis
from assets.operators._common import COORDS
from assets.operators._custardpy import bedpe_product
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


def test_a_registered_bedpe_product_is_read_by_its_named_columns(tmp_path):
    loops = tmp_path / 'loops.bedpe'
    loops.write_text('#chr1\ty1\tx1\tx2\tchr2\ty2\n# juicer_tools version 1.22.01\nchr1\t500\t0\t100\tchr1\t600\n')
    assert bedpe_product(loops).iloc[0].tolist() == ['chr1', 0, 100, 'chr1', 500, 600]
    loops.write_text('#chr1\twrong\tx1\tx2\tchr2\ty2\nchr1\t500\t0\t100\tchr1\t600\n')
    with pytest.raises(ValueError, match='named columns'):
        bedpe_product(loops)


def test_the_library_eigendecomposition_gives_the_same_bytes_for_the_same_map(tmp_path):
    # scipy eigsh drew a fresh start vector from OS entropy: E1 moved in the last bits and every track got a new object id
    gc = gc_track(tmp_path, lambda f: .5 + .1 * np.sin(np.arange(len(f))))
    params = defaults(shipped(), 'compartment_call', view='chrom', chroms=['chrToy'])
    files = [eigs_cis.run(StepContext(tmp_path / name, tmp_path, 1, {'toy': {'gc': {10000: str(gc)}}}), {'matrix': [toy_input()]}, params).files['track']
             for name in ('a', 'b')]
    assert sha256_file(files[0]) == sha256_file(files[1])
