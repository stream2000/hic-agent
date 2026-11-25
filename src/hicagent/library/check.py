"""The library checks that compose or compile: the rules a template or a registry must meet that the build-time tool of the set
(tools/render.py, which imports nothing of the engine) cannot read. Moved from the set's render.py in stage 2.4-d.

    python -m hicagent.library.check <tree>     # exit 1 and list what breaks the rules, as render.py --check does
    python -m hicagent.library.check --write <tree>   # rewrite the generated templates in the tree (scripts/assets/render.py does this
                                                      # on its assembled copy and writes each file back into the set that holds it)

What it checks, in the tree of a library whose set declares a `composition:`:
- the registry's fragment groups that declare different defaults of a runtime slot (shared defaults), `depth_sensitive` and
  `equal_depth_definition` declarations;
- a template with a `measures:` list: every name registered and implemented, every switch the family fragment's own, the
  generated tail (the composer's text of the list) equal to the one in the file, the verdict steps equal to the registry's. A
  template's tail is generated text: this check says when it went stale, and `--write` (scripts/assets/render.py) regenerates it;
- [notes-verbs] a delivered quantity's note that names a verb the plan does not run, planned (plan only) on the synthetic dataset.
A problem line starts with `problem:`, a stale file with `differs from the generated text:`. Registration
(workspace/registry.py) and scripts/assets/render.py run this beside `<build> --check`."""
import json
import re
import sys
from pathlib import Path

import yaml

from ..planner.compose import Composer
from ..planner.compose.assets import load
from ..planner.compose.consts import MARK, UNIMPLEMENTED

BOUNDARY_SIGN = 'stronger boundary'
SCOPES = ('genome', 'chromosome_cis')   # whole-map downsampling keeping trans; per-chromosome cis (measures/same_depth.yaml)


