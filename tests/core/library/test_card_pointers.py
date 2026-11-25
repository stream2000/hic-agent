"""G3: a delivered table that refines a card's numbers is named beside them, not only on the last line.

A table that is read by a block of the card's numbers (the finer layer under the number: per region, sample or seed), or sits in
the same folder as one (the other rows of the same step), or is declared `beside:` a reading (a different quantity of the same
part), gets one line `  → table: <path> (<what it holds>)` after that block. The trailing "Not shown here" line keeps the tables no
block claims. A long reply cuts rows before pointers."""
import csv
import re

import pytest

from hicagent import first_screen
from hicagent.library import module_at
from tests.helpers.library_tree import REPO

LEVELS = ['measure', 'reading', 'target', 'row_kind', 'quantity', 'region', 'branch', 'analysis', 'window_bp', 'tolerance_bp',
          'flank_bp', 'low_bp', 'high_bp', 'motif_class', 'chroms', 'depth_seed', 'stratum', 'condition', 'n', 'samples',
          'sample_values', 'value', 'statistic', 'value_low', 'value_high', 'unit', 'n_positions', 'units_ok', 'units_total',
          'evaluable_fraction', 'left_out', 'flags', 'inputs']
CONTRASTS = ['measure', 'reading', 'target', 'row_kind', 'quantity', 'region', 'condition', 'reference', 'flags']
ARROW = first_screen.POINTER


def _write(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, 'w', newline='') as stream:
        writer = csv.DictWriter(stream, columns, delimiter='\t', restval='')
        writer.writeheader()
        writer.writerows(rows)


def _levels(cards, measure, regions=('chrA', 'chrB')):
    """One levels row per condition (and region) of every row spec of the measure's summary, as the summary operator writes them."""
    rows = []
    for spec in measure['summary']['rows']:
        wants_region = any(c not in ('condition', 'sample', 'depth_seed') for c in spec.get('by') or [])
        for region in regions if wants_region else ('',):
            for condition in ('ctrl', 'treat'):
                rows.append(dict(measure=measure['measure'], reading=spec.get('reading') or 'primary', row_kind=cards._spec_kind(spec),
                                 quantity=spec.get('value') or 'n_rows', region=region, condition=condition, n=2,
                                 value=2.5 if condition == 'ctrl' else 1.5, value_low=1.0, value_high=3.0, units_ok=2, units_total=2))
    return rows


def _items(tmp_path, measure):
    """The delivered tables of the measure as a receipt lists them: every `delivers` entry, a small file each."""
    items = []
    for d in measure.get('delivers') or []:
        _write(tmp_path / 'result/toy' / d['table'], ['sample', 'value'], [dict(sample='s1', value=1)])
        items.append(dict(table=d['table'], path=f"result/toy/{d['table']}", quantity=d['quantity']))
    return items


def _card(tmp_path, name):
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    measure = dict(cards._catalog().registry()[name], readings=None, e1_used=None)
    folder = 'result/toy'
    _write(tmp_path / folder / f'{name}_summary_levels/levels.tsv', LEVELS, _levels(cards, measure))
    _write(tmp_path / folder / f'{name}_summary_contrasts/contrasts.tsv', CONTRASTS, [])
    summary = cards._summary_of(name, tmp_path, folder, {})
    made = cards.card(measure, {}, _items(tmp_path, measure), tmp_path, {}, {2}, cards._catalog(), [], depth='full depth only',
                      summary=summary)
    return cards, made


def _after(lines, block_title):
    """The lines of the numbers block whose title starts with `block_title`, up to the next block or a non-line of numbers."""
    start = next(i for i, x in enumerate(lines) if x.startswith(block_title))
    end = next((i for i in range(start + 1, len(lines)) if not lines[i].startswith(('- ', '  '))), len(lines))
    return lines[start:end]


def _tables(lines):
    pointers = [re.match(rf'\s*{re.escape(ARROW)}(\S+)', x).group(1) for x in lines if x.lstrip().startswith(ARROW)]
    covered = [x for x in lines if x.startswith('Not shown here')]
    return pointers, covered[0] if covered else ''


