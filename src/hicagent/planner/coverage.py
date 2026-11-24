"""Stage G of the planner, the "not done" facts of a plan: what it does not produce, and why.

Stage 2.3 gathers here what was spread over the report seam, the compiler and `not_produced.py` (deleted): the reason
sentences (`skip_line`, `unavailable_names`, `reason`), the rows of the measures left out (`left_out_rows`), the
measures a switch leaves off (`off_measures`), the steps that run without the caller's files, and the union
`will_not_produce`. Moved unchanged (2.3-a); CHANGELOG-S2.md maps each old location to its function here.

What `not_produced.py` said of the reasons:
What a plan will not produce with the inputs it was given, and why: the delivery's `not_produced` reasons and
explain's `will_not_produce` come from the rows made here, so the two say the same.

The reasons, said apart (a table with no rows is never delivered):
- switch off: a parameter turns the output off (compiler `not_produced`);
- skipped: a declared precondition is not met, or every input of the step is an optional set of the caller's
  files (or of steps skipped for that) and none was given: the step is not run (compiler `left_out`);
- computed without: the step runs on its other inputs but got none of the caller's files on its optional list
  inputs (e.g. peaks from `peak_sets`); a table of it with no rows says so, and so does a table of a step that reads
  only such steps.
Anything else with no rows is "the mode does not apply": the data and settings gave no row.
"""

import json
import re

from ..compiler import ASKED, _optional, _refs, _slot, closure, delivery_sources, delivery_switches, input_refs
from .compose.assets import switch_parameters
from .compose.consts import SWITCH_ON
from .part_targets import SATISFIED

MODE = 'not produced this time (mode does not apply)'
ON_TEXT = '[' + ', '.join(SWITCH_ON) + ']'   # the value that turns a vocabulary switch on, as the plan has always said it: [enabled]


def optional_list(item):
    """An input that may be empty and has no upper bound (a list of the caller's sets)."""
    item = _slot(item)
    count = item.get('count')
    return _optional(item) and not (isinstance(count, dict) and 'max' in count)


def caller_inputs(query):
    """{query input: [the list parameters its select names]} for the inputs the caller fills by naming registered or
    declared sets (`select: {external_sets: $param}`)."""
    out = {}
    for name, spec in (query.get('inputs') or {}).items():
        select = (spec or {}).get('select') or {}
        refs = sorted(_refs(select.get('external_sets'))) if isinstance(select, dict) else []
        if refs:
            out[name] = refs
    return out


def _owner(ref, steps):
    return ref if ref in steps else ref.rpartition('.')[0] if ref.rpartition('.')[0] in steps else None


def caller_slots(spec_inputs, binding, given, emptied=()):
    """{slot: refs} of the step's optional list slots bound only to the caller's sets (`given`, caller_inputs) or to
    steps skipped because they got none (`emptied`). The one rule the compiler (which steps run) and the delivery
    (why a table is empty) both use."""
    out = {}
    for slot, item in spec_inputs.items():
        refs = input_refs(binding.get(slot, []))
        if refs and optional_list(item) and all(r in given or _owner(r, emptied) for r in refs):
            out[slot] = refs
    return out


def empty_input_steps(steps, query, inputs):
    """{step id: {slots, params, via}} for the steps that run without any of the caller's files on their optional list
    inputs (`via` empty; slots dropped because they read skipped steps count, step['without']), or whose fed inputs
    all come from such steps (`via` names them)."""
    given = caller_inputs(query)
    ids = {step['id'] for step in steps}
    out = {}
    for step in steps:
        spec = (step.get('spec') or {}).get('inputs') or {}
        binding = step['in'] if isinstance(step.get('in'), dict) else dict(zip(spec, step.get('in') or []))
        caller = caller_slots(spec, binding, given)
        without = step.get('without') or {}
        empty = {slot: refs for slot, refs in caller.items() if not any(inputs.get(r) for r in refs)}
        if (caller or without) and len(empty) == len(caller):
            params = {p for refs in empty.values() for r in refs for p in given[r]} | {p for ps in without.values() for p in ps}
            out[step['id']] = dict(slots=sorted(set(empty) | set(without)), params=sorted(params), via=[])
            continue
        if caller:
            continue
        # fed only by steps that got nothing of the caller's: empty for their reason
        other = [r for slot in spec for r in input_refs(binding.get(slot, []))]
        owners = [_owner(r, ids) for r in other if inputs.get(r) or _owner(r, ids)]
        if owners and all(o in out for o in owners):
            roots = [out[o] for o in dict.fromkeys(owners)]
            out[step['id']] = dict(slots=sorted({s for r in roots for s in r['slots']}),
                                   params=sorted({p for r in roots for p in r['params']}),
                                   via=list(dict.fromkeys(owners)))
    return out


def reason(row):
    """The not_produced reason of a table with no rows from a step that got none of the caller's files (row of
    empty_input_steps): the step ran, on its other inputs."""
    given = ', '.join(row['params'])
    if row['via']:
        return f"no rows: computed from tables made without {', '.join(row['slots'])} ({given} empty)"
    return f"no rows: computed without {', '.join(row['slots'])} ({given} empty)"


def _readers(steps, query, params):
    """The running steps that read any of `params` (in their parameters, their switches or the caller sets they
    bind), with every step downstream of them."""
    given = caller_inputs(query)
    hit = set()
    for step in steps:
        spec = (step.get('spec') or {}).get('inputs') or {}
        binding = step['in'] if isinstance(step.get('in'), dict) else dict(zip(spec, step.get('in') or []))
        refs = [r for b in binding.values() for r in input_refs(b)]
        read = (_refs(step.get('params') or {}) | _refs(step.get('when'))
                | {p for r in refs for p in given.get(r, [])} | {p for ps in (step.get('without') or {}).values() for p in ps})
        if read & set(params) or any(_owner(r, hit) for r in refs):
            hit.add(step['id'])
    return hit


