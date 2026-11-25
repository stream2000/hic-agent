"""ANSWER.md names a reading by what it is, and says a leave-one-out family in one line (9f items 4 and 5, from Q01 EC-ly1/ly2).

Item 4: the lines read `reading "e1_grouping:sign"`, so nothing said which one is the paper's AA x BB / AB^2 on each map's own A/B
classes (Gu 2026). A reading line gives the name the cards give it (the option's short or its says, and its source), then the
tag in brackets for grep. Class lint: every reading line of every measure of the library has a name that is not the tag.
Item 5: a leave-one-out reading per sample made the sheet 22.5k / 18.8k. One line per measure for all of them: how many,
whether any verdict differs from the primary (naming the sample that flips it), the tables. Any axis with more than
GROUPED_AFTER readings is one line too (a declared axis has at most two alternatives in the library, so more come from the data)."""
import csv
import re

import yaml

from hicagent import layered
from tests.helpers.library_tree import REPO

LEVEL = ['measure', 'reading', 'row_kind', 'quantity', 'region', 'condition', 'n', 'value', 'unit', 'branch', 'depth_seed', 'flags']
CONTRAST = ['measure', 'reading', 'row_kind', 'quantity', 'region', 'reference', 'condition', 'effect', 'ci_low', 'ci_high', 'p',
            'today_verdict', 'today_margin', 'today_noise', 'branch', 'depth_seed', 'flags']
LEFT_OUT = [f'leave_out:without_{s}' for s in ('6M_1', '6M_2', '9Y_1', '9Y_2', 'E70_2')]
PAIRS = (('Young adult', 'Fetal'), ('Early ageing', 'Fetal'), ('Early ageing', 'Young adult'))
FLAGS = 'quality_unchecked;rests_on;n_too_small_for_test;left_out'


def _measures(*names):
    return {n: yaml.safe_load((REPO / 'sets/core/measures' / f'{n}.yaml').read_text()) for n in names}


def _table(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, columns, delimiter='\t', restval='')
        writer.writeheader()
        writer.writerows(rows)


def _rows(measure, tags, quantity, verdicts, seeds=4):
    """Q01-shaped rows: three condition pairs and four depth seeds per contrast, six levels per reading; verdicts
    {tag: {(condition, reference): verdict}} (the default is within the replicate spread); a measure with none has no verdict."""
    levels, contrasts = [], []
    for tag in tags:
        for seed in range(seeds):
            for condition, reference in PAIRS:
                said = verdicts.get(tag, {}).get((condition, reference), verdicts.get('default', ''))
                contrasts.append(dict(measure=measure, reading=tag, row_kind=f'metric={quantity}', quantity=quantity, reference=reference,
                                      condition=condition, effect=0.05, ci_low=-0.1, ci_high=0.2, p=0.3, today_verdict=said,
                                      today_margin=-0.1 if said else '', today_noise=0.07 if said else '', branch='depth', depth_seed=seed,
                                      flags=FLAGS))
            for condition in ('Fetal', 'Young adult', 'Early ageing'):
                for region in ('', 'chr1'):
                    levels.append(dict(measure=measure, reading=tag, row_kind=f'metric={quantity}', quantity=quantity, region=region,
                                       condition=condition, n=2, value=1.2, branch='depth', depth_seed=seed, flags=FLAGS))
    return levels, contrasts


def _receipt(tmp_path, spec):
    """spec: {measure: (tags, quantity, verdicts)}; one part with all of them."""
    folder, files = 'result/q', {}
    for measure, (tags, quantity, verdicts) in spec.items():
        levels, contrasts = _rows(measure, tags, quantity, verdicts)
        _table(tmp_path / folder / f'{measure}_summary_levels/levels.tsv', LEVEL, levels)
        _table(tmp_path / folder / f'{measure}_summary_contrasts/contrasts.tsv', CONTRAST, contrasts)
        files.update({f'{folder}/{measure}_summary_levels/levels.tsv': {'source': 'engine'},
                      f'{folder}/{measure}_summary_contrasts/contrasts.tsv': {'source': 'engine'}})
    return {'run_id': 'run-1', 'query': {'name': 'composed-x'}, 'delivery_folder': folder, 'delivery_info': {'files': files},
            'coverage': [{'part': 'compartment patterns and strength', 'measures': list(spec), 'status': 'planned',
                          'by_measure': {m: {'result': 'delivered', 'status': 'planned'} for m in spec}}]}


def _q01(tmp_path, flip=True):
    within, beyond = 'within_replicate_variation', 'beyond_replicate_variation'
    strength = ['primary', 'e1_grouping:own', 'strength_formula:class_product', 'e1_grouping:sign', *LEFT_OUT]
    verdicts = {'default': within, 'e1_grouping:sign': {('Young adult', 'Fetal'): beyond},
                'leave_out:without_9Y_1': {('Young adult', 'Fetal'): beyond if flip else within}}
    spec = {'compartment_switching': (['primary', 'switch_reference:adjacent', *LEFT_OUT], 'label_difference', {}),
            'pc1_correlation': (['primary', *LEFT_OUT], 'r', {}),
            'compartment_strength': (strength, 'value', verdicts)}
    return _receipt(tmp_path, spec), _measures(*spec)


