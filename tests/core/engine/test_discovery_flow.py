"""C-FIND-1 / C-MCP: the discovery through the MCP tools (find -> catalog / describe). The usage text has one source, a refused
call says nothing was started, a reply longer than a preview is kept whole in a workspace file and answered with a short
preview naming it, a format page is a page, the catalog filters refuse what they do not know, and one conversation is
given the one-line lists once and again whenever they change (decision F4). Outcomes only; the pages
are read for their structure (names, counts, files, whether a reply is a refusal), not their sentences. Synthetic toy
registry."""
import re

import pytest

import hicagent.planning as planning
from tests.helpers.engine import mcp_server, question_rows, timed, whole


@pytest.fixture
def mcp(tmp_path):
    return mcp_server(tmp_path, timed)


def refused(page):
    return page.startswith('Not run:')


def test_the_usage_text_has_one_source_and_a_call_missing_its_request_text_is_refused_not_started(mcp, tmp_path):
    server, call = mcp
    usage = whole(call('describe', names=['usage']))
    assert usage and usage in server.instructions
    assert refused(call('find')) and refused(call('find', question=''))                   # a lookup by name is describe's
    assert refused(call('find', question='x', query='time-course-endpoints:card'))        # a section is not a question either
    assert refused(call('describe', names=['no-such-name'])) and refused(call('describe', name='peak_bed', names=['peak_bed']))
    mixed = call('describe', names=['peak_bed', 'no-such-name'])                          # one unknown name loses no other page
    assert not refused(mixed) and 'peak_set' in mixed and 'no-such-name' in mixed and 'refused' in mixed
    assert not list(tmp_path.glob('ws/runs/*/receipt.json'))                                # nothing was started by any of them


def test_one_conversation_is_given_the_lists_once_and_again_when_a_saved_question_changes_them(mcp, tmp_path):
    from hicagent.finding import LISTS_UNCHANGED
    from tests.helpers.library import SET
    _, call = mcp
    question = 'Did the boundaries weaken after treatment?'
    first = whole(call('find', question=question))
    assert question_rows(first) and 'describe(names=["usage"])' in first                    # the usage text is named, not repeated
    again = call('find', question=question)
    assert not question_rows(again) and LISTS_UNCHANGED in again                            # same lists: one line
    assert question_rows(whole(call('describe', names=['lists']))) == question_rows(first)   # and one call gives them again
    saved = tmp_path / 'ws' / 'local' / 'queries' / 'my-time-course'                         # a question saved in this workspace
    saved.mkdir(parents=True)
    source = (SET / 'queries' / 'time-course-endpoints' / 'query.yaml').read_text()
    saved.joinpath('query.yaml').write_text(source.replace('name: time-course-endpoints', 'name: my-time-course', 1))
    changed = whole(call('find', question=question))
    assert LISTS_UNCHANGED not in changed and 'my-time-course' in changed                   # given again, with it
    assert LISTS_UNCHANGED in call('find', question=question)
    assert refused(call('describe', names=[]))


