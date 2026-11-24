"""The transition fractions share their random sampling universe and name their coordinate systems."""
import pandas as pd

from tests.helpers.library import REPO, context, defaults, operator_module, shipped, table_input


def parquet_input(tmp_path, name, frame, kind, **facts):
    path = tmp_path / f'{name}.parquet'
    frame.to_parquet(path)
    return table_input(path, kind, **facts)


def test_observed_transition_matching_uses_the_same_eligible_bins_and_counts_as_the_draws(tmp_path):
    matcher, random = map(operator_module, ('match_boundaries', 'random_positions'))
    match = defaults(shipped(), 'match_boundaries', match_tolerance_bins=0)
    draw = defaults(shipped(), 'random_positions', window=20, n_draws=5)
    grid = pd.DataFrame(dict(chrom='chr1', start=range(0, 100, 10), end=range(10, 110, 10)))
    track = grid.assign(log2_insulation_score_20=0., n_valid_pixels_20=5, is_bad_bin=False)
    tracks = [parquet_input(tmp_path, name, frame, 'insulation_track',
                            reference={'assembly': 'synth1', 'chroms': [['chr1', 100]]}, sample=name)
              for name, frame in [('A', track), ('B', track.assign(is_bad_bin=track.start.eq(40)))]]
    boundaries = parquet_input(tmp_path, 'observed', grid.iloc[[3, 4, 5]], 'boundary_set',
                               sample='A', condition='test')
    transitions = parquet_input(tmp_path, 'transitions', grid.iloc[[3, 4]], 'boundary_set', sample='A')
    draws = random.run(context(tmp_path, 'draws', references={'synth1': {'chromsizes_lengths': {'chr1': 100}}}), {'intervals': [boundaries], 'track': tracks}, draw)
    candidates = table_input(draws.files['universe'], 'boundary_set')
    random_positions = table_input(draws.files['positions'], 'boundary_set', **draws.facts['positions'])
    base = {'reference': [transitions], 'support': []}
    observed = matcher.run(context(tmp_path, 'observed_match'),
                           dict(base, query=[boundaries], query_universe=[candidates]), match)
    null = matcher.run(context(tmp_path, 'random_match'), dict(base, query=[random_positions]), match)
    summary = pd.read_parquet(observed.files['summary']).iloc[0]
    assert (summary.n_query, summary.n_query_matched, summary.frac_query_matched) == (2, 1, .5)
    assert pd.read_parquet(null.files['summary']).n_query.tolist() == [2] * 5
    assert pd.read_parquet(observed.files['matches']).query("side == 'query'").start.tolist() == [30, 50]


def _near_counts(tmp_path, near_width, **choice):
    tag = f"{near_width}{'bp' if choice else 'bins'}"
    """The near table of control boundaries on 25 kb bins against one transition at 500 kb whose interval is `near_width`
    wide (the compartment bin), the sample keeping every control boundary."""
    matcher = operator_module('match_boundaries')
    starts = [350000, 400000, 425000, 500000, 575000, 600000, 700000]
    boundaries = pd.DataFrame(dict(chrom='chr1', start=starts, end=[s + 25000 for s in starts]))
    transition = pd.DataFrame(dict(chrom='chr1', start=[500000], end=[500000 + near_width]))
    inputs = {'reference': [parquet_input(tmp_path, f'control{tag}', boundaries, 'boundary_set', sample='C', condition='Control')],
              'query': [parquet_input(tmp_path, f'treated{tag}', boundaries, 'boundary_set', sample='T', condition='Treated')],
              'near': [parquet_input(tmp_path, f'transition{tag}', transition, 'boundary_set', sample='T')],
              'support': [], 'subset': []}
    params = defaults(shipped(), 'match_boundaries', match_tolerance_bins=0, **choice)
    return pd.read_parquet(matcher.run(context(tmp_path, f'near{tag}'), inputs, params).files['near']).iloc[0]


def test_near_distance_in_bp_does_not_follow_the_width_of_the_near_set(tmp_path):
    """The source pads every compartment edge by 100 kb whatever the compartment resolution (07_Boundary_annotation/
    compare_boundary_Eigen.sh, res=100000): the same 100 kb near distance counts the same boundaries on 25 kb and 100 kb
    transition bins, and the table says the distance it used."""
    narrow, wide = (_near_counts(tmp_path, width, near_tolerance_bp=100000) for width in (25000, 100000))
    assert narrow.n_near == wide.n_near == 5                      # 400 kb .. 600 kb, ends included
    assert narrow.near_tolerance_bp == wide.near_tolerance_bp == 100000
    # without a bp distance the near distance is a number of the near set's own bins, as before
    assert [int(_near_counts(tmp_path, width).near_tolerance_bp) for width in (25000, 100000)] == [25000, 100000]


def test_transition_fragment_reads_its_near_distance_in_bp_from_one_parameter():
    import yaml
    fragment = yaml.safe_load((REPO / 'sets/core/fragments/boundary-transition-relation/fragment.yaml').read_text())
    assert 'transition_tolerance_bins' not in fragment['parameters']
    assert fragment['parameters']['transition_tolerance_bp']['default'] == 100000
    steps = {s['id']: s['params'] for s in fragment['steps'] if s['operator'] == 'match_boundaries'}
    for step in ('retained_near', 'random_retained_near', 'new_near', 'random_new_near'):
        assert steps[step]['tolerance_bp'] == '$transition_tolerance_bp' and 'match_tolerance_bins' not in steps[step]
    assert steps['retention']['near_tolerance_bp'] == '$transition_tolerance_bp' and 'near_tolerance_bins' not in steps['retention']