def test_the_own_reading_per_chromosome_table_sits_beside_the_own_row(tmp_path):
    """Q13: saddle_groupings [shared, own]: the own rows carry `→ table: saddle_own_e1/region_strength.tsv (...)`."""
    cards, made = _card(tmp_path, 'compartment_strength')
    for layer in ('brief', 'full'):
        own = _after(made[layer], 'Reading e1_grouping:own')
        [line] = [x for x in own if x.lstrip().startswith(ARROW + 'saddle_own_e1/region_strength.tsv')]
        assert 'each sample grouped by its own E1' in line and line.startswith('  ')
        # not under the primary rows, and not repeated on the trailing line
        primary = [x for x in made[layer] if x not in own]
        assert not any('saddle_own_e1/region_strength.tsv' in x for x in primary if x.startswith('Not shown here') or x.lstrip().startswith(ARROW))


def test_the_primary_per_chromosome_table_sits_beside_its_own_block(tmp_path):
    cards, made = _card(tmp_path, 'compartment_strength')
    block = _after(made['full'], 'Numbers, Compartment strength of each chromosome')
    assert any(x.lstrip().startswith(ARROW + 'saddle/region_strength.tsv (Compartment strength per chromosome)') for x in block)


def test_the_variance_table_sits_beside_the_insulation_line(tmp_path):
    """Q05: the table of the variance (and its ratio to the control's) is another quantity of the same part: beside the primary
    insulation numbers, whose rows it does not replace."""
    cards, made = _card(tmp_path, 'boundary_insulation_change')
    for layer in ('brief', 'full'):
        lines = made[layer]
        first = next(i for i, x in enumerate(lines) if x.startswith('Numbers, Median insulation depth of each sample at the control boundaries'))
        pointer = next(i for i, x in enumerate(lines) if x.lstrip().startswith(ARROW + 'boundary_pileup_table/summary.tsv'))
        assert pointer > first and not any(x.startswith('Numbers,') for x in lines[first + 1:pointer])
        assert 'variance' in lines[pointer]


def test_every_delivered_table_is_beside_a_line_or_on_the_trailing_line_once(tmp_path):
    """The class: over the core set, no delivered table of a measure with a summary is missing from its card, and none is said twice."""
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    registry = cards._catalog().registry()
    problems = []
    for name, m in sorted(registry.items()):
        rows = (m.get('summary') or {}).get('rows') if isinstance(m.get('summary'), dict) else None
        if not rows or not m.get('delivers'):
            continue
        folder = tmp_path / name
        measure = dict(m, readings=None, e1_used=None)
        try:
            _write(folder / 'result/toy' / f'{name}_summary_levels/levels.tsv', LEVELS, _levels(cards, measure))
            _write(folder / 'result/toy' / f'{name}_summary_contrasts/contrasts.tsv', CONTRASTS, [])
            summary = cards._summary_of(name, folder, 'result/toy', {})
            made = cards.card(measure, {}, _items(folder, measure), folder, {}, {2}, cards._catalog(), [], depth='full depth only',
                              summary=summary)
        except Exception as error:      # a measure whose card needs more than summary rows is not this test's business
            problems.append((name, f'card failed: {type(error).__name__}: {error}'))
            continue
        pointers, trailing = _tables(made['full'])
        delivered = [d['table'] for d in m['delivers'] if not d['table'].startswith(('plots/', 'summary/'))]
        on_trailing = {part.split(' (')[0] for part in trailing.removeprefix(cards.COVERAGE_PREFIX).split('; ')} if trailing else set()
        said = pointers + [t for t in dict.fromkeys(delivered) if t in on_trailing]
        for table in dict.fromkeys(delivered):
            if said.count(table) != 1:
                problems.append((name, f'{table} said {said.count(table)} times'))
    assert not problems, '\n'.join(f'{a}: {b}' for a, b in problems)


def test_a_measure_without_numbers_keeps_every_table_on_the_trailing_line(tmp_path):
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    measure = dict(cards._catalog().registry()['compartment_strength'], readings=None, e1_used=None)
    made = cards.card(measure, {}, _items(tmp_path, measure), tmp_path, {}, {2}, cards._catalog(), [], depth='full depth only')
    pointers, trailing = _tables(made['full'])
    assert not pointers and 'saddle_own_e1/region_strength.tsv' in trailing


