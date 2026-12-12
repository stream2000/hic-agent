"""Comparison records, their decision page and card."""
import json

from hicrun import compare_rows, page, result_values as rv
from hicrun.artifacts import atomic_text
from hicrun.definitions import num


def format_key(key):
    return ', '.join(f'{k}={v}' for k, v in key)


def _keyed_records(out, column):
    recs, forks = [], []
    section = 'Row key × contrast'

    def add(name, value, basis='', group=section, **extras):
        rec = page.reading(name, value, basis, section=group, key=f'r{len(recs)}')
        rec.update(extras)
        recs.append(rec)
        return rec

    def side_rows(result):
        return {r['contrast']: r for r in compare_rows.result_rows(result.rows)}

    columns = list(out.differs_by)
    for key, sub in out.by_key.items():
        key_text = format_key(key)
        main = side_rows(sub)
        beside = {name: side_rows(side) for name, side in sub.beside.items()}
        for condition in out.design['conditions']:
            contrast = f'{condition} vs {out.design["reference"]}'
            row = main.get(contrast)
            row_label = f'{key_text} · {contrast}'
            if row:
                test = compare_rows.test_row_text(row).split(': ', 1)[-1]
                others = [r for r in sub.rows if r['contrast'] == contrast and r.get('differs_by') and r is not row]
                basis = compare_rows.reference_range_text(row, out.design['reference'], others)
                for other in others:
                    detail = f'{other["scope"]}: {_effect_text(other)} ({other["differs_by"]})'
                    basis = '; '.join(filter(None, (basis, detail)))
                if contrast in sub.yardstick:
                    basis = '; '.join(filter(None, (basis, _yardstick_text(sub.yardstick[contrast],
                                                                           out.design['reference']))))
            else:
                test, basis = 'No value for the contrast', 'The reference or compared condition has no readable value.'
            cells = {}
            rec = add(row_label, test, basis, cells=cells)
            for name in columns:
                match = beside.get(name, {}).get(contrast)
                if match is None:
                    cells[name] = (sub.not_compared.get(name) or 'No value for the contrast', None)
                    continue
                scoped = _compare_units(match) != _compare_units(row)
                effect = _effect_text(match, scoped, show_p=scoped)
                signs = rv.sign(match.get('effect')), rv.sign(row.get('effect')) if row else None
                if None not in signs and signs[0] != signs[1]:
                    effect += f'; opposite sign to {column}'
                mine, theirs = (_fork_reads(row, sub, match, sub.beside[name]) if row and name in sub.choose_by
                                else ('', ''))
                cell = add(name, effect, hidden=True, conclusion=theirs)
                cells[name] = (effect, cell['key'])
                if mine:        # the two read this contrast differently on the numbers both have: a fork
                    rec['conclusion'] = mine
                    forks.append(page.fork(f'{column} or {name}, {row_label}', [rec['key'], cell['key']],
                                           choose_by=sub.choose_by[name]))
            if contrast in sub.chromosome_ranges:
                add(row_label, _chromosome_range_text(sub.chromosome_ranges[contrast]), group='Chromosome sensitivity')
        for name, series in sub.across.items():
            choice, ref, subs = series['choice'], series['ref'], series['subs']
            at_ref = side_rows(subs[ref]) if ref in subs else {}
            for v, side in subs.items():
                for contrast, reading in side_rows(side).items():
                    effect = num(reading.get('effect'))
                    if effect is None:
                        continue
                    row = main.get(contrast)
                    same_units = _compare_units(reading) == _compare_units(row)
                    if (row and v == ref and series['column'] == column and same_units and
                            rv.same_value(effect, row.get('effect'))):
                        continue
                    signs = rv.sign(reading.get('effect')), rv.sign(at_ref.get(contrast, {}).get('effect'))
                    fact = f'opposite sign to {choice}={ref}' if v != ref and None not in signs and signs[0] != signs[1] else ''
                    add(f'{key_text} · {contrast} at {choice}={v}' + (' (main)' if v == ref else ''),
                        _effect_text(reading, not same_units), fact, group=f'{name} ({series["file"]})',
                        table=series['file'])
        trend, steps, largest = compare_rows.order_texts(sub.order)
        if trend:
            add(f'{key_text}, trend over {sub.order["field"]}', trend, group='order')
            add(f'{key_text}, ordered steps', steps, largest, group='order')
    for name, why in out.not_compared.items():
        add(name, why, group='Other readings')
    for name, differs in out.differs_by.items():
        if differs:
            add(name, f'Differs by {differs}', group='Reading definitions')
    recs.extend(_compare_depth_records(out))
    return recs, forks, {section: ('row key × contrast', column, *columns, 'reference and design')}


