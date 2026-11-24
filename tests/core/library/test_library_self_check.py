"""C-WS-2 library self-check on the shipped assets/ (and on planted copies of them): `render.py --check` (the set's build-time tool) and
`python -m hicagent.library.check` (the engine's checks of what composes and compiles) are silent on the shipped set,
each of their rules stops a planted breakage in one run (a note that names a step the plan does not run, an operator that lists a source file that is not there, a generated part that differs from what render produces), the set is self-contained and its registry is consistent (imports only
the asset API, delivered items name registered measures, every signed measure says which way its numbers point, no retired name), and two
copies of the set load side by side while rewording a description keeps every version."""
import ast
import importlib.util
import shutil
import subprocess
import sys

import pytest
import yaml

from hicagent.library import load
from tests.helpers.library import ROOT, SET, reached_helper, shipped

RENDER = SET / 'tools' / 'render.py'


def check(cwd, render):
    """(exit code, output) of the build tool's `--check` and of the engine's library check on the tree the tool is in."""
    done = subprocess.run([sys.executable, str(render), '--check'], capture_output=True, text=True, cwd=cwd)
    engine = engine_check(render.parent.parent, cwd)
    return max(done.returncode, engine.returncode), done.stdout + done.stderr + engine.stdout + engine.stderr


def engine_check(tree, cwd):
    return subprocess.run([sys.executable, '-m', 'hicagent.library.check', str(tree)], capture_output=True, text=True, cwd=cwd)


def test_render_check_and_the_engine_check_are_silent_and_succeed_on_the_shipped_assets():
    done = subprocess.run([sys.executable, str(RENDER), '--check'], capture_output=True, text=True, cwd=ROOT)
    # Diagnostics (including notes that do not fail the check) use stdout. Third-party cache diagnostics on stderr are
    # machine-dependent.
    assert done.returncode == 0 and done.stdout.strip() == '', done.stdout + done.stderr
    engine = engine_check(SET, ROOT)
    assert engine.returncode == 0 and engine.stdout.strip() == '', engine.stdout + engine.stderr


def plant(root, notes=False, sources=False, generated=False, reference=False):
    """A copy of the shipped set (two queries kept) with the chosen breakages planted; returns its render.py."""
    shutil.copytree(SET, root / 'assets', ignore=shutil.ignore_patterns('__pycache__'))
    (root / 'tests').symlink_to(ROOT / 'tests')                 # the planning registry is built from tests/helpers/synthetic.py
    assets = root / 'assets'
    for name in ('time-course-endpoints', 'compartment-stratified-domains', 'boundary-multifactor-enrichment', 'boundary-replicate-vote-enrichment', 'reference-drf-segments'):
        shutil.rmtree(assets / 'queries' / name)
    if notes:        # an unguarded note (no `when`) that names a verb no default plan runs: the boundary count read off
        # "registered boundary calls" (registered_boundary_set) while the plans call boundaries themselves; the measure and the
        # generated parts of both kept templates say it alike, so only the notes rule can see it
        for path in (assets / 'measures/boundary_count_change.yaml', assets / 'queries/structure-change-recovery/query.yaml',
                     assets / 'queries/treatment-factor-comparison/query.yaml'):
            text = path.read_text()
            assert "give each sample's selected boundary count" in text, path
            path.write_text(text.replace("give each sample's selected boundary count",
                                         "give each sample's number of registered boundary calls"))
    if sources:      # an operator that lists a source file that is not there
        path = assets / 'operators/pair_contrast.yaml'
        text = path.read_text()
        assert '    impl: pair_contrast.py\n' in text
        path.write_text(text.replace('    impl: pair_contrast.py\n', '    impl: pair_contrast.py\n    sources: [no_such_module.py]\n', 1))
    if generated:    # a generated part edited by hand
        path = assets / 'queries/treatment-factor-comparison/query.yaml'
        text = path.read_text()
        assert 'title: Loop strength at fixed positions,' in text
        path.write_text(text.replace('title: Loop strength at fixed positions,', 'title: Loop strength at FIXED positions,', 1))
    if reference:
        path = assets / 'operators/compartment_reference_classes.yaml'
        text = path.read_text()
        start = text.index('      script: ')
        end = text.index('\n', start)
        path.write_text(text[:start] + '      script: Written in this library' + text[end:])
    return assets / 'tools' / 'render.py'