def test_a_long_reply_cuts_rows_before_pointers():
    rows = [f'- ctrl chr{i}: 2.{i} | full depth 3.{i}' for i in range(40)]
    pointer = f'  {ARROW}own/region_strength.tsv (Compartment strength per chromosome, each sample grouped by its own E1)'
    card = ['== m1 Title (primary) | full depth only | summary', 'Numbers, strength (details: levels.tsv):', *rows[:20], pointer,
            'Reading own (computed beside the primary):', *rows[20:], f'  {ARROW}pileup/summary.tsv (variance)',
            first_screen.COVERAGE_PREFIX + 'a/b.tsv (x)']
    page = '\n'.join(['Run r1', *card, 'Trust:', 'ok'])
    out = first_screen.first_screen(page, 'r1', budget=900).split('\n')
    assert pointer in out and f'  {ARROW}pileup/summary.tsv (variance)' in out
    assert sum(x.startswith('- ctrl') for x in out) < len(rows)
    # the rows that stay are the first ones, in their order, and the pointers keep their places among them
    kept = [x for x in out if x.startswith('- ctrl')]
    assert kept == rows[:len(kept)]
    assert out.index(pointer) > out.index(rows[len(kept) - 1]) if len(kept) >= 20 else True


@pytest.mark.parametrize('beside', ['primary', 'e1_grouping:own', 'saddle/strength.tsv'])
def test_beside_names_a_reading_or_a_summary_table(beside):
    from hicagent.measure_schema import beside_problems
    m = {'summary': {'rows': [{'table': 'saddle/strength.tsv', 'value': 'value'},
                              {'table': 'saddle_own_e1/strength.tsv', 'value': 'value', 'reading': 'e1_grouping:own'}]},
         'delivers': [{'quantity': 'q', 'table': 'x/y.tsv', 'beside': beside}]}
    assert beside_problems('measures/m', m) == []


def test_beside_that_names_nothing_is_a_registry_problem():
    from hicagent.measure_schema import beside_problems
    m = {'summary': {'rows': [{'table': 'saddle/strength.tsv', 'value': 'value'}]},
         'delivers': [{'quantity': 'q', 'table': 'x/y.tsv', 'beside': 'nowhere'}, {'quantity': 'r', 'table': 'x/z.tsv'}]}
    [problem] = beside_problems('measures/m', m)
    assert 'delivers[0].beside' in problem


# The folders of one operator that a measure delivers (saddle, saddle_own_e1, ...) deliver the same tables of it: the Q13 own reading
# had strength.tsv and no region_strength.tsv, so the per-chromosome rows of its secondary reading were on no card line.
SIBLING_GAPS_KEPT = {
    ('compartment_contact_classes', 'saddle_bands', 'strength.tsv'): 'the per-band classes.tsv holds the same corner numbers',
    ('compartment_strength', 'saddle_own_e1', 'cells.tsv'): 'plot data of the saddle matrix, drawn for the primary reading only',
    ('compartment_strength', 'saddle_sign', 'cells.tsv'): 'plot data of the saddle matrix, drawn for the primary reading only',
}


def test_the_folders_of_one_operator_deliver_the_same_tables():
    cards = module_at(REPO / 'sets/core/tools/cards.py')
    operators = sorted({p.stem for p in (REPO / 'sets/core/operators').glob('*.py') if not p.name.startswith('_')}, key=len, reverse=True)
    gaps = set()
    for name, m in cards._catalog().registry().items():
        by = {}
        for d in m.get('delivers') or []:
            folder, _, file = d['table'].rpartition('/')
            operator = next((o for o in operators if folder == o or folder.startswith(o + '_')), None)
            if operator and not folder.startswith(('plots', 'summary')):
                by.setdefault(operator, {}).setdefault(folder, set()).add(file)
        for folders in by.values():
            every = set().union(*folders.values())
            gaps |= {(name, folder, file) for folder, files in folders.items() for file in every - files}
    assert gaps == set(SIBLING_GAPS_KEPT), sorted(gaps ^ set(SIBLING_GAPS_KEPT))
