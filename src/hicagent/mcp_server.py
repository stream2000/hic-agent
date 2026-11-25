"""Three operations backed by the Python workspace API."""
import argparse
import asyncio
import csv
import hashlib
import json
import os
import re
import threading
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from mcp.types import CallToolResult, TextContent
from mcp.server.mcpserver import Context, MCPServer
from mcp.server.mcpserver.exceptions import ToolError
from hicagent import open_workspace
from hicagent.workspace.store import WorkspaceLocked
from hicagent.api import NO_RUN, PLAN_STEP_NOTE_SEPARATOR
from hicagent.planning import PAGE_BUDGET
from hicagent_config import Config

from .first_screen import first_screen

PROGRESS_INTERVAL = 60


def running_text(progress, now=None):
    """'; running: step (operator) 12 min, ...' for the jobs computing now (the progress line of a long call): the
    steps-done count does not move while one long job, e.g. an image step, runs."""
    now = now or datetime.now(timezone.utc)
    shown = []
    for job in (progress.get('running') or [])[:3]:
        seconds = max(0, int((now - datetime.fromisoformat(job['since'])).total_seconds()))
        shown.append(f"{job['step']} ({job['operator']}) {seconds // 60} min {seconds % 60:02d} s")
    more = len(progress.get('running') or []) - len(shown)
    text = f"; running: {', '.join(shown)}{f' and {more} more' if more > 0 else ''}" if shown else ''
    failed = progress.get('failed')
    if failed:
        text = (f"; FAILED: {failed['step']} ({failed['item']}): {failed['error'][:160]}; cancelled: {len(progress.get('cancelled') or [])} "
                f"steps that need it" + text)
    return text


async def wait_with_progress(ctx, call, receipt):
    task = asyncio.create_task(asyncio.to_thread(call))
    while not task.done():
        done, _ = await asyncio.wait({task}, timeout=PROGRESS_INTERVAL)
        if not done:
            # off the event loop: a read that waits out a writer's lock must not stall the server
            progress = (await asyncio.to_thread(receipt))["progress"]
            completed, total = progress["steps_done"], progress["steps_total"]
            await ctx.report_progress(completed, total, f"{completed}/{total} steps done{running_text(progress)}")
    return await task



LISTED = 20


def shaped(value):
    """Per-file listings grow with the number of delivered files; past LISTED entries the reply
    gives their count and where the full list is."""
    value = dict(value)
    info = value.get('delivery_info')
    if info and len(info.get('files', {})) > LISTED:
        value['delivery_info'] = {'files': len(info['files']), 'indexes': info.get('indexes'),
                                  'provenance': info.get('provenance'), 'hint': info.get('hint'),
                                  'preserved_files': info.get('preserved_files', []),
                                  'engine_records': info.get('engine_records', []), 'cards_files': info.get('cards_files', []),
                                  'readme_files': info.get('readme_files', []),   # the report line needs it at any file count
                                  **({'layered': info['layered']} if info.get('layered') else {})}   # the short layered reply reads it
        directories = sorted({str(Path(name).parent) for name in info['files']})
        value['delivery'] = f"Copied {len(info['files'])} files to the caller's working directory ({', '.join(directories[:LISTED])}); per-file list in index.json."
    basis = value.get('basis')
    if isinstance(basis, list) and len(basis) > LISTED:
        value['basis'] = {'entries': len(basis), 'in': sorted({b['provenance'] for b in basis}),
                          'hint': 'per-file source, object ID and sha256: the basis of the listed provenance.json files'}
    coverage = value.get('asset_coverage')
    if coverage and len(coverage['untracked_files']) > LISTED:
        value['asset_coverage'] = dict(coverage, untracked_files=coverage['untracked_files'][:LISTED],
                                       total=len(coverage['untracked_files']),
                                       full_list=value.get('receipt_path'))
    return value


from .step_names import plain as plain_step, scrub as scrub_steps, where_plain


def unavailable_lines(value):
    """Steps the data could not give (a job raised DataUnavailable: receipt["unavailable"]), said apart from the
    errors: a limit of the data is not a fault, and nothing the caller fixes in the call."""
    gone = [u for u in value.get('unavailable') or [] if not u.get('because')]
    if not gone:
        return []
    after = len(value.get('unavailable') or []) - len(gone)
    return (['Not available, a limit of the data (not an error; the rest is computed as usual):']
            + [f"- {plain_step(value, u['step'])}: {u['reason']}" for u in gone]
            + ([f"  ({after} step{'s' if after != 1 else ''} that needed these left out)"] if after else []))


def errors_lines(value):
    """A failed run states its errors before any delivery card; steps the data could not give follow apart."""
    lines = ['errors:']
    for error in value.get('errors') or []:
        error = {**error, 'where': where_plain(value, error.get('where'))} if value.get('step_owners') else error
        lines.append(' | '.join(f'{key}={error[key]}' for key in ('where', 'what', 'path', 'hint') if error.get(key))
                     + ''.join(f' | {k}={json.dumps(v, ensure_ascii=False)}' for k, v in error.items()
                               if k not in ('where', 'what', 'path', 'hint')))
    if value.get('hint'):
        lines.append('hint: ' + value['hint'])
    return lines + [''] + ([*unavailable_lines(value), ''] if value.get('unavailable') else [])


def partial_lines(value):
    """Name the failed quantities and their causes on the partial result page."""
    from .failure import failure_banner, grouped
    failed = grouped(value.get('failed_steps'))
    if value.get('status') != 'partial' or not failed:
        return []
    lines = [failure_banner(value)]
    for f in failed:
        n = len(f['steps'])
        lines.append(f"- {f['item']} failed" + (f" in {n} steps" if n > 1 else '') + f": {f['error']}"
                     + (f" ({f['left_out']} later step{'s' if f['left_out'] != 1 else ''} that needed it not run)" if f['left_out'] else ''))
    if value.get('without'):
        lines.append("The request with those measures omitted: " + value['without'])
    lines.append(f"Full record: detail(run_id={value['run_id']!r}, section=\"steps\").")
    return lines + ['']


def assembly_lines(check):
    """The compile-time assembly check on a stop page (compiler.assembly_mismatch): which sets do not match the
    matrices' assembly, and the fix."""
    lines = [f"- Not computed: {check['line']}.", f"  To fix: {check['hint']}."]
    if check.get('past_end'):
        lines.append(f"  accept=[\"assembly\"] does not apply: rows of {', '.join(check['past_end'])} start past a "
                     f"chromosome end of the matrices, so no position on {check['matrices']} holds them as given.")
    return lines


SKELETON_MAX = 400


def own_step_skeleton(value):
    """`A script step reads the same inputs: {skeleton}` for a page about one measure, else None: the minimal flow call in
    the format of the script template (describe(names=["script"])), derived from the compiled plan: the measure's include
    with the inputs the plan resolved, by name (the caller's first, then the data's and the dataset's), the ones still
    missing as <…> placeholders, then the script step that reads its output. At most SKELETON_MAX characters: the resolved inputs that do not fit are left out and the skeleton ends with …"""
    measures = (((value.get('composed') or {}).get('request') or {}).get('measures')
                or list(((value.get('query') or {}).get('measure_outputs') or {})))
    if len(measures) != 1:
        return None
    missing = [e['where'].removeprefix('params.') for e in value.get('errors') or [] if e.get('where', '').startswith('params.')]
    missing += [n['param'] for n in value.get('needs') or [] if n.get('param')]
    resolved = [r for r in (value.get('how') or {}).get('params') or [] if isinstance(r, dict) and r.get('name') != 'measures']
    order = {'caller': 0, 'data': 1, 'dataset': 1}
    resolved.sort(key=lambda r: order.get(r.get('from'), 2))
    params = {name: '<…>' for name in dict.fromkeys(missing)}
    shown = [r for r in resolved if r['name'] not in params and r.get('from') in order and r.get('value') not in (None, [], {}, '')]

    def render(items):
        return json.dumps({'steps': [{'include': {'measure': measures[0]}, 'as': 'm', 'params': items},
                                     {'id': 'own', 'script': 'scripts/own.py', 'in': {'source': 'm.<…>'}}]},
                          ensure_ascii=False, separators=(',', ':'))

    for row in shown:        # the caller's values first, then the data's: as many as fit, the rest left out
        if len(render({**params, row['name']: row['value']})) > SKELETON_MAX - 1:     # room for the …
            return render(params) + '…'
        params[row['name']] = row['value']
    skeleton = render(params)
    return skeleton if len(skeleton) <= SKELETON_MAX else skeleton[:SKELETON_MAX - 1] + '…'


def needs_page(value):
    """A run that did not compile: only what to change and how (user note 23). The values that did
    resolve stay in the receipt (detail) and are not repeated; the agent re-runs the same call fixed."""
    name = (value.get('query') or {}).get('name')
    stopped = any(c['check'] == 'assembly' and c['result'] == 'mismatch' and not c.get('accepted')
                  for c in value.get('checks') or [])
    from .input_matching import attached
    matched = value.get('inputs_matched') or {}
    drafts = [e['draft'] for e in value.get('errors') or [] if e.get('draft')]
    if drafts:   # a sample sheet drafted from a count matrix (sample_sheet_draft): the draft is the page
        sets = ', '.join(e['where'].split('.')[1] for e in value.get('errors') or [] if e.get('draft'))
        return '\n\n'.join([f"Not run yet: a sample sheet was drafted for {sets}; check it and declare it | {value['run_id']}", *drafts])
    lines = [f"{'Not run' if stopped else 'Not run yet, a value or input is missing'}: {name} | {value['run_id']}"
             + (' | nothing was computed: input coordinates and the matrices\' genome assembly do not match' if stopped else ''),
             *(f'Data: {n}' for n in value.get('dataset_notes') or []), 'To change:']
    from .compiler import NO_NEW_FILES
    said_files = False
    for e in [e for e in value.get('errors') or [] if not e.get('folded_into')]:     # a folded one is on the receipt only
        # what the caller needs to fix it is always shown (the bad rows, an example, the missing columns); the rest
        # of an error's fields only when it has no hint; a consequence of this error is said once ("then")
        shown = ('missing', 'n_rows', 'rows', 'example', 'expected', 'actual')
        extra = {k: v for k, v in e.items() if k not in ('where', 'what', 'hint', 'then') and (not e.get('hint') or k in shown)}
        if e.get('line'):      # an input with no object in this dataset: every source it accepts (input_sources)
            lines.append('- ' + e['line'])
            lines += [f'  {text}' for text in attached(matched, e.get('where'), str(e.get('hint') or ''))]
            continue
        lines.append(f"- {where_plain(value, e['where'])}: {e['what']}" + (f" ({json.dumps(extra, ensure_ascii=False)})" if extra else '')
                     + (f" → {e['hint']}" if e.get('hint') else ''))
        lines += [f'  {text}' for text in attached(matched, e.get('where'), str(e.get('hint') or ''))]
        if e.get('then'):
            lines.append(f"  {e['then']}")
        if e.get('where', '').startswith('external_sets.') and not said_files:     # a file that failed to read or import
            lines.append(f"  {NO_NEW_FILES}")
            said_files = True
    from .compiler import required_text
    for n in value.get('needs') or []:
        if 'param' in n:
            lines.append('- ' + required_text(n['param'], n)
                         + ''.join(f"; {k}={json.dumps(v, ensure_ascii=False)}" for k, v in n.items()
                                   if k not in ('param', 'options', 'means', 'set_type')))
            lines += [f'  {text}' for text in attached(matched, None, '', n.get('param'))]
        else:
            lines.append('- input required: ' + n.get('input', json.dumps(n, ensure_ascii=False))
                         + ''.join(f"; {k}={json.dumps(v, ensure_ascii=False)}" for k, v in n.items() if k != 'input'))
    for c in value.get('checks') or []:
        if c['result'] == 'mismatch' and not c.get('accepted'):
            if c['check'] == 'assembly':
                lines += assembly_lines(c)
                continue
            lines.append(f"- check {c['check']} mismatch: {c['line']} (if it does no harm, add accept=[\"{c['check']}\"] to run)")
    # I-text (attitude): a route, not a wall. The page says what would make the call run, and that the part it was for
    # can still be answered another way when the missing value or input cannot be had.
    if value.get('count_matrix_hint'):
        lines.append(value['count_matrix_hint'])
    if kit := value.get('step_skeleton'):
        lines.append('A script step reads the same inputs: ' + kit['text']
                     + f" Whole step, ready to fill (inputs listed, run() stubbed): {kit['file']}")
    elif skeleton := own_step_skeleton(value):
        lines.append('A script step reads the same inputs: ' + skeleton)
    defects = [e for e in value.get('errors') or [] if 'library defect' in str(e.get('what', ''))]
    if defects and len(defects) == len([e for e in value.get('errors') or [] if not e.get('folded_into')]) and not value.get('needs'):
        # every line is a fault of the library: nothing in the call changes it, so the page does not say to send it again
        lines.append('Nothing ran. The other parameters resolved (values and the full receipt: detail(run_id=' + repr(value['run_id']) + ')). '
                     'This is a fault of the library, not something the call can give: leave this measure out and answer its part another way: '
                     'another measure, a switch, or your own script step in a flow (describe(names=["script"]) has a template); '
                     "say in the answer what was computed instead and how it differs from the library's method.")
    else:
        lines.append('Nothing ran. The other parameters resolved (values and the full receipt: detail(run_id=' + repr(value['run_id']) + ')). '
                     'To run it: give what the points above name and send the call again. If that cannot be had on these data, '
                     'leave this measure out and answer its part another way: another measure, a switch, or your own script step in a flow (describe(names=["script"]) has a template); '
                     "say in the answer what was computed instead and how it differs from the library's method.")
    if value.get('without'):      # the rest of the request can run without the measures whose input is missing
        lines.append('The request with those measures omitted: ' + value['without'])
    return '\n'.join(lines)


