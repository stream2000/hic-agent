"""Finding an asset in three steps. `hic list` prints every query and measure, one line each, grouped by the analysis
keywords of the set (keywords.yaml), queries first in a group, an asset with two keywords in both groups, the method
notes last; `hic list <keyword>` one group. `hic describe a b ...` gives what tells candidates apart (title,
question, not_for; a query's steps by measure name; a method note's report) and nothing of the full page.
`hic describe a --detail` prints each page without what the first part gives (what it answers and not), the rest in
the page's order, a query's steps in full."""
import pytest
import yaml

import hicrun
from hicrun import catalog, cli, config
from hicrun.describe import describe

KEYWORDS = {'boundaries': 'TADs and their boundaries', 'objects': 'Objects and features'}
ASSETS = {
    'measures': [
        {'name': 'retention', 'title': 'Boundary retention', 'says': 'boundary retention, long text', 'recipe': 'r.py',
         'keywords': ['boundaries'], 'question': 'Which boundaries of one map are kept in another.',
         'not_for': 'How a kept boundary changed: change_classes.',
         'parameters': {'tolerance': {'default': 1, 'decision': 'how far a kept boundary may move', 'source': 's'}},
         'readings': {'main': {'column': 'kept', 'answers': 'boundaries kept'},
                      'beside': [{'column': 'kept_equal_depth', 'answers': 'at equal depth', 'differs_by': 'depth'}]}},
        {'name': 'change_classes', 'title': 'Change classes', 'says': 'how each one moves', 'recipe': 'c.py',
         'keywords': ['boundaries'], 'question': 'How each boundary changes.', 'not_for': 'Counts: retention.'},
        {'name': 'association', 'title': 'Correlation of two per-object quantities', 'says': 'correlation',
         'recipe': 'a.py', 'keywords': ['objects', 'boundaries'], 'question': 'Does one quantity go with another.',
         'not_for': 'Class contrasts.'},
    ],
    'queries': [
        {'name': 'boundary_query', 'title': 'Boundaries compared', 'says': 'boundary comparison', 'code': 'q.py',
         'keywords': ['boundaries'], 'question': 'Shared and specific boundaries end to end.', 'not_for': 'Gene links.',
         'steps': ['retention of every sample', {'change_classes of each condition': 'pooled maps'},
                   'compare (condition vs reference) on retention'],
         'readings_by_section': {'sharing': {'main': {'step': 'consensus', 'column': 'only_A_minus_only_B',
                                                      'answers': 'which condition has more specific boundaries'},
                                             'beside': [{'step': 'consensus', 'column': 'n_dihmm',
                                                         'answers': 'the same on DI-HMM', 'differs_by': 'caller'}]}}},
    ],
    'methods': [
        {'name': 'objects_not_independent', 'title': 'Genomic objects are not independent', 'says': 'neighbours',
         'report': 'report p_perm when p and p_perm disagree.'},
    ],
}
CACHES = (config.config, catalog.measures, catalog.queries, catalog.methods, catalog.keywords)


@pytest.fixture
def assets(tmp_path, monkeypatch):
    for kind in ('measures', 'queries', 'recipes', 'methods'):
        (tmp_path / kind).mkdir()
    for kind, records in ASSETS.items():
        for r in records:
            (tmp_path / kind / f'{r["name"]}.yaml').write_text(yaml.safe_dump(r))
    (tmp_path / 'keywords.yaml').write_text(yaml.safe_dump(KEYWORDS, sort_keys=False))   # the file's order is the list's
    monkeypatch.setenv('HICRUN_ASSETS', str(tmp_path))
    for f in CACHES:
        f.cache_clear()
    yield tmp_path
    for f in CACHES:
        f.cache_clear()


def test_list_groups_every_asset_by_keyword_queries_first_and_notes_last(assets):
    text = catalog.list_text()
    groups = text.split('## ')[1:]
    assert [g.splitlines()[0] for g in groups] == ['TADs and their boundaries  [boundaries]',
                                                   'Objects and features  [objects]',
                                                   'Method notes (a decision that applies across measures)  [methods]']
    assert groups[0].splitlines()[1:] == ['boundary_query (query): Boundaries compared',
                                          'association: Correlation of two per-object quantities',
                                          'change_classes: Change classes', 'retention: Boundary retention', '']
    assert 'association: Correlation of two per-object quantities' in groups[1]        # its second keyword
    assert groups[2].splitlines()[1] == 'objects_not_independent (method note): Genomic objects are not independent'
    assert catalog.list_text('objects').startswith('## Objects and features  [objects]\nassociation:')
    assert '[boundaries]' not in catalog.list_text('methods')
    with pytest.raises(KeyError, match='keywords: boundaries, objects, methods'):
        catalog.list_text('loops')


