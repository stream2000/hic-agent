"""4b lane F, class: a summary row that drops a property its table carries. A table that has a `unit` column gives each row's
unit and one with a `not_evaluable` / `reason` / `evidence` column says why a row has no value; a summary row spec that reads such
a table must carry the property (`unit:` / `reason: <column>`) or the card prints a number without its unit or an empty number
without its cause. The check walks every `summary.rows` spec of every measure. The instances that were there when it was written
were fixed; OPEN lists any that cannot be, with the reason; the test fails on a new one and on a listed one that is gone."""
from hicagent.measure_schema import _delivered_tables, registry
from tests.helpers.library import shipped

REASON_COLUMNS = ('reason', 'evidence', 'not_evaluable')

# (measure, table) -> why the spec does not read the column. Empty: the 21 `not_evaluable` instances found when the lint was written
# were fixed in the same lane (`reason: not_evaluable`). A new one is fixed, or listed here with the reason.
OPEN = {
    # 4b TADP: the median_share row of each level carries `reason: reason`; the share_min, share_max and n_pairs rows are `beside` it and
    # print on its line, so the reason is said once, on the line (a beside row has no line of its own to say it on)
    ('tadcompare_boundary_classes', 'tadcompare/pair_type_summary.tsv'): 'the lead row of each level carries the reason; the beside rows print on its line',
}


def instances():
    """{(measure, table): [property, ...]} of the specs that read a table with a unit or reason column and do not carry it."""
    found = {}
    for name, m in sorted(registry(shipped().root).items()):
        tables = _delivered_tables(m)
        for spec in (m.get('summary') or {}).get('rows') or []:
            columns = tables.get(spec.get('table')) or set()
            missing = []
            if 'unit' in columns and 'unit' not in spec:
                missing.append('unit')
            if any(c in columns for c in REASON_COLUMNS) and 'reason' not in spec and 'count' not in spec:
                missing.append('reason')
            if missing:
                found.setdefault((name, spec['table']), set()).update(missing)
    return {key: sorted(value) for key, value in found.items()}


def test_a_summary_row_that_reads_a_table_with_a_unit_or_reason_column_carries_it_unless_listed():
    found = instances()
    new = {key: props for key, props in found.items() if key not in OPEN}
    gone = [key for key in OPEN if key not in found]
    message = []
    if new:
        message.append('summary rows that drop a property of their table (add `unit:` / `reason: <column>` to the spec, or list in OPEN '
                       'with the reason):\n' + '\n'.join(f'  {m} {t}: {p}' for (m, t), p in sorted(new.items())))
    if gone:
        message.append('listed instances that are gone: delete them from OPEN:\n' + '\n'.join(f'  {k}' for k in sorted(gone)))
    assert not message, '\n'.join(message)
