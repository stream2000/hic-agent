"""The equal-depth values reach the full-depth rows also when a registry field (replicate) is set on some samples only:
the full-depth rows carry it on those samples, the equal-depth rows read back from values.tsv carry it empty on the
others (insulation_variance: variance_equal_depth came out empty)."""
from hicrun import api, maps


def test_field_on_some_samples_only():
    rows = [{'sample': 'a', 'condition': 'A', 'unit': 'a', 'window_bp': '250000', 'variance': '0.15'},
            {'sample': 'b', 'condition': 'B', 'unit': 'b', 'window_bp': '250000', 'variance': '0.08', 'replicate': '1'}]
    branch = [{'sample': 'a', 'condition': 'A', 'unit': 'a', 'window_bp': '250000', 'variance': '0.2', 'replicate': ''},
              {'sample': 'b', 'condition': 'B', 'unit': 'b', 'window_bp': '250000', 'variance': '0.09', 'replicate': '1'}]
    cols, unpaired = maps.merge_equal(rows, [branch], ['window_bp', 'variance'], {'a', 'b'})
    assert cols == ['variance'] and unpaired == 0
    assert rows[0]['variance' + maps.EQUAL] == 0.2 and rows[1]['variance' + maps.EQUAL] == 0.09


def test_rows_of_other_settings_do_not_match():
    rows = [{'sample': 'a', 'window_bp': '250000', 'variance': '0.15'}]
    branch = [{'sample': 'a', 'window_bp': '500000', 'variance': '0.2'}]
    assert maps.merge_equal(rows, [branch], ['variance'], {'a'}) == (['variance'], 1)
    assert rows[0]['variance' + maps.EQUAL] == ''


def test_columns_in_another_order():
    """A field set on one condition only (paired_control) sits before the settings in a row built in memory and
    after them in a row read back from values.tsv (boundary_comparison: the paired condition's
    variance_equal_depth came out empty)."""
    rows = [{'sample': 't', 'condition': 'T', 'unit': 't', 'paired_control': 'c', 'window_bp': '500000',
             'variance': '0.25'}]
    branch = [{'sample': 't', 'condition': 'T', 'unit': 't', 'window_bp': '500000', 'variance': '0.28',
               'paired_control': 'c'}]
    maps.merge_equal(rows, [branch], ['window_bp', 'variance'], {'t'})
    assert rows[0]['variance' + maps.EQUAL] == 0.28


def test_text_column_that_moves_with_depth():
    """A text summary column naming a count (loop_strength's selected_on_said: 'none of 3,520 loops' at full depth,
    '3,483' on the drawn maps) does not keep a row from its counterpart; a group measure's rows are paired on their
    samples (loop_strength: every _equal_depth column came out empty)."""
    rows = [{'sample': s, 'condition': c, 'unit': s, 'center_oe': v, 'selected_on_said': f'{s}: none of {n} loops',
             'why_empty': ''} for s, c, v, n in (('a', 'A', '3.0', '3,520'), ('b', 'B', '2.5', '3,400'))]
    branch = [{'sample': s, 'condition': c, 'unit': s, 'center_oe': v, 'selected_on_said': f'{s}: none of {n} loops',
               'why_empty': w} for s, c, v, n, w in (('b', 'B', '2.4', '3,300', 'few'), ('a', 'A', '2.9', '3,483', ''))]
    cols = ['center_oe', 'selected_on_said', 'why_empty']
    assert maps.merge_equal(rows, [branch], cols, {'a', 'b'}) == (['center_oe'], 0)
    assert [r['center_oe' + maps.EQUAL] for r in rows] == [2.9, 2.4]


