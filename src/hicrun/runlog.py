"""The run log: <work>/RUNLOG.md, one entry per call the agent makes (a measure, a comparison or a query), appended
when the call ends. The entry's text exists only in that file; the call, and `hic wait` when a call ends during the
wait, print one line naming the file, the entry number and its lines.
An entry starts with `## <number>. <kind> <name>[ (label <label>)], <HH:MM:SS> UTC`.

A call made inside another call writes no entry of its own: a measure inside a query (ledger caller = the query), the
equal-depth branch, a conversion or a remade input inside a measure. The outermost call's entry covers them.

The run log is written after the call's jobs and its ledger entry: nothing here enters a job key, a result folder's
name or a cached result.

A measure's entry: heading and folder; status (one line when nothing is wrong, otherwise each problem); changed
parameters with their defaults; findings of this call (method-note flags, the registered reading beside it, what its p
counts, what n counts); facts merged across samples; where its tables are.
A comparison's entry: the design and each contrast's primary test row; where the comparison table is.
A query's entry: status over its steps, the result answer block the query code supplies, where its tables are."""
import contextlib
import contextvars
import fcntl
import re
import sys
import time
from pathlib import Path

from hicrun import config, ledger

_ACTIVE = contextvars.ContextVar('hicrun_runlog_active', default=False)
HEADING = re.compile(r'^## (\d+)\. (\S+) ([^\s,]+)')
NUMBER = re.compile(r'(?<![A-Za-z_\d.])-?\d+(?:[.,]\d+)*(?:[eE][-+]?\d+)?%?')   # not the digits of chr13 or a name
FACTS_SHOWN = 20


def path(work=None):
    return Path(work or config.work()) / 'RUNLOG.md'


@contextlib.contextmanager
def call():
    """Yields True for the agent's own outermost call (it writes the entry), False for a call made inside another
    call or inside a query."""
    top = not _ACTIVE.get() and ledger.caller() == 'direct'
    if top:
        _start(path())                    # the file is there from the first call on, before any entry
    token = _ACTIVE.set(True)
    try:
        yield top
    finally:
        _ACTIVE.reset(token)


HEADER = ('# Run log\n\nOne entry per call (measure, compare, query), appended when the call ends. '
          'After each call, read its new entries.\n\n')


def _start(p):
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            if handle.tell() == 0:
                handle.write(HEADER)
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)


def entries(work=None):
    """[(number, kind, name)] of the entries in the run log, in order."""
    p = path(work)
    if not p.exists():
        return []
    out = []
    for line in p.read_text().splitlines():
        m = HEADING.match(line)
        if m:
            out.append((int(m.group(1)), m.group(2), m.group(3)))
    return out


def spans(work=None):
    """{number: (first line, last line)} of each entry in the run log (1-based, blank lines after it left out)."""
    p = path(work)
    if not p.exists():
        return {}
    lines = p.read_text().splitlines()
    starts = [(i, int(m.group(1))) for i, m in enumerate(map(HEADING.match, lines)) if m]
    out = {}
    for k, (i, number) in enumerate(starts):
        end = starts[k + 1][0] if k + 1 < len(starts) else len(lines)
        while end > i + 1 and not lines[end - 1].strip():
            end -= 1
        out[number] = (i + 1, end)
    return out


def pointer(number, name, work=None):
    first_last = spans(work).get(number)
    where = f', lines {first_last[0]}-{first_last[1]}' if first_last else ''
    return f'run log: {path(work)}, entry {number} ({name}){where}'


def write(kind, name, lines, work=None, out=None, label=None):
    """Append one entry (`lines` after its heading) and print the pointer line; returns the entry number."""
    p = path(work)
    p.parent.mkdir(parents=True, exist_ok=True)
    with p.open('a+') as handle:
        fcntl.flock(handle, fcntl.LOCK_EX)
        try:
            handle.seek(0)
            numbers = [int(m.group(1)) for m in map(HEADING.match, handle.read().splitlines()) if m]
            number = (numbers[-1] if numbers else 0) + 1
            if not numbers and handle.tell() == 0:
                handle.write(HEADER)
            heading = f'## {number}. {kind} {name}' + (f' (label {label})' if label else '') + time.strftime(', %H:%M:%S UTC', time.gmtime())
            handle.write('\n'.join([heading, *lines]).rstrip()
                         + '\n\n')
            handle.flush()
        finally:
            fcntl.flock(handle, fcntl.LOCK_UN)
    print(pointer(number, name, work), file=out or sys.stderr, flush=True)
    return number


def failed(kind, name, exc, work=None):
    """The entry of a call that raised: the error, so a call run in the background still ends with an entry."""
    text = ' '.join(str(exc).split())
    return write(kind, name, [f'Status: FAILED, nothing was written for this call: {type(exc).__name__}: {text[:2000]}'],
                 work)


# ------------------------------------------------------------------------------------------------- merging facts

def _template(text):
    return NUMBER.sub('#', text)