def _chromosome_range_text(summary):
    return ('Range of the main effect when leaving out one chromosome: '
            f'{rv.g(summary["low"])} to {rv.g(summary["high"])} ({summary["n"]} chromosomes; within-map)')


def _compare_depth_records(out):
    if not out.depth:
        return []
    shares = '; '.join(f'{name} {share:.3g}' for name, share in out.depth.items())
    return [page.reading('trans share, T/(C+T), all nuclear chromosomes, stored values, cis under 20 kb included',
                         shares + '. Trans over cis of at least 20 kb is in cis_trans_probability and can move the other way.',
                         section='Depth', key='depth:trans_share')]


def _compare_units(row):
    return tuple((row or {}).get(c) for c in ('scope', 'n_reference', 'n_condition'))


def _effect_text(r, scoped=False, show_p=True):
    """'effect 0.12, two-sided p 0.03' of one comparison row; `scoped`: led by the units it reads ('stratum B1, n 2/2
    units: effect ...'), for a row of a contrast the page also reads on other units (a row beside its primary test),
    so its effect and p are not taken for the other one's."""
    lead = f'{r.get("scope")}, n {r.get("n_reference")}/{r.get("n_condition")} units: ' if scoped and r.get('scope') else ''
    effect = f'{lead}effect {rv.g(r.get("effect"))}'
    return f'{effect}, {compare_rows.compare_p_text(r)}' if show_p else effect


