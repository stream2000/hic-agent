"""Measure records, their decision page and the full card for a single call."""
from hicrun import catalog, choices, maps, page, problems as gates, reading_text, result_values as rv
from hicrun.artifacts import atomic_text, write_tsv
from hicrun.asset_rules import rule as asset_rule
from hicrun.definitions import _where_text, num
from hicrun.design import P_COLUMN

CARD_ROWS = 40


def _fmt(value):
    try:
        x = float(value)
    except (TypeError, ValueError):
        return str(value)
    if x != x:
        return 'NaN'
    return f'{x:.4g}'


def p_line(record, cols):
    """The line naming what each p or q column of the summary counts (the measure's `p_counts`, else the
    column's description in `outputs`)."""
    declared = record.get('p_counts') or {}
    described = {}
    for table in (record.get('outputs') or {}).values():
        for col, text in ((table or {}).get('columns') or {}).items():
            for one in str(col).split('/'):
                described.setdefault(one.strip(), str(text))
    names = [c for c in cols if P_COLUMN.search(c) and not c.endswith(('_floor', '_counts')) and not c.startswith('n_')]
    names += [c for c in declared if c not in names]
    if not names:
        return ''
    parts = []
    for c in names:
        text = declared.get(c) or described.get(c)
        parts.append(f'{c} = {text}' if text else f'{c} = not declared (read the definition)')
    return 'p and q count: ' + '; '.join(parts) + '. A p over bins, genes, regions or shifts is not a p over biological units.'


def _write_card(result, rows):
    """The measure card: a record of one call for people (judges, the portal, auditing). The definition text (says,
    cautions, robust reading, sources, limits) is on the asset definition page, so the card names it in one line."""
    r = result.record
    lines = [f'# {r.get("title", result.name)} ({result.name}): {result.status}', '',
             f'Definition: `hic describe {result.name} --detail`; the result file for the agent: {result.result_path}', '']
    if result.problems:
        lines += ['## Problems', *page.gate_lines(result.problems, [], full=True), '']
    if result.choices:
        lines += ['## Choices', *[f'- {c["text"]}' for c in result.choices], '']
    shown = {k: v for k, v in result.params.items() if not k.startswith('_')}
    lines.append('Parameters: ' + ', '.join(f'{k}={v!r}' + (
        '' if k not in result.changed else f' (laboratory default; definition default {result.changed[k]["default"]!r})'
        if result.changed[k].get('lab_default') else f' (changed from default {result.changed[k]["default"]!r})')
        for k, v in shown.items()))
    if result.params.get('_inputs'):
        lines.append('Inputs: ' + '; '.join(f'{k}: {v}' for k, v in result.params['_inputs'].items()))
    if result.params.get('_resolved'):
        lines.append('Defaults resolved: ' + '; '.join(result.params['_resolved']))
    lines += [x for x in result.card_lines if x]
    lines.append('')
    if result.errors:
        lines += ['## Failed jobs', *[f'- {e.splitlines()[0]}' for e in result.errors], '']    # the first line has the reason
    if rows:
        cols = list(rows[0].keys())
        for row in rows[1:]:
            cols += [k for k in row if k not in cols]
        lines += [f'## Values ({len(rows)} rows; all in {result.values_path})', '', '| ' + ' | '.join(cols) + ' |',
                  '|' + '---|' * len(cols)]
        for row in rows[:CARD_ROWS]:
            lines.append('| ' + ' | '.join(_fmt(row.get(c, '')) for c in cols) + ' |')
        if len(rows) > CARD_ROWS:
            lines.append(f'| ... {len(rows) - CARD_ROWS} more rows in values.tsv |')
        lines.append('')
    notes = []
    for job in result.jobs.values():
        for note in job.notes:
            notes.append(f'{job.label}: {note}')
    notes += result.notes
    if notes:
        lines += ['## Facts to read', *[f'- {n}' for n in notes[:60]], '']
    lines += ['## Files', f'- per job: {result.folder}/jobs.tsv (job folders with out/ tables, facts in result.json, log.txt)',
              *([f'- depth per sample: {result.folder}/depth.tsv (map_depth)'] if result.depth else []),
              f'- definition: {r["_path"]}; recipe: {catalog.recipe_path(r)}', '']
    atomic_text(result.folder / 'CARD.md', '\n'.join(lines))


