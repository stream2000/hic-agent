"""Typed targets of the caller's parts (stage 2.3b, DESIGN-2.3B).

A part is one thing the caller wants answered. Its `target` says what it points at, typed: a region, a domain, a named
element, a contrast between two conditions, a series or a feature set. The caller states the type and the coordinates or
names; the engine never reads the part's words. Resolution (this module) checks the coordinates with the region grammar
and the registered chromosome lengths, and matches names exactly (case-sensitive) against what the dataset declares: the
registry's conditions and their aliases, the name column of a registered or call-declared interval table, the registry's
`series` fact, the registered external sets.

The module knows no Hi-C name. Which parameter a target binds into is declared by the asset set's vocabulary
(`takes:` on a concept), read by `bind_targets`; what a target needs beyond its value is a branch of the template.

Rows of `how.targets`, one per part with a target:
    {index, part, type, given, resolved: {...} | None, status, reason, give, bound, scoped, added}
status: resolved (T-a: nothing binds it yet) | bound | scoped | against_reference | given_by_call | not_taken | unresolved.
"""
import re

TYPES = {
    "region": {"required": ("region",), "optional": ()},
    "domain": {"required": ("region",), "optional": ()},
    "element": {"required": (), "optional": ("name", "region", "partners")},
    "contrast": {"required": ("conditions",), "optional": ()},
    "series": {"required": (), "optional": ("name",)},
    "features": {"required": ("sets",), "optional": ()},
}
# a target the plan has dealt with: the part is not short for it
SATISFIED = {"bound", "scoped", "against_reference", "given_by_call"}
ALIAS_SPLIT = re.compile(r"[,;|]")


def shape(target):
    """The error text for a target that is not one of the six shapes, or None."""
    if not isinstance(target, dict) or target.get("type") not in TYPES:
        return f"target.type must be one of {', '.join(TYPES)}; got {target!r}"
    kind, spec = target["type"], TYPES[target["type"]]
    extra = set(target) - {"type", *spec["required"], *spec["optional"]}
    if extra:
        return f"a {kind} target takes {', '.join(('type', *spec['required'], *spec['optional']))}; not {', '.join(sorted(extra))}"
    for name in spec["required"]:
        if name not in target:
            return f"a {kind} target needs {name}"
    for name in ("region", "name"):
        if name in target and not (isinstance(target[name], str) and target[name].strip()):
            return f"target.{name} must be text"
    if kind == "element" and not (target.get("name") or target.get("region")):
        return "an element target needs name or region"
    if kind == "contrast" and not (isinstance(target["conditions"], list) and len(target["conditions"]) == 2
                                   and all(isinstance(c, str) and c for c in target["conditions"])):
        return "a contrast target needs conditions: [a, b], two condition names"
    if kind == "features" and not (isinstance(target["sets"], list) and target["sets"]
                                   and all(isinstance(s, str) and s for s in target["sets"])):
        return "a features target needs sets: [set names]"
    if "partners" in target:
        partners = target["partners"]
        if not (isinstance(partners, list) and partners and all(
                isinstance(p, dict) and len(p) == 1 and set(p) <= {"name", "region"} and isinstance(next(iter(p.values())), str)
                for p in partners)):
            return "target.partners must be a list of {name: ...} or {region: ...}"
    return None


# ---- resolution ----------------------------------------------------------------------------------------------------

def _interval(text, chroms):
    """((chrom, start, end), None) for chrom:start-end (or a chromosome alone: all of it) as the dataset's matrices spell
    it, else (None, why)."""
    from .. import chromnames
    from ..compiler import region_parts
    parts = region_parts(text, "region")
    if not parts:
        return None, f"{text!r} is not chrom:start-end (bp, 0-based half-open) or a chromosome"
    chrom, start, end = parts
    chrom = chromnames.spell([chrom], chroms)[0]
    if chrom not in chroms:
        return None, f"chromosome {parts[0]!r} is not in the data ({', '.join(list(chroms)[:6])}...)"
    length = chroms[chrom]
    if start is None:
        return (chrom, 0, int(length)), None
    if end > length:
        return None, f"{text!r} reaches past the end of {chrom} ({length} bp)"
    return (chrom, start, end), None


def _text(interval):
    return f"{interval[0]}:{interval[1]}-{interval[2]}"


def set_types(record):
    """The types a registered or declared set can be read as: the one its declaration names, else the types its adapter imports
    (the default first); [] when neither is known."""
    from ..importing import adapter_types, default_type
    record = record or {}
    if record.get("type"):
        return [record["type"]]
    return adapter_types(record["adapter"]) if default_type(record.get("adapter")) else []


def named_intervals(dataset):
    """[(set name, name, aliases, interval)] for the interval tables the dataset registers or the call declares that name
    their rows: an external set whose declaration options carry `name_column`, and optionally `alias_column` (a column
    of several names separated by , ; or |). Read as the importer reads the file; an unreadable set names nothing."""
    from ..importing import ADAPTERS, adapter_source
    out = []
    for set_name, record in (getattr(dataset, "external_sets", None) or {}).items():
        options = record.get("options") or {}
        column = options.get("name_column")
        adapter = record.get("adapter")
        if not column or adapter not in ADAPTERS or not (record.get("file") or {}).get("path"):
            continue
        try:
            frame, columns, problem = adapter_source(record["file"]["path"], options, adapter)
        except (OSError, ValueError):
            continue
        coords = ("chrom", "start", "end")
        if problem or column not in frame or any(c not in columns or columns[c] not in frame for c in coords):
            continue
        alias = options.get("alias_column")
        for _, row in frame.iterrows():
            names = [str(row[column])]
            aliases = [a.strip() for a in ALIAS_SPLIT.split(str(row[alias])) if a.strip()] if alias in frame else []
            try:
                out.append((set_name, names[0], aliases, (str(row[columns["chrom"]]), int(row[columns["start"]]),
                                                         int(row[columns["end"]]))))
            except (TypeError, ValueError):
                continue
    return out


def _named(name, rows, chroms):
    """(interval, None, None) for the one row of `rows` (named_intervals) that carries the exact name (or alias), else
    (None, why, give)."""
    from .. import chromnames
    hits = [(s, iv) for s, n, aliases, iv in rows() if name == n or name in aliases]
    if not hits:
        return None, "no table of the dataset names it", [{"param": "region", "value": "chrom:start-end"}]
    if len(hits) > 1:
        rows = ", ".join(f"{s}:{iv[0]}:{iv[1]}-{iv[2]}" for s, iv in hits[:6])
        return None, f"ambiguous: {len(hits)} rows ({rows})", [{"param": "region", "value": "chrom:start-end"}]
    chrom = chromnames.spell([hits[0][1][0]], chroms)[0]
    return (chrom, hits[0][1][1], hits[0][1][2]), None, None


def _contrast(target, dataset):
    aliases = {alias: name for name, spec in dataset.conditions.items() for alias in (spec or {}).get("aliases", [])}
    names, why = [], None
    for given in target["conditions"]:
        name = given if given in dataset.conditions else aliases.get(given)
        if name is None:
            why = f"unknown condition {given!r} (conditions: {', '.join(dataset.conditions)})"
        names.append(name)
    if why is None and names[0] == names[1]:
        why = f"the same condition twice ({names[0]})"
    return names, why


def series_of(dataset):
    """The registry's series, {name: {by, time, unit, conditions, times}} (Dataset.series), {} when it declares none."""
    return dataset.series() if hasattr(dataset, "series") else {}


def resolve_one(index, part, dataset, chroms, rows=None):
    """The `how.targets` row of one part with a target (resolved or unresolved, nothing bound yet)."""
    target = part["target"]
    kind = target["type"]
    rows = rows or (lambda: named_intervals(dataset))
    row = {"index": index, "part": part["part"], "type": kind, "given": target, "resolved": None, "status": "resolved",
           "reason": None, "give": [], "bound": [], "scoped": [], "added": []}

    def refuse(why, give=None):
        row.update(status="unresolved", reason=why, give=give or [])
        return row

    if kind in ("region", "domain"):
        interval, why = _interval(target["region"], chroms)
        if interval is None:
            return refuse(why, [{"param": "region", "value": "chrom:start-end"}])
        row["resolved"] = {"intervals": [_text(interval)]}
    elif kind == "element":
        intervals, partners = [], []
        if target.get("region"):
            interval, why = _interval(target["region"], chroms)
            if interval is None:
                return refuse(why, [{"param": "region", "value": "chrom:start-end"}])
        else:
            interval, why, give = _named(target["name"], rows, chroms)
            if interval is None:
                return refuse(f"{target['name']}: {why}", give)
        intervals.append(interval)
        for partner in target.get("partners") or []:
            if "region" in partner:
                other, why = _interval(partner["region"], chroms)
                give = [{"param": "region", "value": "chrom:start-end"}]
            else:
                other, why, give = _named(partner["name"], rows, chroms)
            if other is None:
                return refuse(f"partner {next(iter(partner.values()))}: {why}", give)
            partners.append(other)
        row["resolved"] = {"intervals": [_text(intervals[0])], "partners": [_text(p) for p in partners]}
    elif kind == "contrast":
        names, why = _contrast(target, dataset)
        if why:
            return refuse(why)
        control = (dataset.defaults or {}).get("reference_condition")
        row["resolved"] = {"conditions": names, "against_reference": control in names}
        if control in names:
            row["status"] = "against_reference"
    elif kind == "series":
        found = series_of(dataset)
        if not found:
            # the data cannot have a series when no sample records a time; otherwise the registry has not said how they group
            if not (dataset.raw or {}).get("series") and not getattr(dataset, "time_axis", None):
                row["unavailable"] = True
                return refuse("no sample of this registry records a time, so it has no series")
            return refuse("the registry declares no series (series: {by, time, source}) with two or more times",
                          [{"param": "series", "value": "{by: <sample field>, time: <sample field>, source: <records>}"}])
        name = target.get("name")
        if name is None and len(found) == 1:
            name = next(iter(found))
        if name not in found:
            why = f"no series {name}" if name is not None else f"{len(found)} series: name one"
            return refuse(f"{why} (the registry has {', '.join(found)})", [{"param": "name", "value": n} for n in found])
        row["resolved"] = {"series": {"name": name, **found[name]}, "conditions": list(found[name]["conditions"])}
        others = [n for n in found if n != name]
        if others:
            row["note"] = f"the registry has {len(others)} other series: {', '.join(others)}"
    elif kind == "features":
        known = getattr(dataset, "external_sets", None) or {}
        missing = [s for s in target["sets"] if s not in known]
        if missing:
            return refuse(f"unknown set {', '.join(missing)} (registered or declared in this call: {', '.join(known) or 'none'})")
        row["resolved"] = {"sets": [{"name": s, "type": (set_types(known[s]) or [None])[0]} for s in target["sets"]]}
    return row


def resolve(parts, dataset):
    """[how.targets row] for the parts that carry a target, in the order of `parts`."""
    if not any(p.get("target") for p in parts or []):
        return []
    from .. import contract
    chroms = contract.dataset_chroms(dataset)
    held = []

    def rows():     # the named tables are read once, and only when an element names itself
        if not held:
            held.append(named_intervals(dataset))
        return held[0]
    return [resolve_one(i, p, dataset, chroms, rows) for i, p in enumerate(parts) if p.get("target")]


# ---- binding (T-d): a resolved target becomes the value of the parameters whose concept takes it -----------------------

def _parse(text):
    chrom, _, span = text.rpartition(":")
    start, _, end = span.partition("-")
    return chrom, int(start), int(end)


def _value(form, options, row, chroms, flank_of):
    """(value to bind, None) for a resolved row in `form`, or (None, why it cannot be given in that form)."""
    resolved = row["resolved"]
    if form == "regions":
        return list(resolved["intervals"]), None
    if form == "region":
        return resolved["intervals"][0], None
    if form == "point":
        chrom, start, end = _parse(resolved["intervals"][0])
        return f"{chrom}:{(start + end) // 2}", None
    if form == "conditions":
        return list(resolved["conditions"]), None
    if form == "sets":
        return [s["name"] for s in resolved["sets"]], None
    if form == "span":
        flank = options.get("flank", 0)
        if isinstance(flank, str):
            flank = flank_of(flank)
        if not isinstance(flank, int) or isinstance(flank, bool):
            return None, "the flank of the window has no value in this plan"
        chrom, start, end = _parse(resolved["intervals"][0])
        far = []
        for text in resolved.get("partners") or []:
            other = _parse(text)
            if other[0] == chrom:
                start, end = min(start, other[1]), max(end, other[2])
            else:
                far.append(text)
        row["note"] = f"{', '.join(far)} lies on another chromosome: no window spans it" if far else None
        return f"{chrom}:{max(0, start - flank)}-{min(int(chroms.get(chrom, end + flank)), end + flank)}", None
    return None, f"form {form} is not built"


def bind_targets(plan):
    """{parameter: {value, inputs}} the resolved targets give, and the rows of `how.targets` updated in place (status bound,
    scoped, given_by_call or not_taken, with `bound`, `scoped`, `reason` and `give`). A parameter binds a target when its
    concept declares `takes: {<type>: <form>}` (the asset set's vocabulary) and an asked measure has it. The caller's value
    always wins; one value per scalar form; a set goes to the one slot of a measure that accepts its type. A measure's
    delivered table with chrom, start and end scopes a region, element or domain target of a part that names the measure.
    Steps appear through the template's own `when:` branches that read the value; nothing here adds one."""
    rows = [r for r in plan.part_targets if r["status"] == "resolved"]
    if not rows:
        return {}
    from .. import contract
    from ..compiler import ASKED, measure_registry
    from ..measure_schema import SCOPED_TYPES, takes_of, template_names
    query, declarations, concepts, supplied = plan.query, plan.declarations, plan.concepts, plan.supplied
    registry = measure_registry(plan.library)
    named = (supplied.get(ASKED) if supplied.get(ASKED) is not None else (declarations.get(ASKED) or {}).get("default"))
    asked = [m for m in (named or query.get("measure_outputs") or []) if m in (query.get("measure_outputs") or {})] \
        if query.get("measure_outputs") else []
    aliases = query.get("parameter_aliases") or {}
    chroms = contract.dataset_chroms(plan.dataset)
    # the control condition a branch calls on: the call's own reference_condition, else the registry's default
    control = supplied.get("reference_condition") or (plan.dataset.defaults or {}).get("reference_condition")
    taking = {}
    for name in declarations:
        for key in (name, *[a for a, t in aliases.items() if t == name]):
            if takes_of(concepts.get(key)):
                taking[name] = (key, takes_of(concepts[key]))
                break

    def declares(m, name, key):
        entries = (registry.get(m) or {}).get("parameters") or {}
        return any({name, key} & set(template_names(k, concepts)) or name == k or key == k for k in entries)

    def reached(name, key):
        out = [m for m in asked if declares(m, name, key)]
        # a parameter no measure of the library declares belongs to the template (conditions, condition_order): it reaches the
        # plan as a whole, so every asked measure answers it
        if not out and not any(declares(m, name, key) for m in registry):
            return list(asked)
        return out

    def flank_of(name):
        value = supplied.get(name, (declarations.get(name) or {}).get("default"))
        return value

    def slot_type(name):
        for slot, spec in (query.get("inputs") or {}).items():
            select = (spec or {}).get("select") or {}
            if isinstance(select, dict) and f"${name}" in (select.get("external_sets") if isinstance(select.get("external_sets"), list)
                                                           else [select.get("external_sets")]):
                return spec.get("type")
        return None

    held = {}       # parameter -> {value, inputs, scalar: bool, rows: [...]}
    for row in rows:
        kind, part = row["type"], plan.parts[row["index"]]
        cands = [(p, key, takes[kind]) for p, (key, takes) in taking.items() if kind in takes and reached(p, key)]
        given, free, why = [], [], []
        for p, key, (form, options) in cands:
            if p in supplied:
                given.append(p)
                continue
            if options.get("needs") == "control" and not control:
                why.append(f"{p}: the dataset names no reference condition to call a {kind} in")
                continue
            value, problem = _value(form, options, row, chroms, flank_of)
            if problem:
                why.append(f"{p}: {problem}")
                continue
            if kind == "features":
                # one slot of a measure per set type: two parameters of one measure accepting the same set are ambiguous
                known = getattr(plan.dataset, "external_sets", None) or {}
                want = {t for s in row["resolved"]["sets"] for t in (set_types(known.get(s["name"])) or [s["type"]])}
                accepted = slot_type(p)
                if accepted not in want:
                    why.append(f"{p}: its slot takes {accepted}, not {', '.join(sorted(want))}")
                    continue
                twins = [q for q, k2, _ in cands if q != p and q not in supplied and set(reached(q, k2)) & set(reached(p, key))
                         and slot_type(q) == accepted]
                if twins:
                    why.append(f"ambiguous slot {', '.join([p, *twins])}")
                    continue
            if p in held and form in ("region", "point", "span"):
                why.append(f"{p} takes one value (already given by the part {held[p]['inputs']['part']!r})")
                continue
            free.append((p, form, value))
        for p, form, value in free:
            entry = held.setdefault(p, {"value": [] if form in ("regions", "conditions", "sets") else None,
                                        "inputs": {"part": row["part"], "target": row["given"]}, "form": form, "rows": []})
            entry["value"] = (list(dict.fromkeys([*entry["value"], *value])) if form in ("regions", "conditions", "sets") else value)
            if entry["rows"]:       # a later target appended to the same list: the first is the record's, the others follow it
                entry["inputs"].setdefault("also", []).append({"part": row["part"], "target": row["given"], "resolved": row["resolved"]})
            else:
                entry["inputs"]["resolved"] = row["resolved"]
            entry["rows"].append(row)
            row["bound"] += [{"measure": m, "param": p, "value": None} for m in reached(p, taking[p][0])]
        positional = [m for m in part.get("measures") or [] if m in asked and kind in SCOPED_TYPES and any(
            {"chrom", "start", "end"} <= set(d.get("columns") or []) for d in (registry.get(m) or {}).get("delivers") or [])]
        row["scoped"] = [{"measure": m, "table": d["table"]} for m in positional for d in (registry[m].get("delivers") or [])
                         if {"chrom", "start", "end"} <= set(d.get("columns") or [])]
        if row["bound"]:
            row["status"] = "bound"
            if why:       # a parameter that could not take it: the rest of the part still binds, and the row says what is missing
                row["note"] = "; ".join(filter(None, [row.get("note"), *why]))
        elif row["scoped"]:
            row["status"] = "scoped"
            if why:
                row["note"] = "; ".join(filter(None, [row.get("note"), *why]))
        elif given:
            row["status"] = "given_by_call"
            if why:
                row["note"] = "; ".join(filter(None, [row.get("note"), *why]))
        else:
            answers = [m for m, e in registry.items() if kind in (e.get("answers") or [])]
            row.update(status="not_taken",
                       reason="; ".join(why) or f"no asked measure takes a {kind} target",
                       give=[{"measure": m} for m in answers if m not in asked])
    # the values the rows bound, now complete
    for p, entry in held.items():
        for row in entry["rows"]:
            for b in row["bound"]:
                if b["param"] == p:
                    b["value"] = entry["value"]
    return held


def scopes_of(rows):
    """The scoped targets of the `how.targets` rows, as the `part_scopes` template parameter a measure's summary reads (DESIGN-IMPL
    §2.3): [{part, type, measure, intervals: [[chrom, start, end]]}], one per scoped table's measure of each region, element or domain
    target, in the rows' order. An element's interval is its own (the partners are not scoped). A row with no scoped measure or no
    resolved interval gives none."""
    out = []
    for row in rows or ():
        if row.get("status") == "unresolved" or row.get("type") not in ("region", "element", "domain"):
            continue
        found = ((row.get("resolved") or {}).get("intervals") or [])[:1]
        if not found:
            continue
        intervals = [list(_parse(text)) for text in found]
        for measure in dict.fromkeys(s["measure"] for s in row.get("scoped") or ()):
            out.append({"part": row["part"], "type": row["type"], "measure": measure, "intervals": intervals})
    return out


def unresolved_parts(parts, dataset, declared=None):
    """The indexes of the parts whose target cannot be resolved against the dataset (and the sets the call declares): the
    composer adds no measure for them, the plan says what to give and every other step stays as it was. `declared` are the
    call's external_sets as given ({"path": ...}) and are read like the registry's."""
    if not any(p.get("target") for p in parts or []):
        return set()
    import copy
    seen = copy.copy(dataset)
    sets = dict(getattr(dataset, "external_sets", None) or {})
    for name, record in (declared or {}).items():
        if isinstance(record, dict) and "object" not in record:
            sets[name] = {**record, "file": record.get("file") or {"path": record.get("path")}}
    seen.external_sets = sets
    return {row["index"] for row in resolve(parts, seen) if row["status"] in ("unresolved", "not_available")}

