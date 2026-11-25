"""The run's result as layered files (config `presentation: layered`).

The agent starts from one short file per run and reaches everything else with `grep`, `head` or `detail`. Every file here is a
view of what the receipt, the summary step's tables and the delivered tables already hold; nothing is added to the receipt,
the provenance, the card text or the plan page, and no knowledge of any science is in this module: a part is the caller's
words, a reading is a tag on the summary step's rows, a flag is a token on a row.

Under `classic` (the default) none of this is written and no reply changes: the agent lists the result folder, so a file that
is only there under `layered` is the treatment itself.

Result folder (`result/<run>/`), under `layered` only:
  ANSWER.md            per asked part, every reading the summary step computed (its table and reading tag), counts where a
                       reading has many rows, the flags on those numbers, the parts nothing answers
  cards/<measure>.md   the measure's full card, as `detail(section="cards", measure=...)` returns it
  cards.md             the index of those files (classic: the whole page)
  tables/INDEX.tsv     every delivered table: path, measure, part, what it holds, key columns, rows
  data-notes.tsv       what the selection leaves out and what the data lacked, one row each
  LIMITS.md, METHODS.md, CITE.md, TRUST.md   the limits, the methods, the citation and the trust section of the README
  README.md            the same sections, the long "How far to trust it" moved to TRUST.md
`plan/<plan_id>/` (the caller's directory): STEPS.tsv, PARAMETERS.tsv and LIMITS.md of a plan, for grep."""
import csv
import io
import json
import re
from collections import Counter
from pathlib import Path

PRESENTATIONS = ('classic', 'layered')
SHOWN_ROWS = 6          # a reading with more rows than this is counted, with its first few named
FLAG_KINDS_SHOWN = 5
KINDS_SHOWN = 6


# ---- small readers ------------------------------------------------------------------------------------------------------

def _rows(path):
    try:
        with Path(path).open(encoding='utf-8', newline='') as stream:
            return list(csv.DictReader(stream, delimiter='\t'))
    except (OSError, UnicodeError, csv.Error):
        return []


def _count_lines(path):
    """Data rows of a text table (the header not counted); None when it cannot be read."""
    try:
        with Path(path).open('rb') as stream:
            return max(sum(chunk.count(b'\n') for chunk in iter(lambda: stream.read(1 << 20), b'')) - 1, 0)
    except OSError:
        return None


def _tsv(columns, rows):
    out = io.StringIO()
    writer = csv.writer(out, delimiter='\t', lineterminator='\n')
    writer.writerow(columns)
    for row in rows:
        writer.writerow([_cell(row.get(c, '')) for c in columns])
    return out.getvalue()


def _cell(value):
    if value is None:
        return ''
    if isinstance(value, (list, tuple, dict)):
        value = json.dumps(value, ensure_ascii=False, default=str)
    return re.sub(r'\s+', ' ', str(value)).strip()


def _num(text):
    """A number as three significant digits; anything else as it is."""
    try:
        value = float(text)
    except (TypeError, ValueError):
        return str(text)
    if value != value:
        return 'nan'
    return f'{value:.3g}'


def _size(n):
    return f'{n / 1000:.1f}k' if n >= 1000 else f'{n}'


def _flag_kinds(rows):
    """{flag kind: rows}: a flag is `kind` or `kind:detail`; the kind counts."""
    seen = Counter()
    for row in rows:
        kinds = {f.partition(':')[0].strip() for f in str(row.get('flags') or '').split(';') if f.strip()}
        seen.update(kinds)
    return seen


# ---- the parts, the measures and their summary tables -------------------------------------------------------------------

def parts_of(receipt):
    """[{part, measures, status, result, reason}] the run was asked: the caller's parts, else one part per measure."""
    return [dict(part=row.get('part'), measures=list(row.get('measures') or []), status=row.get('status'),
                 result=row.get('result'), reason=row.get('reason'), by_measure=row.get('by_measure') or {})
            for row in receipt.get('coverage') or []]


def summary_tables(receipt, destination):
    """{measure: {'levels': [rows], 'contrasts': [rows], 'levels_path', 'contrasts_path'}} of the summary step's tables
    this delivery holds (a file named levels.tsv or contrasts.tsv, whose rows carry `measure` and `reading`)."""
    found = {}
    files = (receipt.get('delivery_info') or {}).get('files') or {}
    for name in sorted(files):
        base = Path(name).name
        if base not in ('levels.tsv', 'contrasts.tsv'):
            continue
        kind = base[:-4]
        for row in _rows(Path(destination) / name):
            if not row.get('measure'):
                continue
            entry = found.setdefault(row['measure'], {'levels': [], 'contrasts': []})
            entry[kind].append(row)
            entry[f'{kind}_path'] = name
    return found


def _folder(receipt):
    return receipt.get('delivery_folder') or ''


def _rel(receipt, name):
    """A delivered path relative to the run folder."""
    folder = _folder(receipt)
    return name[len(folder) + 1:] if folder and name.startswith(folder + '/') else name