def _on_these_data(result):
    """'On these data: ...' lines under the main reading: a criterion the job computed on its own data (facts
    on_these_data, a sentence or a list), such as which of two readings fits this data or whether they agree. One line
    per distinct sentence; sentences that differ only in their numbers (one per map, each with its own share) are one,
    each number as its range over the jobs (choices.same_text_merged); a sentence the jobs do not all write is prefixed
    with the labels of those that do."""
    said = {}
    for job in result.jobs.values():
        if job.error:
            continue
        got = (job.facts or {}).get('on_these_data') or []
        for text in [got] if isinstance(got, str) else got:
            text = ' '.join(str(text).split())
            if text:
                said.setdefault(choices.NUMBER.sub('#', text), []).append((job.label, text))
    n = sum(1 for j in result.jobs.values() if not j.error)
    out = []
    for members in said.values():
        labels = list(dict.fromkeys(label for label, _ in members))
        text = choices.same_text_merged([t for _, t in members])[0]
        out.append(f'On these data: {text}' if len(labels) == n else f'On these data ({", ".join(labels)}): {text}')
    return out


SIGN_DIFFERS = 'sign_differs.tsv'


def _write_sign_differs(folder, found):
    """sign_differs.tsv: every row of a reading whose sign differs from its base reading's on the same row
    ([(reading, base, [(key, base value, value)])])."""
    rows = [{'reading': name, 'against': base, 'row': label, 'value': v, 'against_value': b}
            for name, base, other in found for label, (_, b, v) in zip(reading_text.row_labels([k for k, *_ in other]), other)]
    if rows:
        write_tsv(folder / SIGN_DIFFERS, rows)


def _side_by_side(item, sample_records):
    """Column headings and rows of a reading pivoted by a declared row key."""
    spec = item['side_by_side']
    key = spec['key']
    groups, headings = {}, {}
    for keys, (_, value), basis in zip(item['side_rows'], item['rows'], item['basis']):
        if key not in keys:
            return [], []
        col = str(keys[key])
        headings.setdefault(col, None)
        row = tuple((k, v) for k, v in keys.items() if k != key)
        cells = groups.setdefault(row, {})
        if col in cells:
            return [], []      # keep the ordinary display when the remaining row keys do not identify a row
        labels = sample_records.get(keys.get('sample'), {}).get(spec.get('sample_labels'))
        activity = labels.get(col) if isinstance(labels, dict) else None
        text = rv.g(value, 6) if num(value) is not None else '—'
        cells[col] = ' · '.join(str(v) for v in (text, activity, basis) if v)
    return list(headings), [(dict(row), cells) for row, cells in groups.items()]


