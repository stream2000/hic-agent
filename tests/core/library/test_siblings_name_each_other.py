"""STRP class: measures of one family that answer the same question name each other on their pages. Found on Q01: the
compartment_strength page never named compartment_strength_product (the paper's AA x BB / AB^2), so an agent asked for "compartment
strength" never saw it. "The same question" is read two ways: a user_says line of one that shares at least 3 content words and half
its words with a user_says line of the other, or a title whose content words are all inside the other's title. A page is what
describe shows (title, says, user_says, unit, primary, secondary, fixed, bias, baselines, qualifiers, catalog_note, notes, limits). Both pages must
name the other measure. The pairs below are the instances found and left open (listed in REPORT-STRP.md); the test fails on a new
instance and on a listed one that gets fixed."""
import itertools
import re

import yaml

from tests.helpers.library_tree import REPO

CORE = REPO / 'sets/core'
STOP = set('the a an of in is are was were to for and or on at by with after before between change changed changes how does do did has have '
           'there than that this it its be as from per what which when where whether any each more less not no into over under within across'.split())
PAGE = ('title', 'says', 'user_says', 'unit', 'primary', 'secondary', 'fixed', 'bias', 'baselines', 'qualifiers', 'catalog_note', 'notes')

# instances found 11-24 that name each other on one page at most; fixed only where the pair is STRP's (strength / product)
OPEN = {
    ('matrix_pearson_correlation', 'matrix_spearman_correlation'): 'two statistics of one question, a user picks one; neither page says the other exists',
    ('chromosome_pair_enrichment', 'trans_fraction'): 'chromosome_pair_enrichment names trans_fraction, trans_fraction does not name it back',
    ('loop_per_loop_change', 'loop_strength'): 'per-loop change and the aggregate strength are different questions that share words',
    ('compartment_contact_classes', 'compartment_strength_trans'): 'the corner means and the trans check share the AA/BB/AB words only',
}


def _stem(word):
    return re.sub(r'(ing|ed|es|s)$', '', word) if len(word) > 4 else word


def _tokens(text):
    return {_stem(w) for w in re.findall(r'[a-z][a-z0-9]+', str(text).lower()) if w not in STOP and len(w) > 2}


def _measures():
    out = {}
    for path in sorted((CORE / 'measures').glob('*.yaml')):
        d = yaml.safe_load(path.read_text())
        if d and d.get('kind') == 'measure':
            out[d['measure']] = d
    return out


def _families(measures):
    of = {}
    for path in (CORE / 'fragments').glob('*-family/fragment.yaml'):
        for step in yaml.safe_load(path.read_text())['steps']:
            if 'include' in step:
                of[step['include']] = path.parent.name
    families = {}
    for name, d in measures.items():
        if d.get('fragment') in of:
            families.setdefault(of[d['fragment']], []).append(name)
    return families


def _page(d):
    return ' '.join(str(d.get(k, '')) for k in PAGE) + ' ' + ' '.join(str(x.get('text', '')) for x in d.get('limits') or [])


def _same_question(a, b):
    for x in (_tokens(u) for u in a.get('user_says') or []):
        for y in (_tokens(u) for u in b.get('user_says') or []):
            if len(x & y) >= 3 and len(x & y) / len(x | y) >= 0.5:
                return True
    ta, tb = _tokens(a.get('title', '')), _tokens(b.get('title', ''))
    return len(ta) >= 2 and len(tb) >= 2 and (ta <= tb or tb <= ta)


def _unnamed(measures):
    found = {}
    for names in _families(measures).values():
        for a, b in itertools.combinations(sorted(names), 2):
            if not _same_question(measures[a], measures[b]):
                continue
            named = lambda x, y: re.search(rf'\b{y}\b', _page(measures[x]))
            if not (named(a, b) and named(b, a)):
                found[(a, b)] = (bool(named(a, b)), bool(named(b, a)))
    return found


def test_measures_of_one_family_that_answer_the_same_question_name_each_other():
    found = _unnamed(_measures())
    new = sorted(set(found) - set(OPEN))
    stale = sorted(set(OPEN) - set(found))
    assert not new, f'measures that answer the same question and do not both name the other: {new}'
    assert not stale, f'listed as open but now named (delete them from OPEN): {stale}'


def test_the_strength_pair_is_named_on_both_pages_and_the_gu_variant_names_the_product_measure():
    measures = _measures()
    assert re.search(r'\bcompartment_strength_product\b', _page(measures['compartment_strength']))
    assert re.search(r'\bcompartment_strength\b', _page(measures['compartment_strength_product']))
    variant = yaml.safe_load((CORE / 'variants/gu_saddle_deciles.yaml').read_text())
    assert 'compartment_strength_product' in variant['means']


def test_the_check_finds_a_planted_pair_that_does_not_name_each_other():
    measures = {'a': {'title': 'Loop width', 'says': 'x', 'user_says': ['loop width changed']},
                'b': {'title': 'Loop width per sample', 'says': 'x'}}
    assert _same_question(measures['a'], measures['b'])
    assert not re.search(r'\bb\b', _page(measures['a']))