def readings_of(tables):
    """{measure: [reading tags]} primary first, then in the order the rows come."""
    out = {}
    for measure, entry in tables.items():
        tags = list(dict.fromkeys(row.get('reading') or 'primary' for row in [*entry['levels'], *entry['contrasts']]))
        tags.sort(key=lambda t: t != 'primary')
        out[measure] = tags
    return out


def _finite(text):
    try:
        value = float(text)
    except (TypeError, ValueError):
        return False
    return value == value and value not in (float('inf'), float('-inf'))


def _level_text(row):
    where = ' '.join(x for x in (row.get('quantity'), row.get('region'), row.get('condition')) if x)
    n = f" (n={row['n']})" if row.get('n') not in (None, '', '0') else ''
    unit = f" {row['unit']}" if row.get('unit') else ''
    value = f"{_num(row.get('value'))}{unit}{n}" if _finite(row.get('value')) else 'no value'
    return f"{where or 'value'}: {value}"


HEADLINES = 3           # contrast rows (and level rows) a reading with many rows names in full; the rest are counted


def _ruler(row):
    """The margin of a verdict and the spread it was measured against (the summary row's today_margin / today_noise), as words."""
    if not _finite(row.get('today_margin')):
        return ''
    halves = row.get('today_verdict') in ('beyond_split_half_noise', 'within_split_half_noise')
    noise = f"; {'split-half' if halves else 'replicate'} spread {_num(row['today_noise'])}" if _finite(row.get('today_noise')) else ''
    return f"margin {_num(row['today_margin'])}{noise}"


def _contrast_text(row):
    who = f"{row.get('condition') or '?'} vs {row['reference']}" if row.get('reference') else str(row.get('condition') or '?')
    what = ' '.join(x for x in (row.get('quantity'), row.get('region')) if x)
    head = f"{who}{' ' + what if what else ''}"
    if not _finite(row.get('effect')):
        return f"{head}: no value"
    ci = f" [{_num(row['ci_low'])}, {_num(row['ci_high'])}]" if _finite(row.get('ci_low')) and _finite(row.get('ci_high')) else ''
    p = f", p={_num(row['p'])}" if _finite(row.get('p')) else ''
    unit = f" {row['unit']}" if row.get('unit') else ''
    ruler = _ruler(row)
    verdict = f", {row['today_verdict']}{f' ({ruler})' if ruler else ''}" if row.get('today_verdict') else (f", {ruler}" if ruler else '')
    return f"{head}: {_num(row.get('effect'))}{unit}{ci}{p}{verdict}"


def _scope_order(row):
    """Whole-genome, region-less rows come before rows of one region or stratum; the table's own order within each."""
    return bool(row.get('region')) + bool(row.get('stratum'))


def _headline(rows, text):
    """The rows to name in full: the ones with a value, whole-genome first, one per (condition, reference, quantity, region,
    stratum) (a row repeated over depth seeds is named once, with how many seeds), and how many more rows there are."""
    seen, keep = {}, []
    for index, row in sorted(enumerate(rows), key=lambda x: (_scope_order(x[1]), x[0])):
        if text(row).endswith(': no value'):
            continue
        key = tuple(row.get(k) or '' for k in ('condition', 'reference', 'quantity', 'region', 'stratum'))
        if key in seen:
            seen[key] += 1
        else:
            seen[key] = 1
            keep.append((key, row))
    shown = keep[:HEADLINES]
    named = [text(row) + (f" ({seen[key]} seeds)" if seen[key] > 1 else '') for key, row in shown]
    return named, len(rows) - sum(seen[key] for key, _ in shown)


NAME_CHARS = 90          # a reading's name from its `says` is cut at the last word under this
GROUPED_AFTER = 3       # an axis with more readings than this is one line (see _grouped_line)
VERDICT_KEY = ('condition', 'reference', 'quantity', 'region', 'stratum', 'row_kind', 'branch', 'depth_seed', 'low_bp', 'high_bp', 'test')


def _paper_name(key):
    """gu2026 -> Gu 2026, lieberman_aiden2009 -> Lieberman Aiden 2009 (the library key read as author and year)."""
    match = re.match(r'^(.*?)(\d{4})$', str(key))
    return f"{match.group(1).replace('_', ' ').title()} {match.group(2)}" if match else str(key)


def _source_name(source):
    """The papers an option's source names (else its tool), as `Gu 2026`; '' when it names neither."""
    papers, tools = [], []
    for entry in source if isinstance(source, list) else [source] if source else []:
        found = entry.get('paper') if isinstance(entry, dict) else None
        papers += [found] if isinstance(found, str) else list(found or [])
        if isinstance(entry, dict) and entry.get('tool'):
            tools.append(str(entry['tool']))
    return ', '.join(dict.fromkeys(_paper_name(k) for k in papers)) or ', '.join(dict.fromkeys(tools))