def test_each_rule_of_render_check_stops_its_planted_breakage(tmp_path):
    """One copy with three breakages planted in different files, one run of each checker (as the author runs them): exit 1, and
    each rule names its own breakage once (by rule id and file, not by wording). The build tool stops the operator ones, the
    engine's check the notes and the generated part."""
    code, output = check(tmp_path, plant(tmp_path, notes=True, generated=True, reference=True))
    problems = [x for x in output.splitlines() if x.startswith('problem: ')]
    notes = [x for x in problems if '[notes-verbs]' in x]
    references = [x for x in problems if '[operator-reference]' in x]
    differs = [x for x in output.splitlines() if 'differs from the generated text' in x]
    assert code == 1 and len(problems) == len(notes) + len(references), output
    assert notes and all('registered boundary calls' in x and 'registered_boundary_set' in x for x in notes), output
    assert any('structure-change-recovery' in x for x in notes), notes
    assert len(references) == 1 and 'compartment_reference_classes' in references[0]
    assert [x for x in differs if 'treatment-factor-comparison' in x] == differs and len(differs) == 1


def test_render_check_stops_a_listed_source_file_that_is_gone(tmp_path):
    """The set's build tool names an operator whose `sources:` lists a file that is not there (the engine's own check does not
    run: the library would not load)."""
    done = subprocess.run([sys.executable, str(plant(tmp_path, sources=True)), '--check'], capture_output=True, text=True, cwd=tmp_path)
    problems = [x for x in done.stdout.splitlines() if x.startswith('problem: ')]
    assert done.returncode == 1 and len(problems) == 1, done.stdout + done.stderr
    assert '[operator-sources]' in problems[0] and 'pair_contrast' in problems[0] and "'no_such_module.py'" in problems[0]


