"""C-EXEC-5: empty and missing data. An empty feature table gives empty outputs with their columns, a plot of nothing is
unavailable (not an exception that fails the run), and a missing value is never printed as 0, dropped, or read as a value.
Synthetic tables, one per input slot; the shipped operators and card specs."""
import importlib
import importlib.util
import re
import sys
import types
from pathlib import Path

import numpy as np
import pandas as pd
import pytest
import yaml

from hicagent.schema import StepContext, StepInput


from tests.helpers.library import SET  # the library tree: core + lab + the test set
COORDS = ['chrom', 'start', 'end']
DERIVATION = {'universe': ['a', 'b'], 'window': 500000, 'support_fraction': 0.5}


def operator(name):
    """An operator module of the shipped set (a namespace package, so its relative imports work)."""
    package = 'engine_tests_operators'
    if package not in sys.modules:
        module = types.ModuleType(package)
        module.__path__ = [str(SET / 'operators')]
        sys.modules[package] = module
    return importlib.import_module(f'{package}.{name}')


def load_module(path, name):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


cards = load_module(SET / 'tools' / 'cards.py', 'cards_missing_not_zero')


def table(tmp_path, name, frame, kind, facts=None):
    path = tmp_path / 'in' / f'{name}.parquet'
    path.parent.mkdir(parents=True, exist_ok=True)
    frame.to_parquet(path, index=False)
    return StepInput(name, kind, path, None, facts or {})


def context(tmp_path):
    return StepContext(tmp_path / 'staging', tmp_path / 'tmp', 1, {}, 'empty-inputs')


def columns(path):
    frame = pd.read_parquet(path)
    return list(frame.columns), len(frame)


def test_an_empty_feature_table_gives_empty_outputs_with_their_columns_not_an_exception(tmp_path):
    # no random positions: one row of the observed values, the random side unknown (not 0)
    observed = pd.DataFrame({'condition': ['A'], 'sample': ['a1'], 'retained': [0.5], 'n': [10]})
    empty_random = pd.DataFrame(columns=['condition', 'sample', 'retained', 'n', 'draw'])
    params = {'keys': ['condition', 'sample'], 'metrics': ['retained'], 'n_column': 'n', 'against': '', 'result_key': ''}
    facts = {'positions_derivation': DERIVATION}
    out = operator('chance_baseline').run(context(tmp_path), {
        'observed': [table(tmp_path, 'o', observed, 'metric_table')],
        'random': [table(tmp_path, 'r', empty_random, 'metric_table', facts)]}, params)
    rows = pd.read_parquet(out.files['baseline'])
    assert len(rows) == 1 and rows.n_draws.iloc[0] == 0 and rows.random_mean.isna().all()
    out = operator('chance_baseline').run(context(tmp_path / 'b'), {
        'observed': [table(tmp_path, 'o0', observed.iloc[:0], 'metric_table')],
        'random': [table(tmp_path, 'r0', empty_random, 'metric_table', facts)]}, params)
    names, n = columns(out.files['baseline'])
    assert n == 0 and {'random_mean', 'p_above_random'} <= set(names)
    # no positions at all
    out = operator('compare_positions').run(context(tmp_path / 'c'), {
        'reference': [table(tmp_path, 'ref', pd.DataFrame(columns=COORDS + ['draw']), 'boundary_set')],
        'values': [table(tmp_path, 'v', pd.DataFrame(columns=COORDS + ['sample', 'condition', 'is', 'evaluable']), 'boundary_values')]},
        {'reference_condition': 'A', 'noise_quantile': 0.95, 'window': 500000, 'depth_seed': None, 'result_key': ''})
    for name in ('positions', 'summary'):
        names, n = columns(out.files[name])
        assert n == 0 and {'condition', 'draw'} <= set(names)
    # no drawn positions
    reference = pd.DataFrame({c: pd.Series(dtype='int64' if c != 'chrom' else 'object') for c in COORDS + ['draw']})
    calls = pd.DataFrame({'chrom': ['c1'], 'start': [0], 'end': [10], 'evaluable': [True]})
    out = operator('set_retention').run(context(tmp_path / 'd'), {
        'reference': [table(tmp_path, 'ref2', reference, 'boundary_set', {'derivation': DERIVATION})],
        'calls': [table(tmp_path, f'call{i}', calls, 'boundary_set', {'sample': s, 'condition': 'A'}) for i, s in enumerate(['a1', 'a2'])],
        'support': []}, {'match_tolerance_bins': 1, 'tolerance_sweep_bins': [], 'reference_condition': 'A', 'window': 500000,
                         'depth_seed': None, 'result_key': ''})
    names, n = columns(out.files['features'])
    assert n == 0 and {'reference_sample', 'draw'} <= set(names)
    # no flagged positions and no candidate bins
    flags = pd.DataFrame(columns=COORDS + ['right_condition', 'right_definition', 'flank_bp', 'has_relation'])
    groups = pd.DataFrame(columns=COORDS + ['condition', 'sample', 'evaluable', 'retained_any'])
    out = operator('group_rates').run(context(tmp_path / 'e'), {
        'flags': [table(tmp_path, 'f', flags, 'interval_flags')], 'groups': [table(tmp_path, 'g', groups, 'retention_table')],
        'universe': [table(tmp_path, 'u', flags, 'interval_flags')]}, {'status': 'retained_any', 'n_draws': 10, 'seed': 0})
    for name in ('rates', 'difference'):
        names, n = columns(out.files[name])
        assert n == 0 and 'reading' in names


