"""The delivery's readable summaries (README table lines, the run README's headline lines, the cards) read a delivered
table from disk and keep only what they print: their memory does not grow with the table. A 25 kb whole-chromosome
map delivered tables of 35-39 M rows; read whole as lists of dicts they took more than the run's 48 GB (Q13 r1)."""
import tracemalloc

from hicagent.api import header_only
from hicagent.delivery_summary import card, headline_lines, table_lines

DECLARED = dict(columns=['value'], rows={'branch': 'main', 'window_bp': 'first'}, note='other windows below', spread=None)
RECEIPT = {'expanded': [{'operator': 'maps', 'spec': {'outputs': {'pixels': {'headline': {
    'columns': ['value'], 'rows': {'branch': 'main', 'window_bp': 'first'}, 'note': 'other windows below'}}}}}]}


def write_table(path, n):
    """n rows: main and depth rows in turn, window_bp blank on the first two rows, then 200000 and 500000 in turn by
    pairs. Main rows: the main branch with window_bp blank or 200000 (the first value the column takes)."""
    with path.open('w') as out:
        out.write('branch\twindow_bp\tsample\tcondition\tvalue\n')
        for i in range(n):
            window = '' if i < 2 else ('200000' if (i // 2) % 2 else '500000')
            out.write(f"{'main' if i % 2 == 0 else 'depth'}\t{window}\ts{i % 3}\tc{i % 2}\t{i * 0.5}\n")
    main = sum(1 for i in range(n) if i % 2 == 0 and (i < 2 or (i // 2) % 2))
    return main


def peak(call):
    tracemalloc.start()
    try:
        out = call()
        return out, tracemalloc.get_traced_memory()[1]
    finally:
        tracemalloc.stop()


def test_a_long_table_is_summarized_in_memory_that_does_not_grow_with_its_rows(tmp_path):
    path = tmp_path / 'pixels.tsv'
    n = 60_000
    main = write_table(path, n)
    limit = 4 * 2 ** 20   # the same table read whole as dicts takes tens of MB

    lines, used = peak(lambda: table_lines(path, DECLARED))
    assert used < limit
    assert lines[0] == (f'### pixels.tsv: {n} rows; main rows branch=main, window_bp=200000 (other windows below); '
                        f'main columns value. {main} main rows')
    assert lines[1] == 'Columns: branch, window_bp, sample, condition, value'
    assert len(lines) == 2   # more main rows than are listed by condition: the shape only

    item, used = peak(lambda: card(path, 'result/run/maps/pixels.tsv', {}, DECLARED))
    assert used < limit
    assert item['text'].startswith(f'{n} rows; main rows branch=main, window_bp=200000')
    assert 'not shown inline' in item['text']

    heads, used = peak(lambda: headline_lines(RECEIPT, tmp_path, {'pixels.tsv': {'operator': 'maps'}}))
    assert used < limit
    first, depth = heads
    assert first.startswith('pixels.tsv (branch=main, window_bp=200000): value: 0; 1; 3; 5; 7;')
    assert first.endswith(f'; the other {main - 20} rows are in this file')
    # the table has depth rows: a second line on that branch (its first window is the same 200000)
    assert depth.startswith('pixels.tsv (branch=depth, window_bp=200000): value: 0.5; 1.5; 3.5; 5.5;')

    flag, used = peak(lambda: header_only(path))
    assert used < limit and flag is False


def test_a_short_table_lists_its_main_rows_by_condition_and_a_header_only_table_is_empty(tmp_path):
    path = tmp_path / 'short.tsv'
    write_table(path, 8)
    lines = table_lines(path, DECLARED)
    assert lines[0].endswith('. 3 main rows')
    assert lines[2:] == ['Same in every main row: branch=main',
                         'Main rows by condition (4 significant digits): window_bp | sample | value',
                         'condition=c0', ' | s0 | 0', '200000 | s2 | 1', '200000 | s0 | 3']

    item = card(path, 'result/run/maps/short.tsv', {}, DECLARED)
    assert item['text'].startswith('8 rows; main rows branch=main, window_bp=200000 (other windows below); '
                                   'main columns value. 3 main rows')
    assert item['text'].splitlines()[-3:] == ['main |  | s0 | c0 | 0.0', 'main | 200000 | s2 | c0 | 1.0',
                                              'main | 200000 | s0 | c0 | 3.0']

    empty = tmp_path / 'empty.tsv'
    empty.write_text('branch\tvalue\n')
    assert header_only(empty) is True
    empty.write_text('branch\tvalue')
    assert header_only(empty) is True
    assert header_only(path) is False
