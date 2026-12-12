"""Numeric values, intervals and the direction and order rules shared by measures and comparisons."""
from hicrun.definitions import num


def is_number(x):
    try:
        float(x)
        return True
    except (TypeError, ValueError):
        return False


def g(x, digits=3):
    v = num(x)
    return str(x) if v is None else f'{v:.{digits}g}'


def size(bp):
    try:
        n = int(float(bp))
    except (TypeError, ValueError):
        return str(bp)
    return f'{n / 1e6:g} Mb' if n % 1_000_000 == 0 else f'{n / 1e3:g} kb' if n % 1000 == 0 else f'{n} bp'


def span(values):
    vals = [v for v in (num(x) for x in values) if v is not None]
    if not vals:
        return 'no value'
    lo, hi = min(vals), max(vals)
    return g(lo) if g(lo) == g(hi) else f'{g(lo)} to {g(hi)}'


def sign(x):
    v = num(x)
    return None if v is None or v == 0 else (v > 0)


ROW_INTERVALS = (('block_low', 'block_high'), ('ci_low', 'ci_high'), ('pair_min', 'pair_max'))


def _initials(column):
    words = [w for w in str(column).split('_') if w]
    return ''.join(w[0] for w in words) if len(words) > 1 else ''


FEWEST_UNITS = 3          # values a side below which a range is no evidence of spread (replicates_are_the_unit)


def intervals(row, column, named=False, *, row_fallback=True):
    """[(low, high)] this row gives for its value of `column`, block interval first: `<column>_block_low/_high`, then
    `<column>_low/_high` and `<column>_ci_low/_high`, each also with the column's initials (md_block_low for
    median_difference); else the row's own `block_low/high`, `ci_low/high` or `pair_min/max` (the range over library
    pairs), read as the interval of the row's one value (a contrast row, a compare row). A block interval comes first
    because the object bootstrap behind `<column>_low/_high` treats the objects as independent. A range over fewer
    than FEWEST_UNITS library pairs (`n_pairs`) is two values, not an interval, and is left out. `named`: [(low, high,
    what)], what = 'block interval', 'interval', 'CI' or 'library pairs'. Set row_fallback=False for
    supporting columns that cannot inherit the row's main interval."""
    what = {'_block_low': 'block interval', '_low': 'interval', '_ci_low': 'CI', 'block_low': 'block interval',
            'ci_low': 'CI', 'pair_min': 'library pairs'}
    out = []
    stems = list(dict.fromkeys(x for x in (column, _initials(column)) if x))
    for kind in ('_block', '', '_ci'):
        for stem in stems:
            lo, hi = f'{stem}{kind}_low', f'{stem}{kind}_high'
            a, b = num(row.get(lo)), num(row.get(hi))
            if a is not None and b is not None:
                out.append((a, b, what[f'{kind}_low']))
    if not out and row_fallback:
        pairs = num(row.get('n_pairs'))
        for lo, hi in ROW_INTERVALS:
            if lo == 'pair_min' and pairs is not None and pairs < FEWEST_UNITS:
                continue
            a, b = num(row.get(lo)), num(row.get(hi))
            if a is not None and b is not None:
                out.append((a, b, what[lo]))
    return out if named else [(a, b) for a, b, _ in out]


WITHIN_MAP = 'within-map: chromosomes of one map paired, not biological replicates'


def side(value, neutral):
    """+1 above the neutral value, -1 below, None for no value or one at it exactly."""
    v = num(value)
    if v is None or neutral is None or v == neutral:
        return None
    return 1 if v > neutral else -1


DIRECTION_WORDS = {1: 'higher', -1: 'lower', 0: 'unchanged'}


def direction(value, neutral=0.0):
    """+1 above the neutral value, -1 below, 0 at it exactly (no change), None where there is no value (or no neutral
    value: a level read on its own scale has no direction)."""
    v = num(value)
    return None if v is None or neutral is None else (v > neutral) - (v < neutral)


def direction_state(value, neutral=0.0):
    """(state, word) of a signed value, or of (value, (low, high)) where the row gives an interval: by the interval
    where there is one (1 'higher' above the neutral value, -1 'lower' below it, 0 'interval across <neutral>' where it
    holds it), else by the value (0 'unchanged' at the neutral value exactly); (None, 'no value') where there is none."""
    v, iv = value if isinstance(value, tuple) else (value, None)
    d = direction(v, neutral)
    if d is None:
        return None, 'no value'
    if iv:
        lo, hi = iv[:2]
        d = 1 if lo > neutral else -1 if hi < neutral else 0
        return d, DIRECTION_WORDS[d] if d else f'interval across {g(neutral)}'
    return d, DIRECTION_WORDS[d]


def with_interval(row, column, value=None):
    """(value, (low, high)) of a row's value of `column` with the first interval it gives (intervals: what the page
    prints beside it), or the bare value where it gives none: what direction_state reads."""
    got = intervals(row or {}, column)
    v = (row or {}).get(column) if value is None else value
    return (v, got[0]) if got else v


def fork_differences(a, b, neutral_a=0.0, neutral_b=0.0):
    """How two readings of one thing ({key: value, or (value, interval)} each: a contrast, a stratum, a row of a group
    table) read the keys both give a value for: ([keys whose direction state differs], (keys in the order of a, in the
    order of b) or None). The rule of a fork, the same for every reading declared one: the direction state of each
    (direction_state: by its interval where it has one, against its own neutral value) differs, so 0 or an interval
    across 0 against a change differs and two intervals across 0 do not; a key missing or without a value on either
    side is left out; the order by value is one finding for all the keys, given where some pair of them falls the
    other way round (a tie against an order is no reversal)."""
    point = lambda x: num(x[0] if isinstance(x, tuple) else x)
    both = [k for k in a if k in b and point(a[k]) is not None and point(b[k]) is not None]
    differ = [k for k in both if direction_state(a[k], neutral_a)[0] != direction_state(b[k], neutral_b)[0]] \
        if None not in (neutral_a, neutral_b) else []
    x, y = ({k: point(d[k]) for k in both} for d in (a, b))
    flips = any((x[i] - x[j]) * (y[i] - y[j]) < 0 for n, i in enumerate(both) for j in both[n + 1:])
    order = tuple(tuple(sorted(both, key=lambda k: -d[k])) for d in (x, y)) if flips else None
    return differ, order


def same_value(x, y):
    """Whether two values of a choice are one: as numbers when both are (0.2 and '0.20'), else as words."""
    a, b = num(x), num(y)
    if a is not None and b is not None:
        return abs(a - b) <= 1e-9 * max(1.0, abs(a), abs(b))
    return str(x) == str(y)