def off_line(value):
    """One line: the measures a switch leaves off in this plan and the value that turns each on."""
    rows = value.get('off_measures') or []
    if not rows:
        return []
    def on(s):
        return (f"{s['parameter']}: {s['on']}" if s.get('on') else
                f"give {s['parameter']}" + (f" ({s['type']})" if s.get('type') else ''))
    def describe(row):
        switches = ', '.join(on(s) for s in row['switches'])
        if row.get('reason'):
            return f"{row['measure']} ({row['reason']}, enable with {switches} or {row['alternative']})"
        return f"{row['measure']} ({switches})"
    return ['Off by default (each computes when its switch is given): '
            + '; '.join(describe(row) for row in rows) + '.']


def registered_line(value):
    """One line: the registered results this plan uses as they are instead of computing them, and how to compute
    them instead (compiler.used_registered)."""
    rows = value.get('used_registered') or []
    used = [r for r in rows if not r.get('unmatched') and not r.get('partial') and 'fixed' not in r]
    out = ['Used as registered, not computed again: ' + '; '.join(
        f"{r['what']} (to compute instead: {r['parameter']}: [])" for r in used) + '.'] if used else []
    for r in rows:
        if 'fixed' in r:
            out.append(f"Loops measured at the fixed positions ({', '.join(r['fixed'])}): no sample's own loops are "
                       f"called, so loop count, retained and gained loops, loop length and the union positions are not "
                       f"computed; to call every sample's loops as well give {r['parameter']}: [enabled].")
        if r.get('partial'):
            out.append(f"Registered boundary calls exist for {len(r['partial'])} of the {r['selected']} selected samples "
                       f"({', '.join(r['partial'])}), so boundaries are called on every sample (one detector for the "
                       f"whole comparison); to use them, select only those samples ({r['parameter']} then defaults to "
                       f"[enabled]).")
        if r.get('unmatched'):
            have = ', '.join(f"{b} bp bins, window {w} bp" for b, w in r['unmatched'])
            out.append(f"Registered boundary calls exist ({have}) but not at this plan's bin size and windows, so "
                       f"boundaries are called again; to use them give {r['bin_parameter']} and {r['windows_parameter']} "
                       f"to match ({r['parameter']} then defaults to [enabled]).")
    return out


def branch_lines(value):
    """The plan's depth branches and label rule (the same-depth checks turned off, the measures it leaves out)."""
    from .depth_rule import lines as depth_lines
    from .label_rule import lines as label_lines
    how = value.get('how') or {}
    skipped = how.get('not_run') or []
    lines = []
    for name, by in (how.get('switched_on_by') or {}).items():
        lines.append(f'{name}=["enabled"] because the call gave {by}.')
    for row in skipped:
        switch = f"{row['switch']}={json.dumps(row['value'], ensure_ascii=False)}"
        # recommended: the data show the reason (e.g. the compared samples' depths differ); the cost is the extra draws
        advice = 'suggested by these data, it adds the extra draws as steps: ' if row['recommended'] else ''
        lines.append(f"not run: {row['what']}; why: {row['why']}; to run it: {advice}{switch}")
    return depth_lines(value.get('depth_plan')) + label_lines(value.get('label_plan')) + lines


def candidate_lines(value):
    publications = {row['name']: row for row in value.get('published_measures') or ()}
    by_definition = {}
    for output in value.get('outputs') or ():
        for item in output.get('supporting_definitions', ()):
            if item['origin'] not in ('workspace candidate', 'new script', 'workspace operator', 'workspace image'):
                continue
            revision = item['revision']
            if item['origin'] == 'new script':
                revision = publications.get(item['name'], {}).get('revision', revision)
            by_definition.setdefault((item['name'], revision), []).append(output['name'])
    lines = []
    if by_definition:
        lines.append("Rests on unreviewed workspace definitions: " + "; ".join(
            f"{name} {revision} (outputs: {', '.join(outputs)})" for (name, revision), outputs in by_definition.items()))
    for row in publications.values():
        decision = row['published'] or 'refused'
        reason = f": {row['why']}" if row.get('why') else ''
        lines.append(f"Measure publication: {row['name']} {decision}{reason}")
    return lines


def stop_page(value):
    """A run that stopped (a check did not hold) or failed before delivering anything: where it stopped, why, and what
    the caller can give, as a page; the receipt stays behind detail."""
    name = (value.get('query') or {}).get('name')
    progress = value.get('progress') or {}
    done = (f" | {progress.get('steps_done', 0)}/{progress['steps_total']} steps done" if progress.get('steps_total') else '')
    stopped = value.get('status') == 'stopped'
    lines = [f"{'Stopped (a check did not hold)' if stopped else 'Failed'}, nothing delivered: {name} | {value['run_id']}{done}"]
    lines += candidate_lines(value)
    if stopped:
        for c in value.get('checks') or []:
            if c.get('result') != 'mismatch' or c.get('accepted'):
                continue
            where = ((f"the quantity {c['item']}" if c.get('item') and c['item'] != c['step'] else f"step {c['step']}")
                     if c.get('step') else 'compile time')
            lines += [f"- Stopped at: check {c['check']} of {where}" + (f": {c['title']}" if c.get('title') else ''),
                      f"  Measured: {c.get('line', '')}"]
            if c.get('hint'):
                lines.append(f"  What to do: {c['hint']}")
            lines.append(f"  To take the result anyway (this check not holding is acceptable): the same call with "
                         f"accept=[\"{c['check']}\"]")
    else:
        for e in value.get('errors') or []:
            item = e.get('item')
            where = where_plain(value, e.get('where', '')) if value.get('step_owners') else e.get('where', '')
            lines.append("- Failed at: " + (f"quantity {item} ({where})" if item and where else item or where))
            lines.append(f"  Error: {e.get('what', '')}")
            if e.get('hint'):
                lines.append(f"  What to do: {e['hint']}")
            given = e.get('params')
            if isinstance(given, list):
                lines.append('  Parameters the caller can give for this step: ' + (', '.join(given) if given else
                             'none (its values come from the template and the data; no parameter changes it)'))
        if value.get('hint') and not any(e.get('hint') for e in value.get('errors') or []):
            lines.append(f"- Note: {value['hint']}")
    lines += unavailable_lines(value)
    lines += precondition_lines(value)
    if not stopped and any(e.get('fault') for e in value.get('errors') or []):
        # a fault of the code: the same call fails the same way, so it is not offered again
        lines.append(f"Computed steps are reused by the call that leaves the failed quantity out; the full receipt is "
                     f"detail(run_id={value['run_id']!r}).")
    else:
        lines.append(f"Computed steps are reused: fix and run the same call again; the full receipt is "
                     f"detail(run_id={value['run_id']!r}).")
    return '\n'.join(lines)


def previous_line(value):
    """The previous request's run of the same template against this one (api.previous_comparison), one line."""
    p = value.get('previous_run')
    replay = value.get('replay') or {}
    omitted = replay.get('not_replayed') or []
    notes = ([replay['resolved'] + '.'] if replay.get('resolved') else [])
    notes += (['Replayed caller choices from ' + replay['run_id'] + '; not replayed: '
               + '; '.join(f"{r['name']} ({r['reason']})" for r in omitted)] if omitted else [])
    if not p:
        return notes
    show = lambda v: json.dumps(v, ensure_ascii=False)
    parts = [f"Against the previous request's {p['query']} (same template): "
             + ('changed ' + '; '.join(f"{c['name']} {show(c['before'])} → {show(c['now'])}" for c in p['changed']) if p['changed'] else 'no value changed')]
    if p['kept']:
        parts.append('kept ' + ', '.join(f"{k['name']}={show(k['value'])}" for k in p['kept']))
    if p['dropped']:
        parts.append('set last time, back to the default now: ' + ', '.join(f"{d['name']} (last time {show(d['before'])})" for d in p['dropped'])
                     + ' - if the request did not ask to change them, run again with run(like=\"previous\", params=only what changes now); computed steps are reused')
    if 'recomputed' in p:
        parts.append(f"steps recomputed {len(p['recomputed'])}, reused {len(p['reused'])}")
    return ['; '.join(parts), *notes]


