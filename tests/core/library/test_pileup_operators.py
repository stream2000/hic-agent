"""One operator per analysis (stage 2.5): the loop pileup, the on-diagonal pileup at sites and the stripe profile at one anchor
set are three operators that deliver into the folders measure_loops had, so the measures' tables keep their paths."""
import pytest

from tests.helpers.library import shipped

LOOP_ONLY = {'motif_class', 'center_window', 'min_distance', 'max_distance', 'backgrounds', 'pooled_control_readout', 'site_summary'}
SITE_ONLY = {'flip_negative_strand'}


def spec(name):
    return shipped().operators[name].spec


def test_measure_loops_is_three_operators():
    assert 'measure_loops' not in shipped().operators
    assert set(shipped().operators['loop_pileup'].methods) == {'cooltools', 'juicer_apa'}
    assert not shipped().operators['site_pileup'].methods and not shipped().operators['site_stripe_profile'].methods


def test_each_operator_has_the_parameters_of_its_own_analysis():
    loop, site, stripe = (set(spec(n)['params']) for n in ('loop_pileup', 'site_pileup', 'site_stripe_profile'))
    assert LOOP_ONLY <= loop and not SITE_ONLY & loop
    assert SITE_ONLY <= site and not LOOP_ONLY & site and 'method' not in site
    assert {'site_top_n', 'site_rank_column', 'site_summit_column', 'site_strand_column'} <= stripe and 'method' not in stripe
    assert spec('site_pileup')['params']['common_support']['default'] == 'pixel'
    assert 'pixel' not in spec('loop_pileup')['params']['common_support']['enum']


@pytest.mark.parametrize('name, slots', [('loop_pileup', {'matrices', 'expecteds', 'loops', 'motif_labels'}),
                                         ('site_pileup', {'matrices', 'expecteds', 'sites'})])
def test_the_inputs_of_each_pileup(name, slots):
    assert set(spec(name)['inputs']) == slots


def test_the_pileups_deliver_where_measure_loops_did():
    for name in ('loop_pileup', 'site_pileup'):
        method = shipped().operators[name]
        outputs = (method.methods['cooltools'].spec if method.methods else method.spec)['outputs']
        assert {k for k in outputs} == {'values', 'support', 'summary', 'cells'}
        assert all(f.startswith('result/measure_loops/*/') for k in outputs for f in outputs[k]['files'])
    assert shipped().operators['loop_pileup'].methods['juicer_apa'].spec['outputs']['summary']['files'][0].startswith('result/juicer_apa/')
    assert spec('site_stripe_profile')['outputs']['profiles']['files'] == ['result/site_stripe_profile']


def test_a_pileup_step_writes_the_tables_a_measure_names_under_the_old_folder():
    """Found by the replay of Q11: a delivered table `measure_loops/summary.tsv` was matched to steps by operator name, so after the
    split no step wrote it and the strength step's own summary and values were left out of the delivery."""
    from hicagent.compiler import writes
    library = shipped()
    for operator in ('loop_pileup', 'site_pileup'):
        assert writes(library, {'operator': operator, 'params': {}}, ('measure_loops', 'summary.tsv'))
        assert spec(operator)['delivery_folder'] == 'measure_loops'
    assert not writes(library, {'operator': 'site_stripe_profile', 'params': {}}, ('measure_loops', 'summary.tsv'))
    assert not writes(library, {'operator': 'expected', 'params': {}}, ('measure_loops', 'summary.tsv'))


def test_every_delivered_table_folder_is_an_operator_or_a_declared_delivery_folder():
    """The first path part of a delivered table names the operator that writes it (or its delivery_folder); a rename that
    leaves a folder behind is found here, not in a replay. Four folders are not operators: the plots and three virtual ones (the own-E1 and sign saddles are the saddle operator writing under another folder)."""
    library = shipped()
    folders = set(library.operators) | {op.spec.get('delivery_folder') for op in library.operators.values()}
    named = {d['table'].split('/', 1)[0] for q in library.queries.values() for d in q.get('delivers') or []
             if '/' in (d.get('table') or '')}
    assert named - folders <= {'plots', 'saddle_own_e1', 'saddle_sign', 'reference_track'}, sorted(named - folders)
