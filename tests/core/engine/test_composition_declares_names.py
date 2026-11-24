"""The engine composer names none of the set's Hi-C words: it reads them from the set's composition.yaml.

The proof is a set that uses other words. The shipped core set is copied and every name the composer takes from
composition.yaml is replaced (the same-depth include and its ports, the template slot and parameter of the target
sample, the split-half operator and its own names, the verdict operator, the default comparison). The measures that
exercise the same-depth block, the split halves and the verdict compose to the same template as the shipped set's,
except for the replaced words; the replaced words appear where the old ones were, and the old ones nowhere. A literal
left in the engine would show as an old word in the renamed set's template (or as an unknown comparison, for the default)."""
import json
import re
import shutil

import pytest
import yaml

from hicagent.library import load
from hicagent.library.sets import assemble_sources
from hicagent.planner.compose import compose
from tests.helpers.library_tree import REPO

# the shipped word -> the word of the renamed set (each is declared in composition.yaml and named in the set's files)
FILE_WORDS = {
    'same-depth': 'zz-level',                      # the include (fragments/<name>/)
    'depth_reference_matrix': 'zz_goal_matrix',    # the template input that carries the target sample's map
    'depth_reference': 'zz_goal_samples',          # the template parameter that names the target samples
    'pair_contrast': 'zz_verdict',                 # the verdict operator
    'split_half': 'zz_halve',                      # the operator that makes the two halves
    'ordered_series': 'zz_series',                 # the default comparison (comparisons/<name>.yaml)
}
# words only composition.yaml carries (ports and parameters of the include and the halves operator)
PORT_WORDS = {'target': 'zz_goal', 'matrices': 'zz_drawn', 'draws': 'zz_draws',
              'matrix': 'zz_map', 'half': 'zz_half', 'chroms': 'zz_chroms'}
# the two mixes of the requests: a depth-sensitive measure judged by the verdict (same-depth block, halves, verdict, between table);
# one with the trans draw too
REQUESTS = [['boundary_count_change'], ['compartment_strength_trans'], ['decay_ratio'], ['boundary_count_change', 'boundary_retention']]


def word(token, prefixed=False):
    """The token as a whole word; prefixed: also after a family's prefix (boundary_<word>: the names `combine` gives)."""
    return re.compile((r'(?<![A-Za-z0-9-])' if prefixed else r'(?<![\w-])') + re.escape(token) + r'(?![\w-])')


def replaced(text, words, prefixed=False):
    for old, new in words.items():
        text = word(old, prefixed).sub(new, text)
    return text


@pytest.fixture(scope='module')
def libraries(tmp_path_factory):
    shipped_tree = assemble_sources(REPO, [], tmp_path_factory.mktemp('shipped') / 'assets')
    shipped = load(shipped_tree)

    repo = tmp_path_factory.mktemp('renamed') / 'repo'
    core = repo / 'sets' / 'core'
    shutil.copytree(REPO / 'sets' / 'core', core, ignore=shutil.ignore_patterns('__pycache__'))
    text = ''.join(p.read_text() for p in [*core.rglob('*.yaml'), *core.rglob('*.py')])
    for new in [*FILE_WORDS.values(), *PORT_WORDS.values()]:
        assert not word(new).search(text), f'{new} is already a word of the shipped set; pick another'
    for path in [*core.rglob('*.yaml'), *core.rglob('*.py')]:
        before = path.read_text()
        after = replaced(before, FILE_WORDS)
        if after != before:
            path.write_text(after)
    # the split-half block's variable is a vocabulary label of the set (labels/half.yaml): renamed with its name
    half = core / 'vocabulary' / 'labels' / 'half.yaml'
    half.write_text(half.read_text().replace('name: half\n', f"name: {PORT_WORDS['half']}\n", 1))
    half.rename(half.with_name(PORT_WORDS['half'] + '.yaml'))
    # the files and directories that carry a word in their names (the include's directory, the operators' files, the glossary
    # entry of the verdict, the comparison): deepest first
    for path in sorted(core.rglob('*'), key=lambda p: len(p.parts), reverse=True):
        name = replaced(path.name, FILE_WORDS)
        if name != path.name:
            path.rename(path.with_name(name))

    # the include's own ports, as composition.yaml names them
    fragment = core / 'fragments' / FILE_WORDS['same-depth'] / 'fragment.yaml'
    text = fragment.read_text()
    for old, new, count in [('  target: {type: matrix', f"  {PORT_WORDS['target']}: {{type: matrix", 1),
                            (f"{FILE_WORDS['depth_reference']}: target}}", f"{FILE_WORDS['depth_reference']}: {PORT_WORDS['target']}}}", 1),
                            ('\n  matrices: {type: matrix, from: draw.matrices}', f"\n  {PORT_WORDS['matrices']}: {{type: matrix, from: draw.matrices}}", 1),
                            ('\n  draws: {type: depth_draw_table, from: draw.draws}', f"\n  {PORT_WORDS['draws']}: {{type: depth_draw_table, from: draw.draws}}", 1)]:
        assert text.count(old) == count, old
        text = text.replace(old, new)
    fragment.write_text(text)

    path = core / 'composition.yaml'
    declared = yaml.safe_load(path.read_text())
    halves, depth = declared['split_halves'], declared['same_depth']
    assert (halves['operator'], depth['include'], declared['comparisons']['default']) == (
        FILE_WORDS['split_half'], FILE_WORDS['same-depth'], FILE_WORDS['ordered_series'])
    halves.update(input_port=PORT_WORDS['matrix'], half_param=PORT_WORDS['half'], chroms_param=PORT_WORDS['chroms'])
    depth.update(target_port=PORT_WORDS['target'], maps_output=PORT_WORDS['matrices'], draws_output=PORT_WORDS['draws'])
    path.write_text(yaml.safe_dump(declared, sort_keys=False, width=10 ** 6))
    renamed = load(assemble_sources(repo, [], repo.parent / 'assets'))
    return shipped, renamed