def summary_output(spec):
    """Whether a template output is a measure's summary table (`summary_of: <measure>`, stage 3). It belongs to no entry of
    `measure_outputs`, so it is no asked output: it is never a coverage row or a "not produced" line (what it reads is
    reported by the measure's own outputs)."""
    return bool(spec.get("summary_of"))


def will_not_produce(query, steps, outputs, outputs_off, skipped_outputs, skip_hits, refs, empty, left_out_measures=(),
                     measure_names=None):
    """[{measure, title, outputs, whole, kind, why, give, fix, unchanged}] for explain's first screen and the README's
    Not answered: the template's results this call will not produce, or produces without some of the caller's files,
    and what would produce them. Only the measures the call asks for (left_out_measures are dropped).
    give: parameter or switch names; fix: the skip's own sentence; unchanged: giving them changes no other result.
    outputs: the kept outputs; outputs_off: {output: switches off}; skipped_outputs and skip_hits ({output: its
    left-out row}): the compiler's; refs: {output: the step refs it comes from}; empty: empty_input_steps."""
    by_output = {}
    for name, switches in outputs_off.items():
        by_output[name] = ('switch off', f"switch off ({', '.join(switches)})",
                           [f'{s[4:]} off' if s.startswith('not ') else s for s in switches], None,
                           [s.removeprefix('not ') for s in switches])
    for name, why in skipped_outputs.items():
        hit = skip_hits.get(name.partition('.')[0]) or {}
        if hit.get('not_applicable'):
            continue    # nothing would produce it (a comparison with the control on a one-condition dataset)
        params = hit.get('params') or []
        by_output[name] = ('skipped', why, params, None if params else hit.get('fix'), params)
    for name, sources in refs.items():
        if name in by_output or name not in outputs:
            continue
        rows = [empty.get(r) or empty.get(r.rpartition('.')[0]) for r in sources]
        if sources and all(rows):
            params = sorted({p for row in rows for p in row['params']})
            by_output[name] = ('computed without', reason(rows[0]), params, None, params)
    dropped = {r['measure'] for r in left_out_measures or []}
    measures = query.get('measure_outputs') or {name: [name] for name in by_output}
    sources = {name: spec['from'] for name, spec in outputs.items()}
    out = []
    for measure, names in measures.items():
        hit = [n for n in names if n in by_output]
        if not hit or measure in dropped:
            continue
        kinds = list(dict.fromkeys(by_output[n][0] for n in hit))
        params = sorted({p for n in hit for p in by_output[n][4]})
        # the other results stay as they are when no running step outside this measure reads what is to be given
        reading = _readers(steps, query, params) if params else None
        others = [n for n, ref in sources.items() if n.partition('.')[0] not in names]
        unchanged = reading is not None and not any(
            (ref if ref in reading else ref.rpartition('.')[0]) in reading for n, ref in sources.items() if n in others)
        out.append(dict(measure=measure, title=(measure_names or {}).get(measure, measure),
                        outputs=hit, whole=len(hit) == len(names) and 'computed without' not in kinds,
                        kind=kinds[0] if len(kinds) == 1 else 'mixed',
                        why=list(dict.fromkeys(by_output[n][1] for n in hit)),
                        give=list(dict.fromkeys(g for n in hit for g in by_output[n][2])),
                        fix=next((by_output[n][3] for n in hit if by_output[n][3]), None), unchanged=unchanged))
    return out


# ---- moved from compiler.py --------------------------------------------------------------------------------------------

def unavailable_names(row, by_measure, kept_outputs):
    """What a skipped step leaves unavailable, named at the level it is lost. An item (the measure) is named whole when
    none of its outputs (measure_outputs) is still produced, or when the template names no outputs per measure; a
    measure whose other outputs are delivered is named by the output it lost and the step that would have made it
    ("chromosome_pair_enrichment: output change (step chrom.change)"), so the line does not read as the measure gone."""
    names = []
    for item in row["items"]:
        outputs = by_measure.get(item) or []
        lost = [o for o in outputs if o in row["lost"]]
        names.append(f"{item}: output {', '.join(lost)} (step {', '.join(row['steps'])})"
                     if lost and kept_outputs & set(outputs) else item)
    return names


def skip_line(row):
    """The reason a left-out step's outputs are not there, as the receipt's skipped_* records say it."""
    if row.get("not_applicable"):
        return f"not applicable: {row['item']} needs {row['needs']}, has {row['has']}"
    return f"skipped: {row['item']} needs {row['needs']}, has {row['has']}"



def off_measures(query, values, not_produced, library):
    """[{measure, switches: [{parameter, on}]}]: the template's measures (asked ones, when params.measures names some)
    that this plan does not compute because a switch of theirs (the measure entry's `when`) is off; `on` is the value
    that turns it on when the parameter is a vocabulary switch (unit `switch`: given [enabled]), else None (the caller
    supplies the data the parameter names)."""
    asked = set(values.get(ASKED) or [])
    out = []
    specs = query.get("parameters") or {}
    entries = [(e["measure"], re.split(r"[,\s]+", str(e["when"]))) for e in query.get("measures") or []
               if isinstance(e, dict) and e.get("when") and (not asked or e["measure"] in asked)]
    entries += [(output, not_produced[output]) for spec in specs.values()
                if (output := spec.get("report_off")) in not_produced]
    vocabulary_switches = switch_parameters(library, {n for _, names in entries for n in names if n})
    for measure, names in entries:
        off = [n for n in names if n and not values.get(n)]
        if not off:
            continue
        switches = []
        for n in off:
            switches.append({"parameter": n, "on": ON_TEXT if n in vocabulary_switches else None,
                             "type": (specs.get(n) or {}).get("type")})
        out.append({"measure": measure, "switches": switches})
    return out


