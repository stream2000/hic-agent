"""A step that fails because of a fault of the engine or the assets, told apart from an input the caller can change.

An exception that means the code met something it did not expect (an unchecked lookup, a wrong type, an index out
of range) is a fault: no parameter of the call changes it and the same call fails the same way. The exceptions the
operators raise to refuse an input (ValueError, a missing file, a limit of the data) are not.
An operator that needs a caller-supplied fact validates it explicitly and raises ValueError with the fix. The page for a fault
names the measure that failed and gives the call that leaves it out and delivers the rest.

Operator execution errors leave independent steps running. The receipt and delivery name the quantities affected."""
import json

# What an operator's own refusal is not: a lookup, a type, an arithmetic or an assertion failure inside the code.
FAULTS = (LookupError, TypeError, AttributeError, NameError, ArithmeticError, AssertionError, NotImplementedError)
ASKED = "measures"   # the template parameter naming the measures a call asks for (compiler.ASKED)


def is_fault(exc):
    return isinstance(exc, FAULTS) and not getattr(exc, "data_unavailable", False)


def _step_of(ref, ids):
    return ref if ref in ids else ref.rpartition(".")[0]


def measures_hit(compiled, step_id, item, *, affected=None):
    """The measures of the template that read this step's result (its outputs depend on it): what a call that leaves the
    step out has to leave out. The step's own item when the template has no measure table."""
    query, steps = compiled.get("query") or {}, compiled.get("steps") or []
    table = query.get("measure_outputs") or {}
    if not table:
        return [item] if item else []
    from .compiler import readers_of
    ids = {s["id"] for s in steps}
    dependent = {step_id} | readers_of(steps, {step_id}) if affected is None else affected
    tied = {name.partition(".")[0] for name, spec in (compiled.get("outputs") or {}).items()
            if _step_of(spec.get("from", ""), ids) in dependent}
    hit = [m for m, outputs in table.items() if tied & set(outputs)]
    if affected is not None:
        return hit
    if item in table and item not in hit:
        hit.insert(0, item)
    return hit or ([item] if item else [])


def _kept(compiled, drop):
    """(asked measures that stay when `drop` is left out, whether the request is a composition); the measures the
    composition adds on its own (alongside, auto) are not something the caller asked for."""
    query, values = compiled.get("query") or {}, compiled.get("params") or {}
    table = query.get("measure_outputs") or {}
    composed = str(query.get("name", "")).startswith("composed-")
    asked = (values.get(ASKED) if ASKED in (query.get("parameters") or {}) else None) or list(table)
    unnamed = {e["measure"] for e in query.get("measures") or [] if isinstance(e, dict)
               and (e.get("alongside") or e.get("auto"))}
    return [m for m in asked if m not in drop and not (composed and m in unnamed)], composed


def call_without(compiled, drop):
    """The call that gives everything the failed call asked for except the measures in `drop`, as the caller writes it
    (run for a template, compose for a composition); None when the template has no measure to name."""
    query, values = compiled.get("query") or {}, compiled.get("params") or {}
    sources = compiled.get("param_sources") or {}
    if not drop or not query.get("measure_outputs"):
        return None
    kept, composed = _kept(compiled, drop)
    if not kept:
        return None
    given = {n: v for n, v in values.items() if sources.get(n) == "caller" and n != ASKED}
    params = json.dumps(given if composed else {**given, ASKED: kept}, ensure_ascii=False)
    if composed:
        return f"compose(measures={json.dumps(kept, ensure_ascii=False)}, params={params})"
    return f"run(query={json.dumps(query['name'])}, params={params})"


def describe(compiled, step, item, text, *, affected=None):
    """The fields a fault error carries beyond where/what/item: the kind, the measures it takes out and the call that
    leaves them out. The hint says what to do instead of repeating the call."""
    measures = measures_hit(compiled, step["id"], item, affected=affected)
    call = call_without(compiled, set(measures))
    hint = (f"Internal fault in {item} (step {step['id']}), not an input of the call: no parameter changes it and the "
            f"same call fails the same way. Do not repeat it. "
            + (f"To get everything else, leave {', '.join(measures)} out: {call}. " if call else
               f"Leave {item} out of the call to get the rest. ")
            + "Say in the answer that this quantity could not be computed because of a fault of the engine.")
    return {"fault": "internal", "measures": measures, "without": call, "hint": hint}


def grouped(failed_steps):
    """The failed steps of a run by quantity, for a page: one row per item with its steps (a measure computed per window
    or per depth draw fails in each of them), the first error, the later steps it took out and the call without."""
    rows = {}
    for f in failed_steps or []:
        row = rows.setdefault(f["item"], {"item": f["item"], "measures": [], "steps": [], "error": f.get("error", ""),
                                         "left_out": 0, "without": f.get("without")})
        row["steps"].append(f["step"])
        row["left_out"] += len(f.get("left_out") or [])
        row["measures"] += [m for m in f.get("measures") or [f["item"]] if m not in row["measures"]]
    return list(rows.values())


def failure_banner(receipt):
    """One line giving the affected outputs and their causes, shared by the receipt and the delivery."""
    failures = receipt.get("failed_steps") or []
    status = receipt.get("status")
    if not failures or status not in ("partial", "failed"):
        return ""
    # Expanded plans can fail more than one copy of the same operator for the same reason.
    groups = {}
    for row in failures:
        reason = (row.get("error") or row.get("reason") or "step failed").splitlines()[0].split(" | ", 1)[0]
        groups.setdefault(reason, {}).update(dict.fromkeys(row.get("measures") or [row["step"]]))
    missing = " | ".join(f"{', '.join(items)} ({reason})" for reason, items in groups.items())
    label = "PARTIAL RUN" if status == "partial" else "FAILED RUN"
    return f"{label} — missing results for {missing}."