TABLE = {'x': 'sample_b', 'y': 'frac_weakened', 'hue': 'sample_a', 'facet': ['branch', 'pair'], 'kind': 'bar',
         'filter': {}, 'title': 'per-loop change', 'name': 'per_loop', 'formats': ['png']}
PAIRS = {'value': 'scc', 'direction': 'similarity', 'within': 'both', 'directional': False,
         'orientation': 'reference_to_condition', 'reference_condition': 'A', 'filter': {}, 'result_key': 'scc',
         'title': '', 'value_label': '', 'name': 'pairs', 'formats': ['png']}


@pytest.mark.parametrize('name, slots, params', [
    ('plot_table', {'tables': ['sample_a', 'sample_b', 'branch', 'pair', 'frac_weakened']}, TABLE),
    ('plot_pairs', {'pairs': ['sample_a', 'sample_b', 'condition_a', 'condition_b', 'scc']}, PAIRS),
    ('plot_boundary_classes', {'pairs': ['sample_a', 'sample_b', 'pair'],
                               'positions': ['feature_id', 'sample_a', 'sample_b', 'delta']}, {'name': 'classes'}),
])
def test_a_plot_of_an_empty_table_is_unavailable_with_the_reason_not_a_failure_of_the_run(tmp_path, name, slots, params):
    inputs = {slot: [table(tmp_path, slot, pd.DataFrame(columns=cols), 'metric_table')] for slot, cols in slots.items()}
    with pytest.raises(Exception) as raised:
        operator(name).run(context(tmp_path), inputs, params)
    assert getattr(raised.value, 'data_unavailable', False), raised.value     # the engine leaves the step, the run goes on


def test_an_apa_plot_of_zero_loops_is_unavailable_and_still_draws_the_samples_that_have_loops(tmp_path):
    def cells(sample, valid):
        return pd.DataFrame([dict(branch='main', sample=sample, offset_x=x, offset_y=y, value_sum=float(valid), n_valid=valid,
                                  value_mean=1.5 if valid else float('nan')) for x in range(-2, 3) for y in range(-2, 3)])
    params = {'center_window': 3, 'name': 'apa', 'formats': ['png']}
    with pytest.raises(Exception) as raised:
        operator('plot_apa').run(context(tmp_path), {'cells': [table(tmp_path, 'a', cells('A1', 0), 'pileup_cells')]}, params)
    assert getattr(raised.value, 'data_unavailable', False)
    out = operator('plot_apa').run(context(tmp_path / 'b'), {'cells': [table(tmp_path, 'a', cells('A1', 0), 'pileup_cells'),
                                                                       table(tmp_path, 'b', cells('B1', 4), 'pileup_cells')]}, params)
    assert out.stats['panels_without_loops'] == ['main A1'] and out.stats['n_panels'] == 2


# ---- a missing value is never printed as 0 --------------------------------------------------------------------------

def specs():
    """(measure, card_value spec) of every registered measure."""
    for path in sorted((SET / 'measures').glob('*.yaml')):
        m = yaml.safe_load(path.read_text())
        cv = m.get('card_value') or []
        for spec in cv if isinstance(cv, list) else [cv]:
            yield m['measure'], spec


def numbers(text):
    return [int(x) for x in re.findall(r'(?<![\w.–-])(\d+)(?![\w.–])', text)]


def test_every_count_line_adds_up_and_a_quantity_fed_only_missing_values_is_never_0():
    counted = [(n, s) for n, s in specs() if isinstance(s['value'], dict) and 'counts' in s['value']]
    assert counted
    for measure, spec in counted:      # parts add up to the total, with classes the card does not name
        counts = spec['value']['counts']
        if isinstance(counts, str):
            named = list(spec['value'].get('names') or {})
            rows = [{counts: v} for v in named + ['no_noise_bound', 'mystery', '', named[0] if named else 'x']]
            said = cards._said(spec, rows, [])
            parts, total = said.split(' (total ')
            assert sum(int(p.rsplit(' ', 1)[1]) for p in parts.split(', ')) == int(total.rstrip(')')) == len(rows), (measure, said)
    for measure, spec in specs():      # only missing values: cannot be estimated, no 0 anywhere
        value = spec['value']
        if isinstance(value, str):
            column = value
        elif 'share' in value:
            column = value['share']
        elif isinstance(value.get('counts'), dict):
            column = None
        else:
            continue      # a count of rows or of classes counts rows, it has no cell to miss
        rows = []
        for sample in ('S1', 'S2'):
            row = {'sample': sample, 'condition': 'C', 'depth_seed': '', 'not_evaluable': 'no noise bound'}
            if column:
                row[column] = 'NaN'
            else:
                row.update({c: 'NaN' for c in [*value['counts'], value['total']]})
            rows.append(row)
        for brief in (False, True):
            said = cards._said(spec, rows, [], brief=brief)
            assert 'cannot be estimated' in said and 0 not in numbers(said), (measure, said)