def left_out_rows(query, all_steps, kept_steps, refs, left_out, stop=()):
    """One row per measure the call did not ask for: the steps only it needs (not in the plan), its outputs, and
    what it is, from the template's delivers (its first quantity)."""
    rows = []
    for name in left_out:
        outputs = query["measure_outputs"][name]
        steps = sorted(closure(all_steps, [r for o in outputs for r in refs.get(o, [])], stop) - kept_steps)
        quantity = next((d["quantity"] for d in query.get("delivers") or [] if name in delivery_sources(d)), None)
        # Use this measure's own outputs when it has any. Shared outputs can still run with this measure switched off.
        own = [o for o in outputs if not any(o in v for m, v in query["measure_outputs"].items() if m != name)]
        sources = [r for o in own or outputs for r in refs.get(o, [])]
        producers = {r if r in all_steps else r.rpartition(".")[0] for r in sources}
        rows.append({"measure": name, "quantity": quantity, "outputs": outputs, "steps": steps,
                     "operators": {sid: all_steps[sid].get("operator") for sid in steps},
                     "enabled": bool(sources), "producing_steps": sorted(producers & kept_steps), "produced": False})
    return rows


# ---- moved from the report seam (planner/report.py) --------------------------------------------------------------------

def left_out_skips(plan):
    """What the left-out steps leave unavailable (B57 of the former `_compile_query`, moved from report.py): the
    outputs a skipped step loses are removed from `plan.outputs` and named (skipped_outputs, skip_hits), and one merged
    row per skipped step root with its reason and fix (`skips`). Returns (skips, skipped_outputs, skip_hits)."""
    left_out, outputs, query = plan.left_out, plan.outputs, plan.query
    skips, gates = [], {}
    for item in query.get("delivers") or []:
        for measure, when in delivery_sources(item).items():
            for gate in delivery_switches({"when": when}):
                if not gate.startswith("not "):
                    gates.setdefault(measure, []).append(gate.rpartition(".")[2])
    skipped_outputs, skip_hits, lost_outputs = {}, {}, {}
    for name in list(outputs):
        ref = outputs[name]["from"]
        hit = left_out.get(ref) or left_out.get(ref.rpartition(".")[0])
        if hit and summary_output(outputs[name]):
            del outputs[name]
        elif hit:
            skipped_outputs[name] = skip_line(hit)
            skip_hits[name.partition(".")[0]] = hit
            lost_outputs.setdefault(hit["root"], []).append(name.partition(".")[0])
            del outputs[name]
    kept_outputs = {name.partition(".")[0] for name in outputs}
    merged = {}
    for root in dict.fromkeys(row["root"] for row in left_out.values()):
        head = left_out[root]
        if head.get("not_applicable"):
            continue    # nothing the call could give: not a skip to fix (not_applicable below, the tables' reason)
        items = list(dict.fromkeys(r["item"] for r in left_out.values() if r["root"] == root))
        key = (head["item"], head["needs"], head["has"], head["fix"], tuple(items))
        if key in merged:
            merged[key]["steps"].append(root)
            merged[key]["lost"].extend(o for o in lost_outputs.get(root, []) if o not in merged[key]["lost"])
            continue
        switches = list(dict.fromkeys(g for n in items for g in gates.get(n, [])))
        merged[key] = dict(steps=[root], operator=head["operator"], item=head["item"], needs=head["needs"],
                           has=head["has"], fix=head["fix"], switches=switches, items=items,
                           lost=list(dict.fromkeys(lost_outputs.get(root, []))))
        skips.append(merged[key])
    for row in skips:
        row["unavailable"] = unavailable_names(row, query.get("measure_outputs") or {}, kept_outputs)
        del row["lost"]
    return skips, skipped_outputs, skip_hits


def runnable_steps(steps, left_out_measures):
    """The ids of the steps with something left to run; the left-out measures' producing steps are narrowed to them
    (B62, moved from report.py). Returns the id set."""
    runnable = {s["id"] for s in steps if s.get("reuse", {}).get("total") != 0}
    for row in left_out_measures:
        row["producing_steps"] = [sid for sid in row["producing_steps"] if sid in runnable]
    return runnable


def keys(ledger, plan, steps, outputs, errors):
    """The compile keys that say what the plan leaves out, all views of the ledger (2.3-c to 2.3-f)."""
    return {
        "skipped": skipped_view(ledger), "skipped_outputs": skipped_outputs_view(ledger),
        "left_out_measures": left_out_view(ledger),
        # the steps that get no input file of the caller's, and the results this call will not produce (explain)
        "empty_inputs": empty_view(ledger),
        "will_not_produce": will_not_produce_view(ledger, plan, steps, outputs) if not errors else [],
        "skipped_steps": skipped_steps_view(ledger), "skipped_tables": skipped_tables_view(ledger),
        # declared needs of the delivered quantities not met, the switches a one-sample selection turned off, the
        # selection, and the component switches whose reference track is not registered
        "unmet_needs": [r["facts"]["row"] for r in ledger.of("unmet", "unmet_need") if not r["facts"]["stopped"]],
        "switched_single": [r["facts"]["row"] for r in ledger.of("switch", "single_sample")],
        "single_sample": next((r["facts"]["row"] for r in ledger.of("selection", "single_sample")), None),
        "unavailable_components": [r["facts"]["row"] for r in ledger.of("component", "unavailable_reference")],
        # the outputs a switch turned off (the delivery's not_produced) and the measures a switch of theirs leaves off
        "not_produced": switched_off(ledger), "off_measures": off_measures_view(ledger),
    }


# ---- the ledger and the `coverage` field (2.3-b) ------------------------------------------------------------------------
#
# One ledger per plan: a row for every fact the plan holds about what it does and does not produce, with the raw record
# the old key carried. `coverage` sums the ledger per asked part. Rows are appended in the order the old keys listed
# them; the old keys are computed by the code above until the views take over (2.3-c to 2.3-f).

STATES = ("produced", "switch_off", "not_asked", "skipped", "not_applicable", "computed_without", "unmet_need",
          "single_sample", "unavailable_reference", "registered", "dropped_with_check", "not_available")
PLANNED, PARTIAL, NOT_PLANNED, NOT_AVAILABLE = "planned", "partial", "not_planned", "not_available"
# a part no measure of the plan answers: the reason after `not_planned: `, one text on every page (the plan, the receipt
# row, explain's coverage, the README); `_candidate_fields` makes the one with the catalog's candidates
NO_CANDIDATES = ('no measure of this plan answers it, and the catalog finds none for these words. Compute it as your own '
                 'script step in a flow (describe(names=["script"])).')
