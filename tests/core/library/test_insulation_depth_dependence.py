"""insulation_differential count at full depth against equal depth (the card line "the call set depends on depth"): a noisier
(drawn-down) set of tracks calls fewer positions at the same q; the counts match an independent per-bin paired t-test and
Benjamini-Hochberg by hand, and the card says so only when every equal-depth count is below one third of the full-depth count and
the draws exist."""
import numpy as np
import pandas as pd
import yaml
from scipy import stats

from hicagent.library import module_at
from tests.core.library import test_insulation_differential as base
from tests.core.library.test_card_reason_unit_left_out import LEVELS, write
from tests.helpers.library_tree import REPO

N = base.N_BINS
RNG = np.random.default_rng(7)
SIGNAL = np.array([2.0, 2.0, 2.0, 0.0, 0.0, 0.0, 0.0, 0.0])      # bins 0-2 truly change by +2 in the treated
FIXED = RNG.normal(size=(7, N))                                  # one noise pattern, so the two depths differ only in its size


def tracks(sd):
    """7 donor pairs: the control scores are the base 5 plus noise; the treated are the control plus the signal plus noise."""
    samples = {}
    for k in range(7):
        ctl = 5 + sd * FIXED[k]
        samples[f'A{k}'] = ('Ctl', list(ctl))
        samples[f'B{k}'] = ('Trt', list(ctl + SIGNAL + sd * np.roll(FIXED[k], 3)))
    return samples


def hand_count(samples, q=0.05):
    """Per-bin paired t-test of every bin and the Benjamini-Hochberg count at q, by hand (not through the operator)."""
    p = []
    for i in range(N):
        treated = [samples[f'B{k}'][1][i] for k in range(7)]
        control = [samples[f'A{k}'][1][i] for k in range(7)]
        p.append(stats.ttest_rel(treated, control).pvalue)
    order = sorted(range(N), key=lambda i: p[i])
    passed = [rank for rank, i in enumerate(order, 1) if p[i] * N / rank <= q]
    return max(passed) if passed else 0


def operator_count(tmp_path, samples):
    tmp_path.mkdir(parents=True, exist_ok=True)
    pairs = {f'B{k}': [f'A{k}'] for k in range(7)}
    _, summary = base.run(tmp_path, samples, pairs=pairs, pair_by='registry')
    return int(summary.n_significant.iloc[0]), summary.test.iloc[0]


def test_a_noisier_track_set_calls_fewer_positions_and_the_counts_are_the_hand_values(tmp_path):
    full, drawn = tracks(0.05), tracks(2.5)
    (nf, test_f), (nd, test_d) = operator_count(tmp_path / 'f', full), operator_count(tmp_path / 'd', drawn)
    assert test_f == test_d == 'paired_t'
    assert nf == hand_count(full) == 3          # the three planted positions
    assert nd == hand_count(drawn) and nd < nf  # the noise alone removes calls; the effect is the same


# ---- the card line ----

KIND = 'table=insulation_differential/summary.tsv'


def card_text(tmp_path, rows, rule=True):
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    folder = 'result/toy'
    write(tmp_path / folder / 'insulation_differential_summary_levels/levels.tsv', rows)
    summary = cards._summary_of('insulation_differential', tmp_path, folder, {})
    spec = {'table': 'insulation_differential/summary.tsv', 'value': 'n_significant', 'by': ['window_bp', 'condition'], 'label': 'Positions changed'}
    if rule:
        spec['depth_dependence'] = {'below': 1 / 3, 'basis': 'library choice'}
    measure = dict(cards._catalog().registry()['insulation_differential'], readings=None, e1_used=None, unit='', sample_unit='',
                   summary={'rows': [spec]})
    made = cards.card(measure, {}, [], tmp_path, {}, {3}, cards._catalog(), [], depth='full depth + same depth', summary=summary)
    return '\n'.join(made['full'])


def counts(full, draws):
    rows = [dict(measure='insulation_differential', reading='primary', row_kind=KIND, quantity='n_significant', branch='main',
                 window_bp=200000, condition='TNF', n=0, value=full)]
    rows += [dict(measure='insulation_differential', reading='primary', row_kind=KIND, quantity='n_significant', branch='depth',
                  depth_seed=seed, window_bp=200000, condition='TNF', n=0, value=v) for seed, v in enumerate(draws)]
    return rows


def test_the_card_says_the_call_set_depends_on_depth_when_every_draw_is_below_a_third(tmp_path):
    text = card_text(tmp_path, counts(2530, [120, 31, 47]))
    assert 'the call set depends on depth: 2530 at full depth, 31–120 at equal depth (3 seeds)' in text
    assert 'below 0.333 of the full-depth count' in text


def test_the_card_stays_quiet_when_one_draw_holds_up_when_there_are_no_draws_and_when_the_measure_has_no_rule(tmp_path):
    assert 'the call set depends on depth:' not in card_text(tmp_path / 'a', counts(300, [120, 31, 110]))        # 110 > 100 = a third of 300
    assert 'the call set depends on depth:' not in card_text(tmp_path / 'b', counts(2530, []))                  # no draws: nothing said
    assert 'the call set depends on depth:' not in card_text(tmp_path / 'c', counts(2530, [12, 31]), rule=False)  # a measure that asks for none
    assert 'the call set depends on depth:' not in card_text(tmp_path / 'd', counts(0, [0, 0]))                 # no full-depth positions


def test_the_boundary_is_exactly_a_third(tmp_path):
    assert 'the call set depends on depth:' in card_text(tmp_path / 'a', counts(300, [99, 100 - 1]))             # largest 99 < 100
    assert 'the call set depends on depth:' not in card_text(tmp_path / 'b', counts(300, [100, 50]))             # largest 100 is not below 100


def test_the_measure_carries_the_rule_with_a_basis_and_the_schema_checks_it():
    from hicagent.measure_schema import SUMMARY_ROW_FIELDS, row_spec_problems
    m = yaml.safe_load((REPO / 'sets/core/measures/insulation_differential.yaml').read_text())
    rows = [r for r in m['summary']['rows'] if r.get('depth_dependence')]
    assert len(rows) == 1 and rows[0]['value'] == 'n_significant'
    dd = rows[0]['depth_dependence']
    assert abs(dd['below'] - 1 / 3) < 1e-9 and dd['basis'].startswith('library choice')
    tables = {rows[0]['table']: {'n_significant', 'window_bp', 'condition', 'not_evaluable'}}
    problems = lambda spec: [p for p in row_spec_problems('t', spec, tables, fields=SUMMARY_ROW_FIELDS) if 'depth_dependence' in p]
    assert not problems(rows[0])
    assert problems(dict(rows[0], depth_dependence={'below': 1.5, 'basis': 'x'}))
    assert problems(dict(rows[0], depth_dependence={'below': 0.3}))
