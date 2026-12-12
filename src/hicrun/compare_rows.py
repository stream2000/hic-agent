"""Select the primary comparison rows and describe their tests, reference ranges, strata and design."""
import json

from hicrun.definitions import num
from hicrun.reading_text import interval_text
from hicrun.result_values import g


def primary_rows(rows):
    """The primary row for each row key and contrast, or the first row where no row is primary."""
    out = {}
    for r in rows:
        c = (r.get('row_key'), r.get('contrast', ''))
        is_primary = str(r.get('primary', '')).lower() == 'true'
        if c not in out or (is_primary and str(out[c].get('primary', '')).lower() != 'true'):
            out[c] = r
    return list(out.values())


P_COLUMNS = ('p', 'p_less', 'p_greater', 'q_bh', 'p_parametric')     # read only from a primary row


def compared_row(comparison, condition):
    """The row a query reads for one condition of a comparison (a CompareResult; None or a message when it was not
    made): its primary row; with none (no test estimates the effect: one unit a side, or strata that separate the
    conditions) its first row for the effect, its p values left out, so a p and what is read from it (tested, a
    direction) come from a primary row only. {} when the condition was not compared."""
    if comparison is None or isinstance(comparison, str) or getattr(comparison, 'by_key', None):
        return {}
    rows = [r for r in comparison.rows if r.get('contrast', '').startswith(condition + ' vs')]
    primary = [r for r in rows if str(r.get('primary', '')).lower() == 'true']
    if primary:
        return primary[0]
    return {k: v for k, v in rows[0].items() if k not in P_COLUMNS} if rows else {}


def result_rows(rows):
    """The row the Result line reads for each contrast: its primary row; where no row is primary and the first row has
    no effect (the all-strata rank-sum with n <= 2 a side, 5 vs 0 over two batches), its within-stratum row
    when there is one (each stratum's effect and how many share the sign). The test, beside and across rows of a
    comparison's page all read it."""
    key = lambda r: (r.get('row_key'), r.get('contrast', ''))
    within = {key(r): r for r in rows if r.get('design') == 'within_stratum' and num(r.get('effect')) is not None}
    return [within.get(key(r), r) if str(r.get('primary', '')).lower() != 'true'
            and num(r.get('effect')) is None else r for r in primary_rows(rows)]


def stratum_effects(comparison, condition):
    """Components of the reported estimate. A paired mean has its own components. The rank-sum
    rows carry Hodges-Lehmann shifts with their own intervals. Return {} with fewer than two strata."""
    if comparison is None or isinstance(comparison, str):
        return {}
    main = compared_row(comparison, condition)
    if main.get('stratum_effects'):
        effects = json.loads(main['stratum_effects'])
        return dict(sorted(effects.items())) if len(effects) >= 2 else {}
    out = {}
    for r in comparison.rows:
        if (r.get('contrast', '').startswith(condition + ' vs') and r.get('design') in ('stratum', 'stratum_effect')
                and str(r.get('scope', '')).startswith('stratum ') and num(r.get('effect')) is not None):
            out.setdefault(r['scope'][len('stratum '):], num(r['effect']))
    return out if len(out) >= 2 else {}


def stratum_effects_text(effects, mean, field, digits=3):
    """'by batch RS1 -0.234, RS2 +0.736; same sign in 1 of 2': each stratum's effect and how many share the sign of
    the pooled effect `mean`; '' without effects."""
    if not effects:
        return ''
    same = sum(1 for v in effects.values() if mean and v and (v > 0) == (mean > 0))
    return (f'by {field or "stratum"} ' + ', '.join(f'{s} {v:+.{digits}g}' for s, v in effects.items())
            + (f'; same sign in {same} of {len(effects)}' if mean else ''))


def order_texts(order, digits=3):
    """(trend, steps, largest) of a comparison's ordered conditions (CompareResult.order): the trend test over the
    registry order with its p and floors, each step's effect (over all units, then inside each stratum; the strata
    missing one of its two levels named), and which step is the largest (in how many strata; equal ones tied);
    ('', '', '') without an order."""
    if not order:
        return '', '', ''
    t = order.get('trend') or {}
    f = lambda x: f'{x:+.{digits}g}' if num(x) is not None else 'none'
    if num(t.get('p')) is not None:
        trend = (f'tau {f(t.get("effect"))}, two-sided p {g(t["p"])} (minimum {g(t.get("p_floor"))}), one-sided rise p '
                 f'{g(t.get("p_greater"))} / fall p {g(t.get("p_less"))} (minimum {g(t.get("p_floor_one_sided"))}); '
                 f'{t.get("test")}')
    else:
        trend = f'{t.get("test") or "no test"}' + (f' ({t["note"]})' if t.get('note') else '')
    steps = order.get('steps') or []
    field = order.get('strata_field')
    text = ', '.join(f'{x["step"]} {f(x.get("effect"))}' + (f' (no {field} {", ".join(x["strata_missing"])} with both)'
                                                          if x.get('strata_missing') else '') for x in steps)
    strata = list(dict.fromkeys(s for x in steps for s in (x.get('by_stratum') or {})))
    if strata:
        text += f'; by {field}: ' + '; '.join(
            f'{s} ' + ', '.join(f((x.get('by_stratum') or {}).get(s)) for x in steps) for s in strata)
    big = order.get('largest') or {}
    largest = ''
    if big.get('step'):
        largest = (f'largest steps {big["step"]} (tied)' if big.get('tied') else f'largest step {big["step"]}') + (
            f' in {big["strata"]} of {big["of"]} ({field})' if big.get('of') and big.get('strata') else '')
    return trend, text, largest