NO_SEARCH = ('no measure of this plan answers it; this asset set has no catalog search (listing.search), so no candidates are '
             'listed: catalog(kind="measures", keywords=[...]) searches by hand, or compute it as your own script step in a '
             'flow (describe(names=["script"])).')
NO_MEASURE = NO_SEARCH
NO_PRODUCER = "not applicable: no conditional delivery producer was kept"
LEFT_OUT = "not asked for in this call"
# an optional output of an asked measure that this call leaves off (e.g. same-depth draws): the asked result is
# planned, so "not asked for" was false and read as a gap the agent had to close (8/8 Q12 pilot plans added seeds)
OPTIONAL_OFF = "an optional output this call leaves off; the plan's \"not run\" lines name its switch"


class Ledger:
    """The plan's rows: {kind, state, measure, output, step, facts}. `kind` says what the row is a fact about (an
    output, a step, a merged skip, a table, a left-out or switched-off measure, a step that runs without the caller's
    files, an unmet need, a switched parameter, the selection, a component); `facts` holds the raw record the old
    compile key carried."""

    def __init__(self):
        self.rows = []

    def add(self, kind, state, *, measure=None, output=None, step=None, **facts):
        assert state in STATES, state
        self.rows.append({"kind": kind, "state": state, "measure": measure, "output": output, "step": step, "facts": facts})

    def of(self, kind, state=None):
        return [r for r in self.rows if r["kind"] == kind and (state is None or r["state"] == state)]


def off_rows(plan):
    """([row], [(row, why)]): the measures a switch of theirs leaves off, as `off_measures` lists them, and the rows it
    leaves out: the batch check and the label check a rule turned off have their own line (the batch row is added
    here, with its reason and the bin size that would run it); a dropped row's `why` names the rule."""
    query, values, labelled = plan.query, plan.values, plan.labelled
    BATCH_MEASURES, BATCH_PARAM, batch_off_reason = plan.BATCH_MEASURES, plan.BATCH_PARAM, plan.batch_off_reason
    kept, dropped = [], []
    for row in off_measures(query, values, plan.not_produced, plan.library):
        if batch_off_reason and row["measure"] in BATCH_MEASURES:
            dropped.append((row, "batch"))
        elif (labelled and not labelled["on"] and row["measure"] in plan.LABEL_MEASURES
              and any(g["parameter"] == plan.LABEL_CHECK for g in row["switches"])):
            dropped.append((row, "label"))
        else:
            kept.append(row)
    if batch_off_reason:
        kept.append({"measure": BATCH_MEASURES[0], "reason": batch_off_reason,
                     "switches": [{"parameter": BATCH_PARAM, "on": '["enabled"]'}],
                     "alternative": f'give qc_bin_size={values["qc_bin_size"]}'})
    return kept, dropped


def switched_off(ledger):
    """{output: the switches that are off}: the outputs a switch turned off (compile key `not_produced`, the receipt's
    switched_off_outputs)."""
    return {r["output"]: r["facts"]["switches"] for r in ledger.of("output", "switch_off")}


def skipped_view(ledger):
    """[merged skip row]: the compile key `skipped`, one row per skipped step root with its reason and fix."""
    return [r["facts"]["row"] for r in ledger.of("skip", "skipped")]


def skipped_outputs_view(ledger):
    """{output: reason}: the compile key `skipped_outputs`, the outputs a left-out step would have made."""
    return {r["output"]: r["facts"]["line"] for r in ledger.of("output") if r["state"] in ("skipped", "not_applicable")}


def skipped_steps_view(ledger):
    """{step id or operator: reason}: the compile key `skipped_steps`, every step left out by id and by operator (a
    delivered table's folder)."""
    return {k: r["facts"]["line"] for r in ledger.of("step") for k in (r["step"], r["facts"]["row"].get("operator")) if k}


def skipped_tables_view(ledger):
    """{table: reason}: the compile key `skipped_tables`, the tables a left-out step would have written (its operator's
    result/ files), and the conditional delivery tables no kept step writes."""
    out = {f.removeprefix("result/").rpartition(".")[0]: r["facts"]["line"]
           for r in ledger.of("step") for f in r["facts"]["row"].get("files") or []}
    out.update({r["facts"]["table"].rpartition(".")[0]: r["facts"]["line"] for r in ledger.of("table")})
    return out


def left_out_view(ledger):
    """[row]: the compile key `left_out_measures`, one row per measure the call did not ask for."""
    return [r["facts"]["row"] for r in ledger.of("left_out", "not_asked")]


def empty_view(ledger):
    """{step id: {slots, params, via}}: the compile key `empty_inputs`, the steps that run without the caller's files."""
    return {r["step"]: r["facts"]["row"] for r in ledger.of("empty", "computed_without")}


def will_not_produce_view(ledger, plan, steps, outputs):
    """The compile key `will_not_produce`: the union of the switched-off, skipped and computed-without rows, per measure
    (`will_not_produce` makes the rows; the measure titles are an input)."""
    hits = {r["output"].partition(".")[0]: r["facts"]["hit"]
            for r in ledger.of("output") if r["state"] in ("skipped", "not_applicable")}
    return will_not_produce(plan.query, steps, outputs, switched_off(ledger), skipped_outputs_view(ledger), hits,
                            plan.asked_refs, empty_view(ledger), left_out_view(ledger),
                            {m: e.get("title", m) for m, e in plan.measure_names.items()})


def off_measures_view(ledger):
    """[{measure, switches, ...}]: the compile key `off_measures`."""
    return [r["facts"]["row"] for r in ledger.of("off", "switch_off")]


