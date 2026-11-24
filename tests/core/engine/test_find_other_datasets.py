"""find names the other datasets registered beside the one it describes.

Found in the Q03 coverage run (11-22): the session registered two datasets (the series on hg19 and on hg38, the hg38 one with
early auxin time points the hg19 one lacks). Every tool takes dataset=<name> and defaults to the first, so the agent's
one find call described hg19 only and nothing on the page said another dataset exists: the registered early time series
appeared nowhere in the transcript. A page for one dataset now says which others its registry directory holds."""
import yaml

from hicagent import open_workspace

# the find call Q03's agent made (its tool_calls.tsv / transcript.jsonl), word for word
Q03_FIND = ('In HCT116 RAD21-mAC cells, how do loop domains disappear during six hours of auxin and return after washout, '
            'and what distinguishes the domains that recover fastest from those that recover slowest? '
            'Use the time-course Hi-C maps at 10–25 kb.')
# the conditions of the Q03 run's second registered dataset (rao2017_rad21_hg38: the early auxin points and the long washouts)
Q03_HG38_CONDITIONS = ['Auxin_20m', 'Auxin_240m', 'Auxin_40m', 'Auxin_60m', 'Auxin_6h', 'Washout_1080m', 'Washout_1440m',
                       'Washout_180m', 'Washout_20m', 'Washout_360m', 'Washout_40m', 'Washout_60m', 'Untreated']


def add_dataset(registry, name, assembly, species, conditions):
    """A second registry file in the toy registry's directory: the toy's samples renamed one per condition."""
    raw = yaml.safe_load((registry / 'toy.yaml').read_text())
    donors = list(raw['samples'].values())
    raw['assembly'], raw['species'] = assembly, species
    raw['samples'] = {f'{name}_{c}': {**donors[i % len(donors)], 'condition': c} for i, c in enumerate(conditions)}
    raw['conditions'] = {c: {'aliases': []} for c in conditions}
    raw['defaults'] = {}
    (registry / f'{name}.yaml').write_text(yaml.safe_dump(raw, sort_keys=False))


def page(project, question='Did the boundaries weaken?'):
    ws, _, assets, registry = project
    return ws.find(question)['page']


def test_find_names_the_other_registered_dataset_with_its_conditions(project):
    _, _, _, registry = project
    add_dataset(registry, 'rao2017_rad21_hg38', 'hg38', 'Homo sapiens', Q03_HG38_CONDITIONS)
    text = page(project, Q03_FIND)
    line = next(x for x in text.splitlines() if x.startswith('Other datasets registered here'))
    assert 'dataset=<name>' in line
    assert ('rao2017_rad21_hg38 (hg38, Homo sapiens; 13 samples; conditions Auxin_20m, Auxin_240m, Auxin_40m, Auxin_60m, Auxin_6h, '
            'Washout_1080m, Washout_1440m, Washout_180m, Washout_20m, Washout_360m, Washout_40m, Washout_60m, Untreated)') in line
    assert 'toy' not in line.split('): ', 1)[1]                  # not the dataset the page describes
    assert text.index(line) < text.index('Conditions:')          # said before the facts of this dataset


def test_a_registry_with_one_dataset_adds_nothing(project):
    ws, _, assets, registry = project
    assert 'Other datasets' not in page(project)
    # a registry given as one file has no neighbours either, whatever else its directory holds
    add_dataset(registry, 'series_hg38', 'hg38', 'Homo sapiens', ['Auxin_20m'])
    single = open_workspace('toy', root=ws.store.root.parent / 'workspace-single', assets_dir=assets, registry_dir=registry / 'toy.yaml')
    assert 'Other datasets' not in single.find('Did the boundaries weaken?')['page']


def test_find_counts_the_datasets_beyond_the_cap_and_the_conditions_beyond_theirs(project):
    _, _, _, registry = project
    for i in range(10):
        add_dataset(registry, f'set{i:02d}', 'hg38', 'Homo sapiens', [f'cond{k:02d}' for k in range(20)] if i == 0 else ['A'])
    line = next(x for x in page(project).splitlines() if x.startswith('Other datasets registered here'))
    assert line.count('(hg38, Homo sapiens;') == 8 and line.endswith('; … 2 more.')
    assert 'cond15, … (20 in all)' in line and 'cond16' not in line


def test_a_file_in_the_registry_directory_that_is_not_a_dataset_is_left_out(project):
    _, _, _, registry = project
    (registry / 'notes.yaml').write_text('remarks: not a registry\n')
    (registry / 'broken.yaml').write_text('samples: [unclosed\n')
    assert 'Other datasets' not in page(project)
