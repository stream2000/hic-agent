"""C-FIND-1: the first look at the library. The first find page ranks and prefills nothing: it points to the usage text (the
server instructions) without repeating it, gives the hard facts of the data, and lists every question and measure in the
catalog's fixed order whatever the words (decision F1); within one conversation a later find with the same lists says
so in one line, and gives them again once they change (decision F4). The list of questions holds all six shipped queries in a fixed family
and name order with what screening needs; describe(question) gives the calls that plan it, and they reach its plan.
Outcomes only (which names, which values, which status), on the synthetic toy registry."""
import json
import re
from pathlib import Path

import pytest

from hicagent import planning
from hicagent.finding import LISTS_UNCHANGED, listing_module
from hicagent.library import module_at
from tests.helpers.engine import one_control, question_rows, timed, toy_workspace
from tests.helpers.synthetic import dots_grid


from tests.helpers.library import SET as ASSETS  # the library tree: core + lab + the test set
SHIPPED = {'compartment-stratified-domains', 'boundary-multifactor-enrichment', 'boundary-replicate-vote-enrichment', 'reference-drf-segments',
           'time-course-endpoints', 'structure-change-recovery', 'treatment-factor-comparison'}
WORDINGS = ('Did the boundaries weaken after treatment?', 'what is the weather in Tokyo today?')
PLAN_CALLS = re.compile(r'ask\(.*?query="([^"]+)"\), then explain\(request_id=<from ask>, query="([^"]+)", params=(\{.*?\}) ')


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    root = tmp_path_factory.mktemp('find-questions')
    supported = dots_grid(root / 'supported.mcool')

    def change(raw):
        timed(raw)
        supported(raw)

    return toy_workspace(root, change)


def test_the_first_page_lists_every_question_and_measure_in_the_catalog_order_and_no_wording_changes_it(ws, monkeypatch):
    monkeypatch.setattr(planning, 'PAGE_BUDGET', 10 ** 7)     # whole lists, not folded by family (folding has its own test)
    pages = [ws.find(wording)['page'] for wording in WORDINGS]
    assert pages[0] == pages[1] or pages[0].replace(WORDINGS[0], '') == pages[1].replace(WORDINGS[1], '')   # never ranked by the words
    page = pages[0]
    assert 'query="' not in page                                                            # nothing prefilled
    for name in [*ws.dataset.conditions, *ws.dataset.samples, 'Treatment_24h', 'Treatment_48h']:   # the data's hard facts
        assert name in page, name
    listed = list(question_rows(page))
    catalog = [*question_rows(ws.catalog('questions')), *question_rows(ws.catalog('measures'))]
    assert listed == catalog                                                                 # all of both lists, in the catalog's order
    usage = module_at(ASSETS / 'tools' / 'listing.py').USAGE
    assert ws.describe('usage')['page'] == usage                                           # one source of the usage text
    assert usage not in page and not [line for line in usage.splitlines() if len(line) > 40 and line in page]   # not repeated on the page


def test_one_conversation_gets_the_lists_once_and_again_only_when_they_change(ws, monkeypatch):
    shown = {}                                                                               # the MCP server keeps one per conversation
    first = ws.find(WORDINGS[0], shown=shown)['page']
    again = ws.find(WORDINGS[1], shown=shown)['page']
    assert question_rows(first) and not question_rows(again) and LISTS_UNCHANGED in again    # the second find: one line
    assert again.split(LISTS_UNCHANGED)[0] in first                                         # the facts and the runs are still given
    assert question_rows(ws.find(WORDINGS[0])['page']) and question_rows(ws.find(WORDINGS[0], shown={})['page'])   # no memo / a new one: in full
    monkeypatch.setattr(listing_module(ws.library()), 'COMPACT_BUDGET', 10)                  # the lists change (here: folded)
    changed = ws.find(WORDINGS[0], shown=shown)['page']
    assert LISTS_UNCHANGED not in changed and 'one line per family' in changed              # given again
    assert LISTS_UNCHANGED in ws.find(WORDINGS[0], shown=shown)['page']


