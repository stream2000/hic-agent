"""Class "a selected or headline value ignores the reliability flag computed beside it" (4b lane DECAY; Q05 c / L08: the 15-minute peak
sat at prominence/noise 2.5 and the 60-minute headline was a 0.45 Mb bump at ratio 0.2, while the reliable 6.28 Mb maximum had
selected=False). Three library-wide checks that fail on a new instance:

1. every operator that builds a maxima table (derivative_maxima.maxima_table) states how its `selected` row is chosen (`select=`):
   through the reliability (`reliable`, `reliable_only`), by a caller option whose default is reliable (`peak_selection`), or the
   highest maximum, listed in STATED_HIGHEST with the reason;
2. every measure that delivers a selected-peak table with a reliability column has summary rows for every state of that peak
   (reliable, not_reliable, no_peak), so an unreliable headline is never dropped from the card and never shown unflagged;
3. every measure that delivers a maxima table (one row per maximum, a `selected` and a `reliable` column) reads it through the
   reliability or says so in the row's label.

Static checks on the shipped asset set, and the same checks on synthetic specs that must fail."""
import ast

import yaml

from tests.helpers.library import SET

STATES = {'reliable', 'not_reliable', 'no_peak'}
# Operators that select the highest maximum on purpose, and why. Each is an instance of the class that is NOT fixed here.
STATED_HIGHEST = {
    'loop_size_from_decay': 'the loop-size reading reports the highest value inside a caller-fixed peak_range (Gassler 2017); peaks.tsv '
                            'carries reliable beside it, and no card row reads it. Selecting through the reliability would move the '
                            'secondary pairs of loop_length_change: open for the 4b lead.',
}


def call_problems(name, source, spec):
    """Problems of the `maxima_table(...)` calls in an operator's source: `select` stated, and a defensible value."""
    out = []
    for node in ast.walk(ast.parse(source)):
        if not (isinstance(node, ast.Call) and getattr(node.func, 'id', None) == 'maxima_table'):
            continue
        select = next((k.value for k in node.keywords if k.arg == 'select'), None)
        if select is None:
            out.append(f'{name}: maxima_table is called without select=: say whether the selected maximum goes through the reliability')
        elif isinstance(select, ast.Constant) and select.value == 'highest':
            if name not in STATED_HIGHEST:
                out.append(f'{name}: selects the highest maximum whatever its reliability; use select="reliable" or list it in STATED_HIGHEST with the reason')
        elif isinstance(select, ast.Constant):
            if select.value not in ('reliable', 'reliable_only'):
                out.append(f'{name}: select={select.value!r} is not a known rule')
        else:                                                                        # a name: the caller's option
            option = (spec.get('params') or {}).get('peak_selection')
            if not option or option.get('default') != 'reliable':
                out.append(f'{name}: select comes from a variable, so the operator needs a peak_selection param whose default is reliable')
    return out


def states_of(spec_row):
    where = spec_row.get('where') or {}
    return {where['selected_reliability']} if 'selected_reliability' in where else STATES


def measure_problems(name, spec):
    out = []
    summary = (spec.get('summary') or {}).get('rows') or []
    for delivered in spec.get('delivers') or []:
        columns, table = delivered.get('columns') or [], delivered.get('table')
        reads = [r for r in summary if r.get('table') == table]
        if 'reliable' not in columns:
            continue
        if 'selected_reliability' in columns:
            covered = set().union(*[states_of(r) for r in reads]) if reads else set()
            if STATES - covered:
                out.append(f'{name}: {table} has a selected peak with a reliability, and no summary row for {sorted(STATES - covered)}: '
                           'an unreliable or missing peak would not reach the card')
        elif 'selected' in columns and reads:
            for row in reads:
                if 'reliable' not in (row.get('where') or {}) and 'reliab' not in str(row.get('label', '')):
                    out.append(f'{name}: {table} lists maxima with a reliable column and a summary row reads it without the reliability '
                               f'(where reliable) or a label that says so: {row.get("label")!r}')
    return out


def test_the_shipped_operators_say_how_their_selected_maximum_goes_through_the_reliability():
    found, problems = [], []
    for path in sorted((SET / 'operators').glob('*.py')):
        source = path.read_text()
        if 'maxima_table(' not in source or path.stem == 'derivative_maxima':
            continue
        found.append(path.stem)
        yml = path.with_suffix('.yaml')
        spec = (yaml.safe_load(yml.read_text())['operators'].get(path.stem) or {}) if yml.exists() else {}
        problems += call_problems(path.stem, source, spec)
    assert {'decay_derivative_peak', 'loop_size_from_decay', 'ps_peak'} <= set(found)          # the check finds what it should
    assert not problems, problems
    assert set(STATED_HIGHEST) <= set(found)                                                 # no stale entry


