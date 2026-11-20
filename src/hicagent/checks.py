"""Fact access and check aggregation; scheduling and deduplication belong to callers."""
from dataclasses import asdict

from hicagent.schema import Fact, Verdict


class FactView:
    def __init__(self, objects, store):
        self.slots = objects
        self.identities = {oid: store.get(oid) for ids in objects.values() for oid in ids}

    def objects(self, slot=None):
        return list(self.identities) if slot is None else self.slots.get(slot, [])

    def get(self, fact, id):
        item = self.identities[id].get("facts", {}).get(fact)
        return None if item is None else Fact(item["value"], item["source"])

    def of(self, fact, slot=None):
        return {oid: self.get(fact, oid) for oid in self.objects(slot)}


def run_check(library, name, objects, params, store):
    loaded = library.checks[name]
    try:
        verdicts = loaded.judge(FactView(objects, store), params)
    except Exception as exc:
        verdicts = [Verdict(name, "unchecked", None, loaded.manifest["requires"],
                            f"{type(exc).__name__}: {str(exc)[:160]}")]
    counts = {result: sum(v.result == result for v in verdicts)
              for result in ("pass", "mismatch", "unchecked")}
    result = "mismatch" if counts["mismatch"] else "pass" if counts["pass"] else "unchecked"
    detail = next((v for v in verdicts if v.result == result), None)
    line = f"{counts['pass']} pass, {counts['mismatch']} mismatch, {counts['unchecked']} unchecked"
    if detail:
        if result == "mismatch":
            line += f"; {detail.unit}: {str(detail.measured)[:160]}; {detail.required}"
        elif result == "unchecked":
            line += f"; {detail.reason}"
    else:
        line += "; no applicable units"
    unchecked = next((v for v in verdicts if v.result == "unchecked"), None)
    if unchecked and result != "unchecked":
        line += f"; not checked {unchecked.unit}: {unchecked.reason}"
    return {"check": name, "result": result, "line": line, "verdicts": [asdict(v) for v in verdicts],
            "hint": loaded.manifest["hint"] if result == "mismatch" else "", "accepted": False}


ACCEPTED_UNITS_SHOWN = 8   # units named per accepted check on top of the answer; the rest are counted (checks.json has all)


def _measured(value):
    if isinstance(value, float):
        return f"{value:.3g}"
    if isinstance(value, dict):
        return ", ".join(f"{k}={_measured(v)}" for k, v in value.items())
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(_measured(v) for v in value) + "]"
    return str(value)


def accepted_detail(row, manifest):
    """What a receipt row of an accepted mismatch carries for the top of the answer: the check's title, requirement and
    what accepting it means (manifest if_accepted), and every mismatched unit with what was measured."""
    units = [dict(unit=v["unit"], measured=_measured(v.get("measured")), reason=v.get("reason") or "",
                  required=v.get("required") or "")
             for v in row.get("verdicts") or [] if v.get("result") == "mismatch"]
    return dict(check=row["check"], title=manifest.get("title") or "", requires=manifest.get("requires") or "",
                if_accepted=manifest.get("if_accepted") or "", units=units)


def accepted_note(details):
    """One line for one accepted check, its units gathered over every place and job it ran on: which check, which units, what was measured, what it means for the
    conclusions. A check without if_accepted names its requirement as what the results do not meet for these units."""
    first = details[0]
    units = list({u["unit"]: u for d in details for u in d["units"]}.values())
    shown = [f"{u['unit']} ({u['measured']}" + (f"; {u['reason']}" if u["reason"] else "") + ")"
             for u in units[:ACCEPTED_UNITS_SHOWN]]
    more = f" and {len(units) - ACCEPTED_UNITS_SHOWN} more" if len(units) > ACCEPTED_UNITS_SHOWN else ""
    required = next((u["required"] for u in units if u["required"]), first["requires"])
    means = first["if_accepted"] or (f"the results below do not meet \"{first['requires'] or required}\" for these "
                                     "units; read them with that in mind.")
    default = next((d["default_from"] for d in details if d.get("default_from")), None)
    how = (f"accepted by default, by {default}, not by this call" if default else f"accepted (accept=[\"{first['check']}\"])")
    return (f"- {first['check']} ({first['title'] or first['requires']}) was {how}: "
            f"the run went on although {len(units)} unit{'s' if len(units) != 1 else ''} measured a mismatch: "
            + "; ".join(shown) + more + f". Required: {required}. What it means: {means}")


def accepted_lines(checks):
    """The "Read this first" block of an answer: one line per accepted check over the receipt's rows (they carry
    accepted_detail; the grouped public rows carry accepted_details), [] when none was accepted."""
    by_check = {}
    for c in checks or []:
        if c.get("accepted"):
            for d in [c["accepted_detail"]] if c.get("accepted_detail") else c.get("accepted_details") or []:
                by_check.setdefault(d["check"], []).append(d)
    if not by_check:
        return []
    return ["Read this first: checks that measured a mismatch and were accepted, so the run went on. What rests on "
            "these units below may be wrong:", *(accepted_note(d) for d in by_check.values()), ""]
