"""What a caller's file must and need not match, said by the engine (input_matching.py), never written by hand.

Q12 (pilot): 4 of 5 answers dropped the expression part on a premise ("only culture 427 is shared with the seven Hi-C
cultures"), because nothing said how an external input is matched: the gene step pairs gene tables with Hi-C conditions by
their declared condition (match_condition), not by sample. The binding is derived from the measure's compiled flow:
by condition, by sample, to every sample (and whether the assembly is checked), or unknown (which fails the lint here).
"""
from types import SimpleNamespace

import pytest

from hicagent import catalog, input_matching as im
from hicagent import measure_schema as ms
from hicagent.mcp_server import needs_page
from tests.helpers.engine import operator, toy_workspace
from tests.helpers.library_tree import library_tree

SWITCH = 'expression_change_by_compartment_switch'
CONDITION_LINE = ('{}: matched to the Hi-C maps by its declared condition{}; '
                  'it need not come from the same samples or cultures as the maps.')
EVERY_LINE = '{}: applied to every Hi-C sample{}; any source on the same assembly.'
SAMPLE_LINE = '{}: matched to each Hi-C sample by its declared sample; it must come from the same samples.'


@pytest.fixture(scope='module')
def core():
    """The core set's library, its catalog, and each measure's composed query: {measure: query}."""
    from hicagent.library import load
    cat = catalog.Catalog(load(library_tree(())))
    cat.vocab = cat.load_vocabulary()
    queries = {}
    for name, m in cat.registry().items():
        if m.get('kind') == 'measure' and m.get('status') not in ('unimplemented', 'not_implemented') \
                and cat._family_of_measure(name, cat.registry()) != cat.NO_FAMILY:
            out = cat.compose({'name': name, 'question': name, 'measures': [name]})
            assert not out.get('problems'), (name, out['problems'])
            queries[name] = out['query']
    return SimpleNamespace(cat=cat, lib=cat.lib, queries=queries)


@pytest.fixture(scope='module')
def derived(core):
    """{measure: {parameter: derivation}} for every measure that reads a caller's file."""
    return {name: im.derive(core.lib, q) for name, q in core.queries.items() if im.external_parameters(q)}


# ---- the derivation on the measures the pilot hit -------------------------------------------------------------------

def test_the_switch_measure_matches_its_gene_tables_and_its_deseq2_sample_sheet_by_condition(derived):
    got = derived[SWITCH]
    assert got['gene_change_table_sets']['kind'] == im.BY_CONDITION
    assert got['expression_change_count_matrix']['kind'] == im.BY_CONDITION
    # the step that decides it is the one the fragment writes with match_condition: true
    step = got['gene_change_table_sets']['meetings'][0]
    assert (step['operator'], step['slot'], step['how']) == ('gene_compartment_class', 'genes', 'match_condition')
    # the gene table of DESeq2 is made of the sample sheet and the annotation; the annotation is the sheet's gene
    # intervals, applied to every sample, not matched by condition
    assert got['expression_annotation_sets']['kind'] == im.EVERY_SAMPLE


def test_a_peak_set_and_a_gene_annotation_are_applied_to_every_sample_and_checked_on_the_assembly(derived):
    for measure, parameter in (('boundary_peak_fraction', 'peak_sets'), (SWITCH, 'orientation_gene_sets'),
                               (SWITCH, 'expression_annotation_sets')):
        row = derived[measure][parameter]
        assert (row['kind'], row['assembly']) == (im.EVERY_SAMPLE, True), (measure, parameter, row['meetings'])


def test_two_tables_associated_with_each_other_never_meet_the_hic_maps(derived):
    assert derived['feature_association']['association_x_sets']['kind'] == im.UNBOUND
    assert im.line('association_x_sets', derived['feature_association']['association_x_sets']) is None


# ---- the three forms of binding, and unknown, on a synthetic flow ---------------------------------------------------

