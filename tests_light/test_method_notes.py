"""A method note (methods/<name>.yaml of the asset set) settles a decision that applies across measures once, with its
reason. `hic describe <note>` prints it with the measures that apply it; `hic find` reaches it by its title and user
phrases (not its body, so an analysis question still lists the measures first); a measure that declares it
(`methods: [name]`) names it with the reading to report on its asset definition page; what a job found about it reaches
the run log entry (test_run_log.py)."""
import pytest
import yaml

from hicrun import api, catalog, config
from hicrun.describe import describe

NOTE = {'name': 'objects_not_independent', 'title': 'Genomic objects are not independent',
        'says': 'Neighbouring genes and bins share compartments, domains, marks and expression.',
        'approach': ['the usual test first', 'a position-preserving permutation beside it'],
        'report': 'report p_perm when p and p_perm disagree.', 'deviate': ['when the data are not on a genome'],
        'user_says': ['genes are not independent', 'p value too optimistic'], 'sources': ['Gel B. et al. 2016']}
MEASURE = {'name': 'expression_test', 'title': 'Expression of A against B genes', 'says': 'compartment expression genes',
           'recipe': 'm.py', 'per': 'sample', 'inputs': {'track': 'E1'}, 'methods': ['objects_not_independent'],
           'read_first': ['p is the usual test.']}
CACHES = (config.config, catalog.measures, catalog.queries, catalog.methods, catalog.shared_parameters)


@pytest.fixture
def assets(tmp_path, monkeypatch):
    for kind in ('measures', 'queries', 'recipes', 'methods'):
        (tmp_path / kind).mkdir()
    (tmp_path / 'measures' / 'expression_test.yaml').write_text(yaml.safe_dump(MEASURE))
    (tmp_path / 'methods' / 'objects_not_independent.yaml').write_text(yaml.safe_dump(NOTE))
    monkeypatch.setenv('HICRUN_ASSETS', str(tmp_path))
    for f in CACHES:
        f.cache_clear()
    yield tmp_path
    for f in CACHES:
        f.cache_clear()


def test_describe_a_note_lists_who_applies_it(assets):
    page = describe('objects_not_independent')
    assert '[method note objects_not_independent]' in page
    assert 'report p_perm when p and p_perm disagree' in page and 'Applied by: expression_test' in page
    assert 'when the data are not on a genome' in page and 'Gel B. et al. 2016' in page


def test_a_measure_names_its_note_on_describe(assets):
    line = ('Method note objects_not_independent (Genomic objects are not independent): report p_perm when p and '
            'p_perm disagree. (hic describe objects_not_independent)')
    assert line in ' '.join(describe('expression_test').split())


def test_find_reaches_a_note_by_its_phrases_not_its_body(assets):
    rows = catalog.find('genes are not independent, is my p value too optimistic')
    assert rows[0]['kind'] == 'method' and rows[0]['name'] == 'objects_not_independent'
    rows = catalog.find('compartment expression genes')
    assert rows[0]['name'] == 'expression_test'
    assert all(r['kind'] != 'method' for r in catalog.find('marks expression'))    # body words alone do not match


def test_a_note_is_not_run_and_a_set_without_notes_still_works(assets, tmp_path):
    with pytest.raises(api.MeasureError, match='method note'):
        api.measure('objects_not_independent', None)
    (assets / 'methods' / 'objects_not_independent.yaml').unlink()
    (assets / 'methods').rmdir()
    catalog.methods.cache_clear()
    assert catalog.methods() == {}
    assert 'not in this asset set' in describe('expression_test')