def build(plan, outputs, skips, skips_dropped, skipped_outputs, skip_hits, empty, unmet, switched_single, single,
          unavailable_components, dropped, registered, quality=()):
    """The plan's ledger, built once at the end of the report seam, when every fact is final.
    skips (the merged rows that stay), skips_dropped ([(row, state)] those the stopping needs or a single sample
    said instead), skipped_outputs, skip_hits, empty: the report seam's; unmet: [(row, stopped)] every unmet need, stopped when it stops the plan
    (an error says it then); dropped: the outputs removed
    with an added check that has no measure of the call beside it; outputs: the kept outputs; registered: the
    registered results the plan uses (`used_registered`)."""
    query = plan.query
    owner = {o: m for m, outs in (query.get("measure_outputs") or {}).items() for o in outs}
    of = lambda name: owner.get(name.partition(".")[0])
    summaries = {o for o, spec in (query.get("outputs") or {}).items() if summary_output(spec)}
    summary = lambda name: name.partition(".")[0] in summaries
    ledger = Ledger()
    for name, switches in plan.not_produced.items():
        if not summary(name):
            ledger.add("output", "switch_off", measure=of(name), output=name, switches=switches)
    for name, line in skipped_outputs.items():
        hit = skip_hits.get(name.partition(".")[0]) or {}
        ledger.add("output", "not_applicable" if hit.get("not_applicable") else "skipped", measure=of(name), output=name,
                   line=line, hit=hit)
    for name, spec in outputs.items():
        if not summary_output(spec):
            ledger.add("output", "produced", measure=of(name), output=name, step=spec["from"])
    for name in dropped:
        if not summary(name):
            ledger.add("output", "dropped_with_check", measure=of(name), output=name)
    gone = plan.dropped_depth
    for name in [o for o, v in query["outputs"].items()
                 if not summary_output(v)
                 and (o in plan.dropped_depth_outputs or v["from"] in gone or v["from"].rpartition(".")[0] in gone)]:
        # the same-depth draw is opt-in: its outputs are not planned until the draw's seeds are given
        param = next((p for p, ms in plan.omitted_depth.items() if of(name) in ms), None)
        ledger.add("depth", "switch_off", measure=of(name), output=name, switches=[param] if param else [])
    for step, row in empty.items():
        ledger.add("empty", "computed_without", step=step, row=row)
    for row in plan.left_out.values():
        ledger.add("step", "not_applicable" if row.get("not_applicable") else "skipped", step=row["step"], row=row,
                   line=skip_line(row))
    for row in skips:
        ledger.add("skip", "skipped", row=row)
    for row, state in skips_dropped:
        ledger.add("skip", state, row=row)
    for table in sorted(plan.optional_delivery_tables - plan.kept_delivery_tables):
        ledger.add("table", "not_applicable", table=table, line=NO_PRODUCER)
    for row in plan.left_out_measures:
        ledger.add("left_out", "not_asked", measure=row["measure"], row=row)
    kept, dropped_off = off_rows(plan)
    for row in kept:
        ledger.add("off", "switch_off", measure=row["measure"], row=row)
    for row, why in dropped_off:
        ledger.add("off", "dropped_with_check", measure=row["measure"], row=row, why=why)
    for row, stopped in unmet:
        ledger.add("unmet", "unmet_need", measure=row["item"], row=row, stopped=stopped)
    for row in switched_single:
        ledger.add("switch", "single_sample", row=row)
    if single:
        ledger.add("selection", "single_sample", row=single)
    for row in unavailable_components:
        ledger.add("component", "unavailable_reference", row=row)
    for row in registered:
        ledger.add("registered", "registered", row=row)
    for row in quality:
        # a consumer's requirement its known inputs fail with the consequence refuse (planner/quality.py): the output that
        # reads the refused step is not available, with the remedy; the other branches still plan
        ledger.add("quality", "not_available", measure=row["measure"], output=row["output"], step=row["step"],
                   requirement=row["requirement"], remedy=row["remedy"])
    return ledger


# ---- the `coverage` rows --------------------------------------------------------------------------------------------------

def _switch_give(switches):
    return [{"param": s["parameter"], "value": s["on"]} for s in switches]


def _causes(ledger, measure, outputs, addons=()):
    """[(state, changeable, reason, give)] for every output of `measure` the plan does not produce as asked, and
    the produced ones as ('produced', ...). One entry per output, in the measure's output order. `addons`: the measure's
    outputs marked `needs_control: optional`; one of them that a one-condition dataset leaves out is `optional_control`:
    the asked result is planned and the add-on is named, not counted as a gap (I-full B2, code audit row 18)."""
    by_output = {}
    for row in ledger.of("output") + ledger.of("depth"):
        by_output.setdefault(row["output"].partition(".")[0], []).append(row)
    empty = {r["step"]: r["facts"]["row"] for r in ledger.of("empty")}
    off = {r["measure"]: r["facts"]["row"] for r in ledger.of("off")}
    components = {r["facts"]["row"]["component"] for r in ledger.of("component")}
    refused = {r["output"]: r["facts"] for r in ledger.of("quality") if r["measure"] == measure}
    out = []
    for name in outputs:
        rows = by_output.get(name) or []
        if name in refused:
            out.append(("not_available", False, f"{refused[name]['requirement']}: {refused[name]['remedy']}", None))
            continue
        states = {r["state"] for r in rows}
        if "produced" in states:
            step = next((r["step"] for r in rows if r["state"] == "produced"), None)
            hit = empty.get(step) or empty.get((step or "").rpartition(".")[0])
            out.append(("computed_without", True, reason(hit), [{"param": p, "value": None} for p in hit["params"]])
                       if hit else ("produced", None, None, None))
        elif "switch_off" in states:
            switches = next(r["facts"]["switches"] for r in rows if r["state"] == "switch_off")
            blocked = measure in off and any(g["parameter"] in components for g in off[measure]["switches"])
            give = _switch_give(off[measure]["switches"]) if measure in off else [
                {"param": n.removeprefix("not "), "value": None} for n in switches]
            if not switches:
                give = []
            out.append(("unavailable_reference" if blocked else "switch_off", not blocked,
                        (f"switch off ({', '.join(switches)})" if switches else "the same-depth draw is not asked for"), give))
        elif "not_applicable" in states:
            row = next(r for r in rows if r["state"] == "not_applicable")
            if name in addons and row["facts"]["hit"].get("control"):
                out.append(("optional_control", False, f"optional output not made: {name} needs a control; this dataset has one condition", None))
            else:
                out.append(("not_applicable", False, row["facts"]["line"], None))
        elif "skipped" in states:
            row = next(r for r in rows if r["state"] == "skipped")
            params = row["facts"]["hit"].get("params") or []
            out.append(("skipped", True, row["facts"]["line"], [{"param": p, "value": None} for p in params] or None))
        elif "dropped_with_check" in states:
            out.append(("dropped_with_check", True, "a check that runs beside a measure of the call; none is computed", None))
        else:
            out.append(("not_asked", True, OPTIONAL_OFF, None))
    return out


