"""Equal-depth targets: each chromosome's lowest cis contacts among the compared maps, matched with or without 'chr'
(an archived map named '1' beside reprocessed ones named 'chr1'), given under each map's own spelling; maps with one
spelling get the targets they always got. Synthetic tables only."""
import csv

from hicrun import maps


def _depth(tmp_path, maps):
    depth = {}
    for name, rows in maps.items():
        path = tmp_path / f'{name}.tsv'
        with open(path, 'w', newline='') as h:
            w = csv.writer(h, delimiter='\t')
            w.writerow(['chrom', 'cis_contacts'])
            w.writerows(rows)
        depth[name] = {'chroms_table': str(path)}
    return depth


def test_targets_match_chromosomes_with_or_without_chr(tmp_path):
    depth = _depth(tmp_path, {'old': [('1', 500), ('2', 300), ('MT', 9)], 'new': [('chr1', 400), ('chr2', 350),
                                                                                 ('chrM', 7), ('chrUn', 5)]})
    assert maps.target_size(maps.targets(depth, ['old', 'new'])) == (707, 3)
    assert maps.targets(depth, ['old', 'new']) == {'1': 400, 'chr1': 400, '2': 300, 'chr2': 300, 'MT': 7, 'chrM': 7}


def test_targets_of_maps_with_one_spelling_are_as_before(tmp_path):
    depth = _depth(tmp_path, {'a': [('chr1', 500), ('chr2', 300)], 'b': [('chr1', 400), ('chr2', 350), ('chrY', 3)]})
    assert maps.targets(depth, ['a', 'b']) == {'chr1': 400, 'chr2': 300}
