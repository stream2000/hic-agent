"""Class lint (4b lane AXIS, class "a choice among candidates made by a weak statistic, with no floor or margin").

The shipped default `compartment_axis: gc` took, per chromosome, the eigenvector with the largest |Spearman rho| with the orienting
track among E1-E3, whatever the size of that rho. With a weak track (pig gene density, |rho| 0.2-0.37 on both axes) the largest was
chosen by noise: it moved the A/B axis off E1 on chromosomes where E1 was the compartment (Q01). The class is the shape, not the
eigenvector: an operator picks one of several candidates because its score is the largest, and nothing says how large the score has
to be, or by how much it has to win.

The lint finds every such pick in the operators of the core and lab sets by syntax: a call of argmax / argmin / idxmax / idxmin /
nlargest / nsmallest, `argsort(-x)`, a builtin max / min with `key=`, or `sorted(..., key=lambda ...: -...)`. Each site must be
reviewed here with one verdict and a reason:

* floor        the pick has a floor or a margin before it, or the candidates already passed one (named);
* not_a_choice the pick does not choose a reading: a label, a descriptive flag, a tie-break inside a group that passed its test, a
               resource (coarsest resolution), a standard decoding;
* owned        a real member of the class that another lane owns; the owner is named;
* listed       a member that is not fixed and why (the score and the runner-up are reported beside, a label and no number);
* fixed        a member this lane fixed.

A new site, or a reviewed site that is gone, fails the test: add the verdict with its reason, so the next pick of "the largest of
several weak scores" is looked at once and says what keeps it from choosing noise."""
import ast
from pathlib import Path

import pytest
import yaml

from tests.helpers.library_tree import REPO

SETS = [REPO / 'sets' / name for name in ('core', 'lab')]
CHOICE_CALLS = {'argmax', 'argmin', 'idxmax', 'idxmin', 'nlargest', 'nsmallest'}

REVIEWED = {
    ('core', 'eigs_cis.py', 'choose_axis'): ('fixed', 'axis=gc stays as a named option (the strongest |rho|, no floor); the default axis=e1_unless_off_axis keeps E1 unless another vector beats it by axis_margin and either |rho_E1| < axis_floor (off axis) or |rho_k| >= axis_dominance x |rho_E1| (dominated: Q01 R3 9Y chr10, E1 0.1174 against E2 0.5389); test_axis_floor.py'),
    ('core', 'decay_derivative_peak.py', 'global_maximum'): ('owned', 'DECAY lane (Q05 b, L08): the global maximum, the same selection without reliability'),
    ('core', 'derivative_maxima.py', 'maxima_table'): ('owned', 'DECAY lane: marks the highest maximum as selected beside the reliable flag and prominence it computes'),
    ('core', 'loop_size_from_decay.py', 'peak'): ('owned', 'DECAY lane: the loop size is the highest slope in the range; the maxima table beside it carries the reliability'),
    ('core', 'loop_size_from_decay.py', 'maxima_of'): ('floor', 'only marks `selected` False when the highest value sits at an end of the range; every maximum keeps its prominence and reliable flag'),
    ('core', 'compartment_transition_tracks.py', 'merged'): ('floor', 'the candidates are the edge peaks and valleys that already passed their detection thresholds; the pick is the tie-break inside one merged group'),
    ('core', 'trans_gaussian_hmm.py', 'model_choice'): ('floor', 'the lowest criterion over the k tried is reported with a status (still_falling_at_k_hi / at k_lo, no_sweep): an edge minimum is not called a choice of k'),
    ('core', 'site_stripes.py', 'stripe_reach'): ('not_a_choice', 'the highest smoothed value is the start point of the fall, and it must be above the level or there is no distance (not_above_level)'),
    ('core', 'dihmm_domains.py', 'correct_states'): ('not_a_choice', 'the decoding of the HMM states: the state of largest posterior is the definition of the call'),
    ('core', 'eigenvector_gc_correlation.py', 'run'): ('not_a_choice', 'descriptive flag most_gc_correlated beside every eigenvector\'s own rho; nothing downstream is chosen by it'),
    ('core', 'similarity_groups.py', 'run'): ('not_a_choice', 'names the closest other condition as descriptive evidence beside the within and between scores'),
    ('core', 'similarity_groups.py', 'primary'): ('not_a_choice', 'the smallest sort key of a sample\'s labels: a deterministic order, not a score'),
    ('core', 'subcompartment_mapping.py', 'names'): ('listed', 'a class is named after the reference name of the largest Jaccard overlap (floor: any overlap above 0, no margin); the Jaccard score, the runner-up and its score and a status (shared_name when two classes take one name) are delivered beside, and the name is a label, not a value'),
    ('core', 'loop_list_check.py', 'run'): ('not_a_choice', 'reports the largest span and the spread of a list of loops: description of the lists, no reading is chosen'),
    ('core', 'matrix_qc.py', 'distance_resolution'): ('not_a_choice', 'the finest (else coarsest) resolution the file holds: a resource choice, not a statistic'),
    ('core', 'matrix_qc.py', 'composition_rows'): ('not_a_choice', 'the coarsest resolution of the file: a resource choice, not a statistic'),
    ('core', 'chromosome_pair_contacts.py', 'coarsest'): ('not_a_choice', 'the coarsest resolution group of the file: a resource choice, not a statistic'),
    ('core', 'hiccups_loops.py', 'prepare_cooler'): ('not_a_choice', 'the largest count of a cooler\'s resolutions: a resource choice'),
    ('core', 'replicate_concordance.py', 'h_for'): ('not_a_choice', 'the h of the nearest listed resolution (log distance, a table lookup)'),
    ('core', 'plot_region_map.py', '_representative'): ('not_a_choice', 'a plotting pick of the first valid bin'),
    ('core', 'map_resolution.py', 'search'): ('floor', 'the levels are walked coarse to fine, and the map resolution is the smallest bin size that passes min_contacts and min_fraction: the order is a sort of sizes, the pick has its thresholds'),
    ('core', 'measure_summary.py', '_rank_flags'): ('not_a_choice', 'ranks the rows of a summary by value to print their order; nothing is chosen by it'),
    ('core', 'cis_trans_probability.py', 'run'): ('not_a_choice', 'names each chromosome\'s highest and lowest trans partner by probability (Lieberman-Aiden 2009 Fig. 2A, a descriptive label); both probabilities are delivered beside and nothing downstream is chosen by it (4b F3)'),
    ('core', 'call_loops.py', '_thresholds_pandas3'): ('not_a_choice', 'cooltools\' own all-NA idxmin fallback for pandas 3, not a library choice'),
}


