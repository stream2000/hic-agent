"""The layered result files (config `presentation: layered`, hicagent/layered.py): what they hold, that nothing is lost
from the README, and that `classic` writes and says nothing new.

Class lint (the contract of ANSWER.md): for any summary tables, every part has a block, and every `reading` of every measure
of a part is named in it with its table; a part no measure answers is listed as not answered; a reading with many rows is
counted, not listed row by row. The end-to-end cases run one composed question on the toy data under both presentations."""
import csv
import json
import re
from pathlib import Path

import pytest

from hicagent import layered
from tests.helpers.engine import toy_workspace

LEVEL = ['measure', 'reading', 'target', 'row_kind', 'quantity', 'region', 'condition', 'n', 'samples', 'value', 'unit', 'flags']
CONTRAST = ['measure', 'reading', 'quantity', 'region', 'reference', 'condition', 'effect', 'unit', 'ci_low', 'ci_high', 'p',
            'today_verdict', 'today_margin', 'today_noise', 'flags']


def _table(path, columns, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open('w', newline='') as stream:
        writer = csv.DictWriter(stream, columns, delimiter='\t', restval='')
        writer.writeheader()
        writer.writerows(rows)


@pytest.fixture
def delivered(tmp_path):
    """A delivery folder of two measures with summary tables (decay: three readings, one of them over 30 rows; strength: the
    primary reading with a contrast), a third measure in a part with no summary rows, and a part no measure answers."""
    folder = 'result/q'
    root = tmp_path
    _table(root / folder / 'decay_summary_levels/levels.tsv', LEVEL,
           [dict(measure='decay', reading='primary', quantity='slope', condition=c, n=2, value=v, unit='log-log', flags=f)
            for c, v, f in (('Ctl', -1.1, ''), ('TNF', -1.3, 'not_converged:420'))]
           + [dict(measure='decay', reading='slope_range:1-10Mb', quantity='slope', condition='Ctl', n=2, value=-0.9),
              dict(measure='decay', reading='peaks', quantity='peak', condition='Ctl', n=2, value=3)])
    _table(root / folder / 'decay_summary_contrasts/contrasts.tsv', CONTRAST,
           [dict(measure='decay', reading='primary', quantity='slope', reference='Ctl', condition='TNF', effect=-0.2, unit='log-log',
                 ci_low=-0.3, ci_high=-0.1, p=0.04, today_verdict='beyond_replicate_variation', flags='not_converged:420')])
    _table(root / folder / 'strength_summary_levels/levels.tsv', LEVEL,
           [dict(measure='strength', reading='primary', quantity='strength', region=f'chr{i}', condition='Ctl', n=2, value=1 + i / 10)
            for i in range(1, 31)]
           + [dict(measure='strength', reading='primary', quantity='strength', region=r, condition='Ctl', n=0, value='', flags='table_not_found')
              for r in ('chrX', 'chrY')])
    files = {f'{folder}/{p}': {'source': 'engine'} for p in ('decay_summary_levels/levels.tsv', 'decay_summary_contrasts/contrasts.tsv',
                                                           'strength_summary_levels/levels.tsv')}
    (root / folder / 'strength').mkdir(parents=True, exist_ok=True)
    (root / folder / 'strength/per_chrom.tsv').write_text('chrom\tvalue\n' + ''.join(f'chr{i}\t{i}\n' for i in range(1, 21)))
    files[f'{folder}/strength/per_chrom.tsv'] = {'source': 'engine'}
    receipt = {
        'run_id': 'run-1', 'query': {'name': 'composed-x', 'limits': ['one always', {'text': 'a conditional one', 'when': 'x'}]},
        'delivery_folder': folder, 'delivery_info': {'files': files},
        'coverage': [
            {'part': 'does decay change', 'measures': ['decay'], 'status': 'planned', 'by_measure': {'decay': {'result': 'delivered'}}},
            {'part': 'how strong is it', 'measures': ['strength', 'plain'], 'status': 'planned',
             'by_measure': {'strength': {'result': 'delivered'}, 'plain': {'result': 'delivered'}}},
            {'part': 'where are the loop anchors', 'measures': [], 'status': 'not_planned', 'reason': 'no measure answers it'}],
        'delivers': [{'measure': 'strength', 'quantity': 'strength per chromosome', 'path': f'{folder}/strength/per_chrom.tsv',
                      'columns': ['chrom', 'value']}],
        'dataset_notes': ['sample TNF_1 chr3: ICE not converged', 'sample TNF_2 chr4: ICE not converged', 'chr7 left out'],
        'steps': [{'sample': 'TNF_1'}, {'sample': 'TNF_2'}], 'how': {'params': [{'name': 'chroms', 'value': ['chr3', 'chr4', 'chr7']}]},
        'checks': [{'check': 'orientation', 'result': 'pass'}, {'check': 'orientation', 'result': 'mismatch', 'line': 'one'}],
    }
    return root, receipt


def test_every_part_has_a_block_and_every_reading_of_its_measures_is_named_with_its_table(delivered):
    root, receipt = delivered
    text = layered.answer_sheet(receipt, root, measures={'decay': {'title': 'Contact decay'}})
    tables = layered.summary_tables(receipt, root)
    blocks = [line for line in text.splitlines() if line.startswith('## Part ')]
    assert [b.split(':')[0] for b in blocks] == ['## Part 1', '## Part 2', '## Part 3']
    for part in receipt['coverage']:
        assert f'"{part["part"]}"' in text
        for measure in part['measures']:
            for tag in layered.readings_of(tables).get(measure, []):
                assert f'{measure}, ' in text and f'reading={tag}' in text, (measure, tag)
    # the tables each reading comes from are named
    assert 'decay_summary_levels/levels.tsv' in text and 'decay_summary_contrasts/contrasts.tsv' in text
    # a part no measure answers is said, not dropped
    part3 = text.split('## Part 3')[1].split('## ')[0]
    assert 'no measure was given for this part' in part3
    assert 'part 3 "where are the loop anchors"' in text.split('## Not answered')[1]
    # a measure with no summary rows points at its card and tables
    assert '- plain' in text and 'cards/plain.md' in text


def test_a_reading_with_many_rows_is_counted_and_a_flag_is_on_the_line_it_belongs_to(delivered):
    root, receipt = delivered
    text = layered.answer_sheet(receipt, root)
    line = next(l for l in text.splitlines() if l.startswith('- strength, primary reading'))
    assert 'in all 32 level rows (30 with a value)' in line and '32 regions' in line and '29 more level rows' in line
    decay = next(l for l in text.splitlines() if l.startswith('- decay, primary reading'))
    assert 'not_converged ×2' in decay                         # one level row and the contrast row
    assert 'TNF vs Ctl slope' in decay and 'p=0.04' in decay and 'beyond_replicate_variation' in decay
    assert 'Flags on these numbers: not_converged ×2' in text.split('## Part 1')[1].split('## Part 2')[0]
    # a row with no value is counted as one and the line names the first rows that have one
    assert 'levels: strength chr1 Ctl: 1.1 (n=2); ' in line and 'table_not_found ×2' in line
    assert len(text) < 6000                                    # a diagnostic: the file is short, the rows stay in the tables


def _switching(many_levels=True):
    """A Q12-shaped measure: many level rows (control first, per region) and a contrast, with verdict, margin and spread, on the
    whole genome and in two regions."""
    levels = [dict(measure='switching', reading='primary', quantity='label_difference', region=region, condition=c, n=2, value=v)
              for region in ('', 'chr1', 'chr2', 'chr3') for c, v in (('Unstimulated', 0.133), ('TNF', 0.21))]
    contrasts = [dict(measure='switching', reading='primary', quantity='label_difference', region=region, reference='Unstimulated',
                      condition='TNF', effect=0.077, ci_low=0.01, ci_high=0.14, today_verdict='beyond_replicate_variation',
                      today_margin=0.031, today_noise=0.046) for region in ('chr1', '', 'chr2')]
    return levels, contrasts


def _switching_receipt(tmp_path, **by):
    levels, contrasts = _switching()
    folder = 'result/q'
    _table(tmp_path / folder / 'switching_summary_levels/levels.tsv', LEVEL, levels)
    _table(tmp_path / folder / 'switching_summary_contrasts/contrasts.tsv', CONTRAST, contrasts)
    files = {f'{folder}/{p}': {'source': 'engine'} for p in ('switching_summary_levels/levels.tsv', 'switching_summary_contrasts/contrasts.tsv')}
    return {'run_id': 'run-1', 'query': {'name': 'composed-x'}, 'delivery_folder': folder, 'delivery_info': {'files': files},
            'coverage': [{'part': 'compartment switching', 'measures': ['switching', 'tadcompare'], 'status': 'planned',
                          'by_measure': {'switching': {'result': 'delivered', 'status': 'planned'}, 'tadcompare': {'status': 'planned', **by}}}]}


def test_a_measure_leads_with_its_contrast_verdict_margin_and_spread_whole_genome_first(tmp_path):
    receipt = _switching_receipt(tmp_path, result='delivered')
    text = layered.answer_sheet(receipt, tmp_path)
    line = next(l for l in text.splitlines() if l.startswith('- switching, primary reading'))
    body = line.split('primary reading: ', 1)[1]
    # the first words are the contrast, not a control level; the region-less row is before the regions; verdict, margin and ruler are on it
    assert body.startswith('contrasts: TNF vs Unstimulated label_difference: 0.077 [0.01, 0.14], beyond_replicate_variation '
                           '(margin 0.031; replicate spread 0.046); '), body
    assert body.index('label_difference chr1') > body.index('label_difference:') and body.index('levels: ') > body.index('contrasts: ')
    assert 'in all 3 contrast rows and 8 level rows' in body and 'Unstimulated: 0.133' in body.split('levels: ')[1]


def test_a_measure_the_run_failed_says_failed_with_the_reason_and_the_part_is_not_answered_by_it(tmp_path):
    receipt = _switching_receipt(tmp_path, result='failed')
    receipt['failed_steps'] = [{'step': 'tadcompare-chrM', 'item': 'tadcompare', 'measures': ['tadcompare'],
                                'reason': 'tadcompare failed: Matrix 1 is too small to convert to full\nTraceback ...', 'left_out': ['a', 'b', 'c']},
                               {'step': 'tadcompare-chrY', 'item': 'tadcompare', 'measures': ['tadcompare'], 'reason': 'x', 'left_out': []}]
    text = layered.answer_sheet(receipt, tmp_path)
    line = next(l for l in text.splitlines() if l.startswith('- tadcompare'))
    assert line == ('- tadcompare: failed: tadcompare failed: Matrix 1 is too small to convert to full (2 steps failed, 3 later steps did not run)')
    assert 'no summary rows' not in text and 'Traceback' not in text
    # a measure that only the data could not feed says unavailable with what the run found
    receipt['coverage'][0]['by_measure']['tadcompare'] = {'status': 'planned', 'result': 'unavailable', 'result_reason': 'no matrix at 40 kb'}
    assert '- tadcompare: unavailable: no matrix at 40 kb' in layered.answer_sheet(receipt, tmp_path)


def test_data_notes_are_rows_with_the_sample_and_chromosome_they_name_and_kinds_are_counted(delivered):
    _, receipt = delivered
    rows = layered.data_notes(receipt)
    assert [r['samples'] for r in rows] == ['TNF_1', 'TNF_2', '']
    assert [r['chroms'] for r in rows] == ['chr3', 'chr4', 'chr7']
    count, kinds = layered._note_summary(rows)
    assert count == 3 and len(kinds) == 2                      # the two ICE notes are one kind
    tsv = layered.data_notes_tsv(rows)
    assert tsv.splitlines()[0] == 'kind\tsamples\tchroms\tmeasures\teffect\ttext' and len(tsv.splitlines()) == 4


def test_the_table_index_names_each_delivered_table_with_its_part_and_row_count(delivered):
    root, receipt = delivered
    [row] = list(csv.DictReader(layered.tables_index(receipt, root).splitlines(), delimiter='\t'))
    assert row == {'path': 'strength/per_chrom.tsv', 'measure': 'strength', 'part': 'how strong is it',
                   'holds': 'strength per chromosome', 'key_columns': 'chrom,value', 'rows': '20'}


def test_limits_keep_the_conditional_ones_apart_and_the_measures_own(delivered):
    _, receipt = delivered
    text = layered.limits_md(receipt, {'strength': {'limits': [{'text': 'its own', 'when': ''}]}})
    assert '## Hold on every card\n- one always' in text and '(when x) a conditional one' in text.split('## Hold under')[1]
    assert '## strength\n- its own' in text


README = """# composed-x

## Your question
q

## Answer
- **A**: reading one

Every number behind these lines, the ruler each verdict uses and all limits: cards.md.

## Not answered
- none

## How far to trust it
Checks on the inputs and steps: 1 mismatch, 3 pass.
- orientation: mismatch; one
- a long line per sample and chromosome
- another

## Methods
the methods

## Cite
- a paper

## Files
- a.tsv
"""


def test_the_layered_readme_keeps_its_sections_and_moves_only_the_long_trust_text(delivered):
    _, receipt = delivered
    text, trust = layered.layered_readme(receipt, README, layered.data_notes(receipt))
    assert [h for h, _ in layered.readme_sections(text)] == [h for h, _ in layered.readme_sections(README)]
    assert 'ANSWER.md' in text.split('## Answer')[1].split('## ')[0]
    short = text.split('## How far to trust it')[1].split('\n## ')[0]
    assert 'TRUST.md' in short and 'a long line per sample' not in short and '3 rows in data-notes.tsv' in short
    assert 'a long line per sample and chromosome' in trust and 'orientation: mismatch; one' in trust
    # the sections that are not trust are byte for byte the same
    other = lambda t: [b for h, b in layered.readme_sections(t) if h not in ('How far to trust it', 'Answer')]
    assert other(text) == other(README)
    assert layered.methods_md(README).count('the methods') == 1 and '- a paper' in layered.cite_md(README)


def test_the_cards_are_files_and_cards_md_is_their_index():
    receipt = {'run_id': 'run-1', 'query': {'name': 'q'},
               'card_details': {'measures': {'a': '== a\nline\n', 'b': '== b\nline'}, 'legend': 'L',
                                'headlines': {'a': {'verdict': 'within replicate variation'}}}}
    assert layered.cards_files(receipt) == {'cards/a.md': '== a\nline\n', 'cards/b.md': '== b\nline\n'}
    index = layered.cards_index(receipt)
    assert 'cards/a.md (10 characters): within replicate variation' in index and 'cards/b.md' in index


def test_the_reply_says_where_to_start_and_counts_and_a_run_without_the_files_is_read_as_before(delivered):
    root, receipt = delivered
    notes = layered.data_notes(receipt)
    answer = layered.answer_sheet(receipt, root)
    info = layered.reply_info(receipt, answer, notes, layered.summary_tables(receipt, root), ['result/q/ANSWER.md'])
    value = {'run_id': 'run-1', 'delivery_folder': 'result/q', 'delivery_info': {'layered': info}}
    lines = layered.run_reply(value)
    assert lines[0].startswith('Read result/q/ANSWER.md first (') and 'goes into the answer' in lines[1]
    parts = next(l for l in lines if l.startswith('Parts: '))
    assert '1 does decay change — 1 measure, 3 readings' in parts and '3 where are the loop anchors — not answered' in parts
    assert '3 rows in result/q/data-notes.tsv (2 kinds)' in ' '.join(lines)
    assert layered.run_reply({'run_id': 'run-1', 'delivery_folder': 'result/q', 'delivery_info': {}}) is None


def test_a_plan_writes_its_steps_parameters_and_limits_as_files():
    value = {'plan_id': 'plan-1', 'query': {'limits': []},
             'plan': ['draw.a = sample(m<-source) ×3', 'measure.b = pairs(x<-draw.a) ×6']}
    record = {'resolution': [{'name': 'chroms', 'value': ['chr1'], 'from': 'caller', 'origin': 'call', 'level': 'runtime_slot'},
                             {'name': 'k', 'value': 10, 'from': 'query', 'origin': 'template'}],
              'receipt': {'query': {'limits': ['a limit', {'text': 'b', 'when': 'w'}]}}}
    files = layered.plan_files(value, record)
    steps = list(csv.DictReader(files['STEPS.tsv'].splitlines(), delimiter='\t'))
    assert [(r['step'], r['block'], r['action'], r['jobs']) for r in steps] == [('draw.a', 'draw', 'sample', '3'), ('measure.b', 'measure', 'pairs', '6')]
    parameters = list(csv.DictReader(files['PARAMETERS.tsv'].splitlines(), delimiter='\t'))
    assert parameters[0]['name'] == 'chroms' and parameters[0]['value'] == '["chr1"]' and parameters[1]['from'] == 'query'
    assert '- a limit' in files['LIMITS.md'] and '(when w) b' in files['LIMITS.md']


def test_the_presentation_key_is_classic_by_default_and_refuses_any_other_word(monkeypatch, tmp_path):
    from hicagent_config import Config
    monkeypatch.setenv('HICAGENT_CONFIG', str(tmp_path / 'none.yaml'))
    (tmp_path / 'none.yaml').write_text('home: x\n')
    monkeypatch.delenv('HICAGENT_PRESENTATION', raising=False)
    assert Config().presentation == 'classic'
    monkeypatch.setenv('HICAGENT_PRESENTATION', 'layered')
    assert Config().presentation == 'layered'
    (tmp_path / 'none.yaml').write_text('presentation: layered\n')
    monkeypatch.delenv('HICAGENT_PRESENTATION')
    assert Config().presentation == 'layered'
    for word in ('short', 'Layered'):
        monkeypatch.setenv('HICAGENT_PRESENTATION', word)
        with pytest.raises(ValueError, match='classic or layered'):
            Config().presentation


# ---- one composed question on the toy data, under both presentations -------------------------------------------------------

def _composed(ws, tmp_path):
    labels = tmp_path / 'classes.tsv'
    labels.write_text('chrA\t0\t10\tA1\nchrA\t10\t20\tB1\nchrA\t20\t30\tB2\nchrA\t30\t40\tB1\nchrA\t40\t50\tB2\nchrA\t50\t60\tNA\nchrA\t60\t70\tA1\n')
    decl = dict(assembly='synth1', coordinate_system='0-based-half-open', cell='toy', source='toy', role='signal')
    external = {'classes': dict(path=str(labels), adapter='boundary_table', type='boundary_set',
                                declare={**decl, 'role': 'classes', 'condition': 'Control'})}
    for sample, condition, factor in [('ref1', 'Control', 1), ('ref2', 'Control', 3), ('query', 'Treatment', 4)]:
        path = tmp_path / f'{sample}.bedGraph'
        path.write_text(''.join(f'chrA\t{i * 10}\t{i * 10 + 10}\t{factor * v}\n' for i, v in enumerate([1, 2, 3, 0, 3, 10])))
        external[sample] = dict(path=str(path), adapter='signal_bedgraph', type='signal_track',
                                declare={**decl, 'sample': sample, 'condition': condition, 'signal_name': 'mark',
                                         'signal_unit': 'count', 'signal_normalization': 'raw'})
    return dict(measures=['signal_by_compartment'], external_sets=external,
                params=dict(signal_class_sets=['classes'], signal_sets=['ref1', 'ref2', 'query'], chroms=['chrA']))


@pytest.fixture(scope='module')
def both(tmp_path_factory):
    """The same question run under classic, then under layered in the same workspace (the steps are reused)."""
    from hicagent.mcp_server import layered_plan, wire
    tmp_path = tmp_path_factory.mktemp('layered')
    with pytest.MonkeyPatch.context() as mp:
        mp.delenv('HICAGENT_PRESENTATION', raising=False)
        ws = toy_workspace(tmp_path)                       # the working directory is tmp_path
        call = _composed(ws, tmp_path)
        out = {'tmp': tmp_path}
        plan = ws.compose(**call, plan_only=True, name='lay')
        out['plan'] = plan
        out['plan_classic'] = wire(layered_plan(ws, plan)).content[0].text    # the same plan under classic: nothing is written
        out['plan_dirs_classic'] = sorted(p.name for p in tmp_path.glob('plan*'))
        out['classic'] = ws.compose(**call)
        out['classic_receipt'] = ws.store.read_receipt(out['classic']['run_id'])
        out['classic_reply'] = wire(out['classic']).content[0].text
        mp.setenv('HICAGENT_PRESENTATION', 'layered')
        out['plan_layered'] = wire(layered_plan(ws, plan)).content[0].text
        out['layered'] = ws.compose(**call, name='lay')
        out['layered_receipt'] = ws.store.read_receipt(out['layered']['run_id'])
        out['layered_reply'] = wire(out['layered']).content[0].text
    return out


def _folder(result):
    return Path(result['delivery_directory']) / result['delivery_folder']


def _listing(result):
    return sorted(str(p.relative_to(_folder(result))) for p in _folder(result).rglob('*') if p.is_file())


NEW_FILES = {'ANSWER.md', 'data-notes.tsv', 'LIMITS.md', 'METHODS.md', 'CITE.md', 'TRUST.md', 'tables/INDEX.tsv'}


@pytest.mark.timeout(1500)
def test_classic_writes_and_says_nothing_new(both):
    result = both['classic']
    assert result['status'] == 'completed', result.get('errors')
    listing = _listing(result)
    assert not NEW_FILES & set(listing) and not [n for n in listing if n.startswith('cards/')]
    assert 'layered' not in result['delivery_info'] and 'layered' not in both['classic_receipt']['delivery_info']
    # cards.md is the whole page and the README the README; the reply is the classic one with its cards inline
    receipt = both['classic_receipt']
    assert (_folder(result) / 'cards.md').read_text() == receipt['cards'] + '\n'
    assert 'How far to trust it' in (_folder(result) / 'README.md').read_text() and 'TRUST.md' not in (_folder(result) / 'README.md').read_text()
    reply = both['classic_reply']
    assert 'Index of the 1 cards below' in reply and 'ANSWER.md' not in reply
    # the plan page keeps its steps and no plan directory appears
    assert 'Steps to run (id = action(' in both['plan_classic'] and both['plan_dirs_classic'] == []


def test_layered_adds_the_files_and_leaves_the_rest_of_the_folder_and_the_receipt_as_it_was(both):
    classic, layered_ = both['classic'], both['layered']
    assert layered_['status'] == 'completed', layered_.get('errors')
    added = set(_listing(layered_)) - set(_listing(classic))
    assert NEW_FILES <= added and any(n.startswith('cards/') for n in added)
    assert all(n in NEW_FILES or n.startswith('cards/') for n in added)
    assert set(_listing(classic)) - set(_listing(layered_)) == set()
    # the receipt keeps its keys; delivery_info alone says which files are the layered ones
    assert set(both['layered_receipt']) == set(both['classic_receipt'])
    info = both['layered_receipt']['delivery_info']
    assert {Path(n).relative_to(layered_['delivery_folder']).as_posix() for n in info['layered']['files']} == added
    # the delivered tables are the same bytes
    for item in both['layered_receipt']['delivers']:
        name = Path(item['path']).relative_to(layered_['delivery_folder']).as_posix()
        assert (_folder(layered_) / name).read_bytes() == (_folder(classic) / name).read_bytes(), name


def test_layered_answer_names_every_part_and_reading_and_the_card_files_hold_the_card_text(both):
    result, receipt = both['layered'], both['layered_receipt']
    folder = _folder(result)
    answer = (folder / 'ANSWER.md').read_text()
    tables = layered.summary_tables(receipt, result['delivery_directory'])
    for number, part in enumerate(receipt['coverage'], 1):
        assert f'## Part {number}: "{part["part"]}"' in answer
        for measure in part['measures']:
            for tag in layered.readings_of(tables).get(measure, []):
                assert f'reading={tag}' in answer
    for name, text in receipt['card_details']['measures'].items():
        assert (folder / 'cards' / f'{name}.md').read_text() == text.rstrip('\n') + '\n'
        assert f'cards/{name}.md' in (folder / 'cards.md').read_text()
    rows = list(csv.DictReader((folder / 'tables/INDEX.tsv').open(), delimiter='\t'))
    assert rows and all((folder / r['path']).is_file() for r in rows)
    assert (folder / 'LIMITS.md').read_text().startswith('# Limits of')


def test_layered_readme_has_the_classic_sections_and_the_trust_text_moved_whole(both):
    classic = (_folder(both['classic']) / 'README.md').read_text()
    text = (_folder(both['layered']) / 'README.md').read_text()
    headings = lambda t: [l for l in t.splitlines() if l.startswith('## ')]
    assert headings(text) == headings(classic)
    trust = (_folder(both['layered']) / 'TRUST.md').read_text()
    full = classic.split('## How far to trust it\n')[1].split('\n## ')[0]
    # the layered run is another run: its lines that name a run id differ, the others are the classic lines word for word
    own = [line for line in full.splitlines() if line.strip() and 'run-' not in line]
    assert own and all(line in trust for line in own)
    assert 'TRUST.md' in text and len(text) <= len(classic) + 400


def test_the_layered_reply_is_short_and_the_plan_page_points_at_its_steps_file(both):
    reply, classic = both['layered_reply'], both['classic_reply']
    assert reply.splitlines()[0].startswith('completed | ') and 'ANSWER.md first' in reply
    assert 'Report for the user' in reply and 'Delivered files are under' in reply
    assert len(reply) < len(classic) / 3 and 'Result cards' not in reply and 'What this selection leaves out' not in reply
    page, plan = both['plan_layered'], both['plan']
    directory = Path(both['tmp']) / 'plan' / plan['plan_id']
    assert f"plan/{plan['plan_id']}/STEPS.tsv" in page and 'Steps to run (id = action(' not in page
    steps = list(csv.DictReader((directory / 'STEPS.tsv').open(), delimiter='\t'))
    assert len(steps) == len(plan['plan']) and (directory / 'PARAMETERS.tsv').is_file() and (directory / 'LIMITS.md').is_file()
    # a plan page keeps everything else: the coverage line and the checks
    assert 'Checks: ' in page and 'Next: run(plan_id=' in page


# ---- what the server and its tools say about where results are ------------------------------------------------------------

def _agent_texts(tmp_path, monkeypatch, presentation):
    """{where: text} the agent reads about the server: its instructions, the usage page and every tool's description."""
    from tests.helpers.engine import mcp_server
    if presentation:
        monkeypatch.setenv('HICAGENT_PRESENTATION', presentation)
    else:
        monkeypatch.delenv('HICAGENT_PRESENTATION', raising=False)
    tmp_path.mkdir(parents=True, exist_ok=True)
    server, call = mcp_server(tmp_path)
    texts = {'instructions': server.instructions, 'usage page': call('describe', names=['usage'])}
    texts.update({f'tool {t.name}': t.description for t in server._tool_manager.list_tools()})
    return texts


def test_the_server_and_tool_text_says_where_results_are_under_layered_and_is_the_old_text_under_classic(tmp_path, monkeypatch):
    classic = _agent_texts(tmp_path / 'c', monkeypatch, None)
    texts = _agent_texts(tmp_path / 'l', monkeypatch, 'layered')
    # classic: every text the layered presentation replaces is still there as it was written
    assert 'detail reads results.' in classic['instructions'] and 'detail reads results.' in classic['usage page']
    assert 'deliverables gives a readable bounded summary per file' in classic['tool run']
    for old, _ in layered.TOOL_TEXT['detail']:
        assert old in classic['tool detail'], old
    assert not any('ANSWER.md' in text for text in classic.values())
    # layered: the new wording, and the old one nowhere
    assert layered.RESULTS_SENTENCE in texts['instructions'] and layered.RESULTS_SENTENCE in texts['usage page']
    assert 'the reply names the result folder and its ANSWER.md' in texts['tool run'] and 'deliverables gives' not in texts['tool run']
    assert 'each card is also the file cards/<measure>.md' in texts['tool detail']
    assert texts['tool detail'].endswith(layered.TOOL_APPEND['detail'])
    # the lint: no agent-facing text says the old things
    import re
    for where, text in texts.items():
        assert 'detail reads results' not in text and 'detail reads the results' not in text, where
        assert 'costs less than cat' not in text and 'costs less than reading the tables' not in text, where
        assert not re.search(r'whole page[^.;]*cards\.md', text), where
    # the tools that are not about results are the same text under both
    changed = {'tool run', 'tool detail', 'tool find', 'instructions', 'usage page'}   # find's clause is the library's (listing.LAYERED_FIND)
    assert set(classic) == set(texts)
    for where in classic:
        assert (classic[where] == texts[where]) == (where not in changed), where


# ---- run(plan_id): the short reply, also when partial ---------------------------------------------------------------------

def _partial_flow(project, monkeypatch):
    """The flow of test_partial_delivery_keeps_independent_files...: one step delivers, one reads counts and fails."""
    import yaml
    from tests.helpers.delivery import delivery_flow
    ws, flow, assets, _ = project
    monkeypatch.setenv('HICAGENT_MAX_JOBS', '1')
    delivery_flow(flow, value=17)
    query = yaml.safe_load(flow.read_text())
    query['steps'].insert(0, {'id': 'read_counts', 'operator': 'matrix_qc', 'in': {'matrix': 'source'}})
    query['outputs']['counts_qc'] = {'type': 'matrix_qc_metrics', 'from': 'read_counts.metrics'}
    query['limits'] = ['a limit that always holds']
    flow.write_text(yaml.safe_dump(query))
    with (assets / 'sets/core/operators/matrix_qc.py').open('a') as source:
        source.write('\n\ndef run(ctx, inputs, params):\n    raise ValueError("corrupt counts in test input")\n')
    return ws, flow


@pytest.mark.parametrize('presentation', ['classic', 'layered'])
def test_run_by_plan_id_gives_the_short_layered_reply_also_when_partial_and_the_classic_page_under_classic(project, monkeypatch, presentation):
    from hicagent.mcp_server import lifecycle_wire, wire
    monkeypatch.setenv('HICAGENT_PRESENTATION', presentation)
    ws, flow = _partial_flow(project, monkeypatch)
    plan = ws.run(flow=str(flow), plan_only=True)
    started = ws.run_plan(plan['plan_id'], wait=0)                # what the run tool does: submit, then wait for the run
    ws.join_run(started['run_id'], None)                          # returns at the first failed job while others compute; under
    result = ws.refresh_plan(plan['plan_id'])                     # layered not once only the delivery is left
    assert result['status'] == 'partial', result.get('errors')
    reply = json.loads(lifecycle_wire(result).content[0].text)
    page = reply['page']
    direct = wire(result).content[0].text
    assert page == direct                                    # run(plan_id) says what run(flow) says
    if presentation == 'classic':
        assert 'ANSWER.md' not in page and 'LIMITS.md' not in page
        assert reply['query']['limits'] == ['a limit that always holds']       # classic keeps them in the reply
        return
    assert len(page) < 3000 and 'ANSWER.md' in page and page.startswith('partial | ')
    assert 'corrupt counts in test input' in page or 'PARTIAL' in page      # the partial banner stays
    assert 'limits' not in reply['query'] and 'conditional_limits' not in reply['query']      # they are LIMITS.md
    assert 'LIMITS.md' in page


# ---- every path a layered reply names is in the caller's folder --------------------------------------------------------------

PATH_IN_TEXT = re.compile(r"(?<![\w.:/-])(/[\w.@+=-]+(?:/[\w.@+=-]+)+)")


def _outside(text, folder):
    return sorted({p for p in PATH_IN_TEXT.findall(text) if not p.startswith(str(folder)) and not p.startswith('/dev/')})


def test_the_layered_find_writes_library_tsv_into_the_callers_folder_and_names_that_path(tmp_path, monkeypatch):
    monkeypatch.setenv('HICAGENT_PRESENTATION', 'layered')
    ws = toy_workspace(tmp_path)
    caller = tmp_path / 'caller'
    caller.mkdir()
    monkeypatch.chdir(caller)                                 # the agent's folder; the engine's workspace is elsewhere
    assert not str(ws.store.root).startswith(str(caller))
    page = ws.find('how do the TAD boundaries and insulation change between conditions')['page']
    assert (caller / 'library.tsv').is_file() and not (ws.store.root / 'library.tsv').exists()
    assert str(caller / 'library.tsv') in page
    assert not _outside(page, caller), _outside(page, caller)       # nothing it names is out of reach of the agent
    monkeypatch.delenv('HICAGENT_PRESENTATION')
    other = tmp_path / 'classic'
    other.mkdir()
    monkeypatch.chdir(other)
    assert 'library.tsv' not in ws.find('how do the TAD boundaries change')['page'] and not (other / 'library.tsv').exists()


def test_every_path_the_layered_plan_and_run_replies_name_is_in_the_callers_folder(both):
    folder = both['tmp']
    for text in (both['plan_layered'], both['layered_reply']):
        assert 'plan/' in text or 'ANSWER.md' in text
        assert not _outside(text, folder), _outside(text, folder)


def test_the_short_layered_reply_survives_the_compaction_of_a_long_file_list():
    """Real runs deliver hundreds of files; shaped() compacts delivery_info past LISTED entries and must keep `layered`
    (Q12/Q06/Q01 EC-ly1/ly2 got the classic page because it was dropped; the toy runs had fewer files)."""
    from hicagent.mcp_server import LISTED, shaped
    from hicagent.layered import run_reply
    info = {'files': {f'result/x/t{i}.tsv': {} for i in range(LISTED + 5)},
            'layered': {'files': ['ANSWER.md'], 'answer_chars': 900, 'parts': ['part 1: 1 reading'], 'note_rows': 0, 'note_kinds': 0}}
    value = shaped({'delivery_info': info, 'delivery_folder': 'result/x', 'run_id': 'run-1'})
    assert value['delivery_info']['files'] == LISTED + 5 and value['delivery_info']['layered'] == info['layered']
    assert run_reply(value)[0].startswith('Read result/x/ANSWER.md first')