def imports_of(path):
    for node in ast.walk(ast.parse(path.read_text(), filename=str(path))):
        if isinstance(node, ast.Import):
            yield from ((a.name, 0) for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            yield node.module or '', node.level


def test_the_notes_rule_plans_with_toys_assembly_when_the_library_has_none(tmp_path):
    """A lab workspace's registry has no dataset toy, so the notes rule plans on the engine checkout's synthetic toy,
    whose assembly synth1 is in the test-only set, not a shipped one. It plans in a copy with synth1 added; the tree
    checked is left as it is."""
    from tests.helpers.synthetic import synthetic_registry
    tree = tmp_path / 'assets'
    shutil.copytree(SET, tree, symlinks=True, ignore=shutil.ignore_patterns('__pycache__'))
    (tree / 'references/assemblies/synth1.yaml').unlink()
    shutil.rmtree(tree / 'references/synth1')
    from hicagent.library import check as library_check
    registry = str(synthetic_registry(tmp_path))
    planned = library_check._planning_root(tree, registry)
    assert planned != tree and 'synth1' in load(planned).references
    assert not (tree / 'references/assemblies/synth1.yaml').exists()
    assert library_check._planning_root(SET, registry) == SET      # a library with synth1 is planned in itself


def test_the_set_is_self_contained_and_its_registry_is_consistent():
    bad = [f'{path.relative_to(ROOT)}: {module}' for path in [*(SET / 'operators').glob('*.py'), *(SET / 'checks').glob('*/check.py')]
           for module, level in imports_of(path) if level == 0 and (module.split('.')[0] == 'assets' or (module.split('.')[0] == 'hicagent' and module != 'hicagent.asset_api'))]
    assert not bad, bad                                                          # the set imports only the asset API and itself
    manifest = yaml.safe_load((SET / 'assetset.yaml').read_text())               # the library's composed manifest
    assert {'name', 'version', 'environment'} <= manifest.keys() and (SET / manifest['environment']).is_file()
    lib = shipped()
    spec = importlib.util.spec_from_file_location('render_under_test', RENDER)
    render = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(render)
    registered = render.registry()
    measures = registered
    paths = sorted((SET / 'queries').glob('*/query.yaml'))
    assert len(paths) == 7 and {p.parent.name for p in paths} <= set(lib.queries)
    for path in paths:          # every delivered item names a registered measure, and no template names one that is not implemented
        query = yaml.safe_load(path.read_text())
        named = {m['measure'] for m in query['measures']}
        assert named <= set(measures) and not [m for m in named if measures[m].get('status')], path.parent.name
        assert query['delivers'] and all(item['measure'] in measures for item in query['delivers']), path.parent.name
        head = yaml.safe_load(path.read_text().split('# ---- generated below')[0])
        for key in ('title', 'question', 'questions', 'asked', 'use_when', 'avoid_when'):      # an unquoted "x: y" sentence reads as a mapping and breaks every find
            values = head.get(key) or []
            assert all(isinstance(v, str) for v in (values if isinstance(values, list) else [values])), (path.parent.name, key)
    assert render.sign_problems(registered) == []                                # every signed measure says which way its numbers point
    signed = next(n for n, m in registered.items() if isinstance(m.get('sign'), dict) and m['sign'].get('of'))
    broken = {n: dict(m) for n, m in registered.items()}
    broken[signed]['sign'] = {'positive': 'more in b', 'of': ['no_such_column']}
    first = next(n for n in registered if n != signed)
    del broken[first]['sign']
    problems = render.sign_problems(broken)
    assert any(f'measures/{signed}:' in p for p in problems) and any(f'measures/{first}:' in p for p in problems)
    retired = render.deprecated_names()                                          # no file uses a name the glossary retired
    assert retired and render.deprecated_problems() == []


def copy_of(source, target):
    shutil.copytree(source, target, ignore=shutil.ignore_patterns('__pycache__'))
    return target


def reworded(target, operators, check_name, change_default=False):
    """Rewrite every description of the given operator files and of one check (what it does, the reference, the words that name it in a
    template's text, each parameter's basis, each setting's prose; a check's title, requirement, hint and unit)."""
    for name in operators:
        path = target / 'operators' / name
        doc = yaml.safe_load(path.read_text())
        for spec in doc['operators'].values():
            spec['does'] = 'Reworded: ' + spec['does']
            if spec.get('named_in_text'):
                spec['named_in_text'] = list(spec['named_in_text']) + ['reworded phrase']
            if isinstance(spec.get('reference'), dict):
                spec['reference'] = {k: f'reworded {k}' for k in spec['reference']}
            for p in (spec.get('params') or {}).values():
                p['basis'] = 'reworded basis'
            for s in (spec.get('settings') or {}).values():
                s.update(value='reworded value', default='reworded default', basis='reworded basis')
            if change_default:
                for p in (spec.get('params') or {}).values():
                    if isinstance(p.get('default'), int) and not isinstance(p['default'], bool):
                        p['default'] += 1
                        break
        path.write_text(yaml.safe_dump(doc, allow_unicode=True, sort_keys=False))
    path = target / 'checks' / check_name / 'check.yaml'
    manifest = yaml.safe_load(path.read_text())
    manifest.update(title='Reworded title', requires='Reworded requirement', hint='Reworded hint {flank}', unit='reworded unit')
    path.write_text(yaml.safe_dump(manifest, allow_unicode=True, sort_keys=False))


def test_two_copies_load_side_by_side_each_seeing_its_own_helpers(tmp_path):
    first, second = copy_of(SET, tmp_path / 'one'), copy_of(SET, tmp_path / 'two')
    common = second / 'operators/_common.py'            # the second copy's shared helper differs: each set's operators must see their own
    common.write_text(common.read_text() + '\nSET_MARK = "two"\n')
    helper, edit = reached_helper(first / 'operators', 'call_boundaries.py')      # and one helper that call_boundaries uses
    (second / 'operators' / helper).write_text(edit((second / 'operators' / helper).read_text()))
    a, b = load(first), load(second)
    assert a.package != b.package and a.name == b.name
    helpers_a = __import__(a.package + '.operators._common', fromlist=['x'])
    helpers_b = __import__(b.package + '.operators._common', fromlist=['x'])
    assert not hasattr(helpers_a, 'SET_MARK') and helpers_b.SET_MARK == 'two'
    assert a.operators['call_boundaries'].version != b.operators['call_boundaries'].version
    assert a.operators['call_boundaries'].run.__globals__['__package__'] == a.package + '.operators'
    assert b.operators['call_boundaries'].run.__globals__['__package__'] == b.package + '.operators'


def test_rewording_a_description_keeps_every_version_but_a_changed_default_moves_the_version_of_its_operator(tmp_path):
    files = ['plots.yaml', 'match_loops.yaml', 'compare_to_reference.yaml']
    base = shipped()
    one, two = copy_of(SET, tmp_path / 'reworded'), copy_of(SET, tmp_path / 'default')
    reworded(one, files, 'reference_consistent')
    reworded(two, files, 'reference_consistent', change_default=True)
    a, b = load(one), load(two)
    assert a.operators['plot_decay_slope_curve'].spec['does'].startswith('Reworded')
    assert {n: o.version for n, o in base.operators.items()} == {n: o.version for n, o in a.operators.items()}
    assert {n: c.version for n, c in base.checks.items()} == {n: c.version for n, c in a.checks.items()}
    assert base.query_version('time-course-endpoints') == a.query_version('time-course-endpoints')
    in_files = {k for f in files for k in yaml.safe_load((SET / 'operators' / f).read_text())['operators']}
    moved = [n for n in base.operators if base.operators[n].version != b.operators[n].version]
    assert 'match_loops' in moved and set(moved) <= in_files