def _measure_status(ledger, measure, outputs, addons=()):
    """{status, outputs_planned, outputs_not, reason, give} of one measure, from its outputs' rows and its unmet needs."""
    unmet = [r["facts"]["row"] for r in ledger.of("unmet") if r["measure"] == measure]
    off = [r["facts"]["row"] for r in ledger.of("off") if r["measure"] == measure]
    if not outputs:
        if off:
            switches = off[0]["switches"]
            return dict(status=NOT_PLANNED, outputs_planned=[], outputs_not=[],
                        reason=f"switch off ({', '.join(s['parameter'] for s in switches)})", give=_switch_give(switches))
        return dict(status=PLANNED, outputs_planned=[], outputs_not=[], reason=None, give=None)
    causes = _causes(ledger, measure, outputs, addons)
    planned = [o for o, c in zip(outputs, causes) if c[0] == "produced"]
    partial = [o for o, c in zip(outputs, causes) if c[0] == "computed_without"]
    optional = [c[2] for c in causes if c[0] == "optional_control"]
    note = {"optional_not_made": optional} if optional else {}
    lost = [(o, c) for o, c in zip(outputs, causes) if c[0] not in ("produced", "computed_without", "optional_control")]
    reasons = list(dict.fromkeys(c[2] for _, c in lost if c[2]))
    give = [g for _, c in lost for g in c[3] or []]
    give = [dict(t) for t in dict.fromkeys(tuple(g.items()) for g in give)]
    if not lost and not partial:
        files = [r for r in unmet if r["kind"] == "files"]
        if files:
            return dict(status=PARTIAL, outputs_planned=planned, outputs_not=[], reason=files[0]["has"], give=None, **note)
        return dict(status=PLANNED, outputs_planned=planned, outputs_not=[], reason=None, give=None, **note)
    if planned or partial:
        reasons = reasons or [c[2] for c in causes if c[0] == "computed_without"][:1]
        give = give or [g for c in causes if c[0] == "computed_without" for g in c[3]]
        return dict(status=PARTIAL, outputs_planned=planned + partial, outputs_not=[o for o, _ in lost],
                    reason="; ".join(reasons) or None, give=give or None, **note)
    changeable = any(c[1] for _, c in lost)       # the call can change a cause: a switch, a precondition, a measure left out
    return dict(status=NOT_PLANNED if changeable else NOT_AVAILABLE, outputs_planned=[], outputs_not=[o for o, _ in lost],
                reason="; ".join(reasons) or None, give=give or None)


def coverage_rows(ledger, query, values, parts=None, targets=None, candidates=None):
    """The `coverage` field: one row per asked part (see DESIGN-2.3 §2.3). Without `parts`, one part per measure the
    call names, else one per measure of `measure_outputs`; a template with no `measure_outputs` is one part named after
    the template, over its outputs. `parts`: [{part, measures[, target]}] as the caller gave them; `targets`: the plan's
    `how.targets` rows (DESIGN-2.3B §3.5). A part is `planned` only when its measures are planned and its target, if any,
    is bound, scoped, against the control or given by the call; a target the data cannot have makes it `not_available`.
    `candidates`: words -> [{measure, missing}] ranked, [] or None (the asset set's catalog search, listing.search); a
    part no measure of the plan answers gets the candidates it finds for its words, and its reason says them (they only
    propose: nothing in the plan changes)."""
    declared = query.get("outputs") or {}
    # a measure's registered outputs the query does not declare (a family's same-depth draws, when the composition has
    # no such branch) are not part of this plan: they count neither for nor against the measure
    table = ({m: [o for o in outs if o in declared] for m, outs in query["measure_outputs"].items()}
             if query.get("measure_outputs") else {query.get("name") or "template": list(declared)})
    named = [m for m in values.get(ASKED) or [] if m in table] if ASKED in (query.get("parameters") or {}) else []
    left = {r["measure"] for r in ledger.of("left_out")}
    wanted = parts if parts is not None else [{"part": m, "measures": [m]} for m in (named or [m for m in table if m not in left])]
    addons = query.get("control_addons") or {}
    by_measure = {m: _measure_status(ledger, m, table[m], addons.get(m, ())) for m in table}
    by_index = {t["index"]: t for t in targets or []}
    out = []
    for index, part in enumerate(wanted):
        target = by_index.get(index)
        measures = list(part.get("measures") or [])
        # the measures a target brought in (added for it, or whose parameter took it) answer the part too
        measures += [m for m in dict.fromkeys([*(target or {}).get("added", []), *(b["measure"] for b in (target or {}).get("bound", []))])
                     if m not in measures]
        rows = {m: (by_measure[m] if m in by_measure else
                    dict(status=NOT_PLANNED, outputs_planned=[], outputs_not=[], reason=NO_MEASURE, give=None))
                for m in measures}
        for m in measures:
            if m in left and rows[m]["status"] == PLANNED:
                rows[m] = dict(status=NOT_PLANNED, outputs_planned=[], outputs_not=list(table.get(m) or []),
                               reason=LEFT_OUT, give=None)
        statuses = [r["status"] for r in rows.values()]
        if not measures and target:
            status, reason, give = PLANNED, None, None          # a target nothing else is asked for: only the target decides
        elif not any(m in by_measure for m in measures):
            status, reason, give = NOT_PLANNED, NO_MEASURE, None
        else:
            if all(s == PLANNED for s in statuses):
                status = PLANNED
            elif all(s == NOT_AVAILABLE for s in statuses):
                status = NOT_AVAILABLE
            elif all(s in (NOT_PLANNED, NOT_AVAILABLE) for s in statuses):
                status = NOT_PLANNED
            else:
                status = PARTIAL
            short = [r for r in rows.values() if r["status"] != PLANNED]
            reason = "; ".join(dict.fromkeys(r["reason"] for r in short if r["reason"])) or None
            give = [dict(t) for t in dict.fromkeys(tuple(g.items()) for r in short for g in r["give"] or [])] or None
        row = {"part": part["part"], "measures": measures}
        if optional := [x for r in rows.values() for x in r.get("optional_not_made", [])]:
            row["optional_not_made"] = optional
        if target:
            met = target["status"] in SATISFIED
            if not met:
                said = target.get("reason") or "target resolved, no measure takes it yet"
                gone = bool(target.get("unavailable"))
                planned = any(r["status"] in (PLANNED, PARTIAL) for r in rows.values())
                if planned:
                    status = PARTIAL
                elif status in (PLANNED, NOT_AVAILABLE, NOT_PLANNED):
                    status = NOT_AVAILABLE if gone else NOT_PLANNED
                reason = "; ".join(dict.fromkeys(x for x in (reason, f"{target['type']} target: {said}") if x))
                give = [dict(t) for t in dict.fromkeys(tuple(g.items()) for g in [*(give or []), *(target.get("give") or [])])] or None
            row["targets"] = [{"type": target["type"], "status": target["status"], "reason": target.get("reason"),
                               "give": target.get("give") or None}]
        row.update(status=status, reason=reason, give=give,
                   by_measure={m: {k: v for k, v in r.items() if k != "give"} for m, r in rows.items()})
        if (candidates and status == NOT_PLANNED and not any(m in by_measure for m in measures)
                and not (target or {}).get("added")):
            fields = _candidate_fields(part["part"], candidates(part["part"]), in_plan=set(table) - left)
            fields["reason"] = (reason or NO_MEASURE).replace(NO_MEASURE, fields["reason"])   # a target's own note stays
            row.update(fields)
        out.append(row)
    return out