def _permutation_mode(r):
    """How the null distribution was computed, including rows written with only the method name."""
    exact = str(r.get('exact', '')).lower()
    method = r.get('method') or ''
    if exact in ('true', 'false'):
        return 'exact' if exact == 'true' else 'Monte Carlo'
    if method.endswith('_mc'):
        return 'Monte Carlo'
    if method.endswith('_exact') or method.endswith('(exact)'):
        return 'exact'
    return ''


def compare_p_text(r):
    """Directional tails and the two-sided test, with their reported floors and a parametric note when supplied."""
    parts = []
    if num(r.get('p')) is not None:
        mode = _permutation_mode(r)
        floor_label = {'exact': 'minimum p', 'Monte Carlo': 'sampling floor'}.get(mode, 'p floor')
        two = f'two-sided p {g(r["p"])}'
        if num(r.get('p_floor')) is not None:
            two += f' ({floor_label} {g(r["p_floor"])})'
        if mode:
            parts.append(f'{mode} permutation')
        parts.append(two)
        tails = [f'{direction} {g(r[key])}' for key, direction in
                 (('p_less', 'condition < reference'), ('p_greater', 'condition > reference'))
                 if num(r.get(key)) is not None]
        if tails:
            one = 'one-sided p ' + ', '.join(tails)
            if num(r.get('p_floor_one_sided')) is not None:
                one += f' ({floor_label} {g(r["p_floor_one_sided"])})'
            parts.append(one)
        if num(r.get('q_bh')) is not None:
            parts.append(f'q {g(r["q_bh"])}')
    else:
        parts.append('no p' + (f' ({r["note"]})' if r.get('note') else ''))
    if num(r.get('p_parametric')) is not None:
        test = r.get('parametric_test')
        parts.append(f'(parametric p {g(r["p_parametric"])}' + (f', {test})' if test else ')'))
    return ', '.join(parts)


def compare_effect_text(r):
    effect = f'effect {g(r.get("effect", ""))}'
    interval = interval_text(r, 'effect')
    return f'{effect} ({interval})' if interval else effect


def test_row_text(r):
    """One comparison row with the test, unit counts, effect and p-values."""
    test = r.get('test') or 'no test'
    if _permutation_mode(r) and test.startswith('exact '):
        test = test[len('exact '):]
    head = f'{r.get("contrast", "")}: {test}'
    n = f'n {r.get("n_reference", "")}/{r.get("n_condition", "")}' + (f' {r["p_counts"]}' if r.get('p_counts') else '')
    parts = [n, compare_effect_text(r), compare_p_text(r)]
    if r.get('paired_in_unpaired') and str(r.get('method', '')).startswith(('rank_sum_samples', 'van_elteren')):
        parts[1] += (' (weighted Hodges-Lehmann shifts)' if r.get('design') == 'strata' else ' (Hodges-Lehmann shift)')
    if r.get('stratum_weights') and r.get('stratum_effects'):
        effects = json.loads(r['stratum_effects'])
        weights = json.loads(r['stratum_weights'])
        scale = 'log2 ' if r.get('effect_kind') == 'log2_ratio' else ''
        parts.append(f'mean {scale}differences by stratum (weight in parentheses) ' + ', '.join(
            f'{s} {g(v)} ({g(weights[s])})' for s, v in sorted(effects.items())))
    if r.get('design') == 'within_stratum' and r.get('stratum_effects'):
        try:
            each = ', '.join(f'{k} {g(v)}' for k, v in json.loads(r['stratum_effects']).items())
        except (TypeError, ValueError, AttributeError):
            each = r['stratum_effects']
        parts.append(f'per stratum {each}; {r.get("n_same_sign", "")} of {r.get("n_strata", "")} share the sign of the mean')
    return f'{head}; ' + ', '.join(parts)


