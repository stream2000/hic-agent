"""Plan context for the find page, and the keyword matcher ask uses for its candidates.

keyword_v1(question, context) -> list[dict]: the templates in ``context['assets']['templates']`` that share words
with the question, sorted best first; each row has ``name``, ``score`` and ``matched_terms``.

The find page itself belongs to the asset set (assetset.yaml `response: <file>.py:<function>`, read by
get_response): ``respond(question, context, tools) -> dict``; ``tools.lists()`` gives the set's list sizes, ``tools.compact()``
its two lists in one line per item (listing.compact).
"""
import json
import re
from pathlib import Path

from . import contract
from .importing import default_type

DEFAULT_SOURCES = ('query', 'dataset', 'data', 'assembly', 'condition_order')
# The largest page an agent is handed in one reply. Basis: Claude Code keeps an MCP reply above ~49.3-49.5k characters
# in a file and shows a 2 KB preview (86 of 1,387 engine replies in the 11-16 quick runs; none at or under 49,538
# truncated; research data-mgmt/db-data-agents/20261116_info-layering-many-measures-queries §5.1), less a margin for
# the JSON wrapping. A part of a page that scales with the library (the measure catalog, the question catalog) is
# shown whole while the page stays under it, else as an index with a note naming what is left out and the call that
# gives it.
PAGE_BUDGET = 40000
TEMPLATE_FIELDS = ('title', 'question', 'questions', 'asked', 'use_when', 'avoid_when')


def plan_context(lib, dataset, previous=None, store=None, templates=True):
    """What the find page and the keyword matcher read: the asset set's declarations, the dataset registry summary and the
    previous request's runs, given explicitly as that run's history.jsonl (asset, values and their
    sources; no results). Without it there is no history: a workspace's own log can hold unrelated runs.
    templates=False leaves out the templates and the measure catalog (the find page: its time then does not grow
    with the library)."""
    from .catalog import catalog, composes
    from .finding import outline, switches
    wanted, templates = templates, {}
    for name in (lib.requests() if wanted else []):
        q = lib.queries[name]
        row = {k: q[k] for k in TEMPLATE_FIELDS if k in q}
        row.update(parameters={k: {f: v for f, v in spec.items() if f in ('type', 'default', 'default_from', 'basis', 'suggest')}
                               for k, spec in q.get('parameters', {}).items()},
                   aliases=dict(q.get('parameter_aliases') or {}), outline=outline(q), switches=switches(q))
        row.update(template_actions(lib, q), outputs=list(q['outputs']), inputs={k: v['type'] for k, v in q['inputs'].items()})
        if name in lib.local_names:
            row['local'] = True
        if q.get('measures'):
            row['measures'] = q['measures']
        templates[name] = row
    raw = dataset.raw
    return {
        'assets': {'root': str(lib.root), 'version': lib.version, 'templates': templates,
                   # a set that composes by measure names: its measures, one line each, for a matcher (catalog.py)
                   **({'measures': catalog(lib)} if wanted and composes(lib) else {})},
        'dataset': {'name': dataset.name, 'assembly': raw.get('assembly'),
                    'conditions': {c: {**info, 'samples': dataset.members(c)} for c, info in dataset.conditions.items()},
                    'samples': {s: {k: v for k, v in rec.items() if k in ('condition', 'replicate')}
                                for s, rec in dataset.samples.items()},
                    'bin_sizes': dataset.options('shared_bin_sizes'),
                    'chroms': chromosomes(dataset),
                    'external_sets': {n: {'type': r.get('type', default_type(r.get('adapter'))), 'adapter': r.get('adapter'),
                                          'condition': r.get('declare', {}).get('condition'), 'role': r.get('declare', {}).get('role'),
                                          **{k: v for k, v in r.get('declare', {}).items() if k == 'factor'}}
                                      for n, r in dataset.external_sets.items()},
                    'defaults': dict(dataset.defaults),
                    # the other datasets in this registry directory: a page for one dataset says that more exist
                    'other_datasets': dataset.other_datasets(),
                    # the sample fields beyond the engine's own, as registered, one line per field (Dataset.other_facts)
                    'other_facts': dataset.other_facts(),
                    # the registry's grouping (a sample table column that splits the samples): {column: {value: n samples}}
                    **({'grouping': {c: {v: len(m) for v, m in g.items()} for c, g in dataset.grouping_columns().items()}}
                       if dataset.grouping_columns() else {}),
                    # the registered experimental time axis and the default groups in its order (a time course's
                    # condition_order is chosen from it; untimed groups such as a control are not on it)
                    # each group's samples too: a time point with one sample is weak evidence, said on the first page
                    **({'time_axis': {**dataset.time_axis, 'order': [[g, t] for g, t in dataset.time_order()],
                                      'groups': dataset.time_groups() or {c: dataset.members(c) for c in dataset.conditions}}}
                       if dataset.time_axis else {})},
        'history': history(previous, lib),
        'earlier': earlier(store, lib),
    }