def synthetic(binding, params=None):
    """(library, query): a step that reads the Hi-C maps and a caller's site file, the file bound as `binding`."""
    library = SimpleNamespace(queries={}, operators={'score': operator(
        {'matrix': {'type': 'matrix'}, 'sites': {'type': 'peak_set'}}, {'table': {'type': 'metric_table'}},
        params={'match_condition': {'type': 'bool', 'default': False}}, reads={'sites': ['source']})},
        query_dir=lambda name: None)
    query = {'name': 'q', 'parameters': {'site_sets': {'type': 'list[string]', 'default': []}},
             'inputs': {'matrices': {'type': 'matrix', 'select': {'conditions': ['Control']}},
                        'sites': {'type': 'peak_set', 'select': {'external_sets': '$site_sets'}, 'count': {'min': 0}}},
             'steps': [{'id': 'score', 'operator': 'score', 'in': {'matrix': 'matrices', 'sites': binding},
                        'for_each': 'matrices', **({'params': params} if params else {})}]}
    return library, query


def test_a_file_bound_by_sample_must_come_from_the_same_samples():
    library, query = synthetic({'from': 'sites', 'match': 'sample'})
    got = im.derive(library, query)['site_sets']
    assert got['kind'] == im.BY_SAMPLE
    assert im.lines(library, query)[0]['line'] == SAMPLE_LINE.format('site_sets')


def test_a_file_bound_by_condition_through_the_binding_or_the_operator_parameter():
    for binding, params in (({'from': 'sites', 'match': 'condition'}, None), ('sites', {'match_condition': True})):
        library, query = synthetic(binding, params)
        assert im.derive(library, query)['site_sets']['kind'] == im.BY_CONDITION, (binding, params)
    library, query = synthetic('sites')
    got = im.derive(library, query)['site_sets']
    assert (got['kind'], got['assembly']) == (im.EVERY_SAMPLE, True)
    assert im.lines(library, query)[0]['line'] == EVERY_LINE.format('site_sets', '; its assembly is checked')


def test_a_binding_none_of_the_forms_names_is_unknown_and_has_no_line():
    for binding, params in (({'from': 'sites', 'match': 'replicate'}, None), ('sites', {'match_condition': '$by_condition'})):
        library, query = synthetic(binding, params)
        got = im.derive(library, query)['site_sets']
        assert got['kind'] == im.UNKNOWN and im.line('site_sets', got) is None, (binding, params)


# ---- the pages ------------------------------------------------------------------------------------------------------

def test_the_measure_page_carries_the_derived_lines_with_the_exact_wording(tmp_path):
    ws = toy_workspace(tmp_path)
    page = ws.describe(SWITCH)['inputs_matched']
    assert CONDITION_LINE.format('gene_change_table_sets', ' and assembly') in page
    assert CONDITION_LINE.format('expression_change_count_matrix', '') in page
    assert EVERY_LINE.format('orientation_gene_sets', '; its assembly is checked') in page
    assert EVERY_LINE.format('peak_sets', '; its assembly is checked') in ws.describe('boundary_peak_fraction')['inputs_matched']
    # a measure that reads no caller's file has none
    assert 'inputs_matched' not in ws.describe('decay_curve')


def test_the_measure_page_shows_applies_as_the_lead_wrote_it(tmp_path, monkeypatch):
    applies = {'when': 'the gene tables are the changes of one condition against the reference.',
               'not_needed': ['the cultures of the gene tables are the Hi-C cultures']}
    ws = toy_workspace(tmp_path)
    registry = catalog.Catalog.registry
    monkeypatch.setattr(catalog.Catalog, 'registry', lambda self: {
        k: ({**v, 'applies': applies} if k == SWITCH else v) for k, v in registry(self).items()})
    assert ws.describe(SWITCH)['applies'] == applies
    assert 'applies' not in ws.describe('decay_curve')


def test_an_applies_on_an_input_class_reaches_the_page_of_every_measure_that_reads_it_and_a_measure_applies_overrides_it(
        core, tmp_path, monkeypatch):
    """The subcompartment reference partition is matched by position, not by sample: said once on vocabulary/inputs, shown
    on the page of each compartment-family measure that reads it; a measure's own `applies` wins."""
    readers = [n for n, q in core.queries.items() if core.cat.input_applies(q)]
    assert len(readers) > 1, readers
    line = 'the reference partition is registered for the assembly and is read by position only'
    ws = toy_workspace(tmp_path)
    for name in readers:
        page = ws.describe(name)['applies']
        assert any(x.startswith(line) for x in page['not_needed']), name
    own = {'when': 'its own sentence.', 'not_needed': ['its own premise']}
    registry = catalog.Catalog.registry
    monkeypatch.setattr(catalog.Catalog, 'registry', lambda self: {
        k: ({**v, 'applies': own} if k == readers[0] else v) for k, v in registry(self).items()})
    assert ws.describe(readers[0])['applies'] == own


