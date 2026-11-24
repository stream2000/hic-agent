"""4b lane D, the class checks (COMMON-RULES "Class rule"): each walks the whole shipped library, so a new instance of the class fails here.

- D1/D6: a measure that sits in a family whose operators produce a quality-judged object (`facts:` of quality.yaml) declares a
  `summary:`, the only place `rests_on` / `quality_unchecked` and the leave-out of units that fail a required fact are carried; and
  every requirement whose consequence is `unchecked` declares the leave-out (`sensitivity: leave_out`) or says why it cannot.
- Cite: no measure cites the GC rule of the orientation to a paper that states no sign rule (Lieberman-Aiden 2009 gives the A/B
  sign by the eigenvector, not by GC); it is Open2C 2024 / Imakaev 2012.
"""
import yaml
import pytest

from tests.helpers.library_tree import library_tree

# measures of a carrier family that have no summary, with why they are not members
NO_SUMMARY = {
    'open_chromatin_index': 'a local/distal contact ratio of the OCI family: its bin_signal fact (finite_fraction) is a refuse requirement, '
                            'and it carries no per-unit table a leave-out could drop (reported to the lead; the OCI family is not lane D)',
}
# measures whose GC source cites a paper that states no GC rule, with why they are not fixed here
GC_CITE_PENDING = {
    'compartment_strength': 'its file belongs to the lane A follow-up (saddle operators); reported to the lead',
}
# requirements with consequence `unchecked` that carry no leave-out, with why
NO_LEAVE_OUT = {}


@pytest.fixture(scope='module')
def tree():
    return library_tree(())


@pytest.fixture(scope='module')
def registry(tree):
    from hicagent.library import load
    from hicagent.planner.compose import Composer
    composer = Composer(load(tree))
    return composer, composer.registry()


def _operators_of(tree, fragment, seen=None):
    seen = set() if seen is None else seen
    if fragment in seen:
        return set()
    seen.add(fragment)
    path = tree / 'fragments' / fragment / 'fragment.yaml'
    if not path.exists():
        return set()
    out = set()
    for step in yaml.safe_load(path.read_text()).get('steps') or []:
        if 'operator' in step:
            out.add(step['operator'])
        if 'include' in step:
            out |= _operators_of(tree, step['include'], seen)
    return out


def test_every_measure_in_a_family_that_produces_a_judged_object_has_a_summary_to_carry_rests_on(tree, registry):
    composer, measures = registry
    quality = yaml.safe_load((tree / 'quality.yaml').read_text())
    carriers = {where.split('.')[0] for where in quality['facts']}
    assert {'compartment_call', 'trans_gaussian_hmm'} <= carriers
    without, seen = [], 0
    for name, measure in sorted(measures.items()):
        if measure.get('kind') != 'measure' or not measure.get('fragment'):
            continue
        family = composer._family_of_measure(name, measures)
        ops = _operators_of(tree, measure['fragment']) | (_operators_of(tree, family + '-family') if family != 'NO_FAMILY' else set())
        if not ops & carriers:
            continue
        seen += 1
        if not measure.get('summary') and name not in NO_SUMMARY:
            without.append(name)
    assert seen > 20, seen
    assert not without, f'measures of a family with a judged object but no summary (rests_on has nowhere to go): {without}'
    assert all(reason for reason in NO_SUMMARY.values())


def test_every_requirement_that_leaves_a_failing_unit_in_says_how_the_number_looks_without_it(tree):
    quality = yaml.safe_load((tree / 'quality.yaml').read_text())
    missing = [r['id'] for r in quality['requires'] if r['consequence'] == 'unchecked'
               and r.get('sensitivity') != 'leave_out' and r['id'] not in NO_LEAVE_OUT]
    assert not missing, f'requirements that flag a unit but give no leave-out: {missing}'


def _cited(source):
    for s in (source if isinstance(source, list) else [source] if source else []):
        if isinstance(s, dict) and s.get('paper'):
            yield from (s['paper'] if isinstance(s['paper'], list) else [s['paper']])


def test_the_gc_orientation_is_cited_to_open2c_and_imakaev_never_to_a_paper_with_no_gc_rule(registry):
    _, measures = registry
    wrong, seen = [], 0
    for name, measure in sorted(measures.items()):
        axis = (measure.get('readings') or {}).get('orientation_track') or {}
        gc = next((o for o in axis.get('options') or [] if o['name'] == 'gc'), None)
        param = (measure.get('parameters') or {}).get('orientation_track')
        for label, source in (('parameter', param and param.get('source')), ('reading', gc and gc.get('source'))):
            if source is None:
                continue
            seen += 1
            papers = set(_cited(source))
            if 'lieberman_aiden2009' in papers and name not in GC_CITE_PENDING:
                wrong.append(f'{name} {label}')
            elif name not in GC_CITE_PENDING:
                assert {'open2c2024', 'imakaev2012'} <= papers, (name, label, papers)
    assert seen >= 20, seen
    assert not wrong, f'GC orientation cited to Lieberman-Aiden 2009, which states no GC rule: {wrong}'