def precondition_lines(value):
    """The steps whose declared preconditions this selection does not meet (compiler.precondition_rows), first on
    the plan page and the run reply: which item, why, what parameter meets it; everything else runs as usual.
    A condition with a single sample under a weak_evidence precondition (pair_contrast) is not a gap: its items are
    named under their own head with what the card says, and no parameter."""
    rows = value.get('preconditions') or []
    skips = value.get('skipped') or []
    needs = value.get('unmet_needs') or []
    off = value.get('switched_single') or []
    data_notes = value.get('dataset_notes') or []
    replicate = value.get('replicate_notes') or []
    pairing = pairing_lines(value.get('pairing_notes') or [])
    single = value.get('single_sample')
    weak = [r for r in rows if r['effect'] == 'weak_evidence']
    rows = [r for r in rows if r['effect'] != 'weak_evidence']
    from .chrom_scope import chrom_scope_lines, source_lines, standard_default_lines
    from .measure_schema import snapped_lines
    from .compiler import pool_lines, unit_lines
    lines = ([row['hint'] for row in (value.get('how') or {}).get('hic_vectors') or []]
             + pool_lines((value.get('how') or {}).get('pools')) + unit_lines((value.get('how') or {}).get('map_units'))
             + snapped_lines((value.get('how') or {}).get('bin_snapped'))
             + standard_default_lines((value.get('how') or {}).get('standard_defaults'))
             + chrom_scope_lines((value.get('how') or {}).get('chroms_excluded'))
             + source_lines((value.get('how') or {}).get('chroms_source'))
             # an optional output the dataset cannot make (needs a control, one condition): said, not a precondition of the measure
             + list(dict.fromkeys(x for row in value.get('coverage') or [] for x in row.get('optional_not_made', []))))
    if weak:
        per, by_items = {}, {}
        for r in weak:
            per.setdefault(r['condition'], (r['samples'], []))[1].append(r['item'])
        # the conditions sharing the same items on one line (Rao: six single samples)
        for condition, (samples, items) in per.items():
            by_items.setdefault(tuple(dict.fromkeys(items)), []).append((condition, samples))
        split = sorted({r['condition'] for r in weak if r.get('split_half')})
        lines.append('Conditions with a single sample (everything runs; nothing to change): the numbers are given and '
                     'judged against the replicates the other side has, the card says the evidence is weak; with one '
                     'sample on both sides there is no threshold (no replicates). Do not pool samples of other '
                     'conditions or of unknown origin to reach two:' if not split else
                     'Conditions with a single sample (everything runs; nothing to change): the numbers are given; '
                     f"{', '.join(split)} {'is' if len(split) == 1 else 'are'} split into two random halves of the "
                     "sample's reads and the difference between the halves is its own noise ruler (split-half "
                     "pseudoreplicates, half depth, counting noise only; split_half_samples=[] leaves it out), the "
                     'card says the evidence is weak. Do not pool samples of other conditions or of unknown origin '
                     'to reach two:')
        for items, conditions in by_items.items():
            has = ', '.join(f"{c} has {len(m)}" + (f" ({', '.join(m)})" if m and list(m) != [c] else '')
                            for c, m in conditions)
            lines.append(f"- {has}: {', '.join(items)}")
    if not rows and not skips and not needs and not off and not data_notes and not single:
        return lines + replicate_lines(replicate) + pairing
    lines.append('What this selection leaves out (everything else runs as usual):')
    for n in data_notes:
        lines.append(f'- data: {n}')
    if single:
        lines.append(f"- one sample selected ({single['sample']}): steps that compare samples do not apply; quantities "
                     f"within this sample and their tests on this map are computed"
                     + (f"; {single['left_out']} steps that compare pairs of samples are left out" if single['left_out'] else '')
                     + ('; replicate variation reads "no replicates, cannot be estimated"' if single['no_replicates'] else '')
                     + '.')
    for s in off:
        lines.append(f"- switched off: {s['param']}={json.dumps(s['was'], ensure_ascii=False)} → []: {s['why']}. "
                     f"Giving {s['param']} explicitly turns it back on.")
    per_need = {}
    for r in needs:
        per_need.setdefault((r['kind'], r['needs'], str(r['has']), r['fix'], r.get('why') or 'compares samples'),
                            []).append(r['item'])
    for (kind, need, has, fix, why), items in per_need.items():
        if kind == 'files':
            lines.append(f"- {', '.join(items)}: {why}; {has}; " + (
                "not available, the other quantities are computed as usual" if 'none of the' in has else
                "those samples' rows are left out, the rest is computed as usual") + f". To get it: {fix}.")
        elif kind == 'samples':
            why = 'compare samples' if why == 'compares samples' else why
            lines.append(f"- {', '.join(items)}: {why}, need {need}, this selection has {has}; "
                         f"not evaluable, the other quantities are computed as usual. To meet it: {fix}.")
        else:
            lines.append(f"- {', '.join(items)}: needs {need}, {has}; reads not evaluable. To meet it: {fix}.")
    # one line per set of items and fix: the conditions sharing them are named together (Rao: six single samples)
    per = {}
    for r in rows:
        per.setdefault((r['condition'], tuple(r['samples']), r['needs'].split(' samples of ')[0], r['effect'],
                        r['parameter'], r['fix']), []).append(r['item'])
    by = {}
    for (condition, samples, need, effect, parameter, fix), items in per.items():
        by.setdefault((tuple(dict.fromkeys(items)), need, effect, parameter, fix), []).append((condition, samples))
    for (items, need, effect, parameter, fix), conditions in by.items():
        has = ', '.join(f"{c} has {len(s)}" + (f" ({', '.join(s)})" if s and list(s) != [c] else '')
                        for c, s in conditions)
        what = (f"needs {need} samples of {conditions[0][0]}" if len(conditions) == 1
                else f"needs {need} samples of each of these conditions")
        does = ('no replicate-based result for it (its own replicate variation is not seen); the numbers are given'
                if effect == 'no_variation' else effect)
        from .compiler import NO_FIX
        meet = (f"{fix[0].upper()}{fix[1:]}." if fix.startswith(NO_FIX.split('{n}')[0])
                else f"Has replicates: {fix} (parameter {parameter}).")
        lines.append(f"- {', '.join(items)}: {what}, {has}; {does}. {meet}")
    for s in skips:
        # a step the plan leaves out (its precondition declares otherwise: skip), with what reads it
        switch = f" (switch {', '.join(s['switches'])})" if s.get('switches') else ''
        lines.append(f"- skipped {s['item']}: needs {s['needs']}, has {s['has']}; not available: "
                     f"{', '.join(s['unavailable'])}. To get it: {s['fix']}{switch}.")
    return lines + replicate_lines(replicate) + pairing


def replicate_lines(rows):
    """Groups used as replicates whose origin the registry does not give (compiler.replicate_origin_rows)."""
    if not rows:
        return []
    return ['Replicates of unverified origin (the verdicts treat these samples as replicates; check that they are, '
            'or compare them as separate conditions, where a comparison with a single sample is judged against the other side\'s replicate pairs only ([single sample side])):'] + [
        f"- {r['condition']} ({', '.join(r['samples'])}): {'; '.join(r['why'])}" for r in rows]


def pairing_lines(rows):
    """Samples whose registered paired control is not among the selected controls (compiler.pairing_notes): they are
    compared on every across pair; the old overview pulled the paired control in (include_paired_controls)."""
    if not rows:
        return []
    by_number = [r for r in rows if r.get('kind') == 'replicate']
    left = [r for r in rows if r.get('kind') == 'replicate_unpaired']
    lines = []
    if by_number or left:
        # pair_by=replicate: pairs the registry does not state, made from the replicate numbers because the caller asked
        lines += ['Paired by replicate number (pair_by=replicate; an assumption, the registry gives no such pairing): '
                  + ', '.join(f"{'/'.join(r['controls'])}->{r['sample']} ({r['why']})" for r in by_number)
                  + ('.' if not left else '; not paired, so their conditions are compared on every control pair: '
                     + '; '.join(f"{r['sample']} ({r['why']})" for r in left) + '.')]
    mixed = [r for r in rows if r.get('kind') == 'condition_pairing']
    rows = [r for r in rows if r.get('kind') not in ('replicate', 'replicate_unpaired', 'condition_pairing')]
    if mixed:
        # the registry's pairing is not one design within a condition: the replicate-pair ruler may hold pairs that are not
        # replicates of one another (a warning only, nothing is changed)
        lines += ['Paired controls not consistent within a condition (a warning; the registry is not changed; the condition\'s '
                  'replicate pairs may hold samples that are not replicates of one another, and its verdict reads them):'] + [
            f"- {r['condition']} ({', '.join(f'{m}->{c}' for m, c in r['controls'].items())}): {r['why']}" for r in mixed]
    if rows:
        lines += ['Paired controls not selected (these samples are compared on every control pair; add the control to '
                  'the reference group, or give paired_controls, to pair them):'] + [
            f"- {r['sample']}: registered paired control {', '.join(r['controls'])} ({r['why']})" for r in rows]
    return lines


def empty_default(row):
    """A parameter row whose value is empty ('', [], {}, null) and is the template's default (left to the template, or
    marked equal to the default): nothing to read on a parameter page."""
    if row.get('value') not in ('', [], {}, None):
        return False
    return bool(row.get('equals_default')) or (row.get('from') == 'query' and row.get('origin') == 'template')


def given_values(how, head):
    """The parameter line of a reply: the values not left to the template default that this plan reads, then the
    ones the caller gave that no step reads under the switches this run has (compiler.unused_parameters)."""
    params = [p for p in (how or {}).get('params', []) if p['from'] != 'query']
    shown = lambda ps: '; '.join(f"{p['name']}={json.dumps(p['value'], ensure_ascii=False)} ({p['from']}" + (f", given as {p['given_as']}" if p.get('given_as') else '') + ")" for p in ps)
    lines = [head + shown([p for p in params if not p.get('unused')])]
    idle = [p for p in params if p.get('unused') and p['from'] == 'caller']
    lines.extend(p['basis'] for p in params if p.get('basis') and not p.get('unused'))
    if idle:
        lines.append('Given but not used (no step under the switches and branches of this run reads it): ' + shown(idle))
    return lines


def earlier_lines(value):
    """The earlier runs' objects this call takes as inputs, and what an earlier run in this workspace made from the
    same sources with other settings (earlier_objects.py, D77)."""
    show = lambda v: json.dumps(v, ensure_ascii=False)
    rows = lambda n: f", {n} rows" if n is not None else ''
    out = []
    used = value.get('earlier_objects') or []
    if used:
        out.append("Earlier runs' objects used as inputs (as they are, by content): " + '; '.join(
            f"{', '.join(r.get('inputs') or []) or r.get('name') or 'not read by this plan'} <- {r['object']} ({r['type']}{rows(r.get('rows'))}; "
            f"{r.get('output')} of {r.get('step')} in {r['run']}" + (f" ({r['query']})" if r.get('query') else '') + f"; content {r['hash']})"
            for r in used) + '.')
    # one line per kind of object, earlier run and set of differences (per-sample objects differ alike); the latest
    # earlier run of each object only (the receipt keeps every pair)
    groups, seen = {}, set()
    for d in value.get('earlier_differences') or []:
        if d['object'] in seen:
            continue
        seen.add(d['object'])
        key = json.dumps([d['type'], d['earlier']['run'], d['params'], d['only_earlier'], d['only_now']], sort_keys=True)
        groups.setdefault(key, []).append(d)
    for rows_ in groups.values():
        d, e = rows_[0], rows_[0]['earlier']
        values = lambda vs: ' / '.join(f"{show(v['value'])} ({', '.join(v['operators'])})" for v in vs) or 'not set'
        said = '; '.join(f"{p['param']} {values(p['earlier'])} -> {values(p['now'])}" for p in d['params'])
        steps = ([f"steps only in the earlier run: {', '.join(d['only_earlier'])}"] if d['only_earlier'] else []) + \
                ([f"steps only in this run: {', '.join(d['only_now'])}"] if d['only_now'] else [])
        pairs = ', '.join(f"{r['object']}{rows(r.get('rows'))} here vs {r['earlier']['object']}{rows(r['earlier'].get('rows'))}"
                          + (f", {r['identical_positions']} identical positions" if 'identical_positions' in r else '')
                          for r in rows_)
        out.append(f"Made from the same sources as an earlier run, with other settings ({d['type']}, {e['run']}"
                   + (f" {e['query']}" if e.get('query') else '') + f"): {pairs}. Earlier -> here: "
                   + '; '.join(x for x in [said, *steps] if x)
                   + f'. To use the earlier one instead: {{"object": "{e["object"]}"}} in provide or external_sets.')
    return out


def memory_lines(value):
    """Explain estimates over the run's memory limit and how memory admission applies to them."""
    plan = value.get('memory_plan') or {}
    sources = {'declared': "its operator's declaration", 'default': "the default for an operator without one",
               'measured': 'what this run measured'}
    if plan.get('admission') == 'off':
        return [f"Memory: job {row['job']} of {row['step']} needs about {row['gb']:g} GB "
                f"({sources.get(row['source'], row['source'])}), more than this run's limit of "
                f"{plan['limit_gb']:g} GB ({plan['limit_source']}). Memory admission is off."
                for row in plan.get('over_limit') or []]
    return [f"Memory: job {row['job']} of {row['step']} needs about {row['gb']:g} GB ({sources.get(row['source'], row['source'])}), "
            f"more than this run's limit of {plan['limit_gb']:g} GB ({plan['limit_source']}): "
            + ("the run is refused before any job starts" if row['source'] == 'declared' else
               "it runs alone and may still be killed")
            + "; fewer chromosomes, a coarser bin size or a larger limit makes it fit."
            for row in plan.get('over_limit') or []]


def imported_gene_lines(value):
    return [f"Imported {row['name']} as gene_set. Columns: {', '.join(row['columns'])}. "
            f"Rows left out: {row['rows_left_out']} ({row['rows_other_features']} from other features)."
            + (f" {row['ids_on_several_chromosomes']} gene IDs sit on more than one chromosome (e.g. chrX and chrY "
               f"pseudoautosomal copies); each locus is kept." if row.get('ids_on_several_chromosomes') else '')
            for row in value.get('external_sets', []) if 'rows_other_features' in row]


def plan_steps_lines(value):
    """The "Steps to run" block of the plan page: one line per step. Under presentation: layered the steps are the rows of
    plan/<plan_id>/STEPS.tsv (layered.plan_files) and the page keeps one line that says where."""
    if files := value.get('plan_files'):
        return [f"Steps to run: {len(value['plan'])} steps, {(value.get('how') or {}).get('steps', {}).get('total', 0)} jobs; one row "
                f"each in {files['dir']}/STEPS.tsv (step, block, action, jobs; grep it; detail(run_id={value['run_id']!r}, "
                f"section=\"steps\") reads the same). Parameters: {files['dir']}/PARAMETERS.tsv; limits: {files['dir']}/LIMITS.md."]
    return ['Steps to run (id = action(input slot<-source) each per item ×jobs; steps under a switch that is off are not listed):',
            *('- ' + line for line in value['plan'])]


