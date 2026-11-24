"""An input of a named measure with no object in the dataset says every source the measure accepts for it (derived from
the measure's fragment, its switches and the vocabulary; never a registered set of another role)."""
from types import SimpleNamespace

from hicagent.catalog import external_inputs
from hicagent.input_sources import first_sentence, fitting_sets
from hicagent.library import load
from hicagent.mcp_server import needs_page
from tests.helpers.engine import toy_workspace
from tests.helpers.library import SET

MEASURE = 'expression_change_by_compartment_switch'


def test_first_sentence_is_not_cut_inside_brackets_or_after_e_g():
    assert first_sentence('Caller tables (BED, e.g. a DESeq2 log2FoldChange of a condition). Each declared.') == (
        'Caller tables (BED, e.g. a DESeq2 log2FoldChange of a condition)')
    assert first_sentence('One. Two.') == 'One'
    assert first_sentence('No stop at all.') == 'No stop at all'


def test_a_measure_with_no_gene_change_table_names_the_table_the_count_matrix_and_the_count_sets(tmp_path):
    ws = toy_workspace(tmp_path)
    result = ws.compose([MEASURE, 'compartment_switching'], plan_only=True)
    assert result['status'] == 'needs_input'
    page = needs_page(result)
    lines = [l for l in page.splitlines() if l.startswith('- gene_change_tables: none in this dataset. Its sources: ')]
    assert len(lines) == 1, page
    [line] = lines
    for param in ('gene_change_table_sets', 'expression_change_count_matrix', 'expression_change_count_sets'):
        assert f'({param}=[…])' in line, line
    assert 'annotation' not in line.lower().replace('gene annotation', '') or 'ensembl' not in line
    assert 'Have a count matrix rather than a gene table? Declare it with no sheet' in page   # the count-matrix source's line
    last = page.splitlines()[-1]
    assert last.startswith('The request with those measures omitted: compose(measures=["compartment_switching"'), last


def test_a_gene_annotation_is_not_a_gene_change_table():
    library = load(SET)
    binding = external_inputs(library)['gene_change_tables']
    dataset = SimpleNamespace(external_sets={
        'annotation': {'type': 'gene_set', 'declare': {'role': 'gene annotation'}},
        'lfc': {'type': 'gene_set', 'declare': {'role': 'DESeq2 log2 fold change'}}})
    assert fitting_sets(library, dataset, 'gene_change_tables', binding) == ['lfc']
