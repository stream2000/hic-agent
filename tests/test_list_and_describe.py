"""Finding an asset in three steps. `hic list` prints every query and measure grouped by the analysis keywords of the
set (keywords.yaml), an asset with two keywords in both groups, the method notes last; `hic list <keyword>` one group.
`hic describe a b ...` gives what tells candidates apart (question, not_for; a query's steps by measure name; a method
note's report) and nothing of the full page. `hic describe a --detail` prints the full pages, naming those past the
budget instead of cutting them."""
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


def test_list_puts_every_asset_under_each_of_its_keywords(assets):
    groups = catalog.list_text().split('## ')[1:]
    assert len(groups) == 3 and 'objects_not_independent' in groups[2]                  # the method notes last
    assert all(n in groups[0] for n in ('boundary_query', 'association', 'change_classes', 'retention'))
    assert 'association' in groups[1] and 'retention' not in groups[1]                  # its second keyword too
    one = catalog.list_text('objects')
    assert 'association' in one and 'retention' not in one
    with pytest.raises(KeyError, match='boundaries, objects'):                          # the keywords there are
        catalog.list_text('loops')


def test_brief_tells_candidates_apart_and_leaves_the_rest_to_the_full_page(assets):
    text = describe('retention', 'boundary_query', 'objects_not_independent')
    assert 'Which boundaries of one map are kept in another.' in text and 'How a kept boundary changed' in text
    assert 'retention, change_classes, compare' in text                     # a query's steps by measure name, once each
    assert 'report p_perm' in text
    for full_page_only in ('tolerance', 'decision', 'kept_equal_depth', 'Parameters', 'Call:', 'Family'):
        assert full_page_only not in text


def test_the_full_page_holds_the_parameters_and_readings_and_a_query_refuses_the_options_of_a_measure(assets):
    page = describe('boundary_query', detail=True)
    assert '1. retention of every sample' in page and 'only_A_minus_only_B' in page and 'n_dihmm' in page
    assert 'tolerance = 1' in describe('retention', detail=True)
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
    assert 'remaining 2 pages' in three
    assert three.endswith('hic describe --detail association boundary_query')
    assert 'remaining 1 page,' in describe('retention', 'association', detail=True)
    monkeypatch.setattr(describe_mod, 'PAGES_BUDGET', 10)                  # one page is printed whole however long
    assert describe('boundary_query', detail=True) == describe_mod._describe('boundary_query')


@pytest.mark.parametrize('field, invalid', [('sources', 'missing_source'), ('measure', 'missing_companion'),
                                             ('when', 'bad_condition'), ('inherit', 'bad_parameter')])
def test_companion_links_are_checked_after_all_measures_load(assets, field, invalid):
    source = invalid if field == 'sources' else 'retention'
    rule = {'measure': invalid if field == 'measure' else 'association', 'column': 'other',
            'answers': 'other', 'given_answers': 'given',
            'when': [{'tolerance': 1}, {invalid if field == 'when' else 'tolerance': 2}]}
    record = {'name': 'a_first', 'per': 'sample', 'inputs': {'track': 'a track'},
              'summary': {'table': 'summary', 'columns': ['n']},
              'readings': {'main': {'column': 'n', 'answers': 'a count'}},
              'beside_input': {'input': 'track', 'params': [], 'sources': {source: rule},
                               'inherit': [invalid if field == 'inherit' else 'tolerance']}}
    (assets / 'measures/a_first.yaml').write_text(yaml.safe_dump(record))
    with pytest.raises(catalog.AssetError) as error:
        catalog.measures()
    message = str(error.value)
    assert 'a_first.yaml' in message and 'beside_input.' in message and field in message and invalid in message


def test_the_cli_lists_and_describes_in_two_parts(assets, capsys):
    assert cli.main(['list', 'objects']) == 0
    assert capsys.readouterr().out.startswith('## Objects and features')
    assert cli.main(['describe', 'retention', 'association']) == 0
    out = capsys.readouterr().out
    assert 'retention [measure]' in out and 'association [measure]' in out and 'tolerance' not in out
    assert cli.main(['describe', 'retention', '--detail']) == 0
    assert 'tolerance = 1' in capsys.readouterr().out
    with pytest.raises(KeyError, match=r"retention"):                       # the close name
        catalog.get('retentoin')


def test_a_folder_without_measures_is_refused_by_name(tmp_path, monkeypatch, capsys):
    (tmp_path / 'sets' / 'light' / 'measures').mkdir(parents=True)        # a set one level further down
    monkeypatch.setenv('HICRUN_ASSETS', str(tmp_path))
    for f in CACHES:
        f.cache_clear()
    try:
        assert cli.main(['list']) == 2
    finally:
        for f in CACHES:
            f.cache_clear()