def records(out, column):
    """The Result of a comparison as records (hicrun.page): each contrast's test (section 'test'), with where its units
    lie against the reference range, its additional tests, its yardstick and its paired summary; the same design on
    every other reading of the question (section 'beside': each row's name says what it differs by, its third column
    whether its effect has the same sign as the compared reading's); the design at each value of an across reading's
    choice; and one line per reading not compared, saying where it is. A beside reading declared a fork of the compared
    one (its `fork`, out.choose_by) gives each contrast's change by stratum in its row; the two are set against each
    other on the numbers both have (_fork_reads): a contrast whose direction, over all units or in a stratum both read,
    differs (0 against a change counts, a missing value does not) has an open fork, and where the contrasts both read
    fall in another order, one fork sets the two orders side by side."""
    design = out.design
    recs = []
    forks = []

    def add(label, value, third='', section='test', conclusion=''):
        recs.append(page.reading(label, value, third, section=section, key=f'r{len(recs)}', conclusion=conclusion))
        return recs[-1]
    overall = {}
    for row in out.rows:
        if row.get('design') in {'unpaired', 'strata', 'pairs', 'pairs_blocks'} and num(row.get('p')) is not None:
            overall.setdefault(row.get('contrast'), []).append(row)
    mains = compare_rows.result_rows(out.rows)
    main_rec = {}
    for r in mains:
        c = r.get('contrast')
        text = compare_rows.test_row_text(r)
        # where the units lie against the reference range differs on the row beside it (other reference units):
        # both positions in one sentence leading the primary row's cell, so its position is not read alone
        third = [compare_rows.reference_range_text(r, design['reference'], [o for o in out.rows if o.get('contrast') == c
                                                                   and o.get('differs_by') and o is not r])]
        if c in out.yardstick:
            third.append(_yardstick_text(out.yardstick[c], design['reference']))
        if c in out.paired:
            third.append(_paired_text(out.paired[c], out.yardstick.get(c), design['reference']))
        main_rec[c] = add(str(c), text.split(': ', 1)[-1], '; '.join(x for x in third if x))
        for other in overall.get(c, []):
            if other.get('design') != r.get('design'):
                add(f'{c}, {other.get("design")}', compare_rows.test_row_text(other).split(': ', 1)[-1], 'additional test')
        # the same contrast read another way beside it (one shared stratum: all units, the stratum not controlled)
        for other in (x for x in out.rows if x.get('contrast') == c and x.get('differs_by') and x is not r):
            signs = rv.sign(other.get('effect')), rv.sign(r.get('effect'))
            add(f'{c}, {other.get("scope")}', compare_rows.test_row_text(other).split(': ', 1)[-1],
                '; '.join(x for x in [f'differs by {other["differs_by"]}',
                                      '' if None in signs or signs[0] == signs[1] else f'opposite sign to {r.get("scope")}',
                                      compare_rows.reference_range_text(other, design['reference'])] if x))
    trend, steps, largest = compare_rows.order_texts(out.order)
    if trend:
        o = out.order
        add(f'trend over {o["field"]} ({" < ".join(o["levels"])})', trend, section='order')
        add(f'steps along {o["field"]}', steps, largest, section='order')
    by_contrast = {r.get('contrast'): r for r in mains}
    # contrasts the test section reads on two sets of units (the primary test and a row beside it): a beside or across
    # row of one of them says which units its effect and p read
    two_scopes = {x.get('contrast') for x in out.rows if x.get('differs_by')}
    for col, sub in out.beside.items():
        differs = out.differs_by.get(col)
        first = True
        for b in compare_rows.result_rows(sub.rows):
            m = by_contrast.get(b.get('contrast'))
            signs = rv.sign(b.get('effect')), rv.sign((m or {}).get('effect'))
            # an effect missing (or 0) on one side has no sign to set against the other
            sign = '' if None in signs else 'same sign' if signs[0] == signs[1] else f'opposite sign to {column}'
            fork = col in out.choose_by and m is not None
            by = sub.yardstick.get(b.get('contrast')) if fork else None
            mine, theirs = _fork_reads(m, out, b, sub) if fork else ('', '')
            # what the reading differs by is said on its first row; its other contrasts follow it (in Q11 runs the
            # repeated description was about 8% of every compare page read)
            rec = add(f'{col}' + (f' (differs by {differs})' if differs and first else '') + f', {b.get("contrast")}',
                      _effect_text(b, b.get('contrast') in two_scopes)
                      + (f'; by {by["field"]}: ' + ', '.join(f'{s} {rv.g(v)}' for s, v in by['effects'].items())
                         if by else ''), sign, section='beside', conclusion=theirs)
            first = False
            if mine:
                here = main_rec[b.get('contrast')]
                here['conclusion'] = mine
                forks.append(page.fork(f'{column} or {col}, {b.get("contrast")}', [here['key'], rec['key']],
                                       choose_by=out.choose_by[col]))
        orders = _fork_orders(out, sub) if col in out.choose_by else None
        if orders:
            keys = [add(f'{x}, order of the contrasts', o, section='beside', conclusion=o)['key']
                    for x, o in zip((column, col), orders)]
            forks.append(page.fork(f'{column} or {col}, order of the contrasts', keys, choose_by=out.choose_by[col]))
    for name, x in out.across.items():
        # with the main value empty in every row (Q47: between_oe at band=all) the other values print, no sign fact
        at_ref = {q.get('contrast'): q for q in compare_rows.result_rows(x['subs'][x['ref']].rows)} if x['ref'] in x['subs'] else {}
        for v, sub in x['subs'].items():
            for q in compare_rows.result_rows(sub.rows):
                main = rv.sign((at_ref.get(q.get('contrast')) or {}).get('effect'))
                mine = rv.sign(q.get('effect'))
                fact = '' if v == x['ref'] or None in (main, mine) or main == mine else \
                    f'opposite sign to {x["choice"]}={x["ref"]}'
                add(f'{q.get("contrast")} at {x["choice"]}={v}' + (' (main)' if v == x['ref'] else ''),
                    _effect_text(q, q.get('contrast') in two_scopes), fact, section=f'{name} ({x["file"]})')
    for col, why in out.not_compared.items():
        if why != 'no value in this call':      # a reading with no value in this call is not printed
            add(col, f'not compared: {why}', section='not compared')
    for contrast, summary in out.chromosome_ranges.items():
        add(contrast, _chromosome_range_text(summary), section='Chromosome sensitivity')
    recs.extend(_compare_depth_records(out))
    return recs, forks