class Checks(Composer):
    """The checks that compose: a Composer for one tree that also says what is wrong with its registry and templates."""

    def shared_default_problems(self, measures):
        """A fragment group whose members declare different defaults of a runtime slot needs the family fragment's own
        default for it (the value a composition that names none of them takes)."""
        out = []
        for path in sorted((self.root / 'fragments').glob('*/fragment.yaml')):
            fam = path.parent.name
            for key, by_value in self.shared_choices(self.strict_members(fam, measures)).items():
                if self.group_default(fam, key) is None:
                    said = '; '.join(f"{', '.join(ms)}: {v}" for v, ms in by_value.items())
                    out.append(f'fragments/{fam}: its measures declare different {key} defaults ({said}); give the '
                               f'fragment parameter {key} a default, the group\'s value when the named measures do not choose')
        return out

    def named_problems(self, query, measures):
        """A template's `measures` list against the registry: every name registered, none marked not implemented."""
        problems = []
        for entry in query['measures']:
            m = measures.get(entry['measure'])
            if m is None:
                problems.append(f'{entry["measure"]} named in measures is not registered')
            elif m.get('status') == UNIMPLEMENTED:
                problems.append(f'{entry["measure"]} named in measures is registered as not implemented (missing: {"; ".join(m.get("missing") or [])})')
        return problems

    def boundary_sign_problems(self, measures):
        """The positive sign of a boundary-family measure always starts with BOUNDARY_SIGN (the family comes from the
        composer: the fragment group that computes the measure), so a signed number reads the same way on every boundary card."""
        out = []
        for name, m in measures.items():
            sign = m.get('sign')
            if m.get('kind') != 'measure' or not isinstance(sign, dict) or not sign.get('positive'):
                continue
            if self._family_of_measure(name, measures) == 'boundary' and not str(sign['positive']).startswith(BOUNDARY_SIGN):
                out.append(f'measures/{name}: the positive sign of a boundary-family measure always starts with "{BOUNDARY_SIGN}", got "{sign["positive"]}"')
        return out

    def depth_sensitive_problems(self, measures):
        """depth_sensitive, the one field of the comparison control (it also wires the same-depth reading: depth_reading),
        is {sensitive: true|false, basis: why, written for the card's reader, source: where that comes from, pairs?:
        replicates} (the plan's depth rule reads it: depth_rule.depth_plan). A descriptive measure (verdict: none) compares
        no conditions, so it is not declared sensitive (a true there is never read) unless it declares compares_depths:
        true, the comparison of its count at full and at equal depth (its summary then carries a depth_dependence); the same_depth qualifier and its old
        roles (primary / check) are not written in the registry: which branch a main number reads is the plan's."""
        problems = []
        for name, m in measures.items():
            if m.get('kind') != 'measure':
                continue
            if any(q == 'same_depth' or (isinstance(q, dict) and 'same_depth' in q) for q in m.get('qualifiers') or []):
                problems.append(f'measures/{name}: same_depth is not written in qualifiers (it follows depth_sensitive; the '
                                "main branch is the plan's choice, no primary / check role)")
            if m.get('reads_branch'):
                problems.append(f'measures/{name}: reads_branch is retired (equal depth by definition: equal_depth_definition)')
            d = m.get('depth_sensitive')
            if d is None:
                continue
            if not isinstance(d, dict) or not isinstance(d.get('sensitive'), bool) or not d.get('basis') or not d.get('source') \
                    or d.get('pairs') not in (None, 'replicates') or not isinstance(d.get('default_draws', True), bool) \
                    or not isinstance(d.get('compares_depths', True), bool):
                problems.append(f'measures/{name}: depth_sensitive is {{sensitive: true|false, basis: ..., source: ..., pairs?: replicates, default_draws?: bool}}, got {d!r}')
            elif d['sensitive'] and m.get('verdict') == 'none' and d.get('compares_depths') is not True:
                problems.append(f'measures/{name}: descriptive (verdict: none), so not declared depth-sensitive: it compares no '
                                'conditions and the depth rule never reads it (a measure with no verdict that compares its count '
                                'at full and at equal depth says so: depth_sensitive.compares_depths: true)')
        return problems

    def equal_depth_definition_problems(self, measures):
        """A measure computed at equal depth as part of its definition declares equal_depth_definition: {scope, seeds: how
        many draws its definition takes, reads?: the measure whose draw it reads, basis, source}; it is not also in the
        comparison rule (depth_sensitive); a fragment with a `defined` block draws as many seeds as its measures say."""
        problems = []
        for name, m in measures.items():
            d = m.get('equal_depth_definition')
            if d is None:
                continue
            if not isinstance(d, dict) or not isinstance(d.get('seeds'), int) or d['seeds'] < 1 or not d.get('basis') \
                    or not d.get('source') or d.get('scope') not in SCOPES or (d.get('reads') and d['reads'] not in measures):
                problems.append(f'measures/{name}: equal_depth_definition is {{scope: {"|".join(SCOPES)}, seeds: n >= 1, '
                                f'reads?: a measure, basis: ..., source: ...}}, got {d!r}')
                continue
            if m.get('depth_sensitive'):
                problems.append(f'measures/{name}: computed at equal depth by definition, so not in the comparison depth '
                                'rule too (drop depth_sensitive)')
            block = next((s for s in load(self.root / 'fragments' / m['fragment'] / 'fragment.yaml').get('steps') or []
                          if s.get('id') == 'defined'), None) if m.get('fragment') else None
            if block and len((block.get('for_values') or {}).get('seed') or []) != d['seeds']:
                problems.append(f"measures/{name}: equal_depth_definition says {d['seeds']} draw(s), the defined block of "
                                f"fragments/{m['fragment']} draws {block['for_values']}")
        return problems

    def stale_tail(self, path, measures, problems):
        text = path.read_text()
        head = text.split(MARK)[0]
        query = yaml.safe_load(head)
        named = self.named_problems(query, measures)
        if not named:
            named = [x for f, entries in self.families_of(query, measures).items()
                     for x in self.switch_problems(dict(query, measures=entries), measures, f)]
        if named:
            problems += [f'{path}: {p}' for p in named]
            return text
        auto = self.label_check_entries(query, measures) + self.batch_check_entries(query, measures)
        query = dict(query, measures=query['measures'] + auto)
        new = head.rstrip('\n') + '\n' + self.generated(query, measures, auto)
        for step in yaml.safe_load(new).get('steps', []):
            if step.get('operator') != self.verdict_by:
                continue
            key = step['params'].get('result_key')
            verdicts = [v for m in measures.values() for v in self._verdicts(m.get('verdict'))]
            match = [v for v in verdicts if v.get('result_key') == key]
            if not match:
                problems.append(f'{path}: verdict step {step["id"]} has result_key {key} with no registered verdict')
                continue
            for k in self.verdict_keys:
                expected = {**match[0], **self.comparison(query.get('comparison')).get('contrast', {})}.get(k)
                if step['params'].get(k) != expected:
                    problems.append(f'{path}: verdict step {step["id"]} has {k}={step["params"].get(k)}, the registry says {match[0].get(k)}')
        return new


