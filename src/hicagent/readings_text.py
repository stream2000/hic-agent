"""The "Rests on" line (DESIGN-READINGS §4.3), shared by the plan page and the asset set's result cards.

It is built from `how.readings` (planner/rules.py: one row per asked measure and axis) and, on a card, from what the card
already compares (the delivered readings against the primary: `compared`). The planner records and never compares: a plan
page can say which reading a conclusion will rest on and what the companions are, not whether they agree.

An axis is printed when
- it is a school or scenario axis whose primary came from the default (nothing named or pinned it); or
- it is a school axis the question should name (`question_names`, user rule 23:1x): always, "the question did not name the
  school" when the default was used; or
- a computed companion disagrees with the primary (`compared`); or
- it is a sensitivity axis, as one clause per axis (what the check computed and what it showed).
A companion is said as `<name>: computed beside` (plan page, nothing compared yet), as the card's comparison (`same direction`,
`direction changes`, `verdict differs`), or `not computed (listed | expensive | pinned by <origin> | snaps onto the primary
at this bin)`. A companion whose declared value is not whole bins at the call's bin size is computed at the nearest whole
bins (the `snap_to_bins` rule) and says that value, not the declared one: `w500k: 480 kb at 40 kb bins (snapped to a multiple
of the bin)`.
"""
from __future__ import annotations

from .method_choices import _source_text

_BY = {'caller': 'set in this call', 'verify': 'pinned by the verify query'}


def _by(row):
    chosen = row.get('chosen_by') or 'default'
    if chosen in _BY:
        return _BY[chosen]
    if chosen.startswith('rule:'):
        return f'chosen by the rule {chosen[5:]}'
    if row.get('question_names'):
        return 'library default; the question did not name the school'
    return 'library default, no rule for this data' if row['kind'] == 'scenario' else 'library default'


def _source(source):
    """The citation of a paper or tool source; a library choice is not a citation (it is the "library default")."""
    items = source if isinstance(source, list) else [source]
    return _source_text(source) if any(isinstance(i, dict) and (i.get('paper') or i.get('tool')) for i in items) else ''


def _bp(value):
    return f'{value // 1000:g} kb' if isinstance(value, (int, float)) and value >= 1000 and not value % 1000 else f'{value:g} bp'


def _companion(tag, compare, labels):
    name = (labels or {}).get(tag['name']) or tag['name']
    cited = _source((labels or {}).get(tag['name'] + ' source') or tag.get('source'))
    head = name + (f' ({cited})' if cited else '')
    if tag.get('computed') and tag.get('snapped_to') is not None:
        # the declared value (and a label that names it) is not what was computed: the tag names the value that was
        snapped = f"{_bp(tag['snapped_to'])} at {_bp(tag['bin_size'])} bins"
        if compare:
            return (f"{tag['name']} ({snapped}, snapped to a multiple of the bin): {compare['status']}"
                    + (f" ({compare['detail']})" if compare.get('detail') else ''))
        return f"{tag['name']}: {snapped} (snapped to a multiple of the bin)"
    if tag.get('computed'):
        if compare:
            return f"{head}: {compare['status']}" + (f" ({compare['detail']})" if compare.get('detail') else '')
        return f'{head}: computed beside'
    return f"{head}: not computed ({tag.get('why_not') or 'listed'})"


def _disagrees(row, compared):
    return any((compared or {}).get((row['axis'], c['name']), {}).get('disagrees') for c in row.get('companions') or [])


def _printed(row, compared):
    return (row['kind'] == 'sensitivity' or bool(row.get('question_names')) or (row.get('chosen_by') or 'default') == 'default'
            or _disagrees(row, compared))


def _item(row, compared, labels, measures):
    names = (labels or {}).get(row['axis']) or {}
    axis = names.get('axis') or row['axis'].replace('_', ' ')
    primary = row.get('primary')
    value = names.get(primary) or primary
    if primary is None:
        head = f"{axis} = a value outside the declared readings ({row.get('value')})"
    else:
        head = f"{axis} = {value} ({row['kind']}; {_by(row)})"
    if measures:
        head += ' for ' + ', '.join(measures)
    companions = [_companion(c, (compared or {}).get((row['axis'], c['name'])), names) for c in row.get('companions') or []]
    return head + (' — ' + '; '.join(companions) if companions else '')


def _signature(row):
    return (row['axis'], row['kind'], row.get('says'), row.get('primary'), str(row.get('value')) if row.get('primary') is None else None,
            row.get('chosen_by'), bool(row.get('question_names')),
            tuple((c['name'], bool(c.get('computed')), c.get('why_not'), c.get('snapped_to')) for c in row.get('companions') or []))


def rests_on_line(rows, compared=None, labels=None, by_measure=False):
    """'Rests on: …' for the rows to say (None when none is printed). rows: `how.readings` rows (a card gives its measure's);
    compared: {(axis, companion): {status, detail?, disagrees?}} from the card's comparison; labels: {axis: {axis: text,
    <option name>: text, '<option name> source': a declared source}}; by_measure: group equal rows over measures and name them (the plan page)."""
    printed = [r for r in rows or [] if _printed(r, compared)]
    if not printed:
        return None
    groups = {}
    for row in printed:
        groups.setdefault(_signature(row), []).append(row)
    items = [_item(rs[0], compared, labels, sorted({r['measure'] for r in rs}) if by_measure else None) for rs in groups.values()]
    return 'Rests on: ' + '. '.join(items) + '.'