def test_a_question_page_names_what_it_delivers_per_measure_and_a_long_batch_files_only_its_long_pages(mcp, monkeypatch):
    import json
    _, call = mcp
    card = json.loads(whole(call('describe', names=['structure-change-recovery'])))
    tables = json.loads(whole(call('describe', names=['structure-change-recovery:delivers'])))
    assert card['delivers'] and len(card['delivers']) < len(tables['delivers'])                 # one line per measure
    assert all(' · columns ' not in line for line in card['delivers']) and tables['outputs']    # the columns are the section's
    measures = {line.split(':', 1)[0] for line in card['delivers']}
    assert all(any(f'[{m}]' in line or line.startswith(m) for line in tables['delivers']) for m in measures)
    alone = len(call('describe', names=['peak_bed']))
    long = whole(call('describe', names=['structure-change-recovery']))
    monkeypatch.setattr(planning, 'PAGE_BUDGET', alone + len(long) // 2)
    batch = call('describe', names=['structure-change-recovery', 'peak_bed', 'usage', 'no-such-name'])
    assert batch.startswith('{"pages":[') and len(batch) <= planning.PAGE_BUDGET                  # the reply is not one file
    pages = json.loads(batch)['pages']                                                          # and parses, text pages too
    assert [p['name'] for p in pages] == ['structure-change-recovery', 'peak_bed', 'usage', 'no-such-name']
    path = FILE.search(pages[0]['whole_in_file']).group(1)                                      # the long page has its own file
    assert open(path).read() == long                                                            # holding what describe of it alone gives
    assert 'whole_in_file' not in pages[1] and 'peak_set' in json.dumps(pages[1])               # the short ones are in the reply
    assert pages[2]['page'] == whole(call('describe', names=['usage']))
    assert 'refused' in pages[3] and 'whole_in_file' not in pages[3]                            # a refusal stays in the reply


def test_a_delivers_line_counts_distinct_tables_and_says_a_condition_only_when_every_entry_has_it():
    from hicagent.finding import delivers_summary
    items = [dict(measure='m', quantity='a', table='t1.tsv'), dict(measure='m', quantity='b', table='t1.tsv'),
             dict(measure='m', quantity='c', table='t2.tsv'),
             dict(measure='g', quantity='x', table='g1.tsv', when='label_check'), dict(measure='g', quantity='y', table='g2.tsv', when='qc'),
             dict(measure='h', quantity='z', table='h.tsv', when='plots')]
    m, g, h = delivers_summary(items, 'q')
    assert m == 'm: 2 tables (t1.tsv, t2.tsv)'
    assert 'label_check' not in g and 'q:delivers' in g
    assert h.endswith('(only with plots on)')


def test_a_format_page_is_a_page_not_a_crash(mcp):
    _, call = mcp
    page = call('describe', names=['peak_bed'])                 # a format page's `how` is text where a run's is a dict: once crashed the wire
    assert not refused(page) and 'peak_set' in page and call('describe', name='peak_bed') == page


def test_the_catalog_filters_narrow_the_lists_and_refuse_an_unknown_family_or_kind(mcp, monkeypatch):
    _, call = mcp
    monkeypatch.setattr(planning, 'PAGE_BUDGET', 10 ** 7)     # whole lists, not folded by family (folding has its own test)
    questions = question_rows(whole(call('catalog', kind='questions')))
    refusal = call('catalog', kind='questions', family='no-such-family')
    assert refused(refusal) and all(family in refusal for family in ('boundary-multifactor', 'compartment-domain', 'reference-drf'))
    assert refused(call('catalog', kind='tables')) and refused(call('catalog', kind='measures', family='boundaries'))
    every = question_rows(whole(call('catalog', kind='measures')))
    family = question_rows(whole(call('catalog', kind='measures', family='boundary')))
    assert family and set(family) < set(every) and all(name in every for name in family) and len(questions) <= 7
    rule = question_rows(whole(call('catalog', kind='measures', verdict='rule')))
    assert rule and set(rule) < set(every)
    hits = whole(call('catalog', kind='measures', keywords=['saddle', 'zzqx']))
    assert 'compartment_strength' in hits and 'zzqx' in hits                                # a keyword with no hit is said, with the closest names


FILE = re.compile(r' in (/\S+/pages/\S+\.md) ')


def test_a_long_reply_is_kept_whole_in_a_workspace_file_and_answered_with_a_short_preview(mcp, tmp_path):
    from hicagent.mcp_server import INDEX
    PREVIEW = planning.PAGE_BUDGET
    from hicagent import open_workspace
    from tests.helpers.engine import toy_registry
    _, call = mcp
    (tmp_path / 'other').mkdir()
    ws = open_workspace('toy', root=tmp_path / 'ws2', registry_dir=toy_registry(tmp_path / 'other', timed))
    for args, page in (
            (('describe', {'names': ['structure-change-recovery']}), ws.describe('structure-change-recovery')),):
        reply = call(args[0], **args[1])
        assert len(reply) <= INDEX, args                                                     # the reply is the short index
        path = FILE.search(reply).group(1)
        text = open(path).read()
        assert len(text) > PREVIEW and path.startswith(str(tmp_path / 'ws' / 'pages'))
        assert (page in text) if isinstance(page, str) else all(str(key) in text for key in page)
        assert FILE.search(call(args[0], **args[1])).group(1) == path                       # the same page, the same file
    assert refused(call('describe', names=['authoring'], page=1)) and refused(call('catalog', kind='measures', page=1))   # no paging
    for args in (('describe', {'names': ['peak_bed']}), ('describe', {'names': ['authoring']}), ('catalog', {'kind': 'measures'})):
        short = call(args[0], **args[1])
        assert not FILE.search(short) and len(short) <= PREVIEW, args                         # a page under the budget is the reply itself


def test_a_list_over_the_budget_folds_to_one_line_per_family_on_the_catalog_and_on_the_first_page(tmp_path, monkeypatch):
    from hicagent.finding import listing_module
    from tests.helpers.engine import toy_workspace
    ws = toy_workspace(tmp_path, timed)
    whole = ws.catalog('questions')
    monkeypatch.setattr(planning, 'PAGE_BUDGET', len(whole) - 1)
    folded = ws.catalog('questions')
    assert len(folded) < len(whole) and not question_rows(folded)                          # one line per family, no rows
    assert 'time-course-endpoints' in question_rows(ws.catalog('questions', family='several families'))
    question = 'Did the boundaries weaken after treatment?'
    assert question_rows(ws.find(question)['page'])                                        # under its budget the first page has the rows
    monkeypatch.setattr(listing_module(ws.library()), 'COMPACT_BUDGET', 10)
    page = ws.find(question)['page']
    assert not question_rows(page) and 'one line per family' in page                       # over it, one line per family