def _span(values):
    """One number slot over several facts: the value when all agree, else lowest-highest as written."""
    distinct = list(dict.fromkeys(values))
    if len(distinct) == 1:
        return distinct[0]

    def num(v):
        try:
            return float(v.rstrip('%').replace(',', ''))
        except ValueError:
            return float('nan')
    ordered = sorted(distinct, key=num)
    return f'{ordered[0]}-{ordered[-1]}'


def merge_facts(facts, samples=()):
    """[text] from [(sample or '', text)]: facts whose text is the same once numbers and sample names are set aside
    are printed once with the number of samples they hold for (numbers that differ as their range); facts that hold
    for fewer samples come first, so a fact about one map is not buried under one repeated for every map."""
    names = sorted({s for s in samples if s} | {s for s, _ in facts if s}, key=len, reverse=True)
    name_re = re.compile('|'.join(re.escape(n) for n in names)) if names else None
    groups = {}
    for sample, text in facts:
        text = ' '.join(str(text).split())
        bare = name_re.sub('<sample>', text) if name_re else text
        key = _template(bare)
        g = groups.setdefault(key, {'texts': [], 'samples': [], 'bare': []})
        g['bare'].append(bare)
        g['texts'].append(text)
        if sample and sample not in g['samples']:
            g['samples'].append(sample)
    out = []
    for key, g in groups.items():
        holders = g['samples']
        if len(holders) <= 1 and len(g['texts']) == 1:
            who = f'{holders[0]}: ' if holders else ''
            out.append((1, who + g['texts'][0]))
            continue
        slots = [NUMBER.findall(b) for b in g['bare']]
        parts = NUMBER.split(g['bare'][0])
        merged = parts[0]
        for i, rest in enumerate(parts[1:]):
            merged += _span([s[i] for s in slots if i < len(s)]) + rest
        if len(holders) > 1:
            shown = ', '.join(holders[:4]) + (f', +{len(holders) - 4} more' if len(holders) > 4 else '')
            who = f'{len(holders)} samples ({shown}): '
        else:
            who = f'{holders[0]}: ' if holders else ''
        out.append((len(holders), who + merged))
    out.sort(key=lambda x: x[0])     # stable: facts of fewer samples first, otherwise in order of appearance
    return [text for _, text in out]


# ------------------------------------------------------------------------------------------------- entries

def _size(bp):
    try:
        n = int(float(bp))
    except (TypeError, ValueError):
        return str(bp)
    return f'{n / 1e6:g} Mb' if n % 1_000_000 == 0 else f'{n / 1e3:g} kb' if n % 1000 == 0 else f'{n} bp'


def _g(x, digits=3):
    try:
        v = float(x)
    except (TypeError, ValueError):
        return str(x)
    return f'{v:.{digits}g}'


BALANCE_PROBLEM = re.compile(r'not converged|could not be converged|did not converge')
LEFT_OUT = re.compile(r'could not be converted|draw failed|map_depth failed|left out of the equal-depth')


def measure_problems(result):
    """(problems, fine, facts used) of a MeasureResult: failed jobs with their first error line, balancing recovered or
    not converged, a read layer finer than a map's resolution, maps left out; the depth ratio and whether equal depth
    was redone go into `fine` when nothing is wrong with them."""
    info = getattr(result, 'log', None) or {}
    problems, fine, used = [], [], set()
    errors = list(result.errors)
    for branch in list(getattr(result, 'equal_depth', []) or []) + list(getattr(result, 'beside', []) or []):
        errors += branch.errors
    if errors:
        firsts = list(dict.fromkeys(e.splitlines()[0] for e in errors))
        problems.append(f'{len(errors)} failed job(s): ' + '; '.join(firsts[:4])
                        + (f'; +{len(firsts) - 4} more on the measure card' if len(firsts) > 4 else ''))
    else:
        fine.append('no failed jobs')
    notes = [(s, t) for s, t in info.get('facts', [])]
    unconverged = [(s, t) for s, t in notes if BALANCE_PROBLEM.search(t)]
    left = [(s, t) for s, t in notes if LEFT_OUT.search(t)]
    for s, t in unconverged + left:
        problems.append(f'{s}: {t}' if s else t)
        used.add((s, t))
    if info.get('weights_line'):
        problems.append(info['weights_line'])
    if info.get('balance_note'):
        problems.append(info['balance_note'])
    if info.get('reads_ice') and not (unconverged or info.get('weights_line') or info.get('balance_note')):
        fine.append('maps balanced')
    if info.get('finer'):
        problems.append(f'the read layer {_size(info["resolution"])} is finer than the map resolution of '
                        + ', '.join(info['finer']) + ' (hic samples <dataset> --depth)')
    ratio = info.get('ratio')
    if ratio:
        text = f'depth ratio {_g(ratio["value"])} ({ratio["low"]} to {ratio["high"]} cis contacts)'
        equal = info.get('equal')
        if equal == 'redone':
            text += ', redone at equal depth (columns <name>_equal_depth)'
        elif equal == 'off':
            text += ', not redone at equal depth (depth_draws=1 redoes it)'
        fine.append(text)
    elif info.get('equal') == 'same':
        fine.append('the compared maps hold the same cis contacts')
    return problems, fine, used