def _range_values(r):
    """(reference unit values, condition unit values) of a comparison row that holds them, else None."""
    if not r.get('values'):
        return None
    try:
        vals = json.loads(r['values'])
        ref = [float(x) for x in vals['reference']]
        cond = [float(x) for x in vals['condition']]
    except (TypeError, ValueError, KeyError):
        return None
    return (ref, cond) if ref and cond else None


def reference_positions(r):
    """[(value, 'above it' | 'below it' | 'inside it' | 'equal to it')] of each condition unit against the range of
    the row's reference units, or [] when the row does not hold their values."""
    got = _range_values(r)
    if got is None:
        return []
    ref, cond = got
    lo, hi = min(ref), max(ref)

    def where(v):
        if v > hi:
            return 'above it'
        if v < lo:
            return 'below it'
        return 'equal to it' if lo == hi else 'inside it'
    return [(v, where(v)) for v in cond]


def reference_range_text(r, reference, beside=()):
    """Where each condition unit's value lies against the range of reference units, when the row holds their values.
    `beside`: the rows that read the same contrast over other reference units (every batch, or every pair); where the
    units lie elsewhere against one of their ranges, both positions are one sentence that leads the cell ('KO 2.7, 2.8
    above the reference WT range of stratum B2 (2 to 2.5) and inside that of all units, batch not controlled (2 to 3;
    the row below)'; units placed apart name each value with its place: 'KO 2.7 inside, 1.8 below ...'), so the
    position on the primary row is not read alone."""
    got = _range_values(r)
    if got is None:
        return ''
    ref, cond = got
    lo, hi = min(ref), max(ref)
    name = str(r.get('contrast', '')).split(' vs ')[0] or 'condition'
    span = (f'{g(lo)} (one unit: no range)' if lo == hi else f'{", ".join(g(x) for x in sorted(ref))} (range {g(lo)} to {g(hi)})')
    mine = reference_positions(r)
    differ = [o for o in beside if (theirs := reference_positions(o)) and [w for _, w in theirs] != [w for _, w in mine]]
    if differ:
        def where(pos):
            words = [w.replace(' it', '') for _, w in pos]
            return words[0] if len(set(words)) == 1 else ', '.join(f'{g(v)} {w}' for (v, _), w in zip(pos, words))
        lead = (', '.join(g(v) for v in cond) + ' ') if len({w for _, w in mine}) == 1 else ''
        parts = [f'{where(mine)} the reference {reference} range of {r.get("scope") or "this row"} ({g(lo)} to {g(hi)})']
        for o in differ:
            o_ref = _range_values(o)[0]
            parts.append(f'{where(reference_positions(o))} that of {o.get("scope") or o.get("differs_by")} '
                         f'({g(min(o_ref))} to {g(max(o_ref))}; the row below)')
        return (f'{name} {lead}' + ' and '.join(parts)
                + f'; values: reference {reference} {span}')
    return (f'values: reference {reference} {span}; {name} '
            + ', '.join(f'{g(v)} {w}' for v, w in mine))


def design_line(design):
    units = '; '.join(f'{c} {len(u)}' for c, u in design['units'].items())
    pairs = len(design.get('pairs') or [])
    return (f'Design: units per condition {units}; strata {design.get("strata_field") or "none"}; registered pairs '
            f'{pairs}' + (f'; within {design["within"]}' if design.get('within') else '')
            + (f'; compared on {design["level"]}' if design.get('level') else '')
            + ''.join(f'; {c}: {batch_text(b, design["reference"])}' for c, b in (design.get('batches') or {}).items())
            + '.')


def batch_text(b, reference):
    """The batch facts of one contrast compare.py wrote (facts batches): where each side lies when the strata do not
    hold both alike, the units across strata left out of the stratified test, the units with no stratum, the pairs
    across strata, and what the primary test reads."""
    f, parts, unknown = b['field'], [], b.get('unregistered') or {}

    def lies(side, name):
        known = ', '.join(b[side]) or 'none'
        return (f'{name} in {f} {known}' + (' only' if len(b[side]) == 1 and side not in unknown else '')
                + (' where registered' if side in unknown else ''))
    if b.get('rule') or unknown:
        parts.append(f'{lies("condition", b["compared"])}, {lies("reference", reference)}')
    if b.get('across'):
        parts.append(f'{", ".join(b["across"])} with libraries in more than one {f}, left out of the {f} test')
    for side, names in (b.get('unregistered') or {}).items():
        parts.append(f'no {f} for {len(names)} {side} unit(s) ({", ".join(names)})')
    if b.get('pairs_across'):
        parts.append(f'{b["pairs_across"]} registered pair(s) with their libraries in different {f} values, beside the test')
    tested = b['tested']
    return ', '.join(parts) + (' (no row is primary)' if tested == 'no primary test' else
                               f' (the primary test reads {tested})')
