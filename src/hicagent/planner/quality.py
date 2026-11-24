"""The consumers' quality requirements on a plan (DESIGN-QUALITY §3.1-§3.2).

`quality.yaml`'s `requires:` says, per fact, which consumers need it, the criterion, its source and what happens when it fails.
The planner finds each requirement's consuming steps in the final plan, compiles it into a row of the generic check `quality` on
that step's `checks_before` (the existing check placement and key), and evaluates the rows whose objects are already known
(registered inputs, reused outputs) with the same code the compile-time before-checks use. What that gives:

- `unchecked`: the units that failed, said on the plan page, nothing else changes;
- `refuse`: the consuming branch is not available; each output of a measure that reads the step lands in the coverage ledger as
  `not_available` with the remedy (the run marks the branch unavailable when it meets the row; the other branches still run).

The planner records the verdicts the check gave; it decides nothing about the science."""
from __future__ import annotations

PLACED = "placed"


def _steps_by_id(steps):
    return {s["id"]: s for s in steps}


def _slot_type(spec):
    return spec if isinstance(spec, str) else (spec or {}).get("type")


def carriers(library, fact):
    """{<operator>.<output>} the producers that declare `fact` in quality.yaml's `facts:`: the outputs that carry it."""
    return {where for where, declared in ((getattr(library, "quality", None) or {}).get("facts") or {}).items() if fact in declared}


def _carried(ref, by_id, bindings, store, where, library=None):
    """Whether the object(s) a reference names carry the fact: the output of a step whose operator declares it, or a known
    object (registered, reused) whose provenance names such an output. A reference that is a step's id alone names its only output
    (the engine's rule for a bare step reference, compiler.resolve), so a step read as `reference_track.call` carries what
    `reference_track.call.track` does."""
    if ref in by_id and library is not None:
        from ..compiler import _step_outputs
        outputs = _step_outputs(library, by_id[ref])
        if len(outputs) == 1:
            return f'{by_id[ref].get("operator")}.{next(iter(outputs))}' in where
    step, _, output = ref.rpartition(".")
    if step in by_id:
        return f'{by_id[step].get("operator")}.{output}' in where
    for oid in bindings.get(ref) or ():
        try:
            provenance = store.get(oid).get("provenance") or {}
        except Exception:       # an object the store cannot name carries nothing we know
            continue
        if f'{provenance.get("operator")}.{provenance.get("output")}' in where:
            return True
    return False


def consumers(requirement, plan, steps, weight_reads):
    """[(step, [slots])]: the steps of the plan that consume what the requirement is about, with the input slots that do.
    A requirement applies by what the consumer reads (no list of measures or operators to keep in step with the library):
    `readers_of: weight` the steps that read a matrix's balancing weights; `carried: true` every step that reads an object
    whose producer declares the requirement's fact (`facts:`). `slot` only narrows the slots."""
    from ..compiler import input_refs
    on = requirement["on"]
    wanted = [on["slot"]] if isinstance(on.get("slot"), str) else list(on.get("slot") or [])
    by_id = _steps_by_id(steps)
    where = carriers(plan.library, requirement["fact"]) if on.get("carried") else set()
    out = []
    for step in steps:
        incoming = step.get("in")
        if not isinstance(incoming, dict) or "operator" not in step or step.get("inserted"):
            continue
        spec = (step.get("spec") or {}).get("inputs") or {}
        slots = []
        for slot, binding in incoming.items():
            if slot not in spec or (wanted and slot not in wanted):
                continue
            if on.get("readers_of") == "weight":
                if not (weight_reads.get(step["id"]) and _slot_type(spec[slot]) == "matrix"):
                    continue
            if on.get("carried") and not any(_carried(ref, by_id, plan.bindings, plan.store, where, plan.library)
                                             for ref in input_refs(binding) if isinstance(ref, str)):
                continue
            slots.append(slot)
        if slots:
            out.append((step, slots))
    return out


