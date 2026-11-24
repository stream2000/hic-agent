"""Fact access and check aggregation; scheduling and deduplication belong to callers."""
from dataclasses import asdict

from hicagent.schema import Fact, Verdict


class FactView:
    def __init__(self, objects, store, quality=None):
        self.slots = objects
        self.identities = {oid: store.get(oid) for ids in objects.values() for oid in ids}
        self._store = store
        self._quality = quality or {}          # the library's quality.yaml `facts:` mapping (hicagent.quality)

    def objects(self, slot=None):
        return list(self.identities) if slot is None else self.slots.get(slot, [])

    def get(self, fact, id):
        item = self.identities[id].get("facts", {}).get(fact)
        return None if item is None else Fact(item["value"], item["source"])

    def same_object(self, a, b):
        """Whether object ids a and b stand for the same data. An id carries the reuse key of the step that made the
        object, so a step recomputed under a new version can make an object of identical content under a new id,
        while a step downstream that reuses by content keeps facts naming the old id. Equal ids, or equal content
        hashes in the object records (an id out of view is read from the store), are the same object; an id
        that cannot be read is not. A check that compares a fact holding an object id with the consuming object
        asks this, not `==`."""
        if a == b:
            return True
        hashes = []
        for oid in (a, b):
            try:
                identity = self.identities.get(oid) or self._store.get(oid)
                hashes.append(identity["content"]["hash"])
            except Exception:       # unreadable (not in the store, no content record): not known to be the same
                return False
        return hashes[0] == hashes[1]

    def of(self, fact, slot=None):
        return {oid: self.get(fact, oid) for oid in self.objects(slot)}

    def quality_units(self, fact):
        """[(unit, measured value)] of the quality fact `fact` over the objects in view (hicagent.quality.units_of): what the
        contract of each says about it, read from the object's own facts and its producer's declared facts."""
        from hicagent import contract, quality
        out = []
        for oid, identity in self.identities.items():
            record = contract.of_identity(identity, None, self._quality.get('facts'))
            held = record.quality.get(fact)
            label = record.sample or oid
            finite = None
            if fact == 'orientation' and held and hasattr(self._store, 'resolve'):
                try:
                    finite = quality.finite_bins(identity, self._store.resolve(oid).path)
                except Exception:   # no readable table: every region counts as read
                    finite = None
            if fact == 'finite_fraction' and held is None and hasattr(self._store, 'resolve'):
                try:        # a track's evaluable bins are read from its own table (quality.yaml `from: track_column`)
                    held = quality.track_fraction(identity, self._store.resolve(oid).path, self._quality.get('facts'))
                except Exception:
                    held = None
            out += quality.units_of(fact, held, label, finite)
        return out