def test_the_question_list_holds_all_six_shipped_queries_in_a_fixed_family_and_name_order(ws):
    page = ws.catalog('questions')
    assert page == ws.catalog('questions')                                                  # the same every time
    found = question_rows(page)
    folded = {n for row in found.values() for m in re.findall(r'same measures \(\d+ more\): (.*)$', row) for n in m.split(', ')}
    assert set(found) | folded == SHIPPED == set(ws.library().requests())                  # every question, none hidden
    families = re.findall(r'^\[([^\]]+)\] \d+$', page, re.M)
    plain = [f for f in families if f not in ('several families', 'own pipelines', 'no family')]
    assert plain == sorted(plain) and families[:len(plain)] == plain                       # families in order, the mixed ones last
    for block in re.split(r'^\[[^\]]+\] \d+$', page, flags=re.M)[1:]:
        names = [line[2:].split(' | ', 1)[0] for line in block.splitlines() if line.startswith('- ')]
        assert names == sorted(names)
    for name, row in found.items():                                                         # what screening needs, and nothing of how to use it
        fields = [part.split(': ', 1)[0] for part in row.split(' | ')[1:]]
        assert fields == ['answers', 'delivers', 'measures', 'extra', 'instead', 'here'], name
        assert 'find(' not in row and 'params' not in row, name
    instead = [p for p in found['treatment-factor-comparison'].split(' | ') if p.startswith('instead: ')][0]
    assert 'time-course-endpoints' in instead                                              # a series of conditions is the other question's


def test_a_control_without_replicates_changes_what_the_row_says_about_this_data(ws, tmp_path):
    def here(workspace):
        return [p for p in question_rows(workspace.catalog('questions'))['time-course-endpoints'].split(' | ') if p.startswith('here: ')]
    one = toy_workspace(tmp_path, lambda raw: (timed(raw), one_control(raw)))
    assert here(ws) != here(one) and len(here(one)) == 1
    assert one.find(WORDINGS[0])['page'] != ws.find(WORDINGS[0])['page']                    # the first page says it as well


@pytest.mark.parametrize('name', ['compartment-stratified-domains', 'time-course-endpoints'])
def test_the_calls_a_question_gives_reach_its_plan(ws, name):
    how = ws.describe(name)['how_to_use']
    call = PLAN_CALLS.search(how[0])
    assert call and call.group(1) == call.group(2) == name
    params = json.loads(call.group(3))
    request = ws.ask('when does the effect start, and has it levelled off?', 'verbatim', query=name, params=params)
    assert request['match']['query'] == name and ws.store.read_receipt(request['match']['compile_run_id'])
    plan = ws.explain(request_id=request['request_id'], query=name, params=params)
    assert plan['request_id'] == request['request_id'] and plan['invocation']['query'] == name
    if name == 'time-course-endpoints':
        assert params == {'condition_order': ['Control', 'Treatment_24h', 'Treatment_48h']}   # the data's own time axis
        assert plan['status'] == 'ready', plan['decisions']


def test_the_first_page_offers_every_parameter_that_takes_a_kind_of_external_set():
    """One vocabulary file per input has no hand order: the page names each parameter of a set's type, not the first."""
    find_short = module_at(ASSETS / 'tools/find_short.py')
    chooses = find_short._set_params(ASSETS)
    assert {'peak_sets', 'annotation_density_sets'} <= set(chooses['peak_set'])
    assert {'anchor_sets', 'loop_sets'} <= set(chooses['loop_set'])
    # an input that takes sets of several types is offered under each of them (a list type crashed every find, 11-21)
    several = [kind for kind, params in chooses.items() if 'signal_class_sets' in params]
    assert {'boundary_set', 'domain_set', 'peak_set'} <= set(several), several
    data = {'name': 'toy', 'assembly': 'hg38', 'chroms': ['chr1'], 'defaults': {'reference_condition': 'Control'},
            'conditions': {'Control': {'samples': ['c1']}}, 'external_sets': {'ctcf': {'type': 'peak_set'}}}
    line = next(l for l in find_short._dataset(data, ASSETS) if l.startswith('External sets'))
    assert 'peak_sets=[name]' in line and 'annotation_density_sets=[name]' in line, line
