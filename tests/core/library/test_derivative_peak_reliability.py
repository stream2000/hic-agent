"""Class "an extreme taken from a noisy derived curve with no reliability fact" (4b lane A, L08 and its sibling): the reliability rule
(prominence, noise, reliable) is written once, in operators/derivative_maxima.py, and every operator that reports a peak or an
extreme of the P(s) derivative uses it: decay_derivative_peak and loop_size_from_decay, which compute the same quantity from
different inputs. The static check fails on a new operator that writes a derivative peak without it. Synthetic data only."""
import ast
import re

import numpy as np
import pandas as pd

from tests.helpers.library import SET, operator_module

decay = operator_module('decay_derivative_peak')
loops = operator_module('loop_size_from_decay')


def mids(n=50):
    return list(1e4 * 10 ** (np.arange(n) / 10))


def local(mids, slopes):
    """Combined local slope rows as loop_size_from_decay reads them: one per log bin, centred on its mid."""
    edges = np.sqrt(np.asarray(mids[:-1]) * np.asarray(mids[1:]))
    lo = np.concatenate([[mids[0] ** 2 / edges[0]], edges])
    return pd.DataFrame(dict(low_bp=lo, high_bp=np.asarray(mids) ** 2 / lo, slope=slopes))


def bump(n, centre, width, height):
    return height * np.exp(-0.5 * ((np.arange(n) - centre) / width) ** 2)


def planted(n=50):
    rng = np.random.default_rng(3)
    return -1.2 + bump(n, 30, 2.5, 0.5) + np.where(np.arange(n) % 2, 0.004, -0.004) * rng.random(n)


def test_loop_size_from_decay_gives_every_maximum_its_prominence_noise_and_reliable_and_selects_what_peak_reports():
    x, slope = mids(), planted()
    frame = local(x, slope)
    lo, hi = x[0], x[-1]
    found = loops.maxima_of(frame, lo, hi, 3.0)
    reported, _, _, why = loops.peak(frame, lo, hi)
    assert why == ''
    big = found.loc[found.prominence.idxmax()]
    assert bool(big.reliable) and bool(big.selected) and big.reliable_rank == 1
    assert np.isclose(big.peak_bp, reported)                       # the selected maximum is the reported peak, unmoved
    assert found.selected.sum() == 1 and not found.loc[~found.reliable].selected.any()
    assert (found.noise == found.noise.iloc[0]).all() and found.noise.iloc[0] > 0
    assert np.allclose(found.prominence_over_noise, found.prominence / found.noise)


def test_a_peak_at_an_end_of_the_range_selects_nothing_and_the_columns_beside_it_say_not_reliable():
    x = mids(31)
    frame = local(x, [-0.5 - 0.05 * i for i in range(len(x))])
    bp, *_ = loops.peak(frame, x[0], x[-1])
    found = loops.maxima_of(frame, x[0], x[-1], 3.0)
    assert np.isnan(bp) and not found.selected.any()
    beside = loops.reliability_of_selected(found)
    assert beside['reliable'] is False and np.isnan(beside['prominence'])


def test_the_two_operators_apply_the_same_rule_to_the_same_curve():
    x, slope = mids(), planted()
    one = decay.local_maxima(pd.DataFrame({'distance_bp': x, 'slope': slope}), x[0], x[-1], 3.0)
    other = loops.maxima_of(local(x, slope), x[0], x[-1], 3.0)
    for column in ('observed_bp', 'prominence', 'noise', 'prominence_over_noise', 'reliable', 'reliable_rank', 'selected'):
        pd.testing.assert_series_equal(one[column].reset_index(drop=True), other[column].reset_index(drop=True), check_exact=False,
                                       check_names=False, rtol=1e-6)


def test_every_operator_that_writes_a_peak_of_a_derivative_uses_the_shared_reliability_rule():
    """A peak or extreme read off a derivative is named `peak_slope` in the tables the library writes. An operator that writes that
    column imports derivative_maxima, which writes `reliable` with prominence and noise."""
    operators = SET / 'operators'
    writers = [p for p in sorted(operators.glob('*.py')) if p.stem != 'derivative_maxima' and re.search(r'\bpeak_slope\b', p.read_text())]
    assert {p.stem for p in writers} >= {'decay_derivative_peak', 'loop_size_from_decay'}        # the rule below finds what it should
    helper = (operators / 'derivative_maxima.py').read_text()
    assert "'reliable'" in helper and 'MAXIMA_COLUMNS' in helper and 'prominence' in helper    # what importing it gives
    missing = [path.name for path in writers
               if not any(isinstance(n, ast.ImportFrom) and n.module == 'derivative_maxima' for n in ast.walk(ast.parse(path.read_text())))]
    assert not missing, f'operators that write a derivative peak without the shared reliability columns: {missing}'


def test_a_curve_with_too_few_points_for_a_peak_writes_the_min_n_columns_and_the_reason_in_words():
    """The min-n class (lane H): fewer points than a peak needs gives the normal row with no value and n, min_n, not_evaluable;
    the same words from both operators."""
    x = mids(31)
    for n in (0, 2):
        frame = local(x, np.linspace(-1.5, -1.0, 31)).iloc[:n]
        bp, _, seen, why = loops.peak(frame, x[0], x[-1])
        assert np.isnan(bp) and seen == n
        want = f"3 log bins needed for a peak of the P(s) derivative, {'none' if n == 0 else n} given"
        assert why == want
        assert decay.local_maximum(pd.DataFrame({'distance_bp': x[:n], 'slope': np.zeros(n)}), x[0], x[-1])[3] == want
    short = operator_module('derivative_maxima').too_few_points(2)
    assert short == {'n': 2, 'min_n': 3, 'not_evaluable': '3 log bins needed for a peak of the P(s) derivative, 2 given'}
    assert operator_module('derivative_maxima').too_few_points(3) is None
    # one helper, not a copy: derivative_maxima imports short_of from _common (lane H's), it does not define its own
    source = ast.parse((SET / 'operators' / 'derivative_maxima.py').read_text())
    assert not [n for n in source.body if isinstance(n, ast.FunctionDef) and n.name == 'short_of']
    assert any(isinstance(n, ast.ImportFrom) and n.module == '_common' and 'short_of' in [a.name for a in n.names] for n in source.body)
    assert operator_module('_common').MIN_N_COLUMNS == ('n', 'min_n', 'not_evaluable')


def test_the_two_derivative_peak_operators_declare_min_n_and_write_its_columns():
    import yaml
    for name in ('decay_derivative_peak', 'loop_size_from_decay'):
        spec = yaml.safe_load((SET / 'operators' / f'{name}.yaml').read_text())['operators'][name]
        assert 'bins' in spec['min_n'], name
        source = (SET / 'operators' / f'{name}.py').read_text()
        assert 'min_n=' in source and 'n=n' in source, name