def _is_negated(node):
    return any(isinstance(n, ast.UnaryOp) and isinstance(n.op, ast.USub) for n in ast.walk(node))


def sites(path):
    """[(function, kind)] of every pick of the largest or smallest of several scores in one operator source."""
    out = []

    class Visitor(ast.NodeVisitor):
        def __init__(self):
            self.stack = []

        def visit_FunctionDef(self, node):
            self.stack.append(node.name)
            self.generic_visit(node)
            self.stack.pop()

        visit_AsyncFunctionDef = visit_FunctionDef

        def visit_Call(self, node):
            f = node.func
            name = f.attr if isinstance(f, ast.Attribute) else getattr(f, 'id', None)
            kind = None
            if name in CHOICE_CALLS:
                kind = name
            elif name in ('max', 'min') and any(k.arg == 'key' for k in node.keywords):
                kind = f'{name}(key=)'
            elif name == 'argsort' and node.args and isinstance(node.args[0], ast.UnaryOp) and isinstance(node.args[0].op, ast.USub):
                kind = 'argsort(-x)'
            elif name == 'sorted' and any(k.arg == 'key' and _is_negated(k.value) for k in node.keywords):
                kind = 'sorted(key=-x)'
            if kind:
                out.append((self.stack[-1] if self.stack else '<module>', kind))
            self.generic_visit(node)

    Visitor().visit(ast.parse(path.read_text()))
    return out


def found():
    seen = {}
    for root in SETS:
        for path in sorted((root / 'operators').glob('*.py')):
            for function, kind in sites(path):
                seen.setdefault((root.name, path.name, function), set()).add(kind)
    return seen


def test_every_pick_of_the_largest_of_several_scores_is_reviewed_with_its_floor_or_its_reason():
    seen = found()
    new = sorted(set(seen) - set(REVIEWED))
    assert not new, ('a choice of the largest or smallest of several scores that no one reviewed: say whether a floor or a margin '
                     'keeps it from choosing noise (floor), why it is not a choice of a reading (not_a_choice), or who owns it '
                     f'(owned / listed), in REVIEWED of this file: {new}')
    gone = sorted(set(REVIEWED) - set(seen))
    assert not gone, f'reviewed sites that no longer exist, delete their entries: {gone}'


def test_the_verdicts_are_the_five_and_each_has_a_reason():
    for key, (verdict, reason) in REVIEWED.items():
        assert verdict in {'floor', 'not_a_choice', 'owned', 'listed', 'fixed'}, key
        assert len(reason) > 20, key


def test_the_lint_sees_the_old_default_pick_in_a_planted_source(tmp_path):
    """The mutation: the pick of the first era of the axis rule, as it was written, is found by the syntax rule."""
    planted = tmp_path / 'op.py'
    planted.write_text('import numpy as np\n\ndef gc_axis(rho, axis):\n    return int(np.argsort(-np.abs(rho))[0]) if axis == "gc" else 0\n')
    assert sites(planted) == [('gc_axis', 'argsort(-x)')]
    planted.write_text('def top(frame):\n    return frame.score.idxmax()\n\ndef name(scores):\n    return sorted(scores, key=lambda n: (-scores[n], n))[0]\n')
    assert sites(planted) == [('top', 'idxmax'), ('name', 'sorted(key=-x)')]


def test_the_verdict_of_choose_axis_names_the_dominance_clause_and_the_operator_declares_it():
    """AXIS2 (Q01 R3): a weak-choice verdict that only names the floor let a dominated E1 (0.1174 against 0.5389) through."""
    verdict, why = REVIEWED[('core', 'eigs_cis.py', 'choose_axis')]
    assert verdict == 'fixed' and 'axis_dominance' in why and 'axis_floor' in why and 'axis_margin' in why
    spec = yaml.safe_load((SETS[0] / 'operators' / 'structure_overview.yaml').read_text())['operators']['compartment_call']['params']
    assert spec['axis_dominance']['default'] == 2.0 and 'library choice' in spec['axis_dominance']['basis']
