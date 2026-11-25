"""E1 item 2: a measure whose question belongs to another catalog group is listed there too (composition.yaml `also_in`), once in
find's and catalog's lists and in a keyword hit; and a static class lint: a measure whose title or user_says names a group it is
neither in nor cross-listed under is a failure unless it is on the small allowlist below, with the reason.
Item 4: superdomain, superloop and megadomain route to the three contact measures."""
import re

import pytest

from hicagent.catalog import Catalog
from hicagent.finding import listing_module
from tests.helpers.engine import toy_workspace

# A genuine non-member: (measure, group) -> why a mention of the group's word does not make the measure answer that group's question.
ALLOWED = {
    ('boundary_class_transition', 'compartment'): 'a boundary method: boundary classes by what the A/B compartment does at them',
    ('boundary_transition_relation', 'compartment'): 'a boundary method: boundaries against A/B compartment transitions',
    ('boundary_insulation_change', 'domain'): 'insulation at boundaries, not a domain call or strength',
    ('compartment_boundary_sharpness', 'boundary'): 'a compartment method (loop-spanned compartment boundaries), not TAD boundary calling',
    ('compartment_boundary_sharpness', 'domain'): 'same: the boundaries are compartment boundaries, no domains are read',
    ('compartment_boundary_sharpness', 'loop'): 'same: loops only span the compartment boundary, none is called or scored',
    ('contact_correlation_map', 'compartment'): 'the plaid map to look at, nothing tested; no compartment is called',
    ('custard_boundary_class_annotation_enrichment', 'loop'): 'enrichment of boundary classes; peak loops are only an annotation',
    ('decay_curve', 'loop'): 'reads a loop-size signature off P(s); no loop is called or scored',
    ('decay_slope', 'loop'): 'same: the P(s) slope, no loop is called or scored',
    ('differential_contacts', 'compartment'): 'its title says it is not A/B compartment switching',
    ('dihmm_domains', 'directionality'): 'calls domains from the DI; the directionality group is the DI track itself',
    ('directionality_index', 'domain'): 'its title says it is not a domain call',
    ('directionality_index_profile', 'boundary'): 'a DI profile around positions given by the caller (TAD borders are one example)',
    ('domain_retention_overlap', 'boundary'): 'its title says domains are matched as intervals, not by boundary position',
    ('e1_signal_correlation', 'compartment'): 'compartments group the bins for another quantity (a 1D signal), none is called',
    ('expression_by_compartment', 'compartment'): 'compartments group the genes for another quantity (expression), none is called',
    ('expression_change_by_compartment_switch', 'compartment'): 'same: expression change of genes grouped by compartment switch',
    ('signal_by_compartment', 'compartment'): 'compartments group the bins for another quantity (a 1D signal), none is called',
    ('signal_by_compartment', 'boundary'): 'the boundaries are those of labelled intervals, not TAD boundaries',
    ('feature_association', 'domain'): 'association of any two per-object quantities; domains are one example',
    ('region_contact_counts', 'domain'): 'counts the contacts of any region the caller names (a domain is one; megadomain routes it)',
    ('site_insulation', 'boundary'): 'pileup at 1D sites the caller gives; boundaries are one example of a site set',
    ('site_insulation', 'loop'): 'its user_says say it is not on loops',
}


@pytest.fixture(scope='module')
def world(tmp_path_factory):
    """(workspace, library, listing module, catalog), built once: the toy workspace on the core set takes ~30 s to open."""
    ws = toy_workspace(tmp_path_factory.mktemp('catalog_cross_listing'))
    lib = ws.library()
    return ws, lib, listing_module(lib), Catalog(lib)


# Group names that are ordinary nouns of the whole library ("contact map", "site", "qc"), not a topic a question is asked about.
GENERIC_GROUPS = {'map', 'site', 'qc', 'integration'}


def _forms(word):
    return {word, word + 's', word + 'es', word[:-1] + 'ies' if word.endswith('y') else word}


def raw_hits(cat):
    """[(measure, group)]: the measure's title or user_says names a one-word topic group (boundary, loop ...) while the measure is in no
    group named for that word (its own family `compartment-domain` is named for compartment) and is not cross-listed there."""
    groups, _, reg = cat._catalog_groups(cross_listed=True)
    topics = [g for g in groups if re.fullmatch(r'[a-z]+', g) and g not in GENERIC_GROUPS]
    where = {}
    for g, names in groups.items():
        for n in names:
            where.setdefault(n, []).append(g)
    hits = []
    for name, in_groups in where.items():
        m = reg[name]
        text = ' '.join([m.get('title') or '', *cat.user_says(m)]).lower().replace('_', ' ')
        for group in topics:
            if any(group in re.split(r'[-_]', g) for g in in_groups):
                continue
            if any(re.search(r'(?<![a-z0-9])' + re.escape(w) + r'(?![a-z0-9])', text) for w in _forms(group)):
                hits.append((name, group))
    return sorted(hits)


def test_class_lint(world):
    """A measure whose title or user_says names a topic group it is neither in nor cross-listed under is on ALLOWED with a reason."""
    cat = world[3]
    hits = raw_hits(cat)
    new = [h for h in hits if h not in ALLOWED]
    assert not new, 'cross-list these in composition.yaml also_in if they answer the group\'s question, else add them to ALLOWED with a reason:\n' + \
        '\n'.join(f'{a} -> {b}: ' + (cat.registry()[a].get('title') or '') for a, b in new)
    stale = [h for h in ALLOWED if h not in hits]
    assert not stale, f'ALLOWED entries that no longer hit (delete them): {stale}'
    assert all(ALLOWED.values())


def test_the_cross_listed_measure_is_a_row_of_the_boundary_group_and_keeps_its_own(world):
    ws, lib, module, cat = world
    own = cat._catalog_groups()[0]
    listed = cat._catalog_groups(cross_listed=True)[0]
    assert 'tadcompare_boundary_classes' in own['tadcompare'] and 'tadcompare_boundary_classes' not in own['boundary']
    assert {'tadcompare_boundary_classes'} <= set(listed['boundary']) and 'tadcompare_boundary_classes' in listed['tadcompare']
    first = module.compact(lib, ws.dataset, budget=10 ** 7)   # the whole list, not the one-line-per-family fold
    groups, current = {}, None
    for line in first:
        if re.fullmatch(r'\[[^\]]+\]', line):
            current = line[1:-1]
        elif current and line.startswith('- tadcompare_boundary_classes'):
            groups.setdefault(current, []).append(line)
    assert set(groups) == {'boundary', 'tadcompare'}, groups
    page = module.listing(lib, ws.dataset, 'measures', family='boundary')
    assert page.count('- tadcompare_boundary_classes |') == 1


def test_a_keyword_hit_counts_the_cross_listed_measure_once(world):
    ws, lib, module, _ = world
    page = module.listing(lib, ws.dataset, 'measures', keywords=['TADCompare'])
    assert page.count('- tadcompare_boundary_classes |') == 1 and '[TADCompare] 1 hit ' in page
    assert len(module.search(lib, ws.dataset, 'TADCompare differential boundaries')) == len({n for n, _ in module.search(lib, ws.dataset, 'TADCompare differential boundaries')})


def test_superdomain_superloop_megadomain_route_to_the_three_contact_measures(world):
    ws, lib, module, _ = world
    for word in ('superdomain', 'superloop', 'megadomain'):
        page = module.listing(lib, ws.dataset, 'measures', keywords=[word])
        assert 'no hit' not in page, word
        for name in ('interval_class_contacts', 'site_pair_contacts', 'region_contact_counts'):
            assert f'- {name} |' in page, (word, name)