def plan_page(value):
    """A plan_only run that compiled: the steps it would run and the values not left to the template
    default, so the agent can confirm the plan without detail (user note 23)."""
    how = value.get('how') or {}
    composed = value.get('composed') or {}
    lines = [f"Plan compiled (plan_only, not run): {value['query']['name']} | {value['run_id']} | {how.get('steps', {}).get('total', 0)} jobs"
             + (f" | plan_id {value['plan_id']}" if value.get('plan_id') else ''),
             *precondition_lines(value), *previous_line(value), *composed.get('lines', []),
             *plan_steps_lines(value)]
    from .planner.coverage import coverage_line
    first = 1
    if line := coverage_line(value.get('coverage'), given=bool(how.get('parts_given'))):
        lines.insert(1, line)      # one line right after the head, no list prefix: the page's first issue stays the first item
        first = 2
        if kit := next((r['step_skeleton'] for r in value.get('coverage') or [] if r.get('step_skeleton')), None):
            # a part no measure answers and the first measure the catalog offers for it: its script step, ready to fill
            lines.insert(2, f"A script step for {kit['measure']}, the first candidate: {kit['text']} Whole step, ready to fill: {kit['file']}")
            first = 3
    from .readings_text import rests_on_line
    if line := rests_on_line(how.get('readings'), by_measure=True):
        lines.insert(first, line)  # beside the Coverage line: what the conclusions rest on, from how.readings (R-d)
        first += 1
    from .planner.unread import unread_line
    if line := unread_line(value.get('unread_inputs')):
        lines.insert(first, line)  # the sets the call or the registry has that no asked measure reads (stage 2.3b-g)
    # the measures off by default, the depth branch and the expected time, just before the steps
    at = next(i for i, x in enumerate(lines) if x.startswith('Steps to run'))
    definitions = {(d['name'], d['origin']) for group in value.get('definitions', {}).values() for d in group}
    basis = [f"Measurement definitions: " + ', '.join(f"{name} ({origin})" for name, origin in sorted(definitions))] if definitions else []
    if value.get('comparison'):
        basis.append(f"Comparison: {value['comparison']}")
    basis.append(f"Question review status: {value['query']['status']}")
    lines[at:at] = [*basis, *registered_line(value), *imported_gene_lines(value), *earlier_lines(value),
                    *off_line(value), *branch_lines(value)]
    if ice_skipped := how.get('ice_skipped'):
        lines.insert(at, 'ICE skipped: no step reads it (' + ', '.join(ice_skipped) + ').')
    from .plan_cost import cost_lines
    from .plan_loop_positions import position_lines
    decision_at = next((i for i, line in enumerate(lines) if line.startswith("External files:")), at)
    lines[decision_at:decision_at] = [*position_lines(how), *cost_lines(value)]
    lines += given_values(how, 'Parameters (given by the caller, the dataset and the data registry; the rest take the template default): ')
    if mapping := how.get('bin_size_mapping'):
        if mapping['families']:
            lines.append(f"bin_size={mapping['value']} applied to {', '.join(mapping['families'])}.")
        for family, parameter in mapping.get('taken', {}).items():
            lines.append(f"bin_size taken as {parameter} ({family}-only request).")
        for family, row in mapping.get('defaults', {}).items():
            lines.append(f"bin_size={mapping['value']} left {family} at its default ({row['parameter']}) because {row['why']}.")
    if value.get('method_choices'):
        lines += ['Method choices', *value['method_choices']]
    lines.extend(f"- {row['measure']}: the id becomes {row['id']}"
                 for row in how.get('measure_recipes', []) if row.get('changed'))
    lines.append('Inputs (sample names; objects that are not samples by set name; empty = nothing selected, an optional input is then not used): ' + '; '.join(
        f"{k}: {', '.join(map(str, v)) or 'empty'}" for k, v in value.get('plan_inputs', {}).items()))
    checks = value.get('checks') or []
    failed = [c for c in checks if c['result'] != 'pass' and c['check'] != 'quality']   # its units are the Quality lines
    assessment = 'none recorded' if not checks else 'all passed'
    if failed:
        assessment = '; '.join(f"{c['check']} {c['result']}: {c['line']}" for c in failed)
    lines.append('Checks: ' + assessment)
    lines.extend(row['line'] for row in how.get('quality') or [] if row.get('line'))
    lines.extend(memory_lines(value))
    lines.extend(row['hint'] for row in value.get('reuse_warnings') or [])
    lines.extend(row['hint'] for row in value.get('literal_warnings') or [])
    lines.extend(row['hint'] for row in value.get('text_warnings') or [])
    lines.extend(row['hint'] for row in value.get('vector_choices') or [])
    if value.get('literal_warnings_detail'):
        lines.append('Full list of literals: ' + value['literal_warnings_detail']['path'] + ' (the receipt field literal_warnings also keeps the full text).')
    lines.append((f"Next: run(plan_id={value['plan_id']!r}) runs exactly this plan" if value.get('plan_id') else
                  'Next: the same call without plan_only runs it')
                 + f"; per-step parameters detail(run_id={value['run_id']!r}, section=\"steps\").")
    text = '\n'.join(lines)
    if len(text) <= PAGE_BUDGET or value.get('plan_files'):
        return text
    # a plan of several families lists hundreds of steps: over the budget the steps are summed per block, every step stays one call away (paged)
    at = next(i for i, x in enumerate(lines) if x.startswith('Steps to run'))
    lines[at:at + 1 + len(value['plan'])] = [
        f"Steps to run: {len(value['plan'])} steps, more than this page has room for, so here they are summed per block "
        f"(block: steps, jobs; the actions). Every step with its wiring and values: detail(run_id={value['run_id']!r}, "
        "section=\"steps\", page=0) and the pages after it; one step: detail(run_id=..., step=<id>).",
        *('- ' + line for line in step_blocks(value['plan'])),
        *('- ' + line for line in value['plan'] if PLAN_STEP_NOTE_SEPARATOR in line)]
    return '\n'.join(lines)


def layered_plan(ws, value):
    """Under presentation: layered, a plan that compiled (plan_only) writes plan/<plan_id>/STEPS.tsv, PARAMETERS.tsv and
    LIMITS.md into the caller's directory and its page says where (plan_steps_lines); the value then carries plan_files.
    Under classic, or for a reply that is not a plan page, the value is returned as it is."""
    if (not isinstance(value, dict) or value.get('status') != 'completed' or not value.get('plan') or value.get('deliverables')
            or not value.get('plan_id') or Config().presentation != 'layered'):
        return value
    from .layered import plan_files
    from .workspace.store import write_text
    directory = Path('plan') / value['plan_id']
    try:
        for name, text in plan_files(value, ws.store.get_record('plans', value['plan_id'])).items():
            write_text(Path.cwd() / directory / name, text)
    except OSError:
        return value       # the page keeps its steps when the files cannot be written
    return {**value, 'plan_files': {'dir': str(directory)}}


def layered_run_reply(value):
    """The `run` reply of a run that wrote the layered files (presentation: layered): the status line, the report for the
    user, where the files are, the banner of a partial run and what must be seen at once, then where to start and the
    counts (layered.run_reply). Everything else (the data notes, the limits, the cards) is a file of the result folder.
    None for a run without them: it is read as before."""
    from .layered import run_reply
    from .checks import accepted_lines
    lines = run_reply(value)
    if lines is None:
        return None
    out = [f"{value['status']} | {value['query']['name']} | {value['run_id']}", *report_line(value), *directory_line(value),
           *candidate_lines(value), *accepted_lines(value.get('checks')), *partial_lines(value), *previous_line(value),
           *imported_gene_lines(value), *earlier_lines(value)]
    if value.get('delivery_note'):
        out += ['', 'Delivery folder: ' + value['delivery_note']]
    out += lines + version_lines(value)
    coverage = value.get('asset_coverage')
    if coverage and coverage['untracked_files']:
        out += ['', coverage['hint'], *coverage['untracked_files']]
    out.extend(row['hint'] for row in value.get('reuse_warnings', []))
    out.extend(row['hint'] for row in value.get('literal_warnings', []))
    return out


def report_line(value):
    """The run's README for the person who asked: the delivery's own page (answer, what was not answered and what
    to give, limits, methods and citations, files, how to redo). Said when the engine wrote it."""
    readme = next(iter((value.get('delivery_info') or {}).get('readme_files') or []), None)
    if readme and value.get('delivery_directory'):
        readme = str(Path(value['delivery_directory']) / readme)
    return [f"Report for the user: {readme} (answer, what was not answered, how far to trust it, methods and "
            "citations, files, how to redo); tell the user this file."] if readme else []


def directory_line(value):
    """Where the result/… paths of a reply are: they are relative to the caller's directory the run delivered into,
    which is not the workspace (the receipt_path beside them is the workspace's)."""
    return [f"Delivered files are under {value['delivery_directory']} (every result/… path below is relative to it)."] \
        if value.get('delivery_directory') else []


def version_lines(value):
    """Which analysis version the run used, or the new version it saved. A registered query run as it is saves
    nothing: it says the version used, never "saved"."""
    saved, used = value.get('saved_asset'), value.get('query_used')
    if saved and not saved.get('same_as'):
        return [f"Saved asset: {saved['name']} | {saved['version']} | {saved['run_id']}"]
    used = used or saved
    if not used:
        return []
    release = (value.get('asset_set') or {}).get('release')
    return [f"Analysis version used: {used['name']} | {used['version']}"
            + (f" | asset release {release}" if release else '') + f" | {used['run_id']}"]


def step_blocks(plan):
    """Plan lines ("id = action(...) ×jobs") summed per block (the id's first part): steps, jobs and the actions in
    the order they first run."""
    blocks = {}
    for line in plan:
        line = line.partition(PLAN_STEP_NOTE_SEPARATOR)[0]
        sid, _, rest = line.partition(' = ')
        action = rest.split('(', 1)[0].strip()
        jobs = re.search(r'×(\d+)\s*$', line)
        row = blocks.setdefault(sid.split('.', 1)[0], {'steps': 0, 'jobs': 0, 'actions': {}})
        row['steps'] += 1
        row['jobs'] += int(jobs.group(1)) if jobs else 1
        row['actions'][action] = row['actions'].get(action, 0) + 1
    return [f"{b}: {r['steps']} steps, {r['jobs']} jobs; " + ', '.join(a + (f' ×{n}' if n > 1 else '') for a, n in r['actions'].items())
            for b, r in blocks.items()]


