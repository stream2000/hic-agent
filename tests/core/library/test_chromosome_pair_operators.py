"""One operator per analysis (stage 2.5): chromosome_pair_contacts is the chromosome-pair observed / expected and the trans
fraction; the raw contact probability per bp^2 (cis distance bands and trans pairs) is cis_trans_probability."""
from tests.helpers.library import shipped


def spec(name):
    return shipped().operators[name].spec


def test_the_pair_operator_and_the_probability_operator_are_two_operators():
    assert not shipped().operators['chromosome_pair_contacts'].methods and not shipped().operators['cis_trans_probability'].methods
    pairs, probability = spec('chromosome_pair_contacts')['params'], spec('cis_trans_probability')['params']
    assert 'method' not in pairs and 'method' not in probability
    assert 'cis_chroms' not in pairs and 'cis_distance_bin_width' not in pairs
    assert {'chroms', 'cis_chroms', 'cis_distance_bin_width'} <= set(probability)
    assert set(spec('chromosome_pair_contacts')['inputs']) == set(spec('cis_trans_probability')['inputs']) == {'matrices'}


def test_the_delivery_folders_stay():
    assert [f for o in spec('chromosome_pair_contacts')['outputs'].values() for f in o['files']] == [
        'result/chromosome_pairs/pairs.parquet', 'result/chromosome_pairs/chromosomes.parquet']
    assert all(f.startswith('result/cis_trans_probability/') for o in spec('cis_trans_probability')['outputs'].values() for f in o['files'])