def reading_name(measure_entry, tag):
    """The human name of a reading tag, as the cards name it: the option's `short` (else the first clause of its `says`) and its
    source (`(Gu 2026)`); a leave-out as `without <sample>`; a test as its name beside the default test; a tag the measure does not
    declare as its words (`switch reference = adjacent`). The tag itself is never the name."""
    axis, _, option = str(tag).partition(':')
    if axis == 'leave_out':
        return f"without {option.removeprefix('without_')}"
    if axis == 'test':
        return f"{option.replace('_', ' ')} test beside the default test"
    chosen = next((o for o in (((measure_entry or {}).get('readings') or {}).get(axis) or {}).get('options') or []
                   if o.get('name') == option), None)
    if not chosen:
        return f"{axis.replace('_', ' ')} = {option.replace('_', ' ')}" if option else axis.replace('_', ' ')
    name = chosen.get('short') or re.split(r'[;(,]', chosen.get('says') or option, 1)[0].strip(' ,') or option
    name = name if len(name) <= NAME_CHARS else name[:NAME_CHARS].rsplit(' ', 1)[0] + ' ...'
    source = _source_name(chosen.get('source'))
    return f"{name} ({source})" if source and source.split(',')[0].lower() not in name.lower() else name


def _verdict_map(rows):
    return {tuple(r.get(k) or '' for k in VERDICT_KEY): r['today_verdict'] for r in rows if r.get('today_verdict')}


def _flips(primary, rows):
    """[(row, primary verdict)] the rows whose verdict differs from the primary's for the same contrast; the number compared."""
    base, flips, compared = _verdict_map(primary), [], 0
    for row in rows:
        key = tuple(row.get(k) or '' for k in VERDICT_KEY)
        if row.get('today_verdict') and key in base:
            compared += 1
            if row['today_verdict'] != base[key]:
                flips.append((row, base[key]))
    return flips, compared


def _flip_text(row, was):
    who = f"{row.get('condition') or '?'} vs {row['reference']}" if row.get('reference') else str(row.get('condition') or '?')
    what = ' '.join(x for x in (row.get('quantity'), row.get('region')) if x)
    return f"{who}{' ' + what if what else ''}: {was} -> {row['today_verdict']}"


def _grouped_line(measure, axis, tags, entry, delivery_note, measure_entry):
    """One line for all the readings of an axis whose members come from the data (every left-out sample, every replicate; any axis with
    more than GROUPED_AFTER readings): how many, whether any verdict differs from the primary (naming the member that flips it),
    and the tables. The rows stay in the tables."""
    primary = [r for r in entry['contrasts'] if (r.get('reading') or 'primary') == 'primary']
    names = [reading_name(measure_entry, t) for t in tags]
    if axis == 'leave_out':
        title = f"{len(tags)} leave-one-out readings"
        members = ', '.join(names)
    else:
        says = ((((measure_entry or {}).get('readings') or {}).get(axis) or {}).get('says') or axis.replace('_', ' '))
        title = f"{len(tags)} readings of \"{says}\""
        members = ', '.join(names[:GROUPED_AFTER]) + (f", … {len(names) - GROUPED_AFTER} more" if len(names) > GROUPED_AFTER else '')
    flipped, compared = [], 0
    for tag, name in zip(tags, names):
        flips, n = _flips(primary, [r for r in entry['contrasts'] if r.get('reading') == tag])
        compared += n
        if flips:
            flipped.append((name, flips, n))
    if not _verdict_map(primary):
        said = 'the measure gives no verdict, so none can differ; the levels of each reading are in the tables'
    elif not compared:
        said = 'no verdict of a reading could be matched to the primary\'s'
    elif not flipped:
        said = f"no verdict differs from the primary ({compared} compared)"
    else:
        said = '; '.join(f"{name} changes {len(flips)} of {n} verdicts ({'; '.join(_flip_text(r, was) for r, was in flips[:2])}"
                         f"{f'; {len(flips) - 2} more' if len(flips) > 2 else ''})" for name, flips, n in flipped[:3])
        said += f"; {len(flipped) - 3} more readings change verdicts" if len(flipped) > 3 else ''
        said = f"{len(flipped)} of {len(tags)} change a verdict from the primary: " + said
    paths = ', '.join(delivery_note(p) for p in (entry.get('contrasts_path'), entry.get('levels_path')) if p)
    return f"- {measure}, {title} ({members}): {said} | {paths} " + ' '.join(f'reading={t}' for t in tags)


def _reading_lines(measure, tags, entry, delivery_note, measure_entry=None):
    """The lines of one measure's readings: the primary, each declared alternative on its own line, and one line for each axis that
    is leave-one-out or has more than GROUPED_AFTER readings."""
    by_axis = {}
    for tag in tags:
        if tag != 'primary':
            by_axis.setdefault(str(tag).partition(':')[0], []).append(tag)
    out = [_reading_line(measure, 'primary', entry, delivery_note, measure_entry)] if 'primary' in tags else []
    for axis, members in by_axis.items():
        if axis == 'leave_out' or len(members) > GROUPED_AFTER:
            out.append(_grouped_line(measure, axis, members, entry, delivery_note, measure_entry))
        else:
            out += [_reading_line(measure, tag, entry, delivery_note, measure_entry) for tag in members]
    return out


