"""Analysis families (families.yaml of the asset set): the standard sub-questions of one kind of analysis, and the query
or measures answering each. `hic find` keeps its ranking, prints a placed asset by its `question` (printed as answers:) and `not_for` lines
uncut, and appends the sub-question table of every family a shown row belongs to, so an asset that answers another part
of the same analysis is listed even when no word of the text matches it. `hic catalog` prints every family. Assets not
placed keep the old line (the first 300 characters of `says`)."""
import pytest
import yaml

from hicrun import catalog, cli, config

FAMILIES = {'boundaries': {'title': 'TADs and their boundaries', 'guide': 'Plan from the sub-questions.',
                           'source': 'Zufferey et al. 2018',
                           'aspects': {'sharing': 'Which boundaries are shared?', 'change_type': 'How does each change?',
                                       'gene_link': 'Are changes near genes?'}}}
LONG = 'Runs a package on raw contacts. ' * 20
ASSETS = {
    'measures': [
        {'name': 'retention', 'title': 'Boundary retention', 'says': 'boundary retention shared boundaries ' + LONG,
         'recipe': 'r.py', 'family': 'boundaries', 'aspect': 'sharing',
         'question': 'Which boundaries of one map are kept in another (kept or not).',
         'not_for': 'How a kept boundary changed: change_classes.'},
        {'name': 'change_classes', 'title': 'Change classes', 'says': LONG + 'It says how each one moves.',
         'recipe': 'c.py', 'family': 'boundaries', 'aspect': 'change_type',
         'question': 'How each boundary changes: shifted, merged, split, strength changed.',
         'not_for': 'Counts of shared boundaries: retention.'},
        {'name': 'association', 'title': 'Correlation of two per-object quantities', 'says': 'correlation genes',
         'recipe': 'a.py', 'family': 'objects', 'aspect': 'correlation', 'also_in': 'boundaries/gene_link',
         'question': 'Is one per-object quantity related to another across objects.', 'not_for': 'Class contrasts.'},
        {'name': 'unplaced', 'title': 'Something else', 'says': 'boundary retention ' + LONG, 'recipe': 'u.py'},
    ],
    'queries': [
        {'name': 'boundary_query', 'title': 'Boundaries compared', 'says': 'boundary comparison', 'code': 'q.py',
         'family': 'boundaries', 'aspect': ['sharing', 'change_type'],
         'question': 'Shared and specific boundaries and how they change, end to end.', 'not_for': 'Gene links.'},
    ],
}
CACHES = (config.config, catalog.measures, catalog.queries, catalog.methods, catalog.families)


@pytest.fixture
def assets(tmp_path, monkeypatch):
    for kind in ('measures', 'queries', 'recipes', 'methods'):
        (tmp_path / kind).mkdir()
    for kind, records in ASSETS.items():
        for r in records:
            (tmp_path / kind / f'{r["name"]}.yaml').write_text(yaml.safe_dump(r))
    (tmp_path / 'families.yaml').write_text(yaml.safe_dump(FAMILIES, sort_keys=False))   # the file's order is the plan's order
    monkeypatch.setenv('HICRUN_ASSETS', str(tmp_path))
    for f in CACHES:
        f.cache_clear()
    yield tmp_path
    for f in CACHES:
        f.cache_clear()


def test_find_keeps_the_ranking_and_prints_placed_assets_by_their_answers(assets):
    rows = catalog.find('boundary retention shared')
    assert [r['name'] for r in rows][:2] == ['retention', 'unplaced']
    page = catalog.find_text('boundary retention shared')
    assert 'answers: Which boundaries of one map are kept in another (kept or not).' in page
    assert 'not for: How a kept boundary changed: change_classes.' in page
    assert 'Runs a package on raw contacts.' in page                 # the unplaced asset keeps its says line