def wire(value):
    # Claude Code shows structuredContent instead of the text when both are sent, so only the text goes out.
    if isinstance(value.get('page'), str):
        return CallToolResult(content=[TextContent(type='text', text=value['page'])], isError=False)
    if value.get('status') == 'completed' and value.get('plan') and not value.get('deliverables'):
        return CallToolResult(content=[TextContent(type='text', text=plan_page(value))], isError=False)
    if value.get('status') == 'needs_input' and value.get('run_id'):
        return CallToolResult(content=[TextContent(type='text', text=needs_page(value))], isError=False)
    if value.get('status') in ('stopped', 'failed', 'partial') and value.get('run_id') and not value.get('deliverables'):
        # (a partial run that delivered nothing reads as a failed one: its quantities all failed)
        return CallToolResult(content=[TextContent(type='text', text=stop_page(value))],
                              isError=value['status'] != 'stopped')
    items = value.get('items')
    if items and all({'file', 'text'} <= row.keys() for row in items):
        # detail(section="deliverables"): the per-file cards as text
        lines = [f"{value['run_id']} | delivery notes: {value['total']} files in all, {len(items)} on this page (page={value['page']}); next page: page + 1, or path= for one directory only",
                 *directory_line(value)]
        for card in items:
            lines += ['', card['file'], card['text']]
        return CallToolResult(content=[TextContent(type='text', text='\n'.join(lines))], isError=False)
    value = shaped(value)
    failed = value.get('status') == 'failed'
    if value.get('deliverables') and not failed and (short := layered_run_reply(value)):
        return CallToolResult(content=[TextContent(type='text', text='\n'.join(short))], isError=False)
    if value.get('deliverables'):
        lines = [f"{value['status']} | {value['query']['name']} | {value['run_id']}", *report_line(value), *directory_line(value), *candidate_lines(value)]
        if not (value.get('cards') and not failed):
            # the cards page says it above its index; without cards it goes right under the status line
            from .checks import accepted_lines
            lines += accepted_lines(value.get('checks'))
        lines += [*partial_lines(value), *precondition_lines(value), *previous_line(value), *imported_gene_lines(value),
                  *earlier_lines(value)]
        if failed:
            lines += errors_lines(value)
        elif value.get('unavailable') and not value.get('cards'):   # the cards say it themselves
            lines += ['', *unavailable_lines(value)]
        if value.get('delivery_note'):
            lines += ['', 'Delivery folder: ' + value['delivery_note']]
        run_id = value['run_id']
        if value.get('cards') and not failed:
            # a set that registers its measures: one verdict card per measure; tables, all limits, parameters and
            # per-file notes behind detail
            asked = next((p['value'] for p in (value.get('how') or {}).get('params', []) if p['name'] == 'measures' and p.get('from') == 'caller'), None)
            lines += ['', first_screen(value['cards'], run_id, next(iter((value.get('delivery_info') or {}).get('cards_files') or []), None),
                                       priority=asked if isinstance(asked, list) else ()), '']
            lines += given_values(value.get('how'), 'Values given by the caller and the dataset: ')
        else:
            why = (f"cards failed: {value['cards_error']}" if value.get('cards_error')
                   else 'no verdict cards for a failed run' if failed else 'no verdict cards in this asset set')
            lines += ['', f'{why}; read detail(run_id={run_id!r}, section="deliverables"), section="methodology", '
                          'or section="table", path=a delivered table']
        lines += version_lines(value)
        coverage = value.get('asset_coverage')
        if coverage and coverage['untracked_files']:
            lines += ['', coverage['hint'], *coverage['untracked_files']]
        lines.extend(row['hint'] for row in value.get('reuse_warnings', []))
        lines.extend(row['hint'] for row in value.get('literal_warnings', []))
        return CallToolResult(content=[TextContent(type='text', text='\n'.join(lines))], isError=failed)
    def compact(v):
        return json.dumps(v, ensure_ascii=False, separators=(',', ':'))
    lines = []
    if value.get('run_id') and 'status' in value:
        evidence = candidate_lines(value)
        if evidence:
            value = {'measure_evidence': evidence, **value}
    if failed:
        value = {'status': value['status'], 'errors': value.get('errors'), 'hint': value.get('hint'), **value}
    for key, item in value.items():
        if key == 'pages':
            lines.append(compact(key) + ':[' + ',\n'.join(wire(page).content[0].text for page in item) + ']')
        elif key in ('operators', 'conditions') and 'queries' in value:
            lines.append(compact(key) + ':' + compact(item))
        elif isinstance(item, list) and item and (isinstance(item[0], dict) or key == 'methods'):
            rows = [compact(row) for row in item]
            if key in ('queries', 'operators') and len(rows) > 16:
                rows = [','.join(rows[i:i + 3]) for i in range(0, len(rows), 3)]
            lines.append(compact(key) + ':[' + ',\n'.join(rows) + ']')
        elif key == 'how' and isinstance(item, dict):   # a run's how; a format page's how is its text
            fields = [compact(k) + ':' + ('[' + ',\n'.join(compact(row) for row in v) + ']' if k in ('params', 'methods') else compact(v)) for k,v in item.items()]
            lines.append(compact(key) + ':{' + ',\n'.join(fields) + '}')
        else:
            lines.append(compact(key) + ':' + compact(item))
    return CallToolResult(content=[TextContent(type='text', text='{' + ',\n'.join(lines) + '}')], isError=value.get('status') == 'failed')


# A reply longer than this is kept whole in a file and answered with an index and the start, under INDEX characters.
# Basis: Claude Code moves an MCP reply to a file only above ~49.3k characters and then shows a 2,000-character
# preview (research db-data-agents 20261116 §5.1: 1,301 replies <= 49,538 never moved); the page budget leaves room
# below that. A lower threshold made most describe pages and both lists a preview plus a file read (decision F2,
# 11-19).
INDEX = 2000


def caller_inputs_line(caller, library, dataset):
    """Show inventory rows beside possible external-set bindings, without opening the listed files."""
    from .catalog import external_inputs, input_kinds
    from .importing import adapter_types, default_type, signal_declaration_example

    inventory = Path(caller) / 'inputs.tsv'
    formats = Counter()
    files = []
    try:
        with inventory.open(encoding='utf-8', newline='') as stream:
            for index, row in enumerate(csv.DictReader(stream, delimiter='\t'), start=2):
                if not row.get('path'):
                    continue
                suffixes = Path(row['path']).suffixes
                compressed = suffixes and suffixes[-1].lower() in ('.gz', '.bz2', '.xz')
                suffix = ''.join(suffixes[-2:] if compressed else suffixes[-1:]).lower().lstrip('.')
                kind = 'bigWig' if suffix in ('bw', 'bigwig') else suffix or 'no extension'
                formats[kind] += 1
                files.append((index, Path(row['path']), kind))
    except (OSError, UnicodeError):
        return ''
    if not files:
        return ''
    summary = [f'{count} {kind[:24]}' for kind, count in formats.most_common(6)]
    if len(formats) > len(summary):
        summary.append(f'{len(formats) - len(summary)} other formats')
    count = len(files)
    rows = 'row' if count == 1 else 'rows'
    lines = [f'Caller input files listed in inputs.tsv ({count} {rows}, {", ".join(summary)}). '
             'Open inputs.tsv in the caller files for paths.']
    bindings = external_inputs(library)
    recipes = {suffix: recipe for recipe in input_kinds(library).values() for suffix in recipe['suffixes']}
    registered = {Path(spec['file']['path']): (name, spec) for name, spec in dataset.external_sets.items()
                  if (spec.get('file') or {}).get('path')}
    adapters = {'bigWig': ('signal_bigwig',), 'bedgraph': ('signal_bedgraph',),
                'bedpe': ('loop_bedpe',), 'bed': ('peak_bed', 'boundary_table', 'gene_bed', 'motif_bed')}
    groups = {}
    track_adapters = set()
    for index, path, kind in files:
        file_kind, types = None, []
        if path in registered:
            name, spec = registered[path]
            types = [spec.get('type') or default_type(spec.get('adapter'))]
            file_kind = next((r['name'] for r in recipes.values() if spec.get('declare', {}).get(r['name'])), None)
            label = f'{types[0]} registered as {name!r}. Select that name without redeclaring it'
        elif recipe := recipes.get(kind):
            file_kind = recipe['name']
            label = f'possible {recipe["title"]}. If the archive has those contents, use describe(names=["{file_kind}"])'
        elif choices := adapters.get(kind):
            types = [type_ for adapter in choices for type_ in adapter_types(adapter)]
            label = kind + '. See ' + ' or '.join(f'describe(names=["{adapter}"])' for adapter in choices)
            if kind in ('bigWig', 'bedgraph'):
                track_adapters.update(choices)
        elif kind in ('gtf', 'gtf.gz'):
            label = 'GTF annotation. Convert to a gene interval table to bind a gene_set slot'
        else:
            label = f'{kind}. Check the file contents to identify a compatible input slot'
        slots = [
            f'{slot} (params.{binding["parameter"]})' for slot, binding in bindings.items()
            if (binding.get('file_kind') == file_kind if file_kind
                else not binding.get('file_kind') and binding['type'] in types)
        ]
        if slots:
            label += '. Slots accepting this type (check the required contents on the measure page): ' + ', '.join(slots)
        groups.setdefault(label, []).append(f'row {index} {path.name}')
    for adapter in sorted(track_adapters):
        lines.append(f'For each {adapter} file use a distinct external_sets entry shaped like '
                     f'{json.dumps({"track_name": signal_declaration_example(adapter)}, ensure_ascii=False)}. '
                     'Add the set names needed for the comparison to the listed measure parameter.')
    for label, entries in groups.items():
        lines.append(f'{label}:')
        lines.extend(f'- {entry}' for entry in entries)
    # a file whose coordinates the dataset's build does not hold, said now and not at the compile that would stop on it
    # (the import's own checks: assembly_check.caller_file_line); a registered file declared its assembly at import
    from .assembly_check import CALLER_FILE_ROWS, caller_file_line
    candidates, build = getattr(dataset, 'assembly_check', None), (getattr(dataset, 'raw', None) or {}).get('assembly')
    builds = [f'row {index} {path.name}: {said}' for index, path, kind in files if path not in registered
              if (said := caller_file_line(path, kind, candidates, build))]
    if builds:
        lines.append(f'Build of the listed files against this dataset ({build}), from their own coordinates (the first '
                     f'{CALLER_FILE_ROWS:,} rows of an interval file, the header of a bigWig):')
        lines.extend(f'- {entry}' for entry in builds)
    return '\n'.join(lines)


def _heading(line):
    """A line that names a part of a page: a wire key ("key":…), a list family ([family] …) or a title ending in ':'."""
    return bool(re.match(r'(\{?"[\w :.-]+":|\[[^\]]+\] )', line)) or (line.endswith(':') and len(line) < 120)


def to_file(ws, name, result):
    """A describe / catalog / find reply over PREVIEW characters: the whole text goes to <workspace>/pages/<name>-<hash>.md
    (equal pages share one file) and the reply is a preview under INDEX: what the file holds (its parts with their
    line numbers), its path, then the text's start."""
    from .planning import PAGE_BUDGET as PREVIEW   # read per call: the page budget is the one threshold
    text = result.content[0].text
    if len(text) <= PREVIEW:
        return result
    result.content[0].text = page_file(ws, name, text)
    return result


def page_file(ws, name, text):
    """Write text whole to <workspace>/pages/<name>-<hash>.md and return its preview under INDEX characters."""
    folder = ws.store.root / 'pages'
    folder.mkdir(parents=True, exist_ok=True)
    slug = re.sub(r'[^A-Za-z0-9_.-]+', '-', name).strip('-')[:60] or 'page'
    path = folder / f'{slug}-{hashlib.sha256(text.encode()).hexdigest()[:12]}.md'
    # written whole under a temporary name and renamed: a reader never sees a part, and a failed write leaves no
    # truncated page that a later call would take for the whole one
    temporary = folder / f'.{path.name}.{os.getpid()}.{threading.get_ident()}'
    temporary.write_text(text, encoding='utf-8')
    os.replace(temporary, path)
    lines = text.split('\n')
    head = f'{name}: {len(text):,} characters in {len(lines)} lines, whole in {path} (read it there). It holds:'
    index, room = [], INDEX // 2 - len(head)
    for number, line in enumerate(lines, 1):
        if _heading(line):
            entry = f'- line {number}: {line[:70]}'
            if room - len(entry) - 1 < 0:
                index.append('- … (more parts in the file)')
                break
            index.append(entry)
            room -= len(entry) + 1
    preview = '\n'.join([head, *index, 'Start:', ''])
    left = INDEX - len(preview) - 3
    return preview + (text[:left].rsplit('\n', 1)[0] if left > 0 else '') + '\n…'


def batch_reply(ws, names, value):
    """describe of several names: one JSON object per name, {"name": …} first (a text page as {"name", "page"}, a
    refused name as {"name", "refused"}). Over the page budget, the largest pages, one by one, are each kept whole in a
    file of their own (the same text a describe of that name alone gives) and answered with that file's preview, as
    long as that shortens the reply; refusals always stay in it (interaction iteration 3: a 110k question page sent a
    whole batch to one file, and the agents asked again for the measures beside it in 7 of 13 such calls)."""
    from .planning import PAGE_BUDGET
    compact = lambda v: json.dumps(v, ensure_ascii=False, separators=(',', ':'))
    alone, entries = [], []
    for name, page in zip(names, value['pages']):
        if 'refused' in page:
            alone.append(None)
            entries.append(compact({'name': name, 'refused': page['refused']}))
            continue
        text = wire(page).content[0].text
        alone.append(text)
        entries.append(compact({'name': name, 'page': text}) if isinstance(page.get('page'), str)
                       else wire({'name': name, **{k: v for k, v in page.items() if k != 'name'}}).content[0].text)
    reply = lambda: '{"pages":[' + ',\n'.join(entries) + ']}'
    for i in sorted((i for i in range(len(entries)) if alone[i] is not None), key=lambda i: -len(entries[i])):
        if len(reply()) <= PAGE_BUDGET:
            break
        filed = compact({'name': names[i], 'whole_in_file': page_file(ws, names[i], alone[i])})
        if len(filed) < len(entries[i]):
            entries[i] = filed
    return CallToolResult(content=[TextContent(type='text', text=reply())], isError=False)


