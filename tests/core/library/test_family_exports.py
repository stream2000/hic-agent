"""Class "a table a fragment computes is never exported by the family that carries its measure, so it is never delivered" (4b lane DECAY,
from interaction lane A's export lint, t3/dev-redesign-ux1 5126200b3 test_readings_beside_parity.py::
test_an_output_an_option_switches_on_is_exported_by_each_family_that_exports_the_rest_of_its_measure).

Only the export check is ported (the rest of lane A's file needs its summary helpers). It is widened from the
option-gated outputs to every output: a measure lists (fragment, output) in `output` / `secondary_outputs`; a family fragment that
includes that fragment and re-exports some of the measure's outputs must re-export all of them, or the table is computed and not
delivered (Q01: the option's table; Q05/DECAY: decay-family chrom_slopes / chrom_bins / chrom_fractions, decay-curve-family maxima).
A family that exports none of a measure's outputs (a consumer of it) is not asked. Outputs behind `when`, `needs_control` or `readers`
are the measure's own switches and are not asked of a family.

OTHER_LANES lists the gaps the lint found outside the decay fragments (interaction lane D's, not touched here): the test fails
when one of them is fixed (delete the entry) and when a new one appears."""
import glob
import os

import yaml

from tests.helpers.library_tree import REPO

CORE = REPO / 'sets/core'
MEASURES = {os.path.basename(f)[:-5]: yaml.safe_load(open(f)) for f in sorted(glob.glob(str(CORE / 'measures/*.yaml')))}
FRAGMENTS = {os.path.basename(os.path.dirname(f)): yaml.safe_load(open(f)) for f in glob.glob(str(CORE / 'fragments/*/fragment.yaml'))}
DECAY = {'decay-family', 'decay-curve-family', 'decay-ratio', 'decay-slope', 'decay-curves', 'balanced-decay-curve'}
# (measure, family, 'alias.output') gaps outside the decay fragments, found by this lint on the 4b DECAY base. Interaction lane D has
# since closed the compartment-family sharpness.tracks, adjacent_steps and subcompartments.model_choice and the qc-family merge_labels
# (batch 7); what is left: the expression-change-by-switch entries are a consumer family that exports the part it needs (not a gap).
OTHER_LANES = {
    ('compartment_switching', 'expression-change-by-switch', 'switching.adjacent_steps'),
    ('compartment_switching', 'expression-change-by-switch', 'switching.class_switches'),
    ('compartment_switching', 'expression-change-by-switch', 'switching.pairs'),
    ('compartment_switching', 'expression-change-by-switch', 'switching.segments'),
    ('compartment_switching', 'expression-change-by-switch', 'switching.sign_agreement'),
    ('pc1_correlation', 'expression-change-by-switch', 'switching.pairs'),
}


def exports(fragment):
    return {o['from'] for o in (fragment.get('outputs') or {}).values() if isinstance(o, dict)}


def gaps(measures=None, fragments=None):
    measures, fragments = measures or MEASURES, fragments or FRAGMENTS
    missing = set()
    for family, spec in fragments.items():
        alias = {s['include']: s['as'] for s in spec.get('steps') or [] if isinstance(s, dict) and 'include' in s}
        exported = exports(spec)
        for name, m in measures.items():
            entries = [e for e in [{'fragment': m.get('fragment'), 'output': m.get('output')}, *(m.get('secondary_outputs') or [])]
                       if e.get('fragment') in alias and e.get('output') and not e.get('needs_control') and not e.get('readers')
                       and 'when' not in e]
            ref = lambda e: f"{alias[e['fragment']]}.{e['output']}"
            if any(ref(e) in exported for e in entries):
                missing |= {(name, family, ref(e)) for e in entries if ref(e) not in exported}
    return missing


def test_a_family_that_exports_part_of_a_measure_exports_all_of_it_in_the_decay_fragments():
    found = gaps()
    decay = {g for g in found if g[1] in DECAY}
    assert decay == set(), sorted(decay)


def test_the_gaps_outside_the_decay_fragments_are_the_listed_ones():
    found = {g for g in gaps() if g[1] not in DECAY}
    assert found == OTHER_LANES, {'new': sorted(found - OTHER_LANES), 'fixed': sorted(OTHER_LANES - found)}


def test_the_lint_finds_a_new_instance():
    fragments = {'inner': {'outputs': {'a': {'from': 'x.a'}, 'b': {'from': 'x.b'}, 'c': {'from': 'x.c'}}},
                 'family': {'steps': [{'include': 'inner', 'as': 'in'}], 'outputs': {'a': {'from': 'in.a'}}}}
    measures = {'m': {'fragment': 'inner', 'output': 'a', 'secondary_outputs': [{'fragment': 'inner', 'output': 'b'},
                                                                                {'fragment': 'inner', 'output': 'c', 'when': '$x'}]}}
    assert gaps(measures, fragments) == {('m', 'family', 'in.b')}                    # b is lost; c is the measure's own switch
    fragments['family']['outputs']['b'] = {'from': 'in.b'}
    assert gaps(measures, fragments) == set()
    assert gaps({'m': {'fragment': 'inner', 'output': 'a'}}, {'family': {'steps': [{'include': 'inner', 'as': 'in'}], 'outputs': {}}}) == set()