def _reading_line(measure, tag, entry, delivery_note, measure_entry=None):
    levels = [r for r in entry['levels'] if (r.get('reading') or 'primary') == tag]
    contrasts = [r for r in entry['contrasts'] if (r.get('reading') or 'primary') == tag]
    rows = [*levels, *contrasts]
    where = []
    if contrasts:
        where.append(entry.get('contrasts_path'))
    if levels:
        where.append(entry.get('levels_path'))
    where = ', '.join(delivery_note(p) for p in where if p)
    # the headline first: the contrasts with their verdict, margin and the spread they were measured against, whole genome first,
    # then the levels of each condition, then how many rows there are
    texts = [_contrast_text(r) for r in contrasts] + [_level_text(r) for r in levels]
    valued = [t for t in texts if not t.endswith(': no value')]
    if len(texts) <= SHOWN_ROWS:
        body = '; '.join(texts)
    else:
        parts = []
        for noun, group, text in (('contrast', contrasts, _contrast_text), ('level', levels, _level_text)):
            named, rest = _headline(group, text)
            if named:
                parts.append(f"{noun}s: " + '; '.join(named) + (f"; {rest} more {noun} rows" if rest else ''))
            elif group:
                parts.append(f"{len(group)} {noun} rows, none with a value")
        quantities = list(dict.fromkeys(r.get('quantity') for r in rows if r.get('quantity')))
        regions = {r.get('region') for r in rows if r.get('region')}
        counts = [f'{len(contrasts)} contrast rows' if contrasts else '', f'{len(levels)} level rows' if levels else '']
        count = ' and '.join(c for c in counts if c)
        if len(valued) < len(texts):
            count += f" ({len(valued)} with a value)"
        if quantities:
            count += f", {len(quantities)} quantit{'y' if len(quantities) == 1 else 'ies'} ({', '.join(quantities[:3])}{', …' if len(quantities) > 3 else ''})"
        if regions:
            count += f", {len(regions)} region{'s' if len(regions) != 1 else ''}"
        body = '. '.join(parts + [f'in all {count}'])
    flags = _flag_kinds(rows)
    flag_text = ''
    if flags:
        shown = [f"{k} ×{n}" for k, n in flags.most_common(FLAG_KINDS_SHOWN)]
        more = len(flags) - FLAG_KINDS_SHOWN
        flag_text = f" [flags: {', '.join(shown)}{f', +{more} kinds' if more > 0 else ''}]"
    label = 'primary reading' if tag == 'primary' else f'reading {reading_name(measure_entry, tag)} [{tag}]'
    return f"- {measure}, {label}: {body}{flag_text} | {where} reading={tag}"


def failure_line(receipt, measure, by):
    """One line for a measure the run could not give: `failed` with the first line of what the step said and how many later steps
    it took out, or `unavailable` with what the data lacks. None for a measure that was delivered."""
    result = by.get('result')
    if result == 'failed':
        rows = [f for f in receipt.get('failed_steps') or [] if measure in (f.get('measures') or [f.get('item')])]
        reason = _cell((rows[0].get('reason') or rows[0].get('error') or '').split('\n')[0]) if rows else ''
        reason = reason if len(reason) <= 200 else reason[:197] + '...'
        later = sum(len(f.get('left_out') or []) for f in rows)
        return (f"failed: {reason or 'the step failed'} ({len(rows)} step{'s' if len(rows) != 1 else ''} failed"
                + (f", {later} later step{'s' if later != 1 else ''} did not run" if later else '') + ')')
    if result == 'unavailable':
        return f"unavailable: {by.get('result_reason') or by.get('reason') or 'the data cannot feed it'}"
    return None