def _status_line(problems, fine):
    if not problems:
        return ['Status: ' + '; '.join(fine) + '.']
    return ['Status:', *[f'- {p}' for p in problems], *([f'- {"; ".join(fine)}'] if fine else [])]


def measure_entry(result):
    info = getattr(result, 'log', None) or {}
    lines = [f'Folder: {result.folder}']
    problems, fine, used = measure_problems(result)
    lines += _status_line(problems, fine)
    if result.changed:
        lines.append('Changed parameters: ' + ', '.join(f'{k}={v["value"]!r} (default {v["default"]!r})'
                                                       for k, v in result.changed.items()))
    resolved = [x for x in result.params.get('_resolved') or []]
    if resolved:
        lines.append('Resolved: ' + '; '.join(resolved))
    findings = list(info.get('findings') or [])
    if findings:
        lines += ['Findings of this call:', *[f'- {x}' for x in findings]]
    facts = [(s, t) for s, t in info.get('facts', []) if (s, t) not in used]
    merged = merge_facts(facts, info.get('samples') or ())
    if merged:
        lines += ['Facts:', *[f'- {x}' for x in merged[:FACTS_SHOWN]]]
        if len(merged) > FACTS_SHOWN:
            lines.append(f'- +{len(merged) - FACTS_SHOWN} more on the measure card')
    lines.append(f'Tables: per-sample values table {result.values_path}; measure card {result.folder / "CARD.md"}')
    return lines


def primary_rows(rows):
    """Each contrast's primary row (or its first row when none is primary), in contrast order."""
    out = {}
    for r in rows:
        c = r.get('contrast', '')
        is_primary = str(r.get('primary', '')).lower() == 'true'
        if c not in out or (is_primary and str(out[c].get('primary', '')).lower() != 'true'):
            out[c] = r
    return list(out.values())


def test_row_text(r):
    """One primary test row: test, n and what n counts, effect, p, smallest p the design allows, q."""
    head = f'{r.get("contrast", "")}: {r.get("test", "") or "no test"}'
    n = f'n {r.get("n_reference", "")}/{r.get("n_condition", "")}' + (f' {r["p_counts"]}' if r.get('p_counts') else '')
    p = r.get('p', '')
    try:
        has_p = float(p) == float(p)
    except (TypeError, ValueError):
        has_p = False
    parts = [n, f'effect {_g(r.get("effect", ""))}']
    if has_p:
        parts += [f'p {_g(p)}', f'p floor {_g(r.get("p_floor", ""))}', f'q {_g(r.get("q_bh", ""))}']
    else:
        parts.append('no p' + (f' ({r["note"]})' if r.get('note') else ''))
    return f'{head}; ' + ', '.join(parts)


def design_line(design):
    units = '; '.join(f'{c} {len(u)}' for c, u in design['units'].items())
    pairs = len(design.get('pairs') or [])
    return (f'Design: units per condition {units}; strata {design.get("strata_field") or "none"}; registered pairs '
            f'{pairs}' + (f'; within {design["within"]}' if design.get('within') else '')
            + (f'; compared on {design["level"]}' if design.get('level') else '') + '.')


def compare_entry(result):
    design = result.design
    lines = [f'Folder: {result.folder}', design_line(design)]
    if design.get('unit_line'):
        lines.append(design['unit_line'])
    lines += ['Primary test per contrast (the test over the design; the other rows are in the comparison table):',
              *[f'- {test_row_text(r)}' for r in primary_rows(result.rows)]]
    lines.append(f'Tables: comparison table {result.path}; comparison card {result.folder / "CARD.md"}')
    return lines


def query_entry(result):
    steps = [(k, v) for k, v in (result.results or {}).items() if hasattr(v, 'errors') and hasattr(v, 'record')]
    problems, redone, ratios = {}, 0, []          # a problem several steps share is one line naming them
    for key, step in steps:
        p, _, _ = measure_problems(step)
        for x in p:
            problems.setdefault(x, []).append(key)
        info = getattr(step, 'log', None) or {}
        redone += info.get('equal') == 'redone'
        if info.get('ratio'):
            ratios.append(info['ratio']['value'])
    fine = [f'{len(steps)} steps, no failed jobs' if not any('failed job' in x for x in problems) else f'{len(steps)} steps']
    if ratios:
        fine.append(f'depth ratio up to {_g(max(ratios))}, {redone} step(s) redone at equal depth')
    problems = [f'{", ".join(dict.fromkeys(keys))}: {x}' for x, keys in problems.items()]
    lines = [f'Folder: {result.folder}', *_status_line(problems, fine)]
    answer = (getattr(result, 'answer', '') or '').strip()
    if answer:
        lines += ['', answer, '']
    values = result.folder / 'values.tsv'
    lines.append(f'Tables: ' + (f'per-sample values table {values}; ' if values.exists() else '')
                 + f'query report {result.folder / "REPORT.md"} (the same answer block, then every table)')
    return lines
