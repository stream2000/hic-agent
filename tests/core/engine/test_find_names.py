"""C-FIND-2 and C-FIND-3: find(query=name) answers the names the library registers (and no operator runs for it); every
page the agent is told to look up exists; the first find page names nothing from another dataset.

The list of names is read from the registrations (templates, operators, types, formats, the asset set's own names), never
written here. Synthetic toy registry."""
import asyncio
import re
from pathlib import Path

import pytest

from hicagent.composing import set_names
from hicagent.finding import FORMAT_TYPES
from hicagent.library.sets import entities
from tests.helpers.engine import mcp_server, toy_workspace, whole


ROOT = Path(__file__).resolve().parents[3]
from tests.helpers.library import SET as ASSETS  # the library tree: core + lab + the test set
NAMED = re.compile(r'describe\((?:[^()]*?, )?names=\[\\?"([^"\\]+)\\?"')
LISTS = re.compile(r'catalog\(kind=\\?"(\w+)\\?"')
PLACEHOLDER = re.compile(r'\bname\b|<|…')   # 'name', 'template name:card', 'operator name'
QUESTIONS = ['Did the boundaries weaken after treatment?', 'Do loops get weaker, and does P(s) change?',
             'A/B compartment change?', 'Plot the contact map of a region']


@pytest.fixture(scope='module')
def ws(tmp_path_factory):
    return toy_workspace(tmp_path_factory.mktemp('find-names'))


def registered(lib):
    """{name: kind} of every name describe answers, read from the registrations."""
    names = {**set_names(lib), **{a: 'format' for a in FORMAT_TYPES}}
    names.update({k: 'keyword' for k in ('catalog', 'usage', 'authoring', 'script', 'external_sets', 'formats', 'operators',
                                         'measures', 'preset')})
    names.update({n: 'type' for n in lib.types})
    names.update({n: 'operator' for n in lib.operators})
    names.update({n: 'template' for n in lib.requests() if n not in lib.fragment_names})
    return names


@pytest.fixture(scope='module')
def names(ws):
    return registered(ws.library())


def test_find_answers_every_kind_of_registered_name_and_runs_no_operator(ws, names):
    lib = ws.library()
    # the registrations themselves, so a kind of name the library starts registering is not missed here
    assert {'measure', 'parameter_set', 'format', 'keyword', 'template', 'operator', 'type'} <= set(names.values())
    by_kind = {}
    for name, kind in names.items():
        by_kind.setdefault(kind, []).append(name)
    # every name of the small kinds (templates, formats, ...), the first of each large one
    sample = [n for kind, listed in by_kind.items() for n in (listed if len(listed) <= 6 else listed[:1])]
    failed = {}
    for name in sample:
        try:
            if not ws.describe(name):
                failed[name] = 'empty page'
        except Exception as exc:  # noqa: BLE001 - every failure is reported with its name
            failed[name] = f'{type(exc).__name__}: {exc}'
    assert not failed, failed
    assert not list((ws.store.root / 'runs').glob('*/receipt.json'))   # a named find runs nothing


def test_each_kind_of_name_answers_what_an_agent_asks_it(ws, names):
    formats = [n for n, k in names.items() if k == 'format']
    sets = [n for n, k in names.items() if k == 'parameter_set']
    for n in [n for n, k in names.items() if k == 'measure'][:3]:
        page = ws.describe(n)
        assert page['kind'] == 'measure' and page['title'] and 'compose' in page, n
    for n in formats:
        page = ws.describe(n)
        assert page['declaration']['adapter'] == n and page['declaration']['type'] in page['types'], n
    for word in ('preset', 'parameter_sets'):
        listed = ws.describe(word)['parameter_sets']
        assert [s['name'] for s in listed] == sets and all(s['values'] for s in listed)
    for n in sets:
        page = ws.describe(n)
        assert page['values'] and all('value' in v and 'basis' in v for v in page['values'])


def test_a_name_nothing_registers_gets_one_error_naming_the_catalog(ws, names):
    name = next(n for n, k in names.items() if k == 'operator' and len(n) > 6)
    fragment = next(iter(ws.library().fragment_names))
    for unknown in (name[:-1] + 'q', 'no-such-name', 'types', 'conventions', 'conditions', 'fragments', fragment):
        with pytest.raises(ValueError, match=r'describe\(names=\["catalog"\]\)'):
            ws.describe(unknown)


def test_every_page_the_first_texts_tell_the_agent_to_look_up_exists(tmp_path):
    server, call = mcp_server(tmp_path)
    tools = asyncio.run(server.list_tools())
    question = 'where are the boundaries'
    texts = [server.instructions or '', *[t.description or '' for t in tools], whole(call('find', question=question)),
             whole(call('describe', names=['compartment-stratified-domains']))]
    named = sorted({name for text in texts for name in NAMED.findall(text) if not PLACEHOLDER.search(name)})
    assert {'authoring', 'external_sets', 'preset'} <= set(named), named
    answers = {name: call('describe', names=[name]) for name in named}
    missing = {name: page[:120] for name, page in answers.items() if page.startswith('Not run')}
    assert missing == {}
    kinds = sorted({kind for text in texts for kind in LISTS.findall(text)})
    assert {'questions', 'measures'} <= set(kinds), kinds
    assert not [kind for kind in kinds if call('catalog', kind=kind).startswith('Not run')]   # every list the texts name answers


def foreign_names(dataset):
    """{name: where it comes from} of every assembly's chromosomes in the set's references that this dataset lacks."""
    own = {dataset.name, *dataset.samples, *dataset.conditions,
           *(c for record in dataset.samples.values()
             for r in record['files']['mcool']['resolutions'].values() for c in r['chromsizes'])}
    names = {}
    for assembly, record in entities(ASSETS / 'references', 'assemblies').items():
        for c in record.get('chromsizes', {}).get('chromsizes', {}):
            names.setdefault(str(c), f'chromosome of {assembly}')
    # bare numbers and single letters are in any text; chr-prefixed and other spelled names are checked
    return {n: w for n, w in names.items() if n not in own and not re.fullmatch(r'[0-9]+|[A-Za-z]', n)}


def test_the_first_page_and_the_question_list_name_nothing_of_another_dataset_and_have_no_time_line(ws):
    foreign = foreign_names(ws.dataset)
    assert 'chr19' in foreign
    found = {}
    for question in QUESTIONS:
        page = ws.find(question)['page'] + ws.catalog('questions')
        assert not re.search(r'Reference time|Time on|Time: ', page)
        for line in page.splitlines():
            for name in re.findall(r'[A-Za-z0-9_.\-]+', line):
                if name in foreign:
                    found.setdefault(f'{name} ({foreign[name]})', line[:200])
    assert not found, found