# ---- the notes rule (plans templates on the synthetic dataset) ----

def operator_specs(root):
    """{operator name: (file name, spec)} of every operators/*.yaml (a file is {operators: {...}} or the mapping itself).
    An operator with `methods:` gives one entry per method, `<name> (method <m>)`, with the spec that method sees (the
    shared part and its own fields; library/load.py method_spec)."""
    out = {}
    for path in sorted((root / 'operators').glob('*.yaml')):
        doc = load(path) or {}
        for name, spec in (doc.get('operators') or doc).items():
            if not isinstance(spec.get('methods'), dict):
                out[name] = (path.name, spec)
                continue
            shared = {k: v for k, v in spec.items() if k != 'methods'}
            for method, own in spec['methods'].items():
                seen = dict(shared, **{k: v for k, v in own.items() if k != 'params'})
                seen['params'] = {**(shared.get('params') or {}), **(own.get('params') or {})}
                out[f'{name} (method {method})'] = (path.name, seen)
    return out


def _when_names(when):
    """The parameter names a `when` mentions: `$name` in a step's `when` (string, list, {not: ...}), bare names in a
    delivered item's comma list (`a, not b`)."""
    text = json.dumps(when)
    return set(re.findall(r'\$(\w+)', text)) or {w for w in re.findall(r'[A-Za-z_]\w*', ' '.join(str(when or '').split(',')))
                                                if w != 'not'}


def _verb_gates(steps, operators, root, inherited=frozenset()):
    """Parameter names in the `when` of every step (and of the blocks and includes around it) that runs one of the
    operators, through nested blocks and included fragments."""
    out = set()
    for step in steps or []:
        here = inherited | _when_names(step.get('when')) if step.get('when') else inherited
        if step.get('operator') in operators:
            out |= here
        if step.get('include'):
            path = root / 'fragments' / step['include'] / 'fragment.yaml'
            if path.exists():
                out |= _verb_gates((load(path) or {}).get('steps'), operators, root, here)
        if step.get('steps'):
            out |= _verb_gates(step['steps'], operators, root, here)
    return out


def named_in_text(root):
    """{phrase: {operator names}}: the words that name a verb (operator spec `named_in_text`) in a template's text."""
    named = {}
    for name, (_, spec) in operator_specs(root).items():
        for phrase in spec.get('named_in_text') or []:
            named.setdefault(phrase, set()).add(name.split(' (method ')[0])
    return named