MAX_CANDIDATES = 8
CANDIDATES_BY = "the part's distinct words and the glossary concepts in them, the most matched first, catalog order for ties"


def _candidate_fields(words, found, in_plan=()):
    """The row's candidate fields and its reason. `found`: [{measure, missing}] ranked (the catalog search for the part's
    words), [] when it finds none, None when the asset set has no such search. `in_plan`: the measures this plan
    already computes; a candidate among them is marked `in_plan` and named first, since the part only has to name it
    (a plan that computes compartment_switching was told "no measure of this plan answers it" beside it). `candidates`
    (at most MAX_CANDIDATES), `candidates_more`, `candidates_catalog` (the call that lists the whole catalog's matches),
    `candidates_by`, and `reason`: the text every page prints after `not_planned: `."""
    if found is None:
        return {"reason": NO_SEARCH}
    if not found:
        return {"candidates": [], "candidates_by": CANDIDATES_BY, "reason": NO_CANDIDATES}
    shown = [dict(c, **({"in_plan": True} if c["measure"] in in_plan else {})) for c in found[:MAX_CANDIDATES]]
    out = {"candidates": shown, "candidates_by": CANDIDATES_BY}
    more = ""
    if len(found) > MAX_CANDIDATES:
        out["candidates_more"] = len(found) - MAX_CANDIDATES
        out["candidates_catalog"] = f'catalog(kind="measures", keywords={json.dumps([words], ensure_ascii=False)})'
        more = f"; {out['candidates_more']} more: {out['candidates_catalog']}"
    def name(c):
        return c["measure"] + (f" (missing: {', '.join(c['missing'])})" if c["missing"] else "")
    planned = [c["measure"] for c in shown if c.get("in_plan")]
    others = ", ".join(name(c) for c in shown if not c.get("in_plan"))
    if planned:
        listing = json.dumps([words], ensure_ascii=False)[1:-1]
        out["reason"] = (f"this part names no measure. In this plan already: {', '.join(planned)}; if one of them answers "
                         f'it, name it for this part (parts=[{{"part": {listing}, "measures": ["{planned[0]}"]}}]). '
                         + (f"Other measures whose catalog entries match these words (not chosen; check them with "
                            f"describe): {others}{more}. " if others or more else "")
                         + "Or compute it as your own script step in a flow (describe(names=[\"script\"])).")
        return out
    out["reason"] = ("no measure of this plan answers it. Measures whose catalog entries match these words (not chosen; "
                     f"check them with describe): {others}{more}. Give one in measures=[…] for this part, or compute it as "
                     "your own script step in a flow (describe(names=[\"script\"])).")
    return out


# ---- the caller's parts (2.3-g) -----------------------------------------------------------------------------------------

def check_parts(parts):
    """The caller's `parts` as a list of {part, measures[, target]}: each part is one thing the caller wants answered, in
    the caller's words, the measure ids that answer it, and optionally what it points at (`target`, typed: a region, a
    domain, an element, a contrast, a series or a feature set; planner/part_targets.py). `measures` may be left out when
    a target is given, or both: a part with only its words changes nothing, and the coverage looks for candidate measures
    for them (coverage_rows). A shape that is not that is a call error (ValueError); a measure the plan does not have is not an
    error here: the coverage says it."""
    if parts is None:
        return None
    from . import part_targets
    shape = ("parts is a list of {part: <the caller's words>, measures: [measure ids], target: {type: region | domain | "
             "element | contrast | series | features, ...}} (measures or target)")
    if not isinstance(parts, list):
        raise ValueError(shape)
    out = []
    for item in parts:
        if (not isinstance(item, dict) or not isinstance(item.get("part"), str) or not item["part"].strip()
                or set(item) - {"part", "measures", "target"}
                or ("measures" in item and not (isinstance(item["measures"], list) and all(isinstance(m, str) for m in item["measures"])))):
            raise ValueError(f"{shape}; got {item!r}")
        row = {"part": item["part"], "measures": list(item.get("measures") or [])}
        if "target" in item:
            if problem := part_targets.shape(item["target"]):
                raise ValueError(f"{shape}; {problem}")
            row["target"] = {k: (list(v) if isinstance(v, list) else v) for k, v in item["target"].items()}
        out.append(row)
    return out