def request(measures):
    return {'measures': measures, 'name': 'x', 'question': 'x'}


@pytest.mark.parametrize('measures', REQUESTS, ids='+'.join)
def test_a_set_with_other_words_composes_to_the_same_template_with_those_words(libraries, measures):
    shipped, renamed = libraries
    old = compose(shipped, request(measures))
    new = compose(renamed, request(measures))
    assert not old['problems'] and not new['problems'], (old['problems'], new['problems'])
    old_text, new_text = json.dumps(old, sort_keys=False), json.dumps(new, sort_keys=False)
    # the renamed set's template is the shipped one's with the words replaced, and nothing else changed (the new words are
    # unique to the renamed set, so putting the old ones back is exact)
    assert replaced(new_text, {new_word: old_word for old_word, new_word in {**FILE_WORDS, **PORT_WORDS}.items()}, prefixed=True) == old_text


def walk(value):
    """Every dict of a template, at any depth."""
    if isinstance(value, dict):
        yield value
        for v in value.values():
            yield from walk(v)
    elif isinstance(value, list):
        for v in value:
            yield from walk(v)


def test_the_steps_use_the_declared_include_operators_and_ports(libraries):
    _, renamed = libraries
    query = compose(renamed, request(['boundary_count_change']))['query']
    nodes = list(walk(query['steps']))
    assert {n['include'] for n in nodes if n.get('as') in ('draw', 'draw_trans')} == {'zz-level'}
    assert {n['operator'] for n in nodes if n.get('id') == 'split'} == {'zz_halve'}
    assert {n['operator'] for n in nodes if 'operator' in n} >= {'zz_verdict', 'zz_halve'}
    assert not {n['operator'] for n in nodes if 'operator' in n} & {'pair_contrast', 'split_half'}
    draw = next(n for n in nodes if n.get('as') == 'draw')
    assert draw['bind'] == {'matrices': 'matrices', 'zz_goal': 'zz_goal_matrix'}
    assert query['inputs']['zz_goal_matrix']['select']['samples'] == '$zz_goal_samples'
    assert 'depth_reference_matrix' not in query['inputs']
    block = next(n for n in nodes if n.get('id') == 'depth')
    assert block['outputs']['draws'] == 'draw.zz_draws'
    halves = next(n for n in nodes if n.get('id') == 'halves_draw')
    assert halves['for_values'] == {'zz_half': [1, 2]}
    assert halves['steps'][0]['in'] == {'zz_map': 'split_half_matrices'}
    assert halves['steps'][0]['params'] == {'zz_half': '$zz_half', 'zz_chroms': '$chroms'}


def test_the_default_comparison_is_the_declared_one(libraries):
    _, renamed = libraries
    from hicagent.planner.compose import Composer

    assert Composer(renamed).comparison(None) == Composer(renamed).comparison(FILE_WORDS['ordered_series'])
    with pytest.raises(ValueError, match='unknown comparison: ordered_series'):
        Composer(renamed).comparison('ordered_series')