def test_value_empty_at_full_depth_only():
    """A value 0/0 at full depth and numeric on the drawn maps (boundary_consensus_retention's only_A_lost_share) does
    not keep the rows apart, and gets its twin; the rows of a group measure (no sample) pair on the columns whose
    values both sides share (caller, condition_a, condition_b)."""
    def row(caller, a, b, share, lost):
        return {'sample': 'group', 'caller': caller, 'condition_a': a, 'condition_b': b, 'share': share,
                'only_A_lost_share': lost, 'blocks': f'{share};{lost}'}
    rows = [row('x', 'A', 'B', '0.2', ''), row('x', 'A', 'C', '0.3', '0.5'), row('y', 'A', 'B', '0.1', '')]
    branch = [row('y', 'A', 'B', '0.15', '0.4'), row('x', 'A', 'C', '0.35', '0.6'), row('x', 'A', 'B', '0.25', '0.1')]
    cols = ['caller', 'condition_a', 'condition_b', 'share', 'only_A_lost_share', 'blocks']
    merged, unpaired = maps.merge_equal(rows, [branch], cols, set())
    assert merged == ['share', 'only_A_lost_share'] and unpaired == 0
    assert [(r['share' + maps.EQUAL], r['only_A_lost_share' + maps.EQUAL]) for r in rows] == \
        [(0.25, 0.1), (0.35, 0.6), (0.15, 0.4)]


def test_ambiguous_rows_stay_unpaired():
    """Two rows that only a value tells apart, and a row missing from the draw, are left unpaired (never paired with
    another row's value), and the card says so."""
    rows = [{'sample': 'g', 'site_set': 's1', 'n': '5'}, {'sample': 'g', 'site_set': 's1', 'n': '7'},
            {'sample': 'g', 'site_set': 's2', 'n': '3'}]
    branch = [{'sample': 'g', 'site_set': 's1', 'n': '4'}, {'sample': 'g', 'site_set': 's1', 'n': '6'}]
    merged, unpaired = maps.merge_equal(rows, [branch], ['site_set', 'n'], set())
    assert unpaired == 3 and all(r['n' + maps.EQUAL] == '' for r in rows)
    assert maps.equal_gaps(rows, merged, unpaired) == \
        '3 of 3 rows have no counterpart in the drawn maps (their _equal_depth cells are empty); every _equal_depth ' \
        'column is empty'


def test_several_draws():
    rows = [{'sample': 'a', 'v': '1', 'said': 'x 10'}]
    draws = [[{'sample': 'a', 'v': '2', 'said': 'x 8'}], [{'sample': 'a', 'v': '4', 'said': 'x 7'}]]
    assert maps.merge_equal(rows, draws, ['v', 'said'], {'a'}) == (['v'], 0)
    assert (rows[0]['v' + maps.EQUAL], rows[0]['v' + maps.EQUAL + '_min'], rows[0]['v' + maps.EQUAL + '_max']) == \
        (3.0, 2.0, 4.0)


def test_compare_on_an_empty_column(tmp_path):
    """compare on a column empty in every row says so instead of printing a blank effect."""
    import pytest
    path = tmp_path / 'values.tsv'
    path.write_text('sample\tv\tv_equal_depth\na\t1\t\nb\t2\t\n')
    with pytest.raises(api.MeasureError, match='v_equal_depth is empty in every row.*Equal depth'):
        api._values_from(str(path), 'v_equal_depth')


def test_equal_depth_pairs_declared_numeric_keys_with_changing_annotations():
    rows = [{'sample': 'a', 'band': 100, 'score': 1, 'note': 'full'},
            {'sample': 'a', 'band': 200, 'score': 2, 'note': 'full'}]
    draw = [{'sample': 'a', 'band': 200, 'score': 20, 'note': 'drawn'},
            {'sample': 'a', 'band': 100, 'score': 10, 'note': 'drawn'}]
    merged, unpaired = maps.merge_equal(rows, [draw], ['band', 'score', 'note'], {'a'}, id_columns=['band'])
    assert unpaired == 0 and merged == ['score']
    assert {r['band']: r['score_equal_depth'] for r in rows} == {100: 10.0, 200: 20.0}