def pairs(rows):
    return pd.DataFrame(rows, columns=['sample_a', 'condition_a', 'sample_b', 'condition_b', 'difference', 'not_evaluable'])


def test_pairs_without_a_value_are_counted_and_said_and_a_sample_without_loops_counts_0_but_has_no_length():
    contrast_rows = operator('pair_contrast').contrast
    nan = np.nan
    every = pairs([('C1', 'C', 'C2', 'C', nan, 'C1: no value'), ('T1', 'T', 'T2', 'T', nan, ''),
                   ('C1', 'C', 'T1', 'T', nan, ''), ('C2', 'C', 'T2', 'T', nan, '')])
    row = contrast_rows(every, 'difference', 'C', 'distance', False)[0]
    assert row['verdict'] == 'not_evaluable' and row['n_missing'] == 4 and 'C1: no value' in row['missing']
    assert 0 not in numbers(cards._tier({k: str(v) for k, v in row.items()}))
    some = pairs([('C1', 'C', 'C2', 'C', 0.1, ''), ('T1', 'T', 'T2', 'T', 0.1, ''), ('C1', 'C', 'T1', 'T', 1.0, ''),
                  ('C2', 'C', 'T2', 'T', nan, 'T2: cannot be estimated: 0 loops')])
    row = contrast_rows(some, 'difference', 'C', 'distance', False)[0]
    assert row['verdict'] == 'beyond_replicate_variation' and row['n_missing'] == 1 and row['n_across'] == 1
    # a sample whose loop calling found no loop: 0 loops, infinitely different from a sample with loops, its strength unknown
    difference = operator('sample_pair_difference').DIFFERENCES['abs_log2_ratio']
    assert difference(0.0, 0.0) == 0.0 and difference(0.0, 10.0) == np.inf and difference(8.0, 2.0) == 2.0
    zero = pairs([('C1', 'C', 'C2', 'C', 0.2, ''), ('T1', 'T', 'T2', 'T', 0.0, ''), ('C1', 'C', 'T1', 'T', np.inf, ''),
                  ('C1', 'C', 'T2', 'T', np.inf, ''), ('C2', 'C', 'T1', 'T', np.inf, ''), ('C2', 'C', 'T2', 'T', np.inf, '')])
    row = contrast_rows(zero, 'difference', 'C', 'distance', False)[0]
    assert row['verdict'] == 'beyond_replicate_variation' and row['n_missing'] == 0
    counts = [{'sample': 'T1', 'condition': 'T', 'metric': 'loop_count', 'value': '12', 'not_evaluable': ''},
              {'sample': 'T2', 'condition': 'T', 'metric': 'loop_count', 'value': '0', 'not_evaluable': ''}]
    assert cards._said(next(s for n, s in specs() if n == 'loop_count_per_sample'), counts, ['condition']) == 'T1 12, T2 0; condition mean 6'
    strengths = [{'sample': 'T1', 'condition': 'T', 'value': '1.8', 'not_evaluable': ''},
               {'sample': 'T2', 'condition': 'T', 'value': 'NaN', 'not_evaluable': 'cannot be estimated: 0 loops'}]
    length = next(s for n, s in specs() if n == 'loop_strength')
    assert cards._said(length, strengths, ['condition']) == 'T1 1.8, T2 cannot be estimated (0 loops)'
    assert ' 0 ' not in cards._said(length, strengths, ['condition'], brief=True)


def test_classes_of_pairs_without_a_noise_bound_are_unestimable_not_zeros():
    consistent = operator('pair_classes').consistent        # one control replicate: no bound, every position no_noise_bound
    positions = pd.DataFrame([dict(feature_id=f'f{i}', region_id='chr1', sample_a='C1', sample_b=f'T{j}', condition_b='T',
                                   **{'class': 'no_noise_bound'}) for i in range(3) for j in (1, 2)])
    row = consistent(positions).iloc[0]
    assert row.n_evaluable == 3 and np.isnan(row.n_weakened_every_pair) and np.isnan(row.n_other)
    spec = next(s for n, s in specs() if n == 'loop_per_loop_change' and isinstance(s['value'], dict))
    said = cards._said(spec, [{k: ('' if pd.isna(v) else str(v)) for k, v in row.items()}], [])
    assert 'cannot be estimated' in said and 0 not in numbers(said), said
