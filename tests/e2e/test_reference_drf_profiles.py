"""The optional reference-DRF profiles branch: what turns it on (several compiles, too heavy for core; the default-off plan is
in core test_reference_drf). The samples are toy .hic maps: the chain's PC1 reads a .hic through the CustardPy image (D136),
so these compile and do not run. The run that compared the proximity table with and without the profiles, on toy coolers,
was removed with that change: nothing in it depends on the PC1 producer, and a run needs the image and a real .hic."""
from hicagent.compiler import compile_query
from tests.core.library.test_reference_drf import hic_only
from tests.helpers.engine import toy_workspace


def test_profiles_switch_named_samples_and_standard_roles_choose_the_sample_pc1(tmp_path):
    def group_samples(raw):
        hic_only(tmp_path, raw)
        for name, sample in raw['samples'].items():
            sample['table'] = {'group': 'others' if name.startswith('C') else 'cohesin_and_loaders'}
            sample['perturbation_target'] = {'T1': ['RAD21'], 'T2': ['NIPBL']}.get(name, ['none'])

    ws = toy_workspace(tmp_path, group_samples)
    library = ws.library()
    params = {'reference_samples': ['C1'], 
              'measures': ['reference_drf_transition_profiles']}
    explicit_groups = {'treated_groups': ['cohesin_and_loaders'], 'comparison_groups': ['others']}

    def plan(**kwargs):
        result = compile_query(library, ws.dataset, ws.store, 'reference-drf-segments', params={**params, **kwargs})
        assert not result['errors'] and not result['needs'], result['errors'] or result['needs']
        return result

    def sample_pc1_jobs(receipt):
        return sum(step['reuse']['total'] for step in receipt['steps']
                   if step['operator'] == 'compartment_call' and step['for_each'])

    # standard roles: off by default, the representatives when on; explicit groups: every compared sample when on
    for groups, count in (({}, 2), (explicit_groups, 3)):
        assert sample_pc1_jobs(plan(**groups)) == 0
        on = plan(**groups, transition_profiles=['enabled'])
        assert sample_pc1_jobs(on) == count
        assert any(s['operator'] == 'reference_drf_profiles' for s in on['steps'])
        assert {'tracks', 'profiles'}.isdisjoint(on['not_produced'])
    # naming pc1_samples asks for the branch (enabled_by), and the plan records why
    named = plan(**explicit_groups, pc1_samples=['T2'])
    assert sample_pc1_jobs(named) == 1
    assert named['how']['switched_on_by'] == {'transition_profiles': 'pc1_samples'}
    # an explicit off wins over the named samples
    assert sample_pc1_jobs(plan(**explicit_groups, pc1_samples=['T2'], transition_profiles=[])) == 0