def row_of(requirement, slots):
    """The check row a requirement compiles into: the generic `quality` check over the consumer's slots, the requirement's
    id on it (it is part of the row's key, so two requirements over the same objects are two rows)."""
    return {"check": "quality", "on": list(slots), "requirement": requirement["id"], "hint_bindings": {},
            "params": {"fact": requirement["fact"], "criterion": requirement["criterion"],
                       "consequence": requirement["consequence"], "units": requirement["units"],
                       **({"remedy": requirement["remedy"]} if requirement.get("remedy") else {})}}


def place(plan, steps, weight_reads, where=lambda step: "steps." + step["id"]):
    """Compile every requirement of the library into check rows on its consuming steps and evaluate the rows whose objects are
    known. Returns [{requirement, step, slots, keys}] in plan order. The rows join `checks_before` after the existing ones."""
    from .steps import evaluate_before
    library = plan.library
    requires = (getattr(library, "quality", None) or {}).get("requires") or []
    placed = []
    for requirement in requires:
        for step, slots in consumers(requirement, plan, steps, weight_reads):
            row = row_of(requirement, slots)
            if row not in step.setdefault("checks_before", []):
                step["checks_before"].append(row)
            keys = evaluate_before(plan, step, step.get("for_each"), step["in"], where(step), row)
            for result in plan.checks:
                if result.get("key") in keys and result.get("quality") is not None:
                    result["quality"].setdefault("steps", [])
                    if step["id"] not in result["quality"]["steps"]:
                        result["quality"]["steps"].append(step["id"])
            placed.append({"requirement": requirement, "step": step["id"], "slots": slots, "keys": keys})
    return placed


def _plain(binding):
    """An input binding as a list a step that reads the same objects can take: the references with their `when`, without the
    pairing (`match`) a for_each step uses."""
    from ..compiler import input_refs
    out = []
    for item in binding if isinstance(binding, list) else [binding]:
        if isinstance(item, dict) and item.get("when"):
            out.extend({"from": ref, "when": item["when"]} for ref in input_refs(item))
        else:
            out.extend(input_refs(item))
    return out


def summary_steps(plan, steps):
    """The steps that write a measure's summary: those a plan output marked `summary_of: <measure>` comes from."""
    by_id = _steps_by_id(steps)
    ids = {spec["from"] if spec["from"] in by_id else spec["from"].rpartition(".")[0]
           for spec in (plan.outputs or {}).values() if spec.get("summary_of")}
    return [by_id[i] for i in ids if i in by_id]


def bind_judged(plan, steps, placed):
    """Give each summary step the objects the quality rows judged on the way to it: the `judged` slot (the consumers' input slots
    the requirement judges, for every placed row whose consumer lies in the summary's closure) and the `requirements` parameter (the
    requirements of those rows, in plan order). The summary reads no data of the judged objects; the executor records the verdicts
    on them as the pseudo-fact `quality` (what the key hashes, see `executor._inputs` and `compiler.reuse_key`), so the summary stays
    a function of its inputs and parameters. Returns {summary step id: [requirement id]}."""
    from ..compiler import closure
    by_id = _steps_by_id(steps)
    out = {}
    for step in summary_steps(plan, steps):
        spec = (step.get("spec") or {}).get("inputs") or {}
        if not isinstance(step.get("in"), dict) or "judged" not in spec or "requirements" not in (step.get("spec") or {}).get("params", {}):
            continue
        live = closure(by_id, [step["id"]]) - {step["id"]}
        rows = [p for p in placed if p["step"] in live]
        if not rows:
            continue
        judged, requirements = [], {}
        for p in rows:
            for slot in p["slots"]:
                for item in _plain(by_id[p["step"]]["in"][slot]):
                    if item not in judged:
                        judged.append(item)
            r = p["requirement"]
            requirements.setdefault(r["id"], {k: r[k] for k in ("id", "fact", "criterion", "consequence", "units", "sensitivity") if k in r})
        step["in"]["judged"] = judged
        # a matrix the engine rebalanced replaces the stored weights for the consumers (`in.converted`): the summary judges that
        # copy too, so its quality flags follow the weights the numbers were made from (a stored balance that did not converge
        # does not flag the numbers of a sample rebalanced and converged)
        from ..conversion import CONVERTED, is_rebalance
        from ..compiler import input_refs
        swapped = [ref for sid in live if sid in by_id and isinstance(by_id[sid].get("in"), dict)
                   for ref in input_refs(by_id[sid]["in"].get(CONVERTED) or []) if is_rebalance(ref.split(".")[0])]
        if swapped:
            step["in"][CONVERTED] = list(dict.fromkeys([*input_refs(step["in"].get(CONVERTED) or []), *swapped]))
        step["params"]["requirements"] = list(requirements.values())
        out[step["id"]] = list(requirements)
    return out


