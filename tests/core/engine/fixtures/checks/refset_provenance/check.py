"""Unknown detection provenance is unchecked, never evidence of a mismatch."""
from hicagent.asset_api import Verdict


def judge(facts, params):
    verdicts = []
    reference = params.get("reference_condition")
    for oid in facts.objects("reference_set"):
        called = facts.get("called_on", oid)
        derivation = facts.get("derivation", oid)
        method = derivation.value if derivation else {}
        if method.get("external") or method.get("method") in ("external", "union") or "union" in method.get("steps", []):
            verdicts.append(Verdict(oid, "pass", method, "reference condition, union, or external set"))
            continue
        origins = called.value if called else None
        conditions = [item.get("condition") for item in origins] if origins else []
        if reference is None or not conditions or any(c is None for c in conditions):
            verdicts.append(Verdict(oid, "unchecked", origins, "known detection condition", "called_on or reference_condition is unknown"))
        else:
            matches = reference in conditions
            verdicts.append(Verdict(oid, "pass" if matches else "mismatch", origins,
                                    f"reference set detected on {reference}, a union, or an external set"))
    return verdicts
