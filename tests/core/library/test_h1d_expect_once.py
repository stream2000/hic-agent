"""h1d_expect_once.py: the matrix mean computed once is the same computation as h1d 0.2.10's makeExpect (no image needed)."""
import importlib.util
import inspect
import re

import numpy as np
import pytest

from tests.helpers.library import SET

# h1d 0.2.10, h1d/calculateMetrics.py lines 313-340 (CompartmentPC1.makeExpect), as it is in the image (sha256 f5758d9e...)
H1D_0_2_10_MAKE_EXPECT = '''
    def makeExpect(self,df,smooth):
        num = df.shape[0]
        avg=[]
        for i in range(num):  #间隔为i，格数为num-i
            dig=[]
            for j in range(num):
                if (j+i) < num: dig.append(df[j,j+i])
            avg.append(np.mean(dig))

        if smooth == True:
            for i in range(num):
                if avg[i] < df.mean(): #25000res 为10， 50000应该是10*（50000/25000)^2
                    for flank in range(num):
                        biggerBin = avg[i-flank:i+flank+1]
                        if np.sum(biggerBin)>=df.mean():
                            avg[i] = np.mean(biggerBin)
                            break

        expected = np.zeros((num, num))
        for i in range(num):
            for j in range(num):
                if np.isnan(df[i,j]):
                    expected[i,j] = np.NaN
                else:
                    distance = abs(i-j)
                    expected[i,j] = avg[distance]

        return(expected)
'''


@pytest.fixture(scope='module')
def patched():
    path = SET / 'operators/h1d_expect_once.py'
    spec = importlib.util.spec_from_file_location('h1d_expect_once', path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def original():
    scope = {'np': np, 'numpy': np}
    exec('class Original:\n' + H1D_0_2_10_MAKE_EXPECT.replace('np.NaN', 'np.nan'), scope)   # numpy 2 has no np.NaN; the same value
    return scope['Original']().makeExpect


def statements(text):
    """The code lines of a function, whitespace, comments and blank lines left out; np.NaN is np.nan; return(x) is return x."""
    lines = (re.sub(r'#.*$', '', line) for line in text.splitlines())
    lines = [re.sub(r'\s+', '', line).replace('np.NaN', 'np.nan') for line in lines]
    return [re.sub(r'^return\((.*)\)$', r'return\1', line) for line in lines if line]


def test_the_only_change_is_where_the_matrix_mean_is_taken(patched):
    old = statements(H1D_0_2_10_MAKE_EXPECT)
    new = statements(inspect.getsource(patched.makeExpect))
    assert new.count('mean=df.mean()') == 1 and sum('df.mean()' in line for line in old) == 2
    hoisted = [line for line in new if line != 'mean=df.mean()']
    assert len(new) == len(old) + 1
    # old with its two df.mean() tests read as `mean` is the new body without the hoisted line
    assert [line.replace('df.mean()', 'mean') for line in old] == hoisted


@pytest.mark.parametrize('seed,n,density', [(0, 40, 0.3), (1, 61, 0.05), (2, 120, 0.01), (3, 33, 1.0), (4, 80, 0.0)])
def test_the_expected_matrix_is_byte_identical(patched, seed, n, density):
    rng = np.random.default_rng(seed)
    df = rng.poisson(20, size=(n, n)).astype(float) * (rng.random((n, n)) < density)
    df = np.triu(df) + np.triu(df, 1).T                           # a symmetric contact map, many empty far diagonals
    df[3, :] = df[:, 3] = 0                                       # an empty bin
    with_nan = df.copy()
    with_nan[5, 7] = with_nan[7, 5] = np.nan
    for matrix in (df, with_nan):
        for smooth in (True, False):
            before = original()(matrix, smooth)
            after = patched.makeExpect(None, matrix, smooth)
            assert before.dtype == after.dtype and before.shape == after.shape
            assert before.tobytes() == after.tobytes()


def test_the_smoothing_loop_runs_the_widening_branch_in_these_inputs(patched):
    # a sparse map has far diagonals below the matrix mean, so the flank loop widens them (what the patch must keep)
    rng = np.random.default_rng(7)
    df = rng.poisson(2, size=(50, 50)).astype(float)
    df = np.triu(df) + np.triu(df, 1).T
    df[:, 25:] = 0
    df[25:, :] = 0
    expected = patched.makeExpect(None, df, True)
    plain = patched.makeExpect(None, df, False)
    assert not np.array_equal(expected, plain)