def _units(results):
    """{unit: verdict dict} over check results (one unit once, the failing verdict kept)."""
    seen = {}
    for result in results:
        for v in result.get("verdicts") or []:
            if v["unit"] not in seen or v["result"] != "pass":
                seen[v["unit"]] = v
    return seen


def how_rows(placed, checks):
    """[{requirement, fact, consequence, units, criterion, steps, k, n, not_established, line}]: per requirement, what the
    rows evaluated at plan time found over the units of the known inputs (k of n meet it, and which do not, with what was
    measured). A requirement none of whose rows could be evaluated yet (its objects are computed in the run) has no row."""
    by_key = {c["key"]: c for c in checks if c.get("key")}
    out = []
    for requirement in dict.fromkeys(p["requirement"]["id"] for p in placed):
        mine = [p for p in placed if p["requirement"]["id"] == requirement]
        results = [by_key[k] for p in mine for k in p["keys"] if k in by_key]
        units = _units(results)
        if not units:
            continue
        spec = mine[0]["requirement"]
        failing = sorted((v for v in units.values() if v["result"] != "pass"), key=lambda v: v["unit"])     # by name: the same line on every plan
        row = {"requirement": requirement, "fact": spec["fact"], "criterion": spec["criterion"], "consequence": spec["consequence"],
               "units": spec["units"], "steps": [p["step"] for p in mine if any(k in by_key for k in p["keys"])],
               "k": len(units) - len(failing), "n": len(units),
               "not_established": [{"unit": v["unit"], "reason": v["reason"], "measured": v["measured"]} for v in failing]}
        if failing and spec["consequence"] == "unchecked":
            from ..quality import _undefined, _undefined_clause
            crit = ", ".join(f"{k} {v}" for k, v in spec["criterion"].items())
            weak = [f for f in row["not_established"] if not _undefined(spec["fact"], f)]
            undefined = [f for f in row["not_established"] if _undefined(spec["fact"], f)]
            clauses = []
            if weak:
                clauses.append("not established: " + "; ".join(f"{f['unit']} ({f['reason']})" for f in weak[:8])
                               + (f"; and {len(weak) - 8} more" if len(weak) > 8 else ""))
            if undefined:
                clauses.append(_undefined_clause(undefined))
            row["line"] = f"Quality: {row['k']} of {row['n']} {spec['units']} meet {spec['fact']} ({crit}); " + "; ".join(clauses) + ". Results read them as stored and say so."
        out.append(row)
    return out


def refusals(placed, checks, plan, steps):
    """[{measure, output, step, requirement, remedy}]: for each placed row a check judged `unavailable` at plan time, every
    output of every measure that reads the refused step (its closure), with the remedy the check gave."""
    from ..compiler import closure
    by_key = {c["key"]: c for c in checks if c.get("key")}
    by_id = _steps_by_id(steps)
    table = plan.query.get("measure_outputs") or {}
    out = []
    for p in placed:
        results = [by_key[k] for k in p["keys"] if k in by_key and by_key[k]["result"] == "unavailable"]
        if not results:
            continue
        remedy = next(v["reason"] for r in results for v in r["verdicts"] if v["result"] == "unavailable")
        for measure, names in table.items():
            for name in names:
                spec = plan.outputs.get(name)
                if spec and p["step"] in closure(by_id, [spec["from"]]):
                    out.append({"measure": measure, "output": name, "step": p["step"], "requirement": p["requirement"]["id"],
                                "remedy": remedy})
    return out