def earlier(store, lib):
    """This workspace's own runs (its history.jsonl), each with the folder it delivered to: within one request,
    what the earlier stages ran."""
    if store is None:
        return []
    names = after_results(lib)
    rows = [without_results(row, names) for row in store.read_history()]
    for row in rows:
        try:
            row['delivery_folder'] = store.read_receipt(row['run_id']).get('delivery_folder')
        except FileNotFoundError:
            row['delivery_folder'] = False
    return rows


def chromosomes(dataset):
    """Chromosome names every sample's matrix has, in the first sample's order (how a request's chroms are spelled)."""
    return list(contract.dataset_chroms(dataset))


def after_results(lib, declared=None):
    """Parameter names filled in after seeing results (``after_results: true``), e.g. a judgment
    written back into a rerun: conclusions, not a way of doing the analysis. Any name the library
    declares so (old history rows may name templates since renamed), plus the run's own declarations."""
    names = {n for q in lib.queries.values() for n, spec in q.get('parameters', {}).items() if spec.get('after_results')}
    return names | {n for n, spec in (declared or {}).items() if spec.get('after_results')}


def without_results(row, names):
    return dict(row, params=[p for p in row['params'] if p['name'] not in names])


def history(path, lib):
    """The given history.jsonl's runs (asset, values and their sources); results and after-results values are
    left out."""
    if path is None:
        return []
    path = Path(path)
    rows = [json.loads(line) for line in path.read_text().splitlines() if line.strip()]
    names = after_results(lib)
    return [without_results(row, names) for row in rows]


# English function words carry no subject: "how", "which", "and", "are", "their" in a question and in a template's
# description are not evidence that the two are about the same analysis, so they do not count toward a match.
# words that carry no content in a request: articles, plain conjunctions, auxiliaries, pronouns and wh-words. The
# prepositions of time and comparison (after, before, between, vs, without, under, within …), negation and
# quantifiers stay: in a request they often are the one word that tells two analyses apart ("after washout").
FUNCTION_WORDS = frozenset("""
a an the this that these those there here
and or but nor so yet if then than as because whether either neither both also just
of in on at to by for into onto about
is are was were be been being am do does did doing done have has had having
can could may might must shall should will would
i me my we us our ours you your yours he him his she her hers it its they them their theirs
who whom whose which what when where why how
""".split())


def _terms(text):
    return set(re.findall(r'[a-z][a-z0-9_]+', text.lower())) - FUNCTION_WORDS


def keyword_v1(question, context):
    """Word overlap (English words) with title/question/questions/asked/use_when."""
    requested = _terms(question)
    matches = []
    if not requested:
        return matches
    for name, template in context['assets']['templates'].items():
        description = [template.get('title', ''), template['question'], *template.get('questions', []),
                       *template.get('asked', [])]
        use_when = template.get('use_when', '')
        description.extend(use_when if isinstance(use_when, list) else [use_when])
        overlap = requested & _terms(' '.join(description))
        if overlap:
            matches.append({'name': name, 'score': len(overlap) / len(requested),
                            'matched_terms': sorted(overlap)})
    return sorted(matches, key=lambda row: (-row['score'], row['name']))