def records(result, rows, columns=None):
    """The readings of a measure's page as records (hicrun.page): each declared reading one row of the section
    'readings' (main first, then the readings beside it, the equal-depth one among them), each across reading a
    section of its own (one row per value of its choice), the facts the jobs computed on their own data ('on these
    data'). The third column: the row's interval and basis columns, and where two
    signed readings differ in sign on a row, that fact (reading_text.opposite_text). A beside reading declared a fork of its base
    (its `fork`) read otherwise on the rows both give (fork_reads: a direction state on a row, by its interval where
    it has one; a missing row left out) has an open fork of the two rows of the page, and where the rows fall in
    another order one fork more sets the two orders side by side, as compare does for its contrasts; where every
    shared row agrees, the two are one row, one sentence giving each its numbers. An across reading declared with
    `direction` says in its base reading's row whether each row's direction holds at every value of its choice.
    Returns (records, forks, sign rows found)."""
    record, out, signs, forks = result.record, [], [], []
    sec = 'readings'
    at = {}         # reading name -> its record
    short = {}      # reading name -> its where (reading=vs_flanks), how one sentence of two readings names each
    merged = set()  # keys of the records that give two readings in one sentence

    def add(label, value, third='', section=sec, conclusion=''):
        out.append(page.reading(label, value, third, section=section, key=f'r{len(out)}', conclusion=conclusion))
        return out[-1]
    # A rank summary can show different maps for the two inputs. Pair the values by sample before any summaries.
    if columns is not None and rows and record.get('beside_input'):
        for rule in record['beside_input']['sources'].values():
            if rule['column'] not in rows[0]:
                continue
            main_col = record['readings']['main']['column']
            heading = f'{main_col} by sample (full depth)'
            columns[heading] = ('sample (condition)', rule['given_answers'], rule['answers'], '')
            for row in rows:
                label = f'{row["sample"]} ({row["condition"]})'
                item = add(label, rv.g(row[main_col]) or '—', section=heading)
                item['cells'] = {rule['answers']: (rv.g(row[rule['column']]) or '—', None)}
    if result.readings:
        sample_records = ({s.name: s.record for s in result.dataset.samples()}
                          if columns is not None and result.dataset and any(r.get('side_by_side') for r in result.readings)
                          else {})
        for item in result.readings:
            if item['role'] == 'across':
                if item['values']:          # no row of its table in this call: nothing to read along (as beside)
                    for label, value, third in reading_text.across_rows(item):
                        add(label, value, third, section=f'{item["name"]} ({item["file"]})')
                    signs += [(f'{item["column"]} at {item["by"]}={v}', f'{item["by"]}={item["ref"]}', other)
                              for v, (_, other) in item['opposite_at'].items() if other]
                base = at.get(item['base'])
                if item.get('direction') and base is not None:      # the state at every value, in its base's row
                    said = (f'{short[item["base"]]}: ' if base['key'] in merged else '') + item['direction']
                    base['basis'] = '; '.join(x for x in (base['basis'], said) if x)
                continue
            if (item['role'] == 'beside' or item.get('also')) and not item.get('why_empty') and \
                    not any(num(v) is not None for _, v in item['rows']):
                continue          # no value in this call: nothing to read beside the main reading
            name = item['name'] + (f' ({item["file"]})' if item['file'] != 'values.tsv' else '')
            main = item['role'] == 'main' and not item.get('also')
            side_rows = []
            if columns is not None and item.get('side_by_side'):
                headings, side_rows = _side_by_side(item, sample_records)
            got, base = item.get('fork_reads'), at.get(item['base'] or '')
            short[item['name']] = _where_text(item['where']) or item['column']
            if side_rows:
                heading = name + _said(item, main)
                columns[heading] = ('row', *headings, '')
                for labels, cells in side_rows:
                    row = ' · '.join(f'{k}={v}' for k, v in labels.items()) or 'all'
                    at[item['name']] = add(row, cells.get(headings[0], '—'), section=heading)
                    out[-1]['cells'] = {h: (cells.get(h, '—'), None) for h in headings[1:]}
                got = None          # one row a sample label: no fork between whole readings here
            else:
                value, third = reading_text.reading_value(item, failed=bool(result.errors))
                if got and base is not None and got['agree'] and not got['reads'] and base['key'] not in merged:
                    # two readings declared ways to read one thing whose rows all agree: one sentence, each its numbers
                    base.update(label=f'{base["label"]} and {item["name"]}{_said(item)}',
                                value=f'{short[item["base"]]}: {base["value"]}; {short[item["name"]]}: {value}',
                                basis='; '.join(x for x in (f'same direction: {got["agree"]}', base['basis'], third) if x))
                    merged.add(base['key'])
                    at[item['name']] = base
                else:
                    at[item['name']] = add(name + _said(item, main), value, third)
                pairs = reading_text.pair_matrix(item) if main and record.get('pair_matrix') else None
                if pairs and columns is not None and (matrix := reading_text.matrix_rows(pairs)) is not None:
                    # pairs of maps, map by map (clustered order) under the reading's own row
                    order, cells = matrix
                    heading = f'{item["name"]} map by map (clustered order)'
                    columns[heading] = ('map', *order, '')
                    for row_map, row in cells:
                        add(row_map, row[order[0]], section=heading)
                        out[-1]['cells'] = {h: (row[h], None) for h in order[1:]}
                elif pairs and (order_text := reading_text.order_text(pairs)) is not None:
                    add(f'{item["column"]}, map by map', order_text)
            if got and base is not None and got['reads']:
                base['conclusion'], at[item['name']]['conclusion'] = got['reads']
                if got['agree']:        # the rows the two read alike, said where the fork lists the others
                    here = at[item['name']]
                    here['basis'] = '; '.join(x for x in (here['basis'], f'same direction as {short[item["base"]]}: '
                                                          f'{got["agree"]}') if x)
                forks.append(page.fork(f'{item["base"]} or {item["name"]}', [base['key'], at[item['name']]['key']],
                                       choose_by=item['fork']))
            if got and base is not None and got['order']:
                keys = [add(f'{x}, order of the rows', o, conclusion=o)['key']
                        for x, o in zip((item['base'], item['name']), got['order'])]
                forks.append(page.fork(f'{item["base"]} or {item["name"]}, order of the rows', keys,
                                       choose_by=item['fork']))
            if item['opposite']:
                signs.append((item['name'], item['base'], item['opposite']))
            if item['role'] == 'main' and not item.get('also'):     # once, under the main reading
                for line in _on_these_data(result):
                    head, text = line.split(': ', 1)
                    add(head.lower(), text)
    elif rows:
        cols = [c for c in (record.get('summary') or {}).get('columns') or []
                if any(rv.is_number(r.get(c)) for r in rows)]
        for c in cols[:8]:
            add(c, f'{rv.span(r.get(c) for r in rows)} over {len(rows)} rows',
                '' if c != cols[0] else f'no main reading declared: hic describe {result.name} --detail says which '
                'column answers what')
    if getattr(result, 'depth_range', ''):
        add('depth range', result.depth_range,
            record['depth_sensitive']['reading'] + '. depth_draws=1 redoes it at equal depth.')
    if record.get('resolution_scope') == 'aggregate' and record.get('pools'):
        column = record['pools']
        text = maps.pooled_windows(column, [r.get(column) for r in rows])
        if text:
            add('windows pooled', text)
    depths = result.depth or ({label: maps.depth_rows(job) for label, job in result.jobs.items()}
                              if result.name == 'map_depth' else {})
    if depths:
        registration = result.dataset.path if result.dataset is not None else None
        report = asset_rule('map_depth')
        for section, label, text in report.page_rows(depths, registration):
            add(label, text, section=section)
    return out, forks, signs