# Server instructions: the rules that hold for every call first, then the flow. The engine also enforces them: find
# refuses a call without the request text or with a name, and an argument a tool does not have is refused.
RULES = ('Rules for every call: pass the user\'s request to find(question=...) word for word, every time (do not summarize or reword it). '
         'Look up a name (a scientific question, measure, operator, type, parameter set, file format, "catalog", "authoring", "script") with describe(names=[...]), not with find. '
         'explain(query=question name, params=...) or run(..., plan_only=true) returns the plan without running it. '
         'When the request points at data the registry does not match (e.g. "these two samples" without saying which), ask the user where one is present; otherwise choose, and say which choice and why; plan with registry defaults as usual; the plan says where each value comes from. '
         'run waits until the computation is done, long ones too (progress every 60 seconds); do not set wait=0 and poll, and do not run the Python API in a background shell. '
         'No one will supply new or replacement files during this session; work with the files given (a damaged file can be read in part, or the part reported as not done with the reason). ')
FLOW = ('Ways in: find(question=the user\'s words) gives this dataset\'s facts and its scientific questions. A question that fits: '
        'ask(question, request, query=its name), explain(request_id, query, params) for its plan, run(plan_id). A part no question '
        'covers: your own script step in a flow (describe(names=["script"]) has a template). detail reads the results. ')


def instructions(lib, composes):
    """The server instructions. A set with lists (assetset.yaml `listing:`): its usage text, the same text as the first
    page and describe(names=["usage"]), and the library's size; else RULES and FLOW. Neither names the library's
    questions or measures, so the text every connection reads does not grow with the library."""
    from .catalog import set_names
    from .finding import listing_module
    module = listing_module(lib)
    measures = sum(1 for kind in set_names(lib).values() if kind == 'measure') if composes else 0
    size = (f' This asset set registers {len(lib.requests())} scientific questions'
            + (f' and {measures} measures that compose by name.' if composes else '.'))
    from .layered import flow_text, usage_text
    if module is not None:
        return LIFECYCLE_FLOW + usage_text(module.usage() if hasattr(module, 'usage') else module.USAGE) + size
    return LIFECYCLE_FLOW + RULES + flow_text(FLOW) + size


LIFECYCLE_FLOW = ('Plans and runs: ask(question=an English domain question, request=the original user text) records both '
                  'and matches the registered questions. explain(request_id=..., query=..., params=...) makes the plan of a '
                  'chosen question without running jobs; run(plan_id=...) runs that plan. compose(..., plan_only=true) and '
                  'run(..., plan_only=true) make a plan the same way and return a plan_id; without plan_only they plan and run '
                  'at once. A plan lists the choices it could not settle: settle those the request and the data settle; for the '
                  'others, ask the user where one is present; otherwise choose, and say which choice and why. Changed inputs make a new plan. ')


async def finished(ctx, ws, result, wait):
    """A submitted plan's reply: a running one is waited for (progress every 60 seconds) and reread from its plan."""
    if result['status'] == 'running':
        run_id = result['run_id']
        await wait_with_progress(ctx, lambda: ws.join_run(run_id, wait), lambda: ws.store.read_receipt(run_id))
        result = ws.refresh_plan(result['plan_id'])
    return result


def lifecycle_wire(value):
    # Keep durable internals in SQLite; expose IDs, choices and the readable plan.
    public = {key: value[key] for key in ('request_id', 'plan_id', 'status', 'question', 'original_request',
                                         'candidates', 'run_id') if key in value}
    if 'decisions' in value:
        public['decisions'] = [row for row in value['decisions'] if row.get('required')]
    if 'match' in value:
        public['match'] = value['match']
    if 'receipt' in value:
        receipt = value['receipt']
        if receipt.get('will_not_produce'):
            # first screen: what these inputs cannot give, and what would give it
            rows = receipt['will_not_produce']
            shown = lambda row: dict(result=row['title'], outputs=row['outputs'], why=row['why'], give=row['give'],
                                     **({'fix': row['fix']} if row.get('fix') else {}))
            public['will_not_produce'] = dict(
                note='With these inputs the plan will not produce the results under `results`; `give` says what would. '
                     'Routes: give or set it (external_sets, params) and plan again; compute that result as your own '
                     'script step in a flow (describe(names=["script"])); or run without it and say so in the answer. When only '
                     'the user can supply it, ask the user where one is present; otherwise choose, and say which choice and why. `parts`: '
                     'results that still come out, without the outputs named (often plots switched off); mention '
                     'them only when the user asked for those outputs.',
                results=[shown(row) for row in rows if row.get('whole')],
                parts=[shown(row) for row in rows if not row.get('whole')])
        from .planner.coverage import short_rows
        if short := short_rows(receipt.get('coverage')):
            # first screen: the parts the plan does not give whole, in the caller's words
            public['coverage'] = [{k: row.get(k) for k in ('part', 'status', 'reason', 'give')} for row in short]
        public.update(query=query_head(receipt.get('query'), f"detail(plan_id={value['plan_id']!r}, section='limits')"),
                      plan=receipt.get('plan'),
                      parameters_detail=f"detail(plan_id={value['plan_id']!r}, section='parameters')")
        from .compiler import pool_lines, unit_lines
        how_ = receipt.get('how') or {}
        if lines := pool_lines(how_.get('pools')) + unit_lines(how_.get('map_units')) + list(branch_lines(receipt) or []):
            public['plan_notes'] = lines
    elif 'run_id' in value:
        rendered = wire(value)
        head = query_head(value.get('query'), f"detail(run_id={value['run_id']!r}, section='limits')")
        if isinstance(head, dict) and (value.get('delivery_info') or {}).get('layered'):
            # a run that wrote the layered files: its limits are LIMITS.md in the result folder (the short reply names it)
            head = {k: v for k, v in head.items() if k not in ('limits', 'conditional_limits')}
        public.update(query=head,
                      receipt_path=value.get('receipt_path'),
                      page='\n'.join(block.text for block in rendered.content if block.type == 'text'))
    return CallToolResult(content=[TextContent(type='text', text=json.dumps(public, ensure_ascii=False, default=str))],
                          structuredContent=public, isError=value.get('status') == 'failed')


def limit_text(x):
    """One registered limit as text: a string as written, a {text, when} entry as "(when …) text"."""
    if isinstance(x, dict):
        return (f"(when {x['when']}) " if x.get('when') else '') + str(x.get('text', x))
    return str(x)


def is_conditional(x):
    return bool(x.get('when')) if isinstance(x, dict) else str(x).startswith('(when ')


def query_head(query, where):
    """The question block of an explain or run reply: the limits that always hold, and for the conditional ones
    (written "(when …)"; they may or may not hold for this plan) how many and where to read them (interaction
    iteration 3: the whole list was 7 % of everything the agents read, 55 % of it conditional; the always-holding
    ones, e.g. "with only two replicates per condition this is description, not a test", are the ones the agents'
    answers quoted)."""
    if not isinstance(query, dict):
        return query
    limits = query.get('limits') or []
    standing = [limit_text(x) for x in limits if not is_conditional(x)]
    conditional = len(limits) - len(standing)
    return {**{k: v for k, v in query.items() if k != 'limits'},
            **({'limits': standing} if standing else {}),
            **({'conditional_limits': f'{conditional} more apply only under a stated condition ("(when …)"), which '
                                      f'this plan may meet; check them in the full list: {where}'}
               if conditional else {})}


def crash_text(tool, exc):
    """An exception a tool did not expect, said to the caller instead of the bare "Error executing tool <tool>" the
    server reduces it to: its type and message, where in the engine it was raised, and that nothing was started for this call."""
    import traceback
    frames = [f for f in traceback.extract_tb(exc.__traceback__) if '/hicagent/' in f.filename] \
        or traceback.extract_tb(exc.__traceback__)
    at = f" at {Path(frames[-1].filename).name}:{frames[-1].lineno}" if frames else ''
    return (f"{tool} could not handle this call ({type(exc).__name__}: {exc}{at}). This is a fault of the engine, not "
            "of your values, and nothing was started. The same call with other values may fail the same way; the step can "
            "be computed as your own script step in a flow (describe(names=[\"script\"])). Say in the answer which call failed.")


def refusal_page(tool, name, text, fault=False):
    """A call a tool did not take, as a page rather than an exception (an exception reaches the agent prefixed
    "Error executing tool <tool>"): which call, that nothing was started, the reason with what to give instead. `fault`: the
    cause is a fault of the engine (crash_text), so there is nothing in the call to change and the page does not say there is."""
    return CallToolResult(content=[TextContent(type='text', text='\n'.join([
        f"Not run: {tool}" + (f" {name}" if name else '') + ' | nothing was started or written',
        f"- {text}",
        'Nothing ran; this is a fault of the engine, not something the call can change.' if fault
        else 'Nothing ran; the line above says what the call needs.']))], isError=True)


# An argument a tool does not take is otherwise dropped by the SDK without a word (pydantic ignores extra fields): a
# mistyped compose(plan_only=true) would then run the whole computation instead of planning.
class HiCAgentServer(MCPServer):
    async def call_tool(self, name, arguments, context=None):
        tool = self._tool_manager.get_tool(name)
        known = set(((tool.parameters if tool else None) or {}).get('properties', {}))
        unknown = [k for k in arguments or {} if tool and k not in known]
        if unknown:
            import difflib
            hints = [f"{k} (closest: {', '.join(close)})" if (close := difflib.get_close_matches(k, sorted(known), 2, 0.5)) else k
                     for k in unknown]
            return refusal_page(name, None, f"{name} has no argument {', '.join(hints)}; its arguments are {', '.join(sorted(known))}.")
        try:
            return await super().call_tool(name, arguments, context)
        except Exception as exc:
            locked = exc
            while locked is not None and not isinstance(locked, WorkspaceLocked):
                locked = locked.__cause__ or locked.__context__
            if locked is None:
                raise
            # what the agent reads instead of "Error executing tool <tool>": the lock, the wait, the retry
            return CallToolResult(content=[TextContent(type='text', text=f'Failed: {name} | {locked}')], isError=True)


def layered_find_doc(doc, lib):
    """The find tool description: under classic as written; under presentation layered the clause on the lists ("every scientific
    question and every measure, one line each ... one in full") is the USAGE find bullet of the set (listing.LAYERED_FIND,
    LAYERED-PROMPT-REVIEW §3), the rest unchanged. A set whose listing module has no such text keeps today's."""
    from .catalog import presentation
    from .finding import listing_module
    module = listing_module(lib)
    if presentation() != 'layered' or not hasattr(module, 'LAYERED_FIND'):
        return doc
    start = doc.index(', and on a set with lists every scientific question and every measure, one line each')
    end = doc.index('describe(names=[...]) one in full.', start) + len('describe(names=[...]) one in full.')
    return doc[:start] + '. ' + module.LAYERED_FIND + doc[end:]


