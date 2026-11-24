"""The shipped `summary:` declarations (stage 3, S3-6): every measure the composer gives a `pair_contrast` step declares one, and
each row spec keeps to one kind of row (P1): a table a measure delivers under several `where` (an `analysis` or a `metric` each)
is never read whole, and a pair-contrast measure does not declare a row that no table delivers."""
import glob
import os

import pytest
import yaml

from hicagent.measure_schema import summary_problems
from tests.helpers.library_tree import REPO

MEASURES = {os.path.basename(f)[:-5]: yaml.safe_load(open(f)) for f in sorted(glob.glob(str(REPO / 'sets/core/measures/*.yaml')))}
PAIR_CONTRAST = sorted(n for n, m in MEASURES.items() if isinstance(m.get('verdict'), dict) and m['verdict'].get('by') == 'pair_contrast')


def test_every_pair_contrast_measure_declares_a_valid_summary():
    assert len(PAIR_CONTRAST) == 27
    assert [n for n in PAIR_CONTRAST if not MEASURES[n].get('summary')] == []
    assert {n: p for n in PAIR_CONTRAST if (p := summary_problems(n, MEASURES[n]))} == {}


@pytest.mark.parametrize('name', PAIR_CONTRAST)
def test_P1_a_row_spec_on_a_table_delivered_under_several_wheres_selects_one_kind_of_row(name):
    """The table is delivered under more than one `where` (analysis, metric): the row spec must name one of those columns in its
    own `where`, or it would average rows of different kinds. (`sample` alone separates levels from condition deltas, not kinds.)"""
    m = MEASURES[name]
    wheres = {}
    for d in m.get('delivers') or []:
        wheres.setdefault(d['table'], []).append(d.get('where') or {})
    summary = m['summary']
    for i, row in enumerate([*summary['rows'], *([summary['positions']] if summary.get('positions') else [])]):
        deliveries = wheres.get(row['table']) or []
        if len(deliveries) < 2:
            continue
        kinds = set().union(*deliveries) - {'sample'}
        assert set(row.get('where') or {}) & kinds, f"{name} rows[{i}] reads {row['table']} without naming one of {sorted(kinds)}"


@pytest.mark.parametrize('name', PAIR_CONTRAST)
def test_a_reading_the_summary_tags_is_one_the_measure_declares_and_its_card_fallback_finds_it(name):
    m = MEASURES[name]
    tags = [r['reading'] for r in m['summary']['rows'] if r.get('reading')]
    # a reading carries the rows of its primary: several row specs, each quantity of a table once (lane A, 11-24)
    kinds = [(r['reading'], r['table'], repr(r.get('where')), r.get('value') or r.get('count')) for r in m['summary']['rows'] if r.get('reading')]
    assert len(kinds) == len(set(kinds))
    for tag in set(tags):
        axis, option = tag.split(':')
        assert any(o['name'] == option for o in m['readings'][axis]['options'])


def test_boundary_retention_declares_the_null_of_its_pairs_in_summary_nulls():
    """S3-8, REPORT-S3-8 section 5: the measures of this set that carry an association null read it through `summary.nulls`."""
    nulls = MEASURES['boundary_retention']['summary']['nulls']
    assert nulls == [{'table': 'association_null/boundary_retention.tsv', 'condition': 'sample', 'reference': 'against_sample',
                      'label': nulls[0]['label']}]


# The tables a measure delivers from a step beside its own fragments (the summary of the loop counts reads the loop calls' table, that of
# the insulation change the pooled insulation of the control boundaries): no output of the measure's fragments holds them, so the
# composer does not wire them; the plan reads them when it keeps the output for the table (planner/prune.read_tables, tests/core/engine/
# test_summary_tables.py).
PLAN_TIME = {'boundary_insulation_change': {'compare_positions/summary.tsv'}, 'loop_count_per_sample': {'loop_pair_retention/summary.tsv'}}


@pytest.fixture(scope='module')
def composer():
    from hicagent.planner.compose import Composer
    from tests.helpers.library import shipped
    library = shipped()
    return library, Composer(library)


TEMPLATE_OF = {'boundary_insulation_change': 'structure-change-recovery', 'loop_count_per_sample': 'time-course-endpoints'}


@pytest.fixture(scope='module')
def template_ws(tmp_path_factory):
    import shutil
    from pathlib import Path
    from tests.helpers.engine import toy_workspace
    tmp = tmp_path_factory.mktemp('template_tables')
    repo = Path(shutil.copytree(REPO, tmp / 'assets', ignore=shutil.ignore_patterns('deferred', '__pycache__', '.git')))
    return toy_workspace(tmp, assets_dir=repo)


@pytest.mark.parametrize('name', PAIR_CONTRAST)
def test_every_table_a_summary_reads_is_an_input_of_its_step(name, composer, request):
    """The summary step reads the objects its `tables` input lists, so a table its row specs (or its positions) name must be written
    by one of them: the step the object comes from writes it (the engine's own rule, compiler.writes). A table in a folder no operator
    owns (saddle_own_e1/, juicer_apa/: the folder is named by the step's key or method) is read from the measure's served outputs, and
    the step must have some."""
    from hicagent.compiler import writes
    library, c = composer
    m = c.registry()[name]
    q = c.compose({'measures': [name], 'name': 'x', 'question': 'x'})['query']
    step = next(s for s in q['steps'] if s.get('id') == f'{name}_summary')
    refs = [t['from'] if isinstance(t, dict) else t for t in step['in']['tables']]
    made = [p for p in (c.producer(q['steps'], r) for r in refs) if p]
    assert refs and made
    summary = m['summary']
    declared = {row['table'] for row in summary['rows']} | ({summary['positions']['table']} if summary.get('positions') else set())
    for table in sorted(declared - PLAN_TIME.get(name, set())):
        folder, _, file = table.partition('/')
        owned = folder in library.operators or any(o.spec.get('delivery_folder') == folder for o in library.operators.values())
        if owned:
            assert any(writes(library, p[0], (folder, file)) for p in made), f'{name}: no input of its summary step writes {table}'
    # the template path (nothing asked, nothing pruned): the two plan-time tables are inputs of the step there too
    if name in PLAN_TIME:
        from hicagent.compiler import input_refs
        ws = request.getfixturevalue('template_ws')
        plan = ws.run(TEMPLATE_OF[name], params={'chroms': ['chrA'], 'measures': []}, plan_only=True)
        steps = {s['id']: s for s in ws.store.read_receipt(plan['run_id'])['expanded']}
        read = [steps[r.rpartition('.')[0]] for item in steps[f'{name}_summary']['in']['tables'] for r in input_refs(item)
                if r.rpartition('.')[0] in steps]
        for table in sorted(PLAN_TIME[name]):
            folder, _, file = table.partition('/')
            assert any(writes(library, p, (folder, file)) for p in read), f'{name}: no input of its summary step in the template writes {table}'