def answer_sheet(receipt, destination, tables=None, measures=None, notes=None):
    """ANSWER.md: one block per asked part, in the order asked."""
    destination = Path(destination)
    tables = summary_tables(receipt, destination) if tables is None else tables
    measures = measures or {}
    readings = readings_of(tables)
    folder = _folder(receipt)
    note = lambda p: _rel(receipt, p)
    run_name = receipt['query']['name']
    out = [f"# Answer sheet: {run_name} ({receipt['run_id']})",
           'Every reading the engine computed for each part you asked. Each goes into your answer, or your answer says why not.',
           'Source of each line: table and reading (a reading line gives its name and source, then its tag in brackets: the tag is what '
           'reading= selects in the tables, which are in the file named, in the run folder); '
           'the card of a measure: cards/<measure>.md; every table: tables/INDEX.tsv.', '']
    used, not_answered = set(), []
    parts = parts_of(receipt)
    for number, row in enumerate(parts, 1):
        names = row['measures']
        out.append(f'## Part {number}: "{row["part"]}"' + (f"  (measures: {', '.join(names)})" if names else ''))
        if not names:
            out.append(f"- no measure was given for this part ({row.get('reason') or row.get('status') or 'not planned'}).")
            not_answered.append((number, row))
            out.append('')
            continue
        said = 0
        for measure in names:
            used.add(measure)
            title = (measures.get(measure) or {}).get('title')
            entry = tables.get(measure)
            by = (row.get('by_measure') or {}).get(measure) or {}
            failed = failure_line(receipt, measure, by)
            if failed:
                out.append(f"- {measure}{f' ({title})' if title else ''}: {failed}")
                said += bool(entry and readings.get(measure))      # a failed measure with rows from another step still answers
                if entry and readings.get(measure):
                    out.extend(_reading_lines(measure, readings[measure], entry, note, measures.get(measure)))
            elif entry and readings.get(measure):
                lines = _reading_lines(measure, readings[measure], entry, note, measures.get(measure))
                out.extend(lines)
                said += len(lines)
            elif by.get('result') in ('delivered', 'partial') or by.get('status') == 'planned':
                out.append(f"- {measure}{f' ({title})' if title else ''}: no summary rows; its numbers are in cards/{measure}.md "
                           f"and its tables (tables/INDEX.tsv, measure={measure}).")
                said += 1
            else:
                why = by.get('reason') or by.get('result') or by.get('status') or row.get('reason') or 'not planned'
                out.append(f"- {measure}{f' ({title})' if title else ''}: not delivered ({why}).")
        if not said:
            not_answered.append((number, row))
        flagged = _flag_kinds([r for m in names for r in [*(tables.get(m) or {}).get('levels', []), *(tables.get(m) or {}).get('contrasts', [])]])
        out.append('Flags on these numbers: ' + (', '.join(f'{k} ×{n}' for k, n in flagged.most_common(FLAG_KINDS_SHOWN)) if flagged else 'none')
                   + '; the data notes are in data-notes.tsv.')
        out.append('')
    other = [m for m in tables if m not in used]
    if other:
        out.append('## Computed beside the parts')
        for measure in other:
            out.extend(_reading_lines(measure, readings[measure], tables[measure], note, measures.get(measure)))
        out.append('')
    out.append('## Not answered')
    if not_answered:
        out += [f'- part {n} "{r["part"]}": ' + (r.get('reason') or r.get('status') or 'no measure answers it')
                + '. Compute it with your own step or another measure.' for n, r in not_answered]
    else:
        out.append('- every asked part has at least one reading above.')
    out.append('')
    count, kinds = _note_summary(notes if notes is not None else data_notes(receipt))
    out += ['## Data flags (one line each; the rows are in data-notes.tsv)']
    out += [f'- {n} rows like: {text}' for text, n in kinds[:KINDS_SHOWN]] or ['- none']
    if len(kinds) > KINDS_SHOWN:
        out.append(f'- … {len(kinds) - KINDS_SHOWN} more kinds ({count} rows in all)')
    return '\n'.join(out) + '\n'


# ---- data notes ---------------------------------------------------------------------------------------------------------

def _note_row(kind, text, samples=(), chroms=(), measures=(), effect=''):
    return dict(kind=kind, samples=';'.join(map(str, samples)), chroms=';'.join(map(str, chroms)),
                measures=';'.join(map(str, measures)), effect=effect,
                text=re.sub(r'\s+', ' ', str(text)).strip())


def _names_in(text, names):
    return [n for n in names if n and re.search(r'(?<![\w.-])' + re.escape(str(n)) + r'(?![\w.-])', text)]


def data_notes(receipt):
    """[{kind, samples, chroms, measures, effect, text}]: what the selection leaves out and what the data lacked, from the
    receipt's notes (dataset_notes, preconditions, skipped, unmet needs, single sample, replicates, pairing). A sample or a
    chromosome is named when its name stands in the note's words."""
    samples = sorted({str(job.get('sample')) for job in receipt.get('steps') or [] if job.get('sample')}
                     | {s for row in receipt.get('coverage_ledger') or [] for s in (row.get('samples') or []) if isinstance(s, str)})
    values = {p['name']: p['value'] for p in (receipt.get('how') or {}).get('params', [])}
    chroms = [str(c) for c in values.get('chroms') or []]
    rows = []
    for text in receipt.get('dataset_notes') or []:
        rows.append(_note_row('data', text, _names_in(text, samples), _names_in(text, chroms)))
    for r in receipt.get('preconditions') or []:
        rows.append(_note_row(r.get('effect') or 'precondition',
                              f"{r.get('item')}: needs {r.get('needs')}, {r.get('condition')} has {len(r.get('samples') or [])}"
                              + (f"; to meet it: {r['fix']}" if r.get('fix') else ''),
                              r.get('samples') or [], (), [r.get('item')] if r.get('item') else [], r.get('effect') or ''))
    for r in receipt.get('skipped') or []:
        rows.append(_note_row('skipped', f"{r.get('item')}: needs {r.get('needs')}, has {r.get('has')}; "
                                         f"not available: {', '.join(map(str, r.get('unavailable') or []))}",
                              (), (), [r.get('item')] if r.get('item') else [], 'skipped'))
    for r in receipt.get('unmet_needs') or []:
        rows.append(_note_row('unmet_need', f"{r.get('item')}: needs {r.get('needs')}, {r.get('has')}",
                              (), (), [r.get('item')] if r.get('item') else [], 'not evaluable'))
    for r in receipt.get('switched_single') or []:
        rows.append(_note_row('switched_off', f"{r.get('param')}: {r.get('why')}", (), (), (), 'switched off'))
    if receipt.get('single_sample'):
        r = receipt['single_sample']
        rows.append(_note_row('single_sample', f"one sample selected ({r.get('sample')}): steps that compare samples do not apply",
                              [str(r.get('sample'))], (), (), 'left out'))
    for r in receipt.get('replicate_notes') or []:
        rows.append(_note_row('replicates_unverified', f"{r.get('condition')}: {'; '.join(map(str, r.get('why') or []))}",
                              r.get('samples') or [], (), (), 'treated as replicates'))
    for r in receipt.get('pairing_notes') or []:
        rows.append(_note_row('pairing', json.dumps(r, ensure_ascii=False, default=str), (), (), (), r.get('kind') or ''))
    return rows