def create_server(dataset=None, workspace=None, assets=None, registry=None, previous=None):
    dataset = dataset or Config().get('dataset')
    if not dataset:
        raise ValueError('Set HICAGENT_DATASET or pass a dataset name.')
    initial_dataset = dataset
    first = open_workspace(dataset, workspace, assets, registry, previous)
    from .finding import find_page
    find_page(first.library())   # a set without a find page is refused here, before any call
    workspaces = {dataset: first}
    lists_shown = {}   # dataset name -> hash of the one-line lists this conversation's find last gave (finding.find)

    def ws_for(name):
        if name not in workspaces:
            workspaces[name] = open_workspace(name, assets_dir=assets, registry_dir=registry)
        return workspaces[name]
    def home(dataset, **ids):
        """The dataset whose workspace holds the plan, request or run the call names (lifecycle_lookup): a caller who composed on
        another dataset need not repeat dataset= on run(plan_id) or detail(plan_id). LookupError when none or several hold it."""
        from .lifecycle_lookup import resolve_dataset, workspace_roots
        opened = {name: ws.store.root for name, ws in workspaces.items()}
        return resolve_dataset(dataset, workspace_roots(Config().workspaces, opened), **ids)
    from .catalog import composes as composes_by_name
    composes = composes_by_name(workspaces[dataset].library())
    mcp = HiCAgentServer('HiCAgent', instructions=instructions(workspaces[dataset].library(), composes))

    @mcp.tool(structured_output=False)
    async def ask(question: str, request: str, dataset: str = initial_dataset,
                  query: str | None = None, params: dict | None = None) -> CallToolResult:
        """Record a request: question is its English domain formulation; request preserves the user's original text.
Returns the matching registered questions and the choices a plan needs; explain plans the chosen one. No computation is started. query=a registered
question's name plans that question with params (its values; the plan says where each value comes from)."""
        try:
            return lifecycle_wire(await asyncio.to_thread(ws_for(dataset).ask, question, request, query=query, params=params))
        except Exception as exc:
            return refusal_page('ask', query, str(exc))

    @mcp.tool(structured_output=False)
    async def explain(dataset: str = initial_dataset, request_id: str | None = None,
                      query: str | None = None, flow: str | None = None, params: dict | None = None,
                      provide: dict | None = None, accept: list[str] | None = None,
                      external_sets: dict | None = None, name: str | None = None) -> CallToolResult:
        """Explain and persist a plan without executing jobs. A required decision the request and the data settle is yours to set; for the others, ask the user where one is present; otherwise choose, and say which choice and why; then explain again.
Only a ready plan can run with run(plan_id=...). detail(plan_id=..., section='parameters') pages resolved values and sources; section='limits' lists the template's limits."""
        try:
            dataset = home(dataset, request_id=request_id)
            result = await asyncio.to_thread(ws_for(dataset).explain, request_id=request_id, query=query, flow=flow,
                                            params=params, provide=provide, accept=accept, external_sets=external_sets, name=name)
            return lifecycle_wire(result)
        except Exception as exc:
            return refusal_page('explain', query or flow, str(exc))

    @mcp.tool(structured_output=False)
    async def register_assets(source: str | None = None, dataset: str = initial_dataset) -> CallToolResult:
        """Validate and activate the reviewed asset source as an immutable database revision for this workspace."""
        try:
            return wire(await asyncio.to_thread(ws_for(dataset).register_assets, source))
        except Exception as exc:
            return refusal_page('register_assets', source, str(exc))

    @mcp.tool(structured_output=False)
    async def register_operator(manifest: str, dataset: str = initial_dataset, replace: bool = False) -> CallToolResult:
        """Register your own operator (and, when a method truly needs one, an image) in this workspace only, as an unreviewed candidate: use it when the library has no measure or operator for a step the request needs and the step must compose with library operators (for_each, as the input of a library operator); a one-off computation is simpler as a script step in a flow (describe(names=["script"])). It stays in this workspace and is not added to the library; it is used by name in flows here (operator: <name>), and the run page names it as unreviewed. manifest is the path of a YAML file like:
operators:
  my_caller:
    impl: my_caller.py               # defines run(ctx, inputs, params) -> StepOutput; beside the manifest
    sources: [helpers.py]            # other files it imports, relative (from .helpers import ...)
    does: "What it computes, in one sentence, as the paper or tool defines it."
    inputs: {tracks: {type: di_track, count: {min: 1}}}
    outputs: {domains: {type: domain_set, files: [result/my_caller/domains.parquet], identity: {reference: inherit}}}
    params: {seed: {type: int, default: 0, basis: "Why this default: the paper's or the tool's value."}}
    reads_facts: {tracks: [sample, condition]}
    reference: {source: "Paper and tool", script: "file of the original", same: ["what matches"], differs: ["what does not"]}
The code runs in the worker image (Python 3.12 with numpy, pandas, scipy, scikit-learn, cooler, cooltools) and imports only these, the standard library, hicagent.asset_api (StepOutput) and its own sources, never assets.* (copy a helper instead). Python there is the usual way. If the method truly needs another tool, add its image in the same manifest, pinned by digest, and run the tool's own script:
images:
  tadcompare-1.20.0: {path: "docker://quay.io/biocontainers/bioconductor-tadcompare@sha256:<digest>", source: "where it comes from (tag, build)"}
with, on the operator, environment: tadcompare-1.20.0 and interpreter: [Rscript] (impl is then the script; it reads the job file given as its last argument and writes the result file it names: describe(names=["operators"])). replace=true installs a new revision under the same name."""
        try:
            return wire(await asyncio.to_thread(ws_for(dataset).register_operator, manifest, replace=replace))
        except Exception as exc:
            return refusal_page('register_operator', manifest, str(exc))

    def find(question: str = '', dataset: str = initial_dataset, query: str | None = None) -> CallToolResult:
        """Rules: question is the user's request word for word, every time (do not summarize or reword it). Look a name up with describe, not with find.
find(question): this dataset's hard facts (conditions and their samples, replicates, time axis, registered sets, how to declare the user's file, parameter sets), the runs already made here, and on a set with lists every scientific question and every measure, one line each, in a fixed order (nothing is ranked; one line per family once they pass 25,000 characters; in full on the conversation's first find and whenever they change, otherwise one line saying they are unchanged and that describe(names=["lists"]) gives them again); catalog(kind=...) gives the full rows and filters, describe(names=[...]) one in full. A reply longer than 40,000 characters is kept whole in a file in the workspace; the reply names the file, what it holds (with line numbers) and its start.
query is refused: a chosen question is planned with ask(question, request, query=its name) and explain(request_id, query, params)."""
        if not question.strip():
            return refusal_page('find', None, "question is required: the user's request word for word. "
                                'To look up a name without a request, use describe(names=[...]).')
        if query is not None:
            return refusal_page('find', query, 'find takes no query. To plan a chosen question: ask(question=..., request=..., '
                                f'query={json.dumps(query, ensure_ascii=False)}), then explain(request_id=..., query=..., params=...); '
                                f'to look a name up: describe(names=[{json.dumps(query, ensure_ascii=False)}]).')
        try:
            ws = ws_for(dataset)
            seen = dict(lists_shown)   # kept only once the reply is built: a failed find leaves the lists unseen
            reply = wire(ws.find(question, shown=seen))
            if inputs := caller_inputs_line(Path.cwd(), ws.library(), ws.dataset):
                reply.content[0].text = inputs + '\n\n' + reply.content[0].text
            reply = to_file(ws, 'find', reply)
            lists_shown.update(seen)
            return reply
        except ValueError as exc:
            return refusal_page('find', query, str(exc))
        except Exception as exc:
            return refusal_page('find', query, crash_text('find', exc), fault=True)

    find.__doc__ = layered_find_doc(find.__doc__, workspaces[dataset].library())
    mcp.tool(structured_output=False)(find)

    @mcp.tool(structured_output=False)
    def describe(names: list[str] | str | None = None, dataset: str = initial_dataset, name: str | None = None) -> CallToolResult:
        """Rule: names are names registered in this asset set or dataset (from a list or a page, never guessed); a name nothing registers is refused with a pointer to describe(names=["catalog"]); in a batch only that name is refused, beside the pages found. Use name for one lookup or names for a batch.
The page of: a scientific question (its usage card: parameters with defaults and their basis, inputs, what it delivers one line per measure, switches, limits; "<name>:delivers" gives every table with its columns and rows and the outputs, "<name>:outline" and "<name>:include" the flow parts; the call that plans it: ask(query=its name), then explain), a measure (what it is, unit, how users ask for it, switches, limits, the compose call), an operator ("<operator>:methods" gives its methods and provenance), type, condition, registered external set or file format (how to declare a user's file), a parameter set, or a keyword: usage (how to choose and the rules), catalog (every scientific question), measures, preset, external_sets, authoring, script, operators. describe(names=["authoring"]) and describe(names=["script"]) say how to write a query file and a script step, when no question or composition covers the request.
A reply longer than 40,000 characters is kept whole in a file in the workspace; the reply names the file, what it holds (with line numbers) and its start. Several names: one entry per name ({"name", …}); only the largest pages, until the rest fits, go each to a file of its own ({"name", "whole_in_file"}); the others and any refused name stay in the reply."""
        if (name is None) == (names is None):
            return refusal_page('describe', None, 'Give either name or names.')
        if names is not None:
            name = names[0] if isinstance(names, list) and len(names) == 1 else names
        label = ', '.join(name) if isinstance(name, list) else name
        try:
            if isinstance(name, list) and not name:
                raise ValueError('names is empty: give one name or several')
            ws = ws_for(dataset)
            value = ws.describe(name)
            if isinstance(name, list):
                return to_file(ws, label, batch_reply(ws, name, value))
            return to_file(ws, label, wire(value))
        except ValueError as exc:
            return refusal_page('describe', label, str(exc))
        except Exception as exc:
            return refusal_page('describe', label, crash_text('describe', exc), fault=True)

    @mcp.tool(structured_output=False)
    async def run(ctx: Context, dataset: str = initial_dataset, query: str | None = None, flow: str | None = None, params: dict | None = None,
            provide: dict | None = None, plan_only: bool = False, accept: list[str] | None = None,
            wait: float | None = None, question: str | None = None, name: str | None = None,
            external_sets: dict | None = None, like: str | None = None,
            plan_id: str | None = None, choices: dict | None = None, parts: list[dict] | None = None) -> CallToolResult:
        """Run a reviewed explain result with plan_id. choices may echo explained values; changes require explain again.
Expert calls: query is a scientific question's name from the question catalog (a composition's plan is run with the plan_id compose(..., plan_only=true) returns); params holds only the values that change; plan_only=true explains without running and returns a plan_id; unknown arguments are refused.
Compile and run a query or a query file; external_sets={set name: declaration} imports unregistered files read-only, declaration format in describe(names=["external_sets"]); an earlier run's object in this workspace goes in provide or external_sets as {"object": "<id>"}. When done, deliverables gives a readable bounded summary per file, methodology the methods actually used and the checks, judgment where to fill in the judgment, and basis can be cited directly; with no delivered files, outputs[].table returns the declared tables, and how.methods has one line per finished operator, listing only the parameters used that differ from the registered defaults and the source script name; full card at the how.methods_detail path or describe(names=[operator name]). run without wait waits until the computation is done, long ones too (the engine reports progress every 60 seconds and the call is not cut off); do not set wait=0 and poll yourself, and do not call the Python API in a shell background job and poll it. To do it as last time and change only a few values: like="previous" (the latest run of the same template in the previous request; when none was handed over, this workspace\'s own latest run of it, completed first, and the reply says which run it took) or like=run_id; the parameters, provide, external_sets and accept set last time are carried over as they were, and params holds only what changes now; unchanged steps are reused. parts=[{"part": "<what you want answered, in your words>", "measures": [measure ids]}] makes the plan's coverage field answer per part (planned, partial, not_planned, not_available); a part without a target changes no step or value. A part no measure answers yet is given with measures: [] (its coverage then says so); it is a part to answer another way (another measure, or your own script step), not an error. A part may also give target={"type": ...}: region or domain with region "chrom:start-end"; element with name and/or region, and partners; contrast with conditions [a, b]; series with an optional name; features with sets [names]. The plan then fills the parameter that takes that kind of target, adds a measure that answers it if none of the part's measures does, and says in coverage and how.targets what became of it, so state the type yourself: the words of the part are never read."""
        try:
            dataset = home(dataset, plan_id=plan_id)
        except LookupError as exc:
            return refusal_page('run', plan_id, str(exc))
        ws = ws_for(dataset)
        try:
            if plan_id:
                if plan_only or any(v is not None for v in (query, flow, params, provide, accept, question, name, external_sets, like, parts)):
                    raise ValueError('plan_id runs the explained invocation; use explain again to change its arguments.')
                result = await asyncio.to_thread(ws.run_plan, plan_id, choices, wait=0)
            else:
                if choices is not None:
                    raise ValueError('choices requires plan_id')
                result = await asyncio.to_thread(ws.run, query, flow, params, provide, plan_only, accept, 0, question, name, external_sets, like, parts)
        except ValueError as exc:
            return refusal_page('run', query or flow, str(exc))
        except Exception as exc:
            return refusal_page('run', query or flow, crash_text('run', exc), fault=True)
        result = await finished(ctx, ws, result, wait)
        return lifecycle_wire(result) if plan_id else wire(layered_plan(ws, result))

    @mcp.tool(structured_output=False)
    async def detail(ctx: Context, dataset: str = initial_dataset, run_id: str | None = None, object_id: str | None = None, section: str | None = None,
               check: str | None = None, page: int = 0, page_size: int | None = None, wait: float | None = None, step: str | None = None,
               path: str | None = None, columns: list[str] | None = None, where: dict | None = None,
               measure: str | list[str] | None = None, plan_id: str | None = None,
               request_id: str | None = None, order_by: str | None = None, top: int | None = None) -> CallToolResult:
        """Rules: detail reads only runs made in this workspace; long sections come in pages (page=0, 1, …) and the reply says how many there are.
detail needs run_id (or plan_id, request_id, object_id): every run, compose and explain reply carries them. The summary is merged by logical step; section=steps/jobs/values/checks are paged, check= looks up a check, wait= waits for a change in progress. section=steps gives each step's wiring, parameters, job count and reuse; step=step id gives that step's full declaration and checks. section=deliverables gives per-file notes (path=directory or file for that part only), section=methodology the full methods text (when long, in parts: page=0, 1, … reads part 1, 2, …); section=limits all limits the template registers (also with plan_id; the run and explain replies list the ones that always hold and count the conditional ones, which may apply to this plan); section=cards, measure=measure name or list of names gives the full verdict card: the verdict cards in the run reply are only the first screen (a long card page is cut there to each card's header and first lines, and the reply says so; the whole page is the delivery file cards.md); to see a measure's verdict range, each seed, the other depth branch, each sample's value with numerator and denominator, all limits and the delivered tables, use this; it costs less than reading the tables (without measure: all the cards if they fit one reply, else each card's name and size; the cards go back in order up to about 40,000 characters a call and the rest are named); section=table, path=a delivered table gives some columns and rows of it (columns=[column], where={column: value or list of values}), compact with no alignment spaces; it costs less than cat on the whole table. A table is read in pages of rows: page counts from 0 (page=0 is the first rows, page=1 the next, …) with page_size=rows a page (without it, as many rows as fit about 8,000 characters); order_by=a column (a - in front for descending) puts the rows in that order first, and top=n keeps only the first n rows after that, so order_by=\"-value\", top=10 is the ten largest. When rows are left out, the reply's last line says which rows it shows (rows first–last of n) and is the call for the next rows and the path of the whole file for read_file. A reply longer than 40,000 characters is kept whole in a file in the workspace; the reply names the file, what it holds (with line numbers) and its start."""
        try:
            dataset = home(dataset, plan_id=plan_id, request_id=request_id, run_id=run_id)
        except LookupError as exc:
            return refusal_page('detail', plan_id or request_id or run_id, str(exc))
        ws = ws_for(dataset)
        if plan_id or request_id:
            if (plan_id and request_id) or run_id or object_id:
                return refusal_page('detail', None, 'Give one of plan_id, request_id, run_id or object_id.')
            kind, key = ('plans', plan_id) if plan_id else ('requests', request_id)
            record = ws.store.get_record(kind, key)
            if record is None:
                return refusal_page('detail', key, 'No such lifecycle record.')
            if section == 'limits' and plan_id:
                limits = ((record.get('receipt') or {}).get('query') or {}).get('limits') or []
                text = '\n'.join([f'{plan_id} | limits this template registers (all; a "(when …)" one holds when its '
                                   'condition does, check it against this plan\'s values):'] + [f'- {limit_text(x)}' for x in limits])
                return to_file(ws, f'detail {plan_id} limits', CallToolResult(content=[TextContent(type='text', text=text)]))
            if section in ('parameters', 'decisions'):
                page_size = page_size or 20
                if page < 0 or page_size < 1:
                    return refusal_page('detail', key, 'page must be nonnegative and page_size positive.')
                rows = record.get('resolution' if section == 'parameters' else 'decisions', [])
                hidden = []
                if section == 'parameters':
                    # a row whose value is empty and is the template's empty default says nothing (no_contrast: '');
                    # the plan record keeps it, the page names it
                    hidden = [r['name'] for r in rows if empty_default(r)]
                    rows = [r for r in rows if not empty_default(r)]
                value = {('plan_id' if plan_id else 'request_id'): key, 'section': section,
                         'page': page, 'total': len(rows), 'items': rows[page * page_size:(page + 1) * page_size],
                         **({'hidden_empty': f'{len(hidden)} parameters whose value and template default are both empty, '
                                             f'kept in the plan record: {", ".join(hidden)}'} if hidden else {})}
                text = json.dumps(value, ensure_ascii=False)
                from .planning import PAGE_BUDGET
                if len(text) > PAGE_BUDGET:
                    # text only: a client shows structuredContent instead of the text when both are sent
                    return CallToolResult(content=[TextContent(type='text', text=page_file(ws, f'detail {key} {section} {page}', text))])
                return CallToolResult(content=[TextContent(type='text', text=text)], structuredContent=value)
            if section is not None:
                return refusal_page('detail', key, 'Lifecycle sections are parameters, decisions or limits (plan_id); omit section for summary.')
            if plan_id and record.get('run_id'):
                return lifecycle_wire(ws.refresh_plan(plan_id))
            return lifecycle_wire(record)
        if run_id is None and object_id is None:
            return refusal_page('detail', None, NO_RUN)
        def receipt():
            identity_run = run_id or ws.store.get(object_id)['provenance']['run']
            return ws.store.read_receipt(identity_run)
        try:
            result = await wait_with_progress(ctx,
                lambda: ws.detail(run_id, object_id, section, check, page, page_size, wait, step, path, columns, where, measure, order_by, top), receipt)
        except ValueError as exc:
            raise ToolError(str(exc)) from exc
        # a reply over the page budget (one long card: decay_ratio's per-bin verdicts were 77k) is kept whole in a
        # file with an index, as describe / catalog / find are (decision F2)
        return to_file(ws, ' '.join(str(x) for x in ('detail', run_id or object_id, section, measure) if x), wire(result))

    from .finding import listing_module
    if listing_module(workspaces[dataset].library()) is not None:   # a set with lists (assetset.yaml listing:)
        @mcp.tool(structured_output=False)
        def catalog(kind: str, dataset: str = initial_dataset, family: str | None = None, needs: str | None = None,
                    verdict: str | None = None, keywords: list[str] | None = None) -> CallToolResult:
            """Rules: nothing here is ranked or scored; the rows are for choosing, how to use a chosen one is describe(names=[its name]); every name you then use comes from these rows or a describe page (a compiled plan shows it is real); a row this dataset cannot run is listed with what it lacks, not hidden.
kind="questions" (a question that fits brings its defaults, endpoints and limits): every scientific question by family then name: what it answers, what it delivers and how each is judged, its measures (* main), what it gives beyond composing them (or "equivalent to composing these measures"), which to take instead, whether it runs on this data. kind="measures": every measure by family then name: what it is, how users say it, what it reads (unit; judged against replicates, by its own rule, or descriptive only), the inputs it needs and whether this dataset has them, the questions that use it.
Optional filters only narrow the list: family=, needs=<input, e.g. "peak_sets", or a set type, e.g. "peak_set">, verdict= (measures: replicates, rule, descriptive, none, or a combined-verdict filter the enabled sets list on catalog), keywords=[...] (a shortcut: English words and phrases with their glossary synonyms, each keyword its own group of hits; a keyword without one says so with the closest names). Longer than a page: one line per family, family= opens one. A reply longer than 40,000 characters is kept whole in a file in the workspace; the reply names the file, what it holds (with line numbers) and its start."""
            try:
                ws = ws_for(dataset)
                text = ws.catalog(kind, family=family, needs=needs, verdict=verdict, keywords=keywords)
                return to_file(ws, f'catalog {kind}' + (f' {family}' if family else ''), wire({'page': text}))
            except ValueError as exc:
                return refusal_page('catalog', kind, str(exc))
            except Exception as exc:
                return refusal_page('catalog', kind, crash_text('catalog', exc), fault=True)

    if composes:   # a set that composes by measure names (catalog.py)
        @mcp.tool(structured_output=False)
        async def compose(ctx: Context, measures: list[str] | None = None, dataset: str = initial_dataset, params: dict | None = None,
                          plan_only: bool = False, provide: dict | None = None, accept: list[str] | None = None,
                          wait: float | None = None, question: str | None = None, name: str | None = None,
                          external_sets: dict | None = None, qualifiers: dict | None = None,
                          overrides: dict | None = None, preset: str | None = None, base: str | None = None,
                          add: list[str] | None = None, drop: list[str] | None = None, comparison: str | None = None,
                          parts: list[dict] | None = None) -> CallToolResult:
            """Rule: measures are names from find's lists, catalog(kind="measures") or a describe page, never guessed (a guessed name traces to nothing). compose(measures=[...], params=..., plan_only=true) returns the plan without running it: the measures to compute, the shared and reused steps, each parameter's value and source; run(plan_id=the plan_id it returns) runs that plan, or the same call without plan_only explains and runs it at once (a composition is not run by run(query=its plan name)).
compose(..., plan_only=true) is explain for a composition: its reply ends with run(plan_id=...), which runs exactly that plan.
Use it when the user picks the measures. comparison= names a comparison registered by an enabled set (catalog and describe list them). A question that covers most of the request and lacks a measure or two: compose(base=its name, add=[measure names], drop=[its measures to leave out], plan_only=true) keeps its measures and what it gives beyond them (endpoints, its defaults and limits; the receipt says derived_from); composing its measures plus others by name loses that, and the plan says what. The reference objects a family needs are added automatically. Use ["enabled"] or [] for on/off switches (true/false also work). For a condition list, use registered names, for example between_conditions=["Treatment A", "Treatment B"]. plots: ["enabled"] in params draws each measure's default plot (a measure without one draws none; the plan says so). preset=parameter set name (e.g. "custardpy_defaults") applies a registered set of values when the user asks for a named pipeline or their usual parameters; params win over it. External files: choose a registered set by name in its parameter (e.g. anchor_sets=["untreated_loops"]); declare your own in the same call with external_sets={name: declaration} (how: describe(names=["external_sets"])). parts as for run. Other parameters as for run; without wait it waits until the computation is done."""
            ws = ws_for(dataset)
            label = ', '.join(measures or []) or (f'base={base}' if base else '')
            try:
                result = await asyncio.to_thread(ws.compose, measures, qualifiers, overrides, params, provide, plan_only,
                                                 accept, None if plan_only else 0, question, name, external_sets, preset,
                                                 base, add, drop, comparison, parts)
            except ValueError as exc:
                return refusal_page('compose', label, str(exc))
            except Exception as exc:
                return refusal_page('compose', label, crash_text('compose', exc), fault=True)
            return wire(layered_plan(ws, await finished(ctx, ws, result, wait)))
    from .layered import tool_description
    for tool in mcp._tool_manager.list_tools():       # fixed here, at server start: layered says where the results are
        tool.description = tool_description(tool.name, tool.description)
    return mcp


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--dataset', default=Config().get('dataset'),
                        help='dataset registry name (or set HICAGENT_DATASET)')
    parser.add_argument('--workspace')
    parser.add_argument('--assets', help='the asset repository (holds sets/<name>/)')
    parser.add_argument('--asset-sets', help='the asset sets to enable, names or directories separated by ":" or "," '
                        '(the sets they require come along); sets HICAGENT_ASSET_SETS for this server')
    parser.add_argument('--registry')
    parser.add_argument('--previous', help='history.jsonl of the previous request\'s run; without it there is no "how it was done last time"')
    args = parser.parse_args()
    if args.asset_sets is not None:
        os.environ['HICAGENT_ASSET_SETS'] = args.asset_sets
    if not args.dataset:
        parser.error("--dataset is required unless HICAGENT_DATASET or dataset is configured")
    create_server(args.dataset, args.workspace, args.assets, args.registry, args.previous).run()


if __name__ == '__main__':
    main()