def _fork_reads(m, out, b, sub):
    """(what the compared row reads, what the beside row reads) where two readings of one thing read a contrast
    differently (rv.fork_differences on its direction state over all units, by the row's interval where it gives one,
    and in each stratum of the yardstick), else ('', ''): 'higher (batch S1 higher, S2 lower)'."""
    ya, yb = (o.yardstick.get(r.get('contrast')) or {} for o, r in ((out, m), (sub, b)))
    ea, eb = ya.get('effects') or {}, yb.get('effects') or {}
    va, vb = rv.with_interval(m, 'effect'), rv.with_interval(b, 'effect')
    differ, _ = rv.fork_differences({None: va, **ea}, {None: vb, **eb})
    if not differ:
        return '', ''
    both = [s for s in ea if s in eb and None not in (rv.direction(ea[s]), rv.direction(eb[s]))]

    def reads(v, effects, y):
        return (rv.direction_state(v)[1]
                + (f' ({y["field"]} ' + ', '.join(f'{s} {rv.direction_state(effects[s])[1]}' for s in both) + ')'
                   if both else ''))
    return reads(va, ea, ya), reads(vb, eb, yb)


def _fork_orders(out, sub):
    """The order of the contrasts by effect on the two readings ('B vs A > C vs A') where it differs
    (rv.fork_differences), else None."""
    _, order = rv.fork_differences(*({r.get('contrast'): r.get('effect') for r in compare_rows.result_rows(o.rows)}
                                     for o in (out, sub)))
    return tuple(' > '.join(o) for o in order) if order else None


def _files(out):
    design = out.design
    across = design.get('units_across')
    return [('comparison.tsv', 'one row per test'),
            ('units.tsv', 'one value per unit' + (f'; {", ".join(across)}: libraries in several strata, the value over '
                                                  'all of them, not what a within-stratum row reads' if across else '')),
            *([(f'paired_{design["pair_by"]}.tsv', f'the change at each {design["pair_by"]} of each contrast')]
              if out.paired else []),
            *([('order.tsv', f'the trend over {out.order["field"]} and each step')] if out.order else []),
            *[(f'beside {col}', str(sub.path)) for col, sub in out.beside.items()],
            *[(f'across {x["choice"]}', '; '.join(f'{v} {sub.path}' for v, sub in x['subs'].items()))
              for x in out.across.values()],
            ('CARD.md', 'the design and every row, for people')]


def write(out, column, label):
    """Set the records and status once, before writing either file."""
    design = out.design
    design_line = compare_rows.design_line(design)
    if out.by_key:
        recs, forks, columns = _keyed_records(out, column)
        design_line += (f' BH covers {design["family_size"]} primary two-sided tests across all row keys and '
                        'contrasts of the main reading.')
        more = [('comparison.tsv', 'tests by row key, contrast and reading'), ('units.tsv', 'values per unit and row key'),
                ('CARD.md', 'the design and every main row, for people')]
    else:
        recs, forks = records(out, column)
        columns = None
        more = _files(out)
    out.readings, out.forks = page.finalize(recs, forks)
    name = column + (f' (label {label})' if label else '')
    line2 = f'Reference {design["reference"]}; compared: {", ".join(design["conditions"])}. Folder: {out.folder}'
    out.text = page.page('compare', name, line2, out.gates, out.choices, design_line, out.readings, out.forks,
                         more, columns=columns)
    _write_card(out, column)
    atomic_text(out.result_path, out.text)