def _template(text, names):
    """A note's words with its sample and chromosome names and numbers taken out: rows of one kind share it."""
    for name in sorted((n for n in names if n), key=len, reverse=True):
        text = re.sub(r'(?<![\w.-])' + re.escape(str(name)) + r'(?![\w.-])', '<name>', text)
    return re.sub(r'\d[\d,.]*', '#', text)


def _note_summary(rows):
    """(rows, [(a kind's words, its rows)] most frequent first)."""
    names = {n for r in rows for key in ('samples', 'chroms') for n in r[key].split(';') if n}
    kinds = Counter(_template(r['text'], names)[:140] for r in rows)
    return len(rows), kinds.most_common()


def data_notes_tsv(rows):
    return _tsv(['kind', 'samples', 'chroms', 'measures', 'effect', 'text'], rows)


# ---- tables, limits, methods --------------------------------------------------------------------------------------------

def tables_index(receipt, destination, measures=None):
    """tables/INDEX.tsv: one row per delivered table of a measure (receipt.delivers) the delivery holds."""
    folder = _folder(receipt)
    files = (receipt.get('delivery_info') or {}).get('files') or {}
    part_of = {}
    for row in parts_of(receipt):
        for m in row['measures']:
            part_of.setdefault(m, row['part'])
    rows = []
    for item in receipt.get('delivers') or []:
        paths = item.get('paths') or ([item['path']] if item.get('path') else [])
        for path in paths:
            if path not in files:
                continue
            rows.append(dict(path=_rel(receipt, path), measure=item.get('measure') or '', part=part_of.get(item.get('measure'), ''),
                             holds=item.get('quantity') or '', key_columns=','.join((item.get('columns') or [])[:8]),
                             rows=_count_lines(Path(destination) / path) if str(path).endswith(('.tsv', '.csv')) else ''))
    return _tsv(['path', 'measure', 'part', 'holds', 'key_columns', 'rows'], rows)


def limit_text(x):
    if isinstance(x, dict):
        return (f"(when {x['when']}) " if x.get('when') else '') + str(x.get('text', x))
    return str(x)


def limits_md(receipt, measures=None):
    """LIMITS.md: the template's limits (the ones that always hold, then the conditional ones), what this run stated it
    could not do, and each delivered measure's own limits."""
    limits = (receipt.get('query') or {}).get('limits') or []
    conditional = lambda x: bool(x.get('when')) if isinstance(x, dict) else str(x).startswith('(when ')
    always = [limit_text(x) for x in limits if not conditional(x)]
    cond = [limit_text(x) for x in limits if conditional(x)]
    out = [f"# Limits of {receipt['query']['name']} ({receipt['run_id']})", '',
           'The limits that hold on every card, then those that hold under a stated condition (check the condition against this '
           "run's values), then what this run could not do, then each measure's own limits.", '', '## Hold on every card']
    out += [f'- {x}' for x in always] or ['- none registered']
    out += ['', '## Hold under a stated condition'] + ([f'- {x}' for x in cond] or ['- none'])
    from .delivery_summary import run_stated_limits
    stated = run_stated_limits(receipt)
    if stated:
        out += ['', '## Stated by this run (what it could not do on this data)'] + [f'- {x}' for x in stated]
    from .delivers import delivered_measures
    for measure in delivered_measures(receipt.get('delivers') or []):
        own = (measures or {}).get(measure, {}).get('limits') or []
        if own:
            out += ['', f'## {measure}'] + [f'- {limit_text(x)}' for x in own]
    return '\n'.join(out) + '\n'


def readme_sections(text):
    """[(heading, block text)] of a README: the lines before the first `## ` are heading ''."""
    blocks, head, lines = [], '', []
    for line in text.split('\n'):
        if line.startswith('## '):
            blocks.append((head, '\n'.join(lines)))
            head, lines = line[3:].strip(), [line]
        else:
            lines.append(line)
    blocks.append((head, '\n'.join(lines)))
    return blocks