def notes_verb_problems(root):
    """[notes-verbs] a delivered quantity's note that names a verb (an operator's `named_in_text` words, such as
    "cooltools dots" or "registered loop calls") is only true when the plan runs that verb. Every template with such a
    note is planned (plan only) on the synthetic dataset `toy`, with its defaults and with each switch that gates a
    step running the verb or the note's item, on and off; the plan's own text_warnings are the problems. A plan that
    does not complete is not a problem: it has no text to check (a default plan that fails prints a `note:`)."""
    named = named_in_text(root)
    if not named:
        return []
    candidates = {}
    for path in sorted((root / 'queries').glob('*/query.yaml')):
        query = load(path) or {}
        items = [i for i in query.get('delivers') or [] if any(p in str(i.get('note', '')) for p in named)]
        if items:
            candidates[path.parent.name] = (query, items)
    if not candidates:
        return []
    try:
        registry = _planning_registry(root)
        plan_root = _planning_root(root, registry)
    except Exception as error:   # hicagent or the synthetic dataset is missing
        return [f'[notes-verbs] cannot plan the templates {sorted(candidates)}: {type(error).__name__}: {error}']
    jobs = []
    for name, (query, items) in candidates.items():
        verbs = {op for phrase in named if any(phrase in str(i.get('note', '')) for i in items) for op in named[phrase]}
        names = _verb_gates(query.get('steps'), verbs, root) | {n for i in items for n in _when_names(i.get('when'))}
        switches = sorted(n for n in names if str((query.get('parameters') or {}).get(n, {}).get('basis', '')).startswith('Switch'))
        asked = sorted({i['measure'] for i in items if i.get('measure')})   # plan only what the noted quantities need
        jobs += [(plan_root, registry, name, query, {**given, 'measures': asked}, given)
                 for given in [{}] + [{n: v} for n in switches for v in ([], ['enabled'])]]
    # each plan reads the whole set again (about a second); several processes, each with its own workspace
    import multiprocessing
    with multiprocessing.get_context('fork').Pool(min(7, len(jobs))) as pool:
        results = pool.map(_plan_job, jobs, chunksize=1)
    if plan_root != root:
        import shutil
        shutil.rmtree(plan_root.parent, ignore_errors=True)
    problems, seen = [], set()
    for (_, _, name, _, _, given), out in zip(jobs, results):
        if out['status'] != 'completed':
            if not given:   # a switch turned off may leave nothing to plan; the default plan failing leaves the template unchecked
                first = out['errors'][0] if out['errors'] else {}
                print(f"note: notes-verbs: {name} not planned by default ({first.get('where')}: {first.get('what')}); not checked")
            continue
        for w in out['text_warnings']:
            if (name, w['quantity'], w['phrase']) not in seen:
                seen.add((name, w['quantity'], w['phrase']))
                problems.append(f"[notes-verbs] queries/{name}/query.yaml {given or 'by default'}: the note of "
                                f"{w['quantity']!r} names {w['phrase']!r} ({', '.join(w['verbs'])}), which the plan does not run")
    return problems


def _planning_registry(root):
    """The registry directory with dataset toy: the active registry's when it has one, else the synthetic one of
    tests/helpers/synthetic.py (four samples, two conditions), written to a temporary directory."""
    import importlib.util
    import tempfile
    from hicagent_config import Config, registry_file
    config = Config()
    try:
        if registry_file(config.registry, 'toy').exists():
            return str(config.registry)
    except ValueError:   # the registry is one file of another dataset
        pass
    helper = root.parent / 'tests' / 'helpers' / 'synthetic.py'
    if not helper.is_file():
        # Registered assets are staged away from the engine checkout. The
        # bundled planning fixtures stay with that checkout, not each revision.
        from ..api import ROOT
        helper = ROOT / 'tests' / 'helpers' / 'synthetic.py'
    spec = importlib.util.spec_from_file_location('synthetic_for_render', helper)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return str(module.synthetic_registry(Path(tempfile.mkdtemp(prefix='render-check-'))))


