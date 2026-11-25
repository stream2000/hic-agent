"""Class "cluster labels are named by position or order, not by the data's profile" (4b lane SUBC; Q15 L48 / L49: the subcompartment
classes were C1..C5 by decreasing mean E1, so an answer could read their order as the paper's B2 or B3).

Library-wide checks that fail on a new instance:
1. every operator that numbers the classes it makes by their rank (an f-string of one letter and a rank, `f"C{rank}"`) is listed in
   POSITIONAL below with the measure that profiles its classes on the data's marks; that measure must exist and read the
   classes from the measure that delivers them (`bind_inputs`);
2. every operator whose class labels come from the data itself (sign, direction, a reference partition) is listed in
   NAMED_BY_DATA with the reason, so a new positional labeller is not mistaken for one of them;
3. every naming rule of class_profile carries the paper text it comes from, and no rule names a class by an order, a count or a label."""
import ast

import yaml

from tests.helpers.library import SET, operator_module

# operator -> (the measure that delivers its classes, the measure that profiles them)
POSITIONAL = {
    'trans_gaussian_hmm': ('subcompartment_states', 'subcompartment_profile'),
}
# Operators whose source has the pattern but whose label is not the name of a class; each is a stated non-member.
NOT_CLASS_NAMES = {
    'chromhmm_overlap_enrichment': 'S{i} is a temporary alias of the caller\'s own class name, mapped back after the tool runs',
    'eigenvector_gc_correlation': 'E{k} is the k-th eigenvector of a decomposition (an axis, not a class)',
}
# Operators that name their classes by something the data says, not by rank; each is a stated non-member.
NAMED_BY_DATA = {
    'dihmm_domains': 'states ranked by the observed DI mean and named upstream / neutral / downstream: the name is the sign of the data',
    'compartment_call': 'A and B by the sign of E1 oriented on GC or gene density: the name is a correlation with a registered track',
    'scc_cluster': 'groups of samples proposed from 1 - SCC; numbered, named nothing, and a proposal independent of any biological class',
    'subcompartment_mapping': 'A or B by the sign of E1; a name only from a registered reference partition the caller supplies',
}


def positional_labels(source):
    """Names of the f-strings in a source of the form f"<one letter>{rank}" (a letter and a rank or index variable)."""
    found = []
    for node in ast.walk(ast.parse(source)):
        if not isinstance(node, ast.JoinedStr) or len(node.values) != 2:
            continue
        text, value = node.values
        if (isinstance(text, ast.Constant) and isinstance(text.value, str) and len(text.value) == 1 and text.value.isalpha()
                and isinstance(value, ast.FormattedValue) and isinstance(value.value, ast.Name) and value.value.id in {'rank', 'index', 'i', 'k'}):
            found.append(f'{text.value}{{{value.value.id}}}')
    return found


def problems(operators, measures, positional=POSITIONAL, exempt=NOT_CLASS_NAMES):
    """`operators` {name: source}, `measures` {name: spec}: the positional labellers that have no profiling measure."""
    out = []
    for name, source in operators.items():
        if not positional_labels(source) or name in exempt:
            continue
        if name not in positional:
            out.append(f'{name}: numbers its classes by rank ({positional_labels(source)}) and no measure profiles them; list it in POSITIONAL with its profiling measure')
            continue
        delivering, profiling = positional[name]
        spec = measures.get(profiling)
        if spec is None:
            out.append(f'{name}: the profiling measure {profiling} does not exist')
            continue
        bound = [b['from'].split('.', 1)[0] for b in (spec.get('bind_inputs') or {}).values()]
        if delivering not in bound:
            out.append(f'{name}: {profiling} does not read the classes of {delivering} (bind_inputs from {bound})')
    return out


def shipped_sources():
    return {path.stem: path.read_text() for path in sorted((SET / 'operators').glob('*.py'))}


def shipped_measures():
    return {path.stem: yaml.safe_load(path.read_text()) for path in sorted((SET / 'measures').glob('*.yaml'))}


def test_every_operator_that_numbers_its_classes_by_rank_has_a_profile_reading():
    assert problems(shipped_sources(), shipped_measures()) == []


def test_the_non_members_exist_and_the_ones_named_by_data_do_not_number_classes_by_rank():
    sources = shipped_sources()
    for name in NAMED_BY_DATA:
        assert name in sources, f'{name} is listed as named by the data but is not an operator'
        assert not positional_labels(sources[name]), f'{name} numbers classes by rank: move it to POSITIONAL'
    for name in NOT_CLASS_NAMES:
        assert name in sources and positional_labels(sources[name]), f'{name} no longer has the pattern: remove it from NOT_CLASS_NAMES'


def test_the_checker_finds_a_new_positional_labeller_and_a_profile_that_reads_the_wrong_measure():
    source = 'labels = {i: f"K{rank}" for rank, i in enumerate(order, start=1)}'
    assert positional_labels(source) == ['K{rank}']
    assert positional_labels('x = f"{rank}"; y = f"chr{n}"; z = f"S{name}"') == []
    assert problems({'new_clusterer': source}, {}) != []
    measures = {'profile': {'bind_inputs': {'segments': {'from': 'other_measure.segments'}}}}
    assert problems({'new_clusterer': source}, measures, {'new_clusterer': ('states', 'profile')}) != []
    measures = {'profile': {'bind_inputs': {'segments': {'from': 'states.class_segments'}}}}
    assert problems({'new_clusterer': source}, measures, {'new_clusterer': ('states', 'profile')}) == []


def test_every_naming_rule_of_the_profile_has_its_paper_text_and_names_by_marks_only():
    module = operator_module('class_profile')
    for name, rule in module.RULES.items():
        assert rule['source'].strip(), f'{name}: no paper text'
        assert rule['side'] in ('A', 'B') and rule['requires'], f'{name}: a rule needs a side and at least one mark'
        for feature, direction in [*rule['requires'], *rule.get('forbids', [])]:
            assert direction in ('up', 'down', 'not_up'), f'{name}: {direction}'
            assert feature in ('h3k27me3', 'h3k36me3', 'h3k9me3', 'nad', 'lamina') or feature.startswith(('repli_', 'h3k')), \
                f'{name}: {feature} is not a mark a track can measure'
    assert module.A_SOURCE.strip() and set(module.A_PAIR_FEATURES) == {'h3k9me3', 'repli_s2'}