def _yardstick_text(y, reference):
    """The change set against the difference between strata at the reference: the answer first (larger in k of K),
    then the numbers. The same words as the strata_* columns of comparison.tsv."""
    return (f'larger than the difference between {y["field"]} at {reference} ({rv.g(y["spread"])}): {_verdict(y)}'
            + f' in {y["larger"]} of {y["of"]} (the change by {y["field"]}: '
            + ', '.join(f'{s} {rv.g(v)}' for s, v in y['effects'].items())
            + f'; {reference} by {y["field"]}: ' + ', '.join(f'{s} {rv.g(v)}' for s, v in y['reference'].items()) + ')')


def _verdict(y):
    """Whether the change is larger than the difference between strata at the reference in every stratum: yes, no or
    in part."""
    return 'yes' if y['larger'] == y['of'] else 'no' if not y['larger'] else 'in part'


def _against_yardstick(y, reference):
    """The yardstick's answer in the paired line, next to the paired interval, so the interval is not quoted without
    it: the paired interval is within one map and does not hold the difference between strata."""
    if not y:
        return ''
    return (f'; larger than the difference between {y["field"]} at {reference} ({rv.g(y["spread"])}): {_verdict(y)}, in '
            f'{y["larger"]} of {y["of"]} (this interval is within one map and does not hold that difference)')


def _paired_text(x, y=None, reference=None):
    """The paired summary of one contrast; with its yardstick `y`, the yardstick's answer right after the interval."""
    against = _against_yardstick(y, reference)
    if x.get('chromosomes') is not None:
        iv, lo = x['interval'], x['left_out']
        return (f'paired by chromosome pair ({x["n"]} pairs of {x["chromosomes"]} chromosomes'
                + (f', the change inside each {x["field"]} first, then averaged' if x['strata'] else '') + '): '
                f'change {rv.g(x["change"])} '
                + (f'(95% delete-one-chromosome jackknife {rv.g(iv[0])} to {rv.g(iv[1])}'
                   if iv else f'(no interval: fewer than {3} chromosomes')
                + (f'; with one chromosome left out {rv.g(lo[0])} to {rv.g(lo[1])})' if lo else ')') + against
                + f'; {x["higher"]} pairs higher, {x["lower"]} lower; within-map: the chromosomes of one map, '
                'not biological replicates')
    pb, iv = x['pair_by'], x['interval']
    head = (f'paired by {pb} ({x["n"]} {pb} values'
            + (f', the change inside each {x["field"]} first, then averaged' if x['strata'] else '') + '): '
            f'median change {rv.g(x["median"])}, mean {rv.g(x["mean"])} '
            + (f'(95% over {pb} draws {rv.g(iv[0])} to {rv.g(iv[1])})' if iv else f'(no interval: fewer than 3 {pb} values)')
            + against + f'; {x["higher"]} higher, {x["lower"]} lower')
    each = '; '.join(f'{s} median {rv.g(d["median"])} ({d["higher"]} higher, {d["lower"]} lower)'
                     for s, d in x['strata'].items())
    within = rv.WITHIN_MAP if pb == 'chrom' else f'within-map: the {pb} values of one map paired, not biological replicates'
    return head + (f'; in each {x["field"]}: {each}' if each else '') + f'; {within}'


def _clip(text, n=300):
    """text cut at a separator or space before n characters, never inside a word, with where the rest is."""
    text = str(text or '')
    if len(text) <= n:
        return text
    cut = max(text.rfind('; ', 0, n), text.rfind(', ', 0, n), text.rfind(' ', 0, n))
    return text[:cut if cut > 0 else n].rstrip(' ,;') + ' ... (whole in comparison.tsv)'