def _said(item, main=False):
    """What the author declared a reading row reads, after its name: `(differs by …)` for another way to read a
    reading, else the first clause of its `answers` (with `main: ` on the main reading)."""
    if item['role'] == 'beside' and item.get('differs_by'):
        return f' (differs by {item["differs_by"]})'
    said = gates.first_clause(item.get('answers'))
    return f' (main: {said})' if main and said else ' (main)' if main else f' ({said})' if said else ''


def write(result, rows, resolution, label):
    """The call's result file (RESULT.md, hicrun.page.page): status, Problems (the gates), Choices, Result (the readings
    as records) and More (each file once, with where it is; the columns of each table are on the definition page)."""
    record = result.record
    n = len(result.jobs)
    members = result.params.get('_members') or []
    what = (f'{n} samples' if result.per == 'sample' else f'one job over {len(members)} samples' if members else 'one job')
    line2 = what + (f' at {rv.size(resolution)}' if rv.is_number(resolution) else '') + f'. Folder: {result.folder}'
    columns = {}
    readings, forks, signs = records(result, rows, columns)
    result.records, result.forks = page.finalize(readings, forks)
    more = []
    if rows:
        equal = [f'{c}_equal_depth' for c in (record.get('summary') or {}).get('columns') or []
                 if any(f'{c}_equal_depth' in r for r in rows)] if result.equal_depth else []
        more.append(('values.tsv', f'one row per {"sample" if result.per == "sample" else "row of the job"}'
                     + (f'; at equal depth {", ".join(equal[:6])}' if equal else '')
                     + (f' ({result.equal_gaps}; CARD.md, Equal depth)' if equal and result.equal_gaps else '')))
    if signs:
        _write_sign_differs(result.folder, signs)
        more.append((SIGN_DIFFERS, 'every row of the other sign'))
    for tname, spec in (record.get('outputs') or {}).items():
        if rows and tname == (record.get('summary') or {}).get('table'):
            continue          # merged into values.tsv
        if spec and spec.get('side_by_side') and not result.tables(tname):
            continue
        fname = (spec or {}).get('file', tname)
        if result.per == 'sample' or len(result.jobs) > 1:
            more.append((fname, f"one per sample: jobs.tsv, result.tables('{tname}')"))
        else:
            path = next((j.tables.get(tname) for j in result.jobs.values() if j.tables.get(tname)), None)
            more.append((fname, str(path or 'not written')))
    if result.depth:
        more.append(('depth.tsv', 'contacts and map resolution per map (map_depth)'))
    more.append(('CARD.md', 'every fact of this call, for people'))
    name = result.name + (f' (label {label})' if label else '')
    result.text = page.page('measure', name, line2, result.gates, result.choices, '', result.records, result.forks,
                            more, columns=columns, failed=bool(result.jobs) and len(result.errors) == len(result.jobs))
    _write_card(result, rows)
    atomic_text(result.result_path, result.text)