def run_check(library, name, objects, params, store):
    loaded = library.checks[name]
    try:
        verdicts = loaded.judge(FactView(objects, store, getattr(library, "quality", None)), params)
    except Exception as exc:
        verdicts = [Verdict(name, "unchecked", None, loaded.manifest["requires"],
                            f"{type(exc).__name__}: {str(exc)[:160]}")]
    # withheld: the step already left this unit's result out (it measured what the check requires and found it
    # unmet, e.g. a supplied PC1 has nonpositive Spearman correlation with GC): no stop, nothing
    # delivered there to check, and the unit is said on top of the answer (withheld_note)
    counts = {result: sum(v.result == result for v in verdicts)
              for result in ("pass", "mismatch", "unchecked", "withheld", "unavailable")}
    # `unavailable`: a requirement of a consumer that its inputs fail with the consequence refuse (hicagent.quality): that
    # consumer's branch cannot be answered, the run goes on (the executor reads it as a limit of the data, not a stop)
    result = ("mismatch" if counts["mismatch"] else "unavailable" if counts["unavailable"] else
              "pass" if counts["pass"] or (not verdicts and loaded.manifest.get("none_applicable") == "pass") else "unchecked")
    detail = next((v for v in verdicts if v.result == result), None)
    line = (f"{counts['pass']} pass, {counts['mismatch']} mismatch, {counts['unchecked']} unchecked"
            + (f", {counts['withheld']} withheld" if counts["withheld"] else "")
            + (f", {counts['unavailable']} unavailable" if counts["unavailable"] else ""))
    if detail:
        if result == "mismatch":
            line += f"; {detail.unit}: {str(detail.measured)[:160]}; {detail.required}"
        elif result in ("unchecked", "unavailable"):
            line += f"; {detail.reason}"
    else:
        line += "; no applicable units"
    unchecked = next((v for v in verdicts if v.result == "unchecked"), None)
    if unchecked and result != "unchecked":
        line += f"; not checked {unchecked.unit}: {unchecked.reason}"
    withheld = next((v for v in verdicts if v.result == "withheld"), None)
    if withheld:
        line += f"; withheld {withheld.unit}: {withheld.reason}"
    summary = None
    if summarize := getattr(loaded, "summary", None):
        try:
            summary = summarize(verdicts)
        except Exception:
            pass  # An optional presentation hook cannot change a check's verdict.
        if summary:
            line += f"; {summary}"
    return {"check": name, "result": result, "line": line, **({"summary": summary} if summary else {}), "verdicts": [asdict(v) for v in verdicts],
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


def withheld_detail(row, manifest):
    """What a receipt row whose step withheld some units carries for the top of the answer: the check's title and
    every withheld unit with what was measured and the reason (which says what the caller can do)."""
    units = [dict(unit=v["unit"], measured=_measured(v.get("measured")), reason=v.get("reason") or "")
             for v in row.get("verdicts") or [] if v.get("result") == "withheld"]
    return dict(check=row["check"], title=manifest.get("title") or "", units=units) if units else None


def withheld_note(details):
    """One line for one check whose step withheld units, gathered over every place and job it ran on."""
    first = details[0]
    units = list({u["unit"]: u for d in details for u in d["units"]}.values())
    shown = [f"{u['unit']} ({u['measured']}" + (f"; {u['reason']}" if u["reason"] else "") + ")"
             for u in units[:ACCEPTED_UNITS_SHOWN]]
    more = f" and {len(units) - ACCEPTED_UNITS_SHOWN} more" if len(units) > ACCEPTED_UNITS_SHOWN else ""
    return (f"- {first['check']} ({first['title']}): {len(units)} unit{'s' if len(units) != 1 else ''} did not meet it, "
            "so the step left the result there out (NaN) and the run went on: " + "; ".join(shown) + more)


def withheld_lines(checks):
    """Lines on top of the answer for the checks whose step withheld units (the rows carry withheld_detail; the
    grouped public rows withheld_details), [] when none did."""
    by_check = {}
    for c in checks or []:
        for d in [c["withheld_detail"]] if c.get("withheld_detail") else c.get("withheld_details") or []:
            by_check.setdefault(d["check"], []).append(d)
    if not by_check:
        return []
    return ["Read this first: results left out where a check's premise does not hold (the rest of the run is as "
            "usual):", *(withheld_note(d) for d in by_check.values()), ""]


def accepted_lines(checks):
    """The "Read this first" block of an answer: one line per accepted check over the receipt's rows (they carry
    accepted_detail; the grouped public rows carry accepted_details), then the withheld units (withheld_lines); []
    when none was accepted and nothing withheld."""
    by_check = {}
    for c in checks or []:
        if c.get("accepted"):
            for d in [c["accepted_detail"]] if c.get("accepted_detail") else c.get("accepted_details") or []:
                by_check.setdefault(d["check"], []).append(d)
    accepted = (["Read this first: checks that measured a mismatch and were accepted, so the run went on. What rests on "
                 "these units below may be wrong:", *(accepted_note(d) for d in by_check.values()), ""]
                if by_check else [])
    return accepted + withheld_lines(checks)