def _write_card(out, column):
    """The comparison card, a record for people: the primary test row of each contrast and the design, then the
    call's problems and choices (as in its result), then every row."""
    folder, design, table = out.folder, out.design, out.rows

    def row_text(row):
        key = row.get('row_key')
        return (f'{format_key(json.loads(key).items())}: ' if key else '') + compare_rows.test_row_text(row)

    lines = [f'# Comparison of {column}: {out.status}', '',
             'Primary test (the test over the design):',
             *[f'- {row_text(r)}' for r in compare_rows.result_rows(table)],
             *[f'- {c}: {_yardstick_text(y, design["reference"])}' for c, y in out.yardstick.items()],
             *[f'- {c}: {_paired_text(x, out.yardstick.get(c), design["reference"])}' for c, x in out.paired.items()], '',
             f'Reference: {design["reference"]}; compared: {", ".join(design["conditions"])}; strata: '
             f'{design["strata_field"] or "none"}; units per condition: '
             + '; '.join(f'{c} {len(u)}' for c, u in design['units'].items()),
             f'Registered pairs used: {len(design["pairs"])}' + (f' ({", ".join(f"{a}/{b}" for a, b in design["pairs"])})'
                                                                if design['pairs'] else ''),
             *([design['unit_line']] if design.get('unit_line') else []),
             *([f'Without the field {design["unit_source"]}, each its own unit: {", ".join(design["own_unit"])}']
               if design.get('own_unit') else []),
             *([f'Compared on the registry field {design["level"]} (reference and conditions are its values)']
               if design.get('level') else []),
             *([f'Within {design["within"]}: each {design["within"]} with both sides gives one effect (stratum_effect rows); '
                'the within_stratum row combines them and is primary when it has a sign-flip test over strata with '
                'distinct units'] if design.get('within') else []),
             *([f'The registry declares a series by {design["series"].get("by")} with time {design["series"].get("time")}: '
                f'level={design["series"].get("time")!r}, within={design["series"].get("by")!r} compares time points '
                f'inside each {design["series"].get("by")} (one effect per {design["series"].get("by")})']
               if design.get('series') and not design.get('level') else []),
             '',
             *(['## Problems', *page.gate_lines(out.problems, [], full=True), ''] if out.problems else []),
             *(['## Choices', *[f'- {c["text"]}' for c in out.choices], ''] if out.choices else []),
             'Tests use rank-sum over independent units (van Elteren across strata when strata exist), sign-flip '
             'on registered pairs, and when pairs and unmatched units are both present a restricted permutation with '
             'the pairs as blocks. The primary row (primary = True, counted by q_bh) is the sign-flip when every unit '
             'is in exactly one registered pair, the restricted permutation when pairs and unmatched units mix, else '
             'the unpaired test (a shared control or a unit in two pairs keeps the unpaired row primary). '
             'With one stratum shared by both sides and units outside it, the test inside that stratum is primary and '
             'the test over all units is beside it (design all_units, the stratum not controlled); with no shared '
             'stratum while every unit has one, no row is primary (the rows describe). '
             'Exact tests enumerate the assignments. Monte Carlo tests sample assignments and report the sampling floor. '
             'q_bh applies Benjamini-Hochberg to the primary two-sided tests in this call. p_counts names what n '
             'and the permutations count in that row (registered units, registered pairs, or libraries when no unit is '
             'registered).', '',
             '| scope | design | primary | comparison | note |',
             '|---|---|---|---|---|']
    for row in sorted(table, key=lambda r: str(r.get('primary', '')).lower() != 'true'):
        if row.get('design') == 'interaction' and row.get('cell_means'):
            row = {**row, 'note': f'cell means {row["cell_means"]}; units {row.get("cell_n", "")}'
                   + ('; ' + row['note'] if row.get('note') else '')}
        primary = 'yes' if str(row.get('primary', '')).lower() == 'true' else ''
        lines.append('| ' + ' | '.join([row.get('scope', ''), row.get('design', ''), primary, row_text(row),
                                        row.get('note') or row.get('flags') or '']) + ' |')
        if row.get('pair_differences'):
            lines.append(f'| pair differences |  |  | {_clip(row["pair_differences"])} |  |')
    lines += ['', f'Table: {folder}/comparison.tsv; units: {folder}/units.tsv (one value per unit)', '']
    atomic_text(folder / 'CARD.md', '\n'.join(lines))