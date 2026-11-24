"""Every source of an input a named measure reads, for the line that says the dataset has none (S: rows 11 and 13).

A measure's fragment feeds one step from several alternative sources of the same kind of table (a bind list of
`{from: <input or step output>, when: <switches>}`): the registered table itself, or the table computed from a count
matrix, or from single-nucleus count sets. When the input has no object in this dataset the line lists each source by the
parameter that gives it and the first sentence of that parameter's concept. Nothing here is a list written by hand: the
alternatives come from the fragment, the parameters from its switches and the vocabulary, the words from the concepts."""
from __future__ import annotations

import re

NO_OBJECT = "none in this dataset"


def first_sentence(text):
    """The first sentence of a description, without its final period: not cut inside brackets or after e.g. / i.e."""
    text = " ".join(str(text or "").split())
    depth = 0
    for i, ch in enumerate(text):
        if ch in "([":
            depth += 1
        elif ch in ")]":
            depth = max(0, depth - 1)
        elif ch in ".!?" and depth == 0 and (i + 1 == len(text) or text[i + 1] == " "):
            if text[:i + 1].lower().endswith(("e.g.", "i.e.", "vs.", "etc.")):
                continue
            return text[:i]
    return text.rstrip(".")


def _includes(library, fragment, target, seen=()):
    """Whether `fragment` includes `target` (directly or through the fragments it includes)."""
    for step in (library.queries.get(fragment) or {}).get("steps") or []:
        included = step.get("include")
        if isinstance(included, str) and included not in seen and (
                included == target or _includes(library, included, target, (*seen, included))):
            return True
    return False


def _bind_list(library, fragment, slot, seen=()):
    """(the alternatives list of the bind that holds `slot`, the fragment that bind feeds) in `fragment` or the fragments it
    includes, else None."""
    query = library.queries.get(fragment) or {}
    for step in query.get("steps") or []:
        included = step.get("include")
        if not isinstance(included, str):
            continue
        for value in (step.get("bind") or {}).values():
            if isinstance(value, list) and any(isinstance(i, dict) and i.get("from") == slot for i in value):
                return value, included
        if included not in seen and (found := _bind_list(library, included, slot, (*seen, included))):
            return found
    return None


def _families(library, measure, slot):
    """The fragments that take `slot` as an input and include the measure's own fragment: where its sources are bound."""
    from .compiler import measure_registry
    own = (measure_registry(library).get(measure) or {}).get("fragment")
    out = []
    for name, query in library.queries.items():
        if own and query.get("kind") == "fragment" and slot in (query.get("inputs") or {}) and _includes(library, name, own):
            found = _bind_list(library, name, slot)
            # the measure reads the slot only if its fragment is the include the alternatives feed, or includes it
            if found and (found[1] == own or _includes(library, own, found[1])):
                out.append(name)
    return out


def _positive_switches(when):
    """The `$param` names a `when` needs on (a `not` entry needs it off)."""
    items = when if isinstance(when, list) else [when]
    return [i[1:] for i in items if isinstance(i, str) and i.startswith("$")]


def sources_of(library, measures, slot, own_param):
    """[(parameter, first sentence of its concept)] of every source `measures` accept for the input `slot`: the input's own
    selecting parameter (`own_param`) and each sibling alternative's switch. Empty when no measure has alternatives."""
    from .measure_schema import _concepts
    concepts = _concepts(library.root)
    out = {}
    for measure in measures:
        for fragment in _families(library, measure, slot)[:1]:
            for item in (_bind_list(library, fragment, slot) or ([],))[0]:
                if not isinstance(item, dict) or "from" not in item:
                    continue
                params = [own_param] if item["from"] == slot else _positive_switches(item.get("when"))
                for param in params[:1]:
                    out.setdefault(param, first_sentence((concepts.get(param) or {}).get("means")))
    return list(out.items()) if len(out) > 1 else []


def source_line(slot, sources):
    """`{input}: none in this dataset. Its sources: {source 1} ({param}=[…]), {source 2} ({param}=[…]), …`"""
    return f"{slot}: {NO_OBJECT}. Its sources: " + ", ".join(
        f"{means} ({param}=[…])" if means else f"{param} ({param}=[…])" for param, means in sources)


def fitting_sets(library, dataset, slot, binding):
    """The registered external sets of the input's type that are not another role's (a gene annotation is not a table of
    gene changes): a set whose declared role is the role another input of the same type claims is left out."""
    from .catalog import external_inputs
    from .importing import ADAPTERS
    claimed = {b["role"] for n, b in external_inputs(library).items() if b.get("role") and n != slot
               and b.get("role") != binding.get("role")}
    kind = binding["type"]
    kinds = kind if isinstance(kind, list) else [kind]
    return [n for n, r in dataset.external_sets.items()
            if r.get("type", ADAPTERS.get(r.get("adapter"), [None])[0]) in kinds
            and str((r.get("declare") or {}).get("role") or "").strip().lower() not in claimed]


def with_sources(library, dataset, compiled, asked):
    """`compiled['errors']` with each `wrong object count` of an external-set input that has no fitting object replaced by
    the sources line, and the measures that read those inputs; ([measures hit], errors)."""
    from .catalog import external_inputs
    bindings = external_inputs(library)
    hit, errors = [], []
    for error in compiled.get("errors") or []:
        where = error.get("where", "")
        slot = where.removeprefix("inputs.")
        binding = bindings.get(slot)
        if (binding and where.startswith("inputs.") and error.get("what") == "wrong object count" and error.get("got") == 0
                and not fitting_sets(library, dataset, slot, binding)):
            sources = sources_of(library, asked, slot, binding["parameter"])
            if sources:
                line = source_line(slot, sources)
                errors.append({"where": where, "what": NO_OBJECT, "line": line,
                               "sources": [{"param": p, "means": m} for p, m in sources], "hint": line})
                hit += [m for m in asked if m not in hit and _reads(library, m, slot)]
                continue
        errors.append(error)
    return hit, errors


def _reads(library, measure, slot):
    return bool(_families(library, measure, slot))