def _planning_root(root, registry):
    """The library the templates are planned in: root, or, when root does not register toy's assembly (the synthetic
    synth1 is in no shipped set), a temporary copy of root with that assembly added from the engine checkout's
    test-only set tests/asset-sets/synth, next to the synthetic registry it comes with. The copy is only planned in."""
    import shutil
    import tempfile
    from hicagent_config import registry_file
    from .sets import entities
    assembly = (load(registry_file(registry, 'toy')) or {}).get('assembly')
    if not assembly or assembly in entities(root / 'references', 'assemblies'):
        return root
    from ..api import ROOT
    fixture = ROOT / 'tests' / 'asset-sets' / 'synth' / 'references'
    if assembly not in entities(fixture, 'assemblies'):
        return root   # planning reports the missing assembly as before
    copy = Path(tempfile.mkdtemp(prefix='render-check-')) / 'library'
    shutil.copytree(root, copy, symlinks=True)
    shutil.copytree(fixture, copy / 'references', dirs_exist_ok=True)
    return copy


_PLANNERS = {}


def _plan_job(job):
    """(status, errors, text_warnings) of the plan-only run of one template with given parameters, on dataset toy.
    A condition the caller must name (e.g. treated) is filled with the dataset's two conditions."""
    import tempfile
    from ..compiler import compile_query
    from ..dataset import Dataset
    from .load import load as load_library
    from ..workspace.store import FileStore
    root, registry, name, query, params, _ = job
    key = (str(root), registry)
    if key not in _PLANNERS:
        work = Path(tempfile.mkdtemp(prefix='render-check-'))
        _PLANNERS[key] = (load_library(root), Dataset('toy', registry), FileStore(work / 'ws'))
    library, dataset, store = _PLANNERS[key]
    conditions = ['Treatment', 'Control']
    required = {k: conditions[i % 2] for i, k in enumerate(sorted(
        k for k, v in (query.get('parameters') or {}).items()
        if v.get('default') is None and 'default_from' not in v and 'condition' in str(v.get('type'))
        and 'given by the caller' in str(v.get('basis', ''))))}
    # A self-check compiles the candidate directly: opening a workspace here
    # would register it and re-enter the validation that called this check.
    out = compile_query(library, dataset, store, name, params={**required, **params},
                        base=root / 'queries' / name)
    return {'status': 'needs_input' if out['errors'] or out['needs'] else 'completed',
            'errors': out['errors'], 'text_warnings': out['text_warnings']}


def problems(root, write=False):
    """(problems, changed) of the library at `root`: [] and [] when its set declares no composition. `changed`: the templates
    (queries/*/query.yaml, relative to `root`) whose text is not what the registry and the vocabulary generate (their tail,
    their parameters' basis text). With `write`, each is rewritten in place with the generated text, which is what a measure's
    new `summary:` (or any other registry edit that moves a template's tail) needs."""
    from .load import load as load_library
    library = load_library(root)
    if not library.manifest.get('composition'):
        return [], []
    checks = Checks(library)
    measures = checks.registry()
    _, means = checks.vocabulary()
    found = (checks.shared_default_problems(measures) + checks.depth_sensitive_problems(measures) + checks.boundary_sign_problems(measures)
             + checks.equal_depth_definition_problems(measures))
    changed = []
    for path in sorted((checks.root / 'queries').glob('*/query.yaml')):
        if 'measures' not in (load(path) or {}):
            continue
        old = path.read_text()
        new = checks.stale_tail(path, measures, found)
        new = checks.render_parameters(path, new, means, found)
        yaml.safe_load(new)
        if new != old:
            changed.append(str(path.relative_to(checks.root)))
            if write:
                path.write_text(new)
    return found + notes_verb_problems(checks.root), changed


def main(argv):
    write = '--write' in argv
    root = Path([a for a in argv if a != '--write'][0]).resolve()
    found, changed = problems(root, write)
    for p in found:
        print('problem:', p)
    for c in changed:
        print('wrote the generated text:' if write else 'differs from the generated text:', c)
    return 1 if found or (changed and not write) else 0


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