def test_brief_tells_candidates_apart_and_leaves_the_rest_to_the_full_page(assets):
    text = describe('retention', 'boundary_query', 'objects_not_independent')
    assert text.split('\n\n')[0].splitlines() == [
        'retention [measure]: Boundary retention',
        '  Answers: Which boundaries of one map are kept in another.',
        '  Not for: How a kept boundary changed: change_classes.']
    assert '  Steps: retention, change_classes, compare' in text           # by measure name, in order, once each
    assert 'objects_not_independent [method note]: Genomic objects are not independent\n  Report: report p_perm' in text
    for full_page_only in ('tolerance', 'decision', 'kept_equal_depth', 'Parameters', 'Call:', 'Family'):
        assert full_page_only not in text


def test_the_page_leaves_the_brief_to_the_brief_and_prints_a_query_s_readings_by_section(assets):
    page = describe('boundary_query', detail=True)
    assert page.splitlines()[0] == 'Boundaries compared  [query boundary_query]'
    assert ' '.join(page.split('\n\n')[0].splitlines()[1:]) == (
        'For writing the call of this asset. Choosing among assets is done on hic describe boundary_query: '
        'what it answers and what not, and the measures it runs.')
    assert 'boundary comparison' in page                                   # what it does (says) stays
    for in_brief in ('Answers:', 'Not for:', 'Gene links'):
        assert in_brief not in page
    assert 'Steps (each a measure' in page and '1. retention of every sample' in page   # the steps in full stay here
    assert 'Family' not in page and 'hic catalog' not in page
    measure = describe('retention', detail=True)
    assert 'hic describe retention: what it answers and what not.' in ' '.join(measure.split())
    assert 'Which boundaries of one map are kept' not in measure and 'tolerance = 1' in measure
    flat = ' '.join(page.split())
    assert ('sharing: main reading only_A_minus_only_B (step consensus): which condition has more specific '
            'boundaries') in flat
    assert 'beside it n_dihmm (step consensus): the same on DI-HMM (differs by caller)' in flat
    # a query's call says it takes only its own parameters (passed label= twice); a measure's call does not
    assert 'label=, units=, depth_draws= and cores_per_job= are options of hic.measure, and a query refuses' in flat
    assert 'a query refuses' not in ' '.join(measure.split())
    with pytest.raises(hicrun.MeasureError, match="unknown parameter.*label"):
        hicrun.query('boundary_query', object(), label='x')
    two = describe('retention', 'association', detail=True)
    assert two.index('[measure retention]') < two.index('[measure association]')


def test_detail_pages_past_the_budget_are_named_not_cut(assets, monkeypatch):
    import sys
    describe_mod = sys.modules['hicrun.describe']
    one = describe('retention', detail=True)
    monkeypatch.setattr(describe_mod, 'PAGES_BUDGET', len(one) + 10)
    three = describe('retention', 'association', 'boundary_query', detail=True)
    assert three.startswith(one)                                           # the first page whole, as alone
    assert '[measure association]' not in three and '[query boundary_query]' not in three
    tail = three.split('Not printed here')[1].splitlines()
    assert tail[1].startswith('  hic describe association --detail   (') and 'tokens)' in tail[1]
    assert tail[2].startswith('  hic describe boundary_query --detail   (')
    monkeypatch.setattr(describe_mod, 'PAGES_BUDGET', 10)                  # one page is printed whole however long
    assert describe('boundary_query', detail=True) == describe_mod._describe('boundary_query')


def test_the_cli_lists_and_describes_in_two_parts(assets, capsys):
    assert cli.main(['list', 'objects']) == 0
    assert capsys.readouterr().out.startswith('## Objects and features')
    assert cli.main(['describe', 'retention', 'association']) == 0
    out = capsys.readouterr().out
    assert 'retention [measure]' in out and 'association [measure]' in out and 'tolerance' not in out
    assert cli.main(['describe', 'retention', '--detail']) == 0
    out = capsys.readouterr().out
    assert out.startswith('Boundary retention  [measure retention]') and 'tolerance = 1' in out
    with pytest.raises(KeyError, match=r"close: retention\); hic list names them all"):
        catalog.get('retentoin')


def test_a_folder_without_measures_is_refused_by_name(tmp_path, monkeypatch, capsys):
    (tmp_path / 'sets' / 'light' / 'measures').mkdir(parents=True)        # a set one level further down
    monkeypatch.setenv('HICRUN_ASSETS', str(tmp_path))
    for f in CACHES:
        f.cache_clear()
    try:
        assert cli.main(['list']) == 2
        assert f'no asset set at {tmp_path}: it has no measures/ folder' in capsys.readouterr().err
    finally:
        for f in CACHES:
            f.cache_clear()