def history_section(history, rows=False, every=False, ids=True):
    """What was done on this dataset: the latest run of each template or flow, with the values
    that did not come from defaults and their sources; no results. rows=True pairs each
    line with its history row; every=True lists every run, not only each template's latest; ids=False leaves out
    run ids (a previous request's runs are not in this workspace)."""
    from .finding import _brief
    latest = {}
    for row in history:
        latest[row['query'] if not every else row['run_id']] = row
    lines, ordered = [], sorted(latest.values(), key=lambda r: r['finished'] or r['started'], reverse=True)
    for row in ordered:
        chosen = [f"{p['name']}={_brief(p['value'])} ({p['from']})" for p in row['params']
                  if p['from'] not in DEFAULT_SOURCES and not p.get('unused')]
        line = (f"{(row['finished'] or row['started'])[:16]} {'flow' if row['flow'] else 'template'} {row['query']}"
                f" (version {str(row['version']).removeprefix('sha256:')[:12]}, {row['status']}" + (f", {row['run_id']}" if ids else '') + "): "
                + ('; '.join(chosen) + '; other parameters take the template or dataset default' if chosen else 'all parameters take the template or dataset default'))
        lines.append(line)
    return list(zip(lines, ordered)) if rows else lines


def get_response(entry):
    """The find page a set registers (Library.registered_response: `/path/to/file.py:function`)."""
    from .library import module_at
    target, _, symbol = entry.rpartition(':')
    return getattr(module_at(Path(target).resolve()), symbol)


def actions_of(op):
    """Standard actions a verb implements (its `actions` declaration); a verb without one is its own action."""
    return list(op.spec.get('actions') or [op.name])


def _ref(value):
    return value[1:] if isinstance(value, str) and value.startswith('$') and value[1:].isidentifier() else None


def _include_subst(lib, step, subst, declared):
    """Child parameter -> top-level parameter, through the same binding rule as the compiler
    (compiler.include_bindings): explicit params, else a same-named parameter of the including level."""
    from .compiler import include_bindings
    child = lib.queries[step['include']]
    given = include_bindings(step, child, {p: '$' + p for p in declared})
    return {p: subst[_ref(e)] for p, (e, _) in given.items() if _ref(e) in subst}, given


def template_actions(lib, q):
    """Actions a template (or flow) runs by default, and the actions each switch parameter turns on
    (steps under `when:` or `for_values:` on a parameter whose default is empty)."""
    declared = q.get('parameters', {})
    off = {p for p, spec in declared.items() if spec.get('switch') or spec.get('default') in ([], False, '', None) and 'default_from' not in spec}
    always, switched = [], {}

    def walk(steps, subst, gate, never=(), declared=declared):
        for step in steps or []:
            here = gate
            when = step.get('when')
            keys = [_ref(w) for w in (when if isinstance(when, list) else [when])]
            if any(key in never for key in keys):
                continue  # an included module's switch the parent leaves at its empty default never runs
            for key in keys + [_ref(v) for v in (step.get('for_values') or {}).values()]:
                if key in subst and subst[key] in off:
                    here = subst[key]
            if 'include' in step:
                inner, given = _include_subst(lib, step, subst, declared)
                child = lib.queries[step['include']]
                unbound = {p for p, spec in child.get('parameters', {}).items() if p not in given
                           and (spec.get('switch') or spec.get('default') in ([], False, '', None) and 'default_from' not in spec)}
                walk(child.get('steps'), inner, here, unbound, child.get('parameters', {}))
                continue
            if step.get('steps'):
                walk(step['steps'], subst, here, never, declared)
            if step.get('operator'):
                found = actions_of(lib.operators[step['operator']])
                target = always if here is None else switched.setdefault(here, [])
                target.extend(a for a in found if a not in target)

    walk(q['steps'], {p: p for p in declared}, None)
    return {'actions': always, 'switch_actions': {p: [a for a in acts if a not in always] for p, acts in switched.items()}}


def previous_section(history):
    """The previous request's runs, each template's with the call that redoes it changing only some values."""
    lines = ['How the previous request was done' + (' (to do the same with a few values changed: use the run at the end of the line, params only what changes):' if history else ': none')]
    for line, row in history_section(history, rows=True, ids=False):
        lines.append(line + ('' if row['flow'] else f'; same with other values: run(query={json.dumps(row["query"], ensure_ascii=False)}, like="previous", params={{parameter to change: new value}})'))
    return lines