def _sheet(tmp_path, **kw):
    receipt, measures = _q01(tmp_path, **kw)
    return layered.answer_sheet(receipt, tmp_path, measures=measures)


def _line(text, start):
    return next(l for l in text.splitlines() if l.startswith(start))


def test_the_papers_own_class_product_reading_is_named_by_its_formula_and_paper_before_its_tag(tmp_path):
    text = _sheet(tmp_path)
    sign = _line(text, '- compartment_strength, reading the paper')
    assert 'AA x BB / AB^2' in sign and 'Gu 2026' in sign and '[e1_grouping:sign]' in sign and sign.index('Gu 2026') < sign.index('[e1_grouping')
    assert sign.rstrip().endswith('reading=e1_grouping:sign')
    formula = _line(text, '- compartment_strength, reading second formula')
    assert 'AA x BB / AB^2' in formula and 'Gu 2026' in formula and '[strength_formula:class_product]' in formula
    own = _line(text, '- compartment_strength, reading secondary (own E1)')
    assert 'Schwarzer 2017' in own and '[e1_grouping:own]' in own
    assert 'reading "' not in text                                              # the old tag-only wording is gone


def test_every_reading_line_of_the_library_names_the_reading_and_not_only_its_tag():
    """Class lint: for every declared option of every measure, the name the sheet gives is neither empty nor the tag, and the
    name of a tag a measure does not declare is its words."""
    wrong = []
    for path in sorted((REPO / 'sets').glob('*/measures/*.yaml')):
        m = yaml.safe_load(path.read_text())
        for axis, spec in (m.get('readings') or {}).items():
            for option in spec.get('options') or []:
                tag = f"{axis}:{option['name']}"
                name = layered.reading_name(m, tag)
                if not name.strip() or tag in name or re.fullmatch(r'[\w.-]+:[\w.-]+', name):
                    wrong.append(f'{path.stem}: {tag} is named {name!r}')
    assert layered.reading_name({}, 'slope_range:1-10Mb') == 'slope range = 1-10Mb' and layered.reading_name({}, 'peaks') == 'peaks'
    assert not wrong, '\n'.join(wrong)


def test_a_sheet_line_of_any_reading_has_a_name_between_reading_and_the_tag(tmp_path):
    for line in _sheet(tmp_path).splitlines():
        if line.startswith('- ') and ', reading ' in line.split(':')[0]:
            match = re.match(r'^- \S+, reading (.+) \[(.+)\]: ', line)
            assert match and match.group(1) != match.group(2) and match.group(2) not in match.group(1), line


def test_all_left_out_readings_of_a_measure_are_one_line_that_names_the_sample_that_flips_a_verdict(tmp_path):
    text = _sheet(tmp_path)
    lines = [l for l in text.splitlines() if 'leave-one-out' in l]
    assert [l.split(',')[0] for l in lines] == ['- compartment_switching', '- pc1_correlation', '- compartment_strength']
    assert not [l for l in text.splitlines() if l.startswith('- ') and 'reading without' in l]
    strength = _line(text, '- compartment_strength, 5 leave-one-out')
    assert '1 of 5 change a verdict from the primary' in strength and 'without 9Y_1 changes' in strength
    assert 'Young adult vs Fetal' in strength and 'within_replicate_variation -> beyond_replicate_variation' in strength
    assert all(f'reading={tag}' in strength for tag in LEFT_OUT)                  # the rows stay greppable in the tables
    assert 'compartment_strength_summary_contrasts/contrasts.tsv' in strength
    descriptive = _line(text, '- pc1_correlation, 5 leave-one-out')
    assert 'gives no verdict' in descriptive


def test_when_no_left_out_sample_flips_a_verdict_the_line_says_so(tmp_path):
    strength = _line(_sheet(tmp_path, flip=False), '- compartment_strength, 5 leave-one-out')
    assert 'no verdict differs from the primary' in strength and 'changes' not in strength


def test_a_q01_shaped_answer_sheet_is_under_twelve_thousand_characters(tmp_path):
    text = _sheet(tmp_path)
    assert len(text) < 12000, len(text)
    assert text.count('\n- ') < 20, text.count('\n- ')


def test_any_axis_with_more_than_the_limit_of_readings_is_one_line(tmp_path):
    many = [f'window:w{i}' for i in range(layered.GROUPED_AFTER + 2)]
    receipt = _receipt(tmp_path, {'compartment_strength': (['primary', *many], 'value', {'default': 'within_replicate_variation'})})
    text = layered.answer_sheet(receipt, tmp_path, measures=_measures('compartment_strength'))
    line = _line(text, f'- compartment_strength, {len(many)} readings of')
    assert f'{len(many)} readings' in line and all(f'reading={t}' in line for t in many) and 'no verdict differs' in line
    few = [f'window:w{i}' for i in range(layered.GROUPED_AFTER)]
    receipt = _receipt(tmp_path / 'few', {'compartment_strength': (['primary', *few], 'value', {})})
    text = layered.answer_sheet(receipt, tmp_path / 'few', measures=_measures('compartment_strength'))
    assert text.count(', reading ') == len(few) and 'readings of' not in text