def rows_of(compiled, parts, candidates=None):
    """The `coverage` rows of a compiled plan for the caller's parts, from the plan's own ledger. The parts are read
    here, after the plan is made: they change no step, value or reuse key. `candidates`: see coverage_rows."""
    ledger = Ledger()
    ledger.rows = compiled["coverage_ledger"]
    return coverage_rows(ledger, compiled["query"], compiled["params"], parts, (compiled.get("how") or {}).get("targets"),
                         candidates=candidates)


# ---- the ledger at run time (2.3-h) -----------------------------------------------------------------------------------

def ledger_of(receipt):
    """The ledger of a receipt (its `coverage_ledger` rows) as a Ledger."""
    ledger = Ledger()
    ledger.rows = receipt.get("coverage_ledger") or []
    return ledger


def delivery_not_produced(receipt, folder):
    """{<run folder>/<output>: reason}: the outputs the plan did not produce, as the delivery records them (a switch that
    is off, or a step left out), read from the plan's ledger."""
    ledger = ledger_of(receipt)
    out = {f"{folder}/{name}": f"switch off ({', '.join(off)}), not computed" for name, off in switched_off(ledger).items()}
    out.update({f"{folder}/{name}": why for name, why in skipped_outputs_view(ledger).items()})
    return out


def empty_step(receipt, step):
    """The empty_input_steps row of a step (it ran without the caller's files), from the ledger, or None."""
    return empty_view(ledger_of(receipt)).get(step)


def table_skip_reason(receipt, table):
    """The reason a declared table's step was left out (skipped_tables, by the table's path without its suffix)."""
    return skipped_tables_view(ledger_of(receipt)).get(table.rpartition(".")[0])


def step_skip_reason(receipt, folder):
    """The reason the step or operator that writes into `folder` was left out (skipped_steps)."""
    return skipped_steps_view(ledger_of(receipt)).get(folder)


def after_run(receipt, compiled):
    """Writes what the run gave back into the plan's coverage, once, when the run is over: each asked part's `result`
    (delivered / partial / unavailable / failed; None when nothing of it was planned), and the call that leaves the
    failed measures out (`without`). The executor's own records stay the facts: `failed_steps` (an engine fault or an
    error of a step) and `unavailable` (a step the data could not feed)."""
    from ..failure import call_without, measures_hit
    failed = receipt.get("failed_steps") or []
    failed_measures = {m for row in failed for m in row.get("measures") or []}
    stopped, why = set(), {}
    for row in receipt.get("unavailable") or []:
        if row["step"] not in {f["step"] for f in failed}:
            for m in measures_hit(compiled, row["step"], None):
                stopped.add(m)
                why.setdefault(m, row["reason"])
    for part in receipt.get("coverage") or []:
        results = {}
        for measure, row in part["by_measure"].items():
            if row["status"] in (PLANNED, PARTIAL):
                results[measure] = ("failed" if measure in failed_measures else
                                    "unavailable" if measure in stopped else "delivered")
                row["result"] = results[measure]
                if results[measure] == "unavailable" and why.get(measure):
                    row["result_reason"] = why[measure]     # what the run found (a check's remedy, the data's limit)
        values = set(results.values())
        part["result"] = (None if not results else
                          ("delivered" if part["status"] == PLANNED else "partial") if values == {"delivered"} else
                          "partial" if "delivered" in values else
                          "failed" if "failed" in values else "unavailable")
    if failed:
        receipt["without"] = call_without(compiled, failed_measures)


# ---- the pages (2.3-i) ----------------------------------------------------------------------------------------------------

def _said(row):
    out = row["status"] + (f", {row['result']}" if row.get("result") else "")
    if row.get("optional_not_made"):
        out += " (" + "; ".join(row["optional_not_made"]) + ")"
    reasons = list(dict.fromkeys(r["result_reason"] for r in (row.get("by_measure") or {}).values() if r.get("result_reason")))
    if reasons and row.get("result") == "unavailable":
        out += ": " + "; ".join(reasons)
        return out
    return out + (f": {row['reason']}" if row.get("reason") and (row["status"] != PLANNED or row.get("result") not in (None, "delivered")) else "")


def coverage_line(rows, given=True):
    """One line for the plan page, right after its head and without a list prefix: what each asked part gets
    (`Coverage: <part> → planned | <part> → partial: <reason> [<type>: <status>] | ...`, the bracket for a part with a target);
    with no `parts` given the rows are the asked measures, and the line says so (`Coverage: per measure (no parts given): ...`).
    None when there are no rows."""
    if not rows:
        return None
    head = "Coverage: " if given else "Coverage: per measure (no parts given): "
    return head + " | ".join(f"{row['part']} → {_said(row)}" + "".join(
        f" [{t['type']}: {t['status']}]" for t in row.get("targets") or []) for row in rows)


def short_rows(rows):
    """The parts that are not fully planned, or did not come out whole (the run's first screen and the README say them)."""
    return [r for r in rows or [] if r["status"] != PLANNED or r.get("result") not in (None, "delivered")]


def readme_lines(rows):
    """The README's lines for the parts that fell short: `- <part>: <status>[, <result>][: <reason>]` and what would give it."""
    out = []
    for row in short_rows(rows):
        give = ", ".join(f"{g['param']}={g['value']}" if g.get("value") is not None else str(g["param"])
                         for g in row.get("give") or [])
        out.append(f"- {row['part']}: {_said(row)}" + (f" (to plan it: {give})" if give else ""))
    return out