def test_the_shipped_measures_show_every_state_of_a_selected_peak_and_read_maxima_through_the_reliability():
    checked, problems = [], []
    for path in sorted((SET / 'measures').glob('*.yaml')):
        spec = yaml.safe_load(path.read_text())
        if any('reliable' in (d.get('columns') or []) for d in spec.get('delivers') or []):
            checked.append(path.stem)
        problems += measure_problems(path.stem, spec)
    assert 'decay_curve' in checked
    assert not problems, problems


def test_decay_curve_rows_for_the_selected_peak_flag_the_unreliable_one_in_words():
    spec = yaml.safe_load((SET / 'measures/decay_curve.yaml').read_text())
    rows = {(r['table'], tuple((r.get('where') or {}).items())): r for r in spec['summary']['rows'] if r['value'] == 'peak_bp'}
    bad = rows[('contact_decay_balanced/peaks.tsv', (('selected_reliability', 'not_reliable'),))]
    good = rows[('contact_decay_balanced/peaks.tsv', (('selected_reliability', 'reliable'),))]
    assert 'NOT RELIABLE' in bad['label'] and 'NOT RELIABLE' not in good['label'] and bad['value'] == good['value'] == 'peak_bp'
    assert not bad.get('beside') and not good.get('beside')                                     # both are headline rows, not footnotes


# ---- the checks fail on a new instance --------------------------------------------------------------------------------------------

OPERATOR = 'from .derivative_maxima import maxima_table\ndef f(y, place):\n    return maxima_table(y, y, place{select})\n'


def test_a_new_operator_that_builds_maxima_without_stating_the_selection_fails():
    assert call_problems('new_peak', OPERATOR.format(select=''), {})
    assert call_problems('new_peak', OPERATOR.format(select=", select='highest'"), {})        # highest, not listed
    assert not call_problems('new_peak', OPERATOR.format(select=", select='reliable'"), {})
    assert not call_problems('new_peak', OPERATOR.format(select=", select='reliable_only'"), {})
    assert call_problems('new_peak', OPERATOR.format(select=', select=how'), {})              # an option the operator does not declare
    assert call_problems('new_peak', OPERATOR.format(select=', select=how'), {'params': {'peak_selection': {'default': 'highest'}}})
    assert not call_problems('new_peak', OPERATOR.format(select=', select=how'), {'params': {'peak_selection': {'default': 'reliable'}}})
    assert not call_problems('loop_size_from_decay', OPERATOR.format(select=", select='highest'"), {})      # a stated instance


def spec_with(rows, columns):
    return {'delivers': [{'table': 't/peaks.tsv', 'columns': columns}], 'summary': {'rows': rows}}


def test_a_new_measure_whose_selected_peak_row_hides_its_reliability_fails():
    columns = ['sample', 'peak_bp', 'reliable', 'selected_reliability']
    plain = [{'table': 't/peaks.tsv', 'value': 'peak_bp', 'by': ['condition']}]
    assert not measure_problems('m', spec_with(plain, columns))                                   # no `where`: every state is read
    only_reliable = [{'table': 't/peaks.tsv', 'where': {'selected_reliability': 'reliable'}, 'value': 'peak_bp'}]
    assert measure_problems('m', spec_with(only_reliable, columns))
    assert measure_problems('m', spec_with([], columns))                                          # delivered, and not on the card at all
    every = [{'table': 't/peaks.tsv', 'where': {'selected_reliability': s}, 'value': 'peak_bp'} for s in sorted(STATES)]
    assert not measure_problems('m', spec_with(every, columns))


def test_a_new_measure_that_lists_maxima_without_reading_their_reliability_fails():
    columns = ['sample', 'peak_bp', 'reliable', 'selected']
    bare = [{'table': 't/peaks.tsv', 'value': 'peak_bp', 'label': 'Every local maximum at'}]
    assert measure_problems('m', spec_with(bare, columns))
    assert not measure_problems('m', spec_with([{**bare[0], 'where': {'reliable': 'True'}}], columns))
    assert not measure_problems('m', spec_with([{**bare[0], 'label': 'Every local maximum, with its reliability, at'}], columns))
    assert not measure_problems('m', spec_with(bare, ['sample', 'peak_bp', 'selected']))          # a `selected` with no reliability column is another class