def methods_md(readme_text, given_lines=()):
    section = next((b for h, b in readme_sections(readme_text) if h == 'Methods'), '## Methods\n')
    out = [f"# Methods of this run", '', section.rstrip(), '']
    definitions = next((b for h, b in readme_sections(readme_text) if h == 'Definitions behind each output'), '')
    if definitions:
        out += [definitions.rstrip(), '']
    if given_lines:
        out += ['## Values given by the caller and the dataset', *given_lines, '']
    return '\n'.join(out)


def cite_md(readme_text):
    section = next((b for h, b in readme_sections(readme_text) if h == 'Cite'), '## Cite\n')
    return '# How to cite this run\n\n' + section.rstrip() + '\n'


def short_trust(receipt, notes, readme_trust):
    """The README's "How far to trust it" under layered: one line per check with counts, the counts of limits and notes,
    and the file the long text moved to."""
    out = ['## How far to trust it']
    checks = [c for c in receipt.get('checks') or [] if c.get('check') != 'delivered_tables']
    if checks:
        counts = Counter(c['result'] for c in checks)
        out.append('Checks on the inputs and steps: ' + ', '.join(f'{n} {k}' for k, n in sorted(counts.items())) + '.')
        per = {}
        for c in checks:
            per.setdefault(c['check'], Counter())[c['result']] += 1
        out += [f"- {name}: " + ', '.join(f'{n} {k}' for k, n in sorted(c.items())) for name, c in per.items()
                if set(c) != {'pass'}]
    else:
        out.append('No checks were recorded for this run; nothing is taken as passed.')
    count, kinds = _note_summary(notes)
    out.append(f"Data notes: {count} rows in data-notes.tsv ({len(kinds)} kinds).")
    limits = (receipt.get('query') or {}).get('limits') or []
    out.append(f"Limits: {len(limits)} registered for this analysis, in LIMITS.md (each measure's own are on its card).")
    out.append('The full text of this section, with every check line and the depth lines: TRUST.md.')
    out.append('')
    return '\n'.join(out)


def layered_readme(receipt, classic_text, notes):
    """(the README under layered, TRUST.md text): the same sections in the same order, a pointer to ANSWER.md under the
    answer, and the trust section shortened to counts."""
    blocks = readme_sections(classic_text)
    trust = next((b for h, b in blocks if h == 'How far to trust it'), None)
    pieces = []
    for head, block in blocks:
        if head == 'How far to trust it':
            pieces.append(short_trust(receipt, notes, block))
        elif head == 'Answer':
            block = block.replace('Every number behind these lines, the ruler each verdict uses and all limits: cards.md.',
                                  'Every reading per part, with its table row: ANSWER.md. Every card: cards/ (index: cards.md).')
            block = '## Answer\nEvery reading per asked part, with its table row: ANSWER.md.' + block[len('## Answer'):]
            pieces.append(block)
        else:
            pieces.append(block)
    text = '\n'.join(pieces)
    return text, ('# How far to trust it (the full text)\n\n' + trust.split('\n', 1)[1].lstrip('\n')) if trust else ''


# ---- cards --------------------------------------------------------------------------------------------------------------

def cards_files(receipt):
    """{cards/<measure>.md: the card as detail(section="cards", measure=...) returns it}."""
    full = (receipt.get('card_details') or {}).get('measures') or {}
    return {f'cards/{name}.md': text.rstrip('\n') + '\n' for name, text in full.items()}


def cards_index(receipt):
    """The text of cards.md under layered: where each card is, with its first line (the verdict) beside it."""
    details = receipt.get('card_details') or {}
    heads = details.get('headlines') or {}
    out = [f"Cards of {receipt['query']['name']} ({receipt['run_id']}): one file per measure in cards/ (the card text is as "
           f"detail(run_id={receipt['run_id']!r}, section=\"cards\", measure=<name>) returns it). {details.get('legend', '')}".rstrip(), '']
    for name, text in (details.get('measures') or {}).items():
        head = heads.get(name) or {}
        out.append(f"- cards/{name}.md ({len(text)} characters)" + (f": {head['verdict']}" if head.get('verdict') else ''))
    return '\n'.join(out) + '\n'


# ---- the reply ----------------------------------------------------------------------------------------------------------

def reply_info(receipt, answer_text, notes, tables, files):
    """What the layered `run` reply needs, kept in delivery_info.layered (a reply reads the result of the run, not the
    receipt): the files written, the size of ANSWER.md, one phrase per part and the counts of the data notes."""
    readings = readings_of(tables)
    parts = []
    for number, row in enumerate(parts_of(receipt), 1):
        names = row['measures']
        count = sum(len(readings.get(m, [])) for m in names)
        if not names:
            parts.append(f'{number} {row["part"]} — not answered')
        else:
            parts.append(f'{number} {row["part"]} — {len(names)} measure{"s" if len(names) != 1 else ""}, '
                         f'{count} reading{"s" if count != 1 else ""}')
    count, kinds = _note_summary(notes)
    return dict(files=sorted(files), answer_chars=len(answer_text), parts=parts, note_rows=count, note_kinds=len(kinds))