def test_applies_is_a_map_of_a_sentence_and_a_list_of_premises():
    assert ms.applies_field_problems('measures/x', {}) == []
    assert ms.applies_field_problems('measures/x', {'applies': {'when': 'a', 'not_needed': ['b']}}) == []
    for bad in ('text', {}, {'when': ''}, {'not_needed': 'b'}, {'when': 'a', 'extra': 1}):
        assert ms.applies_field_problems('measures/x', {'applies': bad}), bad


def test_the_not_runnable_page_says_how_a_missing_file_would_be_matched(tmp_path):
    ws = toy_workspace(tmp_path)
    missing_input = ws.compose([SWITCH], plan_only=True)
    assert missing_input['status'] == 'needs_input'
    page = needs_page(missing_input)
    assert CONDITION_LINE.format('gene_change_table_sets', ' and assembly') in page
    missing_value = ws.compose(['signal_by_compartment'], plan_only=True)
    assert any(n.get('param') == 'signal_sets' for n in missing_value['needs'])
    assert EVERY_LINE.format('signal_sets', '; its assembly is checked') in needs_page(missing_value)
    # a stop that is not about a caller's file carries no such line
    other = ws.compose(['compartment_switching'], params={'reference_condition': 'enabled'}, plan_only=True)
    assert other['status'] == 'needs_input'
    assert 'matched to the Hi-C' not in needs_page(other) and 'applied to every Hi-C' not in needs_page(other)


# ---- the lint ---------------------------------------------------------------------------------------------------------

def pairing_parameters(core, name):
    """The parameters of the measure whose concept is a column of the caller's sample sheet."""
    concepts = ms._concepts(core.lib.root)
    return [p for p in core.cat.settable(core.cat.registry()[name]) if (concepts.get(p) or {}).get('unit') in im.PAIRING_UNITS]


def test_every_external_parameter_of_every_measure_derives_to_a_known_binding(derived):
    unknown = {(name, p): [(m['step'], m['how']) for m in row['meetings']]
               for name, rows in derived.items() for p, row in rows.items() if row['kind'] not in im.KNOWN}
    assert not unknown, f'a binding form input_matching does not know (kind unknown): {unknown}'


def test_every_measure_that_reads_a_file_says_how_it_is_matched_or_has_an_applies(core, derived, capsys):
    covered = {}
    for name, query in core.queries.items():
        external, pairing = im.external_parameters(query), pairing_parameters(core, name)
        if external or pairing:
            with_line = {r['param'] for r in im.lines(core.lib, query)}
            # an `applies` of the measure, or of the input class a parameter selects through (vocabulary/inputs), says it too
            from_input = {im.external_parameter(query['inputs'][slot]) for slot in core.cat.input_applies(query)}
            applies = bool(core.cat.registry()[name].get('applies'))
            without_line = [p for p in external if p not in with_line and p not in from_input]
            covered[name] = dict(external=external, pairing=pairing, without_line=without_line,
                                 applies=applies or bool(from_input & set(external)),
                                 ok=applies or (bool(external) and not without_line))
    with capsys.disabled():
        print(f'\n[inputs_matched lint] {len(covered)} measures covered (a file input or a pairing parameter):')
        for name, row in covered.items():
            say = 'applies' if row['applies'] else 'lines' if row['ok'] else 'MISSING: ' + ', '.join(row['without_line'] or row['pairing'])
            print(f'  {name}: {say}')
    failing = {name: row['without_line'] or row['pairing'] for name, row in covered.items() if not row['ok']}
    assert covered, 'no measure of the core set reads a caller\'s file: the lint reads nothing'
    assert not failing, ('measures with an external parameter that has no inputs_matched line (the files never meet the Hi-C '
                         'maps in the flow) or a pairing parameter, and no `applies`: the lead writes `applies` '
                         f'(when / not_needed) for each: {failing}')
