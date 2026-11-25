"""Class "a card headline is a reading the source marks as secondary" (4b lane PS; Q05: the card's second-diagonal headline was the
derivative peak, a reading the paper treats as a remark, while the paper's own reading, a local peak of P(s) itself, sat below it).

A measure says which reading is its primary one in the way the library already has: the untagged rows of its summary are the primary
(`readings:` default option), a row tagged `reading: <axis>:<option>` is a companion printed beside it. Library-wide checks that fail
on a new instance:

1. the HEADLINE row of every measure (the first summary row: it opens the card's index line) is a primary row, never a tagged
   companion;
2. a row whose label starts with `Remark` is a companion: it carries a `reading:` tag of a non-default option, so the card prints it
   under its own reading block and never as the headline;
3. a measure that has such remark rows names its primary reading in the label of its headline row ("primary reading");
4. a summary row that reads a table its own `delivers:` entry calls `(secondary)`, `remark` or `companion` while it is untagged and
   not `beside` is a possible headline taken from a secondary reading: listed in STATED with the reason (the instances found by this
   lane that it did not fix), and the check fails on any other.

Static checks on the shipped asset set, and the same checks on synthetic specs that must fail."""
import re

import yaml

from tests.helpers.library import SET

SECONDARY_WORDS = re.compile(r'\(secondary\)|remark|companion', re.I)
# Instances of check 4 found in 4b PS and NOT fixed here (boundary family, not this lane's measures): the delivered table is named
# `(secondary)` as a secondary OUTPUT of the measure, and its numbers are the control-boundary readings the measure's own text describes;
# whether any of them is a headline the source calls secondary is open for the 4b lead.
STATED = {
    ('boundary_insulation_change', 0): 'insulation at the control boundaries: the measure\'s only summary row; named secondary as an output',
    ('boundary_retention', 1): 'control-boundary retention: named secondary as an output; row 0 is the primary',
    ('reference_boundaries', 0): 'the control boundaries themselves: every row of this measure is read from a table named secondary',
    ('reference_boundaries', 1): 'same table as row 0',
    ('reference_boundaries', 2): 'same table as row 0',
}


def problems(name, spec):
    out = []
    rows = (spec.get('summary') or {}).get('rows') or []
    options = {f"{axis}:{o.get('name')}": o for axis, a in (spec.get('readings') or {}).items() for o in a.get('options') or []}
    delivered = {d.get('table'): d.get('quantity', '') for d in spec.get('delivers') or []}
    remarks = [i for i, r in enumerate(rows) if str(r.get('label', '')).startswith('Remark')]
    if rows and rows[0].get('reading'):
        out.append(f'{name}: the headline row (rows[0]) is the tagged companion {rows[0]["reading"]!r}, not a primary reading')
    for i in remarks:
        tag = rows[i].get('reading')
        if tag not in options or options[tag].get('default') is True:
            out.append(f'{name}: rows[{i}] is labelled Remark but is not tagged with a non-default reading ({tag!r})')
    if remarks and 'primary' not in str(rows[0].get('label', '')).lower():
        out.append(f'{name}: has Remark rows, so its headline row must say in its label that it is the primary reading')
    for i, r in enumerate(rows):
        if (name, i) in STATED or r.get('reading') or r.get('beside'):
            continue
        if SECONDARY_WORDS.search(delivered.get(r.get('table'), '')):
            out.append(f'{name}: rows[{i}] reads {r.get("table")}, which delivers "{delivered[r["table"]]}", as an untagged headline row: '
                       'tag it as a companion reading or list it in STATED with the reason')
    return out


def shipped():
    return {path.stem: yaml.safe_load(path.read_text()) for path in sorted((SET / 'measures').glob('*.yaml'))}


def test_no_shipped_measure_has_a_headline_taken_from_a_secondary_reading():
    found = shipped()
    bad = [p for name, spec in found.items() for p in problems(name, spec)]
    assert not bad, bad
    assert 'decay_curve' in found and any('Remark' in str(r.get('label', '')) for r in found['decay_curve']['summary']['rows'])   # the check reads what it should
    assert {k[0] for k in STATED} <= set(found)                                                  # no stale entry
    for (name, i), _ in STATED.items():
        assert SECONDARY_WORDS.search({d['table']: d.get('quantity', '') for d in found[name]['delivers']}.get(found[name]['summary']['rows'][i]['table'], ''))


def test_decay_curve_headline_is_the_ps_peak_and_the_derivative_is_a_remark():
    spec = shipped()['decay_curve']
    rows = spec['summary']['rows']
    assert rows[0]['table'].endswith('ps_peaks.tsv') and rows[0]['value'] == 'peak_bp' and 'primary reading' in rows[0]['label']
    assert not rows[0].get('reading') and rows[0]['where'] == {'counts': 'balanced'}              # the default counts, never moved to raw
    derivative = [r for r in rows if r['table'].endswith(('/peaks.tsv', '/maxima.tsv'))]
    assert derivative and all(r['reading'] == 'second_diagonal:derivative_remark' and r['label'].startswith('Remark') for r in derivative)
    raw = [r for r in rows if (r.get('where') or {}).get('counts') == 'raw']
    assert raw and all(r['reading'] == 'ps_counts:raw' for r in raw)
    axes = spec['readings']
    assert [o['name'] for o in axes['second_diagonal']['options'] if o.get('default')] == ['ps_peak']
    assert [o['name'] for o in axes['ps_counts']['options'] if o.get('default')] == ['balanced']


# ---- the checks fail on a new instance -----------------------------------------------------------------------------------------------

AXES = {'a': {'options': [{'name': 'main', 'default': True}, {'name': 'side'}]}}


def test_a_tagged_headline_fails():
    spec = {'readings': AXES, 'summary': {'rows': [{'table': 't', 'value': 'v', 'reading': 'a:side', 'label': 'x'}]}}
    assert problems('m', spec)


def test_a_remark_row_that_is_not_a_companion_fails_and_one_that_is_passes():
    head = {'table': 't', 'value': 'v', 'label': 'Primary reading: x'}
    remark = {'table': 't2', 'value': 'v', 'label': 'Remark: y'}
    assert problems('m', {'readings': AXES, 'summary': {'rows': [head, remark]}})                                  # untagged remark
    assert problems('m', {'readings': AXES, 'summary': {'rows': [head, {**remark, 'reading': 'a:main'}]}})        # tagged with the default
    assert not problems('m', {'readings': AXES, 'summary': {'rows': [head, {**remark, 'reading': 'a:side'}]}})
    assert problems('m', {'readings': AXES, 'summary': {'rows': [{**head, 'label': 'x'}, {**remark, 'reading': 'a:side'}]}})   # headline does not say primary


def test_an_untagged_headline_from_a_table_delivered_as_secondary_fails():
    spec = {'delivers': [{'table': 't', 'quantity': 'The thing (secondary)'}], 'summary': {'rows': [{'table': 't', 'value': 'v', 'label': 'x'}]}}
    assert problems('m', spec)
    assert not problems('m', {**spec, 'summary': {'rows': [{'table': 't', 'value': 'v', 'label': 'x', 'beside': True}]}})