def test_find_appends_the_family_table_so_a_complement_with_no_word_match_appears(assets):
    assert 'change_classes' not in [r['name'] for r in catalog.find('boundary retention shared')]
    page = catalog.find_text('boundary retention shared')
    block = page[page.index('== TADs and their boundaries'):]
    assert '2. change_type: How does each change? [run by boundary_query]' in block
    assert '- change_classes: How each boundary changes: shifted, merged, split, strength changed.' in block
    assert '- retention (above)' in block                             # shown rows are not repeated
    assert 'Verified query boundary_query runs sub-questions sharing, change_type (above)' in block
    assert '1. sharing: Which boundaries are shared? [run by boundary_query]' in block
    assert '- association: Is one per-object quantity' in block       # also_in places it under gene_link
    assert block.index('1. sharing') < block.index('- retention') < block.index('2. change_type')


OBJECTS = {'title': 'Objects and features', 'guide': 'Tie objects to features.', 'source': 'Gel et al. 2016',
           'aspects': {'correlation': 'Do two per-object quantities go together?', 'by_class': 'Do classes differ?'}}


def _with_objects(assets, query_also_in=None):
    (assets / 'families.yaml').write_text(yaml.safe_dump({**FAMILIES, 'objects': OBJECTS}, sort_keys=False))
    if query_also_in:
        q = yaml.safe_load((assets / 'queries' / 'boundary_query.yaml').read_text())
        (assets / 'queries' / 'boundary_query.yaml').write_text(yaml.safe_dump({**q, 'also_in': query_also_in}))
    for f in CACHES:
        f.cache_clear()


def test_a_further_family_on_a_find_page_is_its_title_and_names(assets):
    _with_objects(assets)
    page = catalog.find_text('boundary retention shared correlation genes')
    assert page.index('== TADs and their boundaries') < page.index('== Objects and features')
    other = page[page.index('== Objects and features'):]
    assert other.splitlines()[1:3] == ['1. correlation: association', '2. by_class: (no asset yet)']
    assert 'Tie objects to features.' not in other and 'Breakdown from' not in other


def test_a_query_placed_by_also_in_shows_the_aspect_it_runs_there(assets):
    _with_objects(assets, query_also_in='objects/by_class')
    block = catalog.catalog_text('objects')
    assert 'Verified query boundary_query runs sub-questions by_class: Shared and specific' in block
    assert '2. by_class: Do classes differ? [run by boundary_query]' in block
    assert '1. correlation: Do two per-object quantities go together?' in block          # not run by the query
    assert '2. by_class: boundary_query' in catalog.catalog_text()


def test_an_unplaced_hit_appends_no_family(assets):
    page = catalog.find_text('something else')
    assert '==' not in page


def test_catalog_lists_every_family_by_names_and_one_family_in_full(assets):
    text = catalog.catalog_text()
    assert '== TADs and their boundaries [family boundaries; whole family: hic catalog boundaries] ==' in text
    assert '1. sharing: boundary_query, retention' in text                    # queries first, then the measures
    assert 'not for:' not in text and 'Breakdown from' not in text            # the bare catalog is an index
    assert '[measure] unplaced: Something else' in text
    full = catalog.catalog_text('boundaries')
    assert full.startswith('== TADs and their boundaries')
    assert 'not for: Counts of shared boundaries: retention.' in full and 'Breakdown from: Zufferey et al. 2018' in full
    with pytest.raises(KeyError, match='no family'):
        catalog.catalog_text('loops')


def test_the_cli_prints_find_and_catalog(assets, capsys):
    assert cli.main(['find', 'boundary', 'retention']) == 0
    assert '== TADs and their boundaries' in capsys.readouterr().out
    assert cli.main(['catalog', 'boundaries']) == 0
    assert 'Breakdown from: Zufferey et al. 2018' in capsys.readouterr().out


def test_a_set_without_families_works_as_before(assets):
    (assets / 'families.yaml').unlink()
    catalog.families.cache_clear()
    page = catalog.find_text('boundary retention shared')
    assert 'answers:' in page and '==' not in page
    assert catalog.catalog_text().startswith('Not placed in a family yet')


def test_describe_opens_with_what_a_placed_asset_answers_and_its_family(assets):
    from hicrun.describe import describe
    page = describe('association')
    assert page.index('Answers: Is one per-object quantity') < page.index('correlation genes')
    assert 'Not for: Class contrasts.' in page
    assert 'Family: TADs and their boundaries, sub-question gene_link (the other sub-questions' in ' '.join(page.split())
    assert 'Answers:' not in describe('unplaced')