def run_reply(value):
    """The lines of the layered `run` reply after the status line: where to start, the parts with their counts, the data
    notes in counts and the files behind them. None for a run that did not write the layered files."""
    info = (value.get('delivery_info') or {}).get('layered')
    if not info or not value.get('delivery_folder'):
        return None
    folder, run_id = value['delivery_folder'], value['run_id']
    lines = [f"Read {folder}/ANSWER.md first ({_size(info['answer_chars'])}): every reading per asked part, with its table row.",
             'Every reading for a part goes into the answer, or the answer says why not.']
    if info['parts']:
        lines.append('Parts: ' + ' | '.join(info['parts']))
    lines.append(f"Data flags: {info['note_rows']} rows in {folder}/data-notes.tsv ({info['note_kinds']} kinds); "
                 f"limits: {folder}/LIMITS.md; cards: {folder}/cards/; tables: {folder}/tables/INDEX.tsv")
    lines.append(f'Same through detail: detail(run_id={run_id!r}, section="cards"|"table"|"limits"|"methodology"|…)')
    return lines


# ---- the plan -----------------------------------------------------------------------------------------------------------

def _step_row(line):
    head, _, rest = line.partition(' = ')
    jobs = re.search(r'×(\d+)\s*$', line)
    action = rest.split('(', 1)[0].strip()
    return dict(step=head.strip(), block=head.split('.', 1)[0], action=action, jobs=jobs.group(1) if jobs else '1', line=line)


def plan_files(value, record):
    """{relative name: text} of `plan/<plan_id>/`: STEPS.tsv (one row per step of the plan page), PARAMETERS.tsv (every
    resolved parameter of the plan record with its source) and LIMITS.md."""
    steps = [_step_row(line) for line in value.get('plan') or []]
    rows = (record or {}).get('resolution') or []
    columns = list(dict.fromkeys(k for r in rows for k, v in r.items() if not isinstance(v, (list, dict)) or k in ('value', 'alternatives', 'source')))
    first = [c for c in ('name', 'value', 'from', 'origin', 'level', 'default') if c in columns]
    columns = first + [c for c in columns if c not in first]
    limits = (((record or {}).get('receipt') or {}).get('query') or value.get('query') or {}).get('limits') or []
    plan_id = value.get('plan_id') or 'plan'
    text = [f'# Limits this template registers for {plan_id} (all; a "(when …)" one holds when its condition does, check it '
            "against this plan's values)", ''] + [f'- {limit_text(x)}' for x in limits]
    return {'STEPS.tsv': _tsv(['step', 'block', 'action', 'jobs', 'line'], steps),
            'PARAMETERS.tsv': _tsv(columns, rows),
            'LIMITS.md': '\n'.join(text) + '\n'}


# ---- server and tool text -----------------------------------------------------------------------------------------------
# What the agent reads about where results are (server instructions, the `run` and `detail` descriptions) is fixed when the
# server starts, so presentation: layered is read there. Classic keeps its bytes: these replace text only under layered, each
# replacement of exact text that must stand in the original (a text that drifted is a startup error, not a silent miss).

RESULTS_SENTENCE = ('A run writes its results as files in the result folder; start with ANSWER.md (every reading per asked '
                    'part, with its table row). detail reads the same files.')

TOOL_TEXT = {
    'run': [('deliverables gives a readable bounded summary per file, methodology the methods actually used and the checks, '
             'judgment where to fill in the judgment, and basis can be cited directly',
             'the reply names the result folder and its ANSWER.md (every reading per asked part, with its table row and '
             'flags); cards/, tables/INDEX.tsv, data-notes.tsv, LIMITS.md and METHODS.md are listed there')],
    'detail': [('the whole page is the delivery file cards.md', 'each card is also the file cards/<measure>.md'),
               ('; it costs less than reading the tables (', ' ('),
               ('; it costs less than cat on the whole table.', '.')],
}
TOOL_APPEND = {'detail': ' Every section detail gives is also a file in the result or plan folder; read whichever suits you.'}


def is_layered():
    from hicagent_config import Config
    return Config().presentation == 'layered'


def _replace(text, pairs):
    for old, new in pairs:
        if old not in text:
            raise ValueError(f'presentation layered: the text {old!r} is not in the text it replaces')
        text = text.replace(old, new, 1)
    return text


def tool_description(name, text):
    """A tool's description under layered (the text as it is under classic otherwise)."""
    if not is_layered() or name not in TOOL_TEXT:
        return text
    return _replace(text.rstrip('\n'), TOOL_TEXT[name]) + TOOL_APPEND.get(name, '')


def usage_text(usage):
    """The USAGE text (server instructions and describe(names=["usage"])) under layered: its closing sentence."""
    return _replace(usage, [('detail reads results.', RESULTS_SENTENCE)]) if is_layered() else usage


def flow_text(flow):
    """mcp_server.FLOW under layered."""
    return _replace(flow, [('detail reads the results. ', RESULTS_SENTENCE + ' ')]) if is_layered() else flow
