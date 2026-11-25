"""Lane A (interaction build, 11-24): a reading computed beside the primary gets the same summary rows as the primary, so the card
gives it the same order line and says where the order changes; the own reading of compartment strength has its per-region rows; the
adjacent-step switching table and the own per-chromosome table are delivered when their option is on; `region_contact_counts` gives
each replicate's sign against the reference's replicate range. Synthetic tables only."""
import glob
import os

import pandas as pd
import yaml

from assets.operators import measure_summary as ms
from hicagent.library import module_at
from tests.helpers.library_tree import REPO

CORE = REPO / 'sets/core'
MEASURES = {os.path.basename(f)[:-5]: yaml.safe_load(open(f)) for f in sorted(glob.glob(str(CORE / 'measures/*.yaml')))}


def cards():
    return module_at(CORE / 'tools/cards.py')


def cells(frame):
    """The rows as the card reads them: dicts of text cells (a delivered tsv)."""
    text = lambda v: '' if v is None or (isinstance(v, float) and v != v) else str(int(v)) if isinstance(v, float) and v == int(v) else str(v)
    return [{k: text(v) for k, v in r.items()} for r in frame.to_dict('records')]


def summary_of(levels, contrasts):
    return cards()._Summary(cells(levels), cells(contrasts))


def card_blocks(name, tables, **params):
    """(the Summary, the lines of the page) of one measure over synthetic tables."""
    m = MEASURES[name]
    levels, contrasts = ms.summarize(tables, m['summary'], measure=name, **params)
    summary = summary_of(levels, contrasts)
    verdicts, rest, notes, heads = cards()._summary_lines(m, summary, 'main', 'depth', params.get('reference_condition'))
    return summary, [(title, lines) for title, lines, _ in (b for b in rest if not isinstance(b, str))]


def block(blocks, start):
    return next(lines for title, lines in blocks if title.startswith(start))


# ---- item 1: the order line of a reading computed beside, and where it changes the primary's -------------------------------------


def pairs(matched, only_a, only_b):
    return pd.DataFrame([dict(window_bp=200000, tolerance_bins=1, condition_a='mESC', condition_b='cortex', n_replicates_a=2,
                              n_replicates_b=2, min_replicates_a=2, min_replicates_b=2, n_A=matched + only_a + 24,
                              n_B=matched + only_b + 31, matched_A_in_B=matched, matched_B_in_A=matched,
                              share_A_in_B=matched / (matched + only_a + 24), share_B_in_A=matched / (matched + only_b + 31),
                              only_A=only_a, only_B=only_b, not_evaluable_A_in_B=24, not_evaluable_B_in_A=31)])


def test_the_dihmm_reading_gets_its_own_order_line_and_the_primary_line_says_the_order_changes():
    """Q06 (EC-r2): insulation shared 1,858 > only mESC 1,474 > only cortex 673, DI-HMM matched 1,026 < mESC-only 1,229: the card
    printed the order line for the insulation reading only, and the DI-HMM block gave `matched_A_in_B` alone."""
    tables = {'boundary_consensus/pairs.tsv': pairs(1858, 1474, 673), 'boundary_consensus/dihmm_pairs.tsv': pairs(1026, 1229, 524)}
    summary, blocks = card_blocks('boundary_consensus_retention', tables, reference_condition='mESC')
    quantities = {r['quantity'] for r in summary.levels if r['reading'] == 'boundary_caller:dihmm'}
    assert {'matched_A_in_B', 'only_A', 'only_B'} <= quantities
    [primary] = block(blocks, 'Headline')
    assert primary.index('1858') < primary.index('1474') < primary.index('673')
    assert 'order changes under boundary_caller:dihmm' in primary
    said = primary.split('order changes under boundary_caller:dihmm: ')[1]
    assert said.index('1229') < said.index('1026') < said.index('524')
    [own] = [line for line in block(blocks, 'Reading boundary_caller:dihmm') if line.startswith('- Order')]
    assert own.index('1229') < own.index('1026') < own.index('524')
    compared = cards()._compared(summary, 'main')[('boundary_caller', 'dihmm')]
    assert compared['disagrees'] and compared['status'] == 'order changes'


def test_a_reading_that_keeps_the_order_adds_no_note_to_the_primary_line():
    tables = {'boundary_consensus/pairs.tsv': pairs(1858, 1474, 673), 'boundary_consensus/dihmm_pairs.tsv': pairs(1164, 891, 700)}
    summary, blocks = card_blocks('boundary_consensus_retention', tables, reference_condition='mESC')
    [primary] = block(blocks, 'Headline')
    assert 'order changes' not in primary
    assert not cards()._compared(summary, 'main')[('boundary_caller', 'dihmm')]['disagrees']


# ---- item 2: the own reading's per-region rows ----------------------------------------------------------------------------------


def strength(chr1, chr2, metric='compartment_strength'):
    """Per sample and chromosome strengths: three replicates of Ctl and of Trt; each argument is (Ctl values, Trt values)."""
    rows = []
    for region, (ctl, trt) in (('chr1', chr1), ('chr2', chr2)):
        rows += [dict(sample=f'c{i + 1}', condition='Ctl', contact_type='cis', region=region, metric=metric, strength=v) for i, v in enumerate(ctl)]
        rows += [dict(sample=f't{i + 1}', condition='Trt', contact_type='cis', region=region, metric=metric, strength=v) for i, v in enumerate(trt)]
    return pd.DataFrame(rows)


def genome(values, metric):
    rows = [dict(sample=f'c{i + 1}', condition='Ctl', metric=metric, value=v) for i, v in enumerate(values[0])]
    return pd.DataFrame(rows + [dict(sample=f't{i + 1}', condition='Trt', metric=metric, value=v) for i, v in enumerate(values[1])])


def test_the_own_reading_has_per_region_rows_and_the_card_shows_both_readings_per_region():
    """Q13/Q01: `row_kind=region` own rows were 0. Two regions, two conditions, own and shared differ in chr2 only."""
    up, down = ([2.0, 2.1, 2.2], [3.0, 3.1, 3.2]), ([2.0, 2.1, 2.2], [1.0, 1.1, 1.2])
    tables = {'saddle/strength.tsv': genome(up, 'compartment_strength'),
              'saddle_own_e1/strength.tsv': genome(up, 'compartment_strength_own_e1'),
              'saddle/region_strength.tsv': strength(up, up),
              'saddle_own_e1/region_strength.tsv': strength(up, down, 'compartment_strength_own_e1')}
    summary, blocks = card_blocks('compartment_strength', tables, reference_condition='Ctl')
    own = [r for r in summary.levels if r['reading'] == 'e1_grouping:own' and r['quantity'] == 'strength']
    assert sorted((r['region'], r['condition']) for r in own) == [('chr1', 'Ctl'), ('chr1', 'Trt'), ('chr2', 'Ctl'), ('chr2', 'Trt')]
    lines = block(blocks, 'Reading e1_grouping:own')
    trt = {line.split(':')[0]: line for line in lines if line.startswith('- Trt chr')}
    assert set(trt) == {'- Trt chr1', '- Trt chr2'} and '3.1' in trt['- Trt chr1'] and '1.1' in trt['- Trt chr2']
    shared = block(blocks, 'Numbers, Compartment strength of each chromosome')
    assert any(line.startswith('- Trt chr2') and '3.1' in line for line in shared)
    said = cards()._compared(summary, 'main')[('e1_grouping', 'own')]
    assert said['disagrees'] and 'chr2' in said['detail'] and 'chr1' not in said['detail']


# ---- item 3 and 2: the tables of an option are delivered when it is on -----------------------------------------------------------


def _planner(tmp_path):
    from tests.core.library.test_lane_d_compartment_readings import _planner
    return _planner(tmp_path)


def _port(plan, done, port):
    ports = plan.ws.store.read_receipt(done['run_id'])['measure_ports']
    return (ports.get(port) or {}).get('refs')


def test_the_adjacent_switching_table_is_a_port_of_the_measure_when_the_option_is_on(tmp_path):
    """Q01: `switch_adjacent=[enabled]` ran the step, but the compartment family did not export its output, so the table was never
    delivered and the agent recomputed it."""
    plan = _planner(tmp_path)
    off, _ = plan(['compartment_switching'], condition_order=['Control', 'Treatment'])
    on, _ = plan(['compartment_switching'], condition_order=['Control', 'Treatment'], switch_adjacent=['enabled'])
    assert off['status'] == on['status'] == 'completed'
    assert _port(plan, on, 'compartment_switching.adjacent_steps') == ['full.switching.adjacent.steps']
    assert not _port(plan, off, 'compartment_switching.adjacent_steps')


def test_the_own_per_chromosome_table_is_a_port_the_summary_reads_only_with_the_own_grouping(tmp_path):
    """Q13/Q01: `saddle_own_e1/region_strength.tsv` was written by the own saddle and delivered to no one, so the summary had no
    per-region own rows."""
    plan = _planner(tmp_path)
    own, _ = plan(['compartment_strength'], saddle_groupings=['shared', 'own'])
    shared, _ = plan(['compartment_strength'])
    assert own['status'] == shared['status'] == 'completed'
    assert _port(plan, own, 'compartment_strength.own_chrom_strength') == ['full.strength.saddle_own.regions']
    reads = lambda done: [str(s['in']) for s in plan.ws.store.read_receipt(done['run_id'])['expanded']
                          if s['id'] == 'compartment_strength_summary']
    assert any('saddle_own.regions' in text for text in reads(own))
    # the new port follows the own grouping exactly as the own strength table did
    assert bool(_port(plan, shared, 'compartment_strength.own_chrom_strength')) == bool(_port(plan, shared, 'compartment_strength.own_strength'))


def _exports(fragment):
    return {o['from'] for o in (fragment.get('outputs') or {}).values() if isinstance(o, dict)}


# Families that export only part of a measure on purpose: they consume it (the expression change at a compartment switch reads the sign
# agreement, the segments, the class switches and the adjacent steps of compartment_switching, and nothing else of it).
CONSUMER_FAMILIES = {'expression-change-by-switch'}
def _export_gaps():
    """(family, measure, alias.output) for each output a measure lists (fragment, output in `secondary_outputs`) that a family
    including the measure's primary fragment and exporting the primary output does not export, gated by an option or not. The output
    may be gated in the fragment (`when`) or computed always: either way a family that stops short of it computes a table nobody
    receives. Entries that need a control or name readers are left to the families that read them."""
    fragments = {os.path.basename(os.path.dirname(f)): yaml.safe_load(open(f)) for f in glob.glob(str(CORE / 'fragments/*/fragment.yaml'))}
    gaps = []
    for family, spec in fragments.items():
        alias = {s['include']: s['as'] for s in spec.get('steps') or [] if isinstance(s, dict) and 'include' in s}
        exported = _exports(spec)
        for name, m in MEASURES.items():
            primary = f"{alias.get(m.get('fragment'))}.{m.get('output')}"
            if family in CONSUMER_FAMILIES or primary not in exported:
                continue
            gaps += [(family, name, f"{alias[e['fragment']]}.{e['output']}") for e in m.get('secondary_outputs') or []
                     if e['fragment'] in alias and not e.get('needs_control') and not e.get('readers') and 'when' not in e
                     and f"{alias[e['fragment']]}.{e['output']}" not in exported]
    return gaps


def test_an_output_a_measure_lists_is_exported_by_each_family_that_exports_the_measure():
    """The class of the Q01 loss, plain gaps included: a measure lists (fragment, output) in `secondary_outputs`, and a family fragment
    that includes the fragment and exports the measure's primary output leaves this one out, so the step ran and its table reached no
    measure port (Q01: adjacent_steps, own_chrom_strength; lane D: sharpness.tracks, subcompartments.model_choice, similarity.merge_labels).
    A consumer family that reads only part of a measure is exempt (CONSUMER_FAMILIES)."""
    assert _export_gaps() == []


# ---- lane D: the verdict of each adjacent step is on the card -------------------------------------------------------------------


def steps():
    base = dict(branch='main', switching_min=0.1, switching_max=0.2, n_pairs=4, within_from_max=0.05, within_to_max=0.06, noise=0.06)
    return pd.DataFrame([dict(base, step=1, from_condition='Ctl', to_condition='T1', switching_fraction=0.31, verdict='beyond_replicate_variation',
                              margin=0.25, strength='clear'),
                         dict(base, step=2, from_condition='T1', to_condition='T2', switching_fraction=0.07, verdict='within_replicate_variation',
                              margin=-0.01, strength='clear'),
                         dict(base, step=3, from_condition='T2', to_condition='T3', switching_fraction=float('nan'), verdict='not_evaluable',
                              margin=float('nan'), strength='not_clear', n_pairs=0)])


def test_the_adjacent_reading_prints_the_verdict_of_each_step_in_the_words_of_the_primary_verdict():
    """LA open issue / attitude problem 4: `steps.tsv` held the verdict of each step (beyond or within replicate variation) and the card
    gave only the switching fractions, so the agent read the table to say whether a step was real."""
    summary, blocks = card_blocks('compartment_switching', {'adjacent_switching/steps.tsv': steps()}, reference_condition='Ctl')
    lines = block(blocks, 'Reading switch_reference:adjacent')
    said = {line.split(':')[0]: line for line in lines if '→' in line.split(':')[0]}
    assert 'beyond replicate variation (margin 0.25; replicate-pair spread 0.06)' in said['- Ctl→T1']
    assert 'within replicate variation' in said['- T1→T2'] and 'beyond' not in said['- T1→T2']
    assert 'not computable' in said['- T2→T3']
    assert 'each step against replicate variation' in said['- Ctl→T1'] and 'no test' not in said['- Ctl→T1']
    assert '[not computable]' not in said['- Ctl→T1']
    # the words are the primary verdict's words: the same function prints them
    cards_ = cards()
    assert cards_._tier_words(dict(verdict='beyond_replicate_variation', noise='0.06')) in said['- Ctl→T1']
    # a verdict row is not a test: the step's verdict does not enter the contrast count of the group tests
    assert not any(r['test'] == 'none' for r in summary.contrasts if r.get('reading') == 'switch_reference:adjacent')


def test_the_step_verdict_rows_do_not_move_the_primary_rows_flags():
    levels, contrasts = ms.summarize({'adjacent_switching/steps.tsv': steps()}, MEASURES['compartment_switching']['summary'],
                                     measure='compartment_switching', reference_condition='Ctl')
    stated = contrasts[contrasts['design'] == 'stated']
    assert list(zip(stated['reference'], stated['condition'], stated['today_verdict'])) == [
        ('Ctl', 'T1', 'beyond_replicate_variation'), ('T1', 'T2', 'within_replicate_variation'), ('T2', 'T3', 'not_evaluable')]
    assert (stated['reading'] == 'switch_reference:adjacent').all() and (stated['p'] == '').all()
    assert not stated['flags'].str.contains('reading_').any()


def test_a_summary_row_that_states_a_verdict_names_columns_the_table_delivers():
    from tests.core.engine.test_summary_schema import OWN, measure, problems, refused
    m = measure()
    spec = dict(OWN, value='metric', verdict_of={'reference': 'condition', 'condition': 'condition', 'verdict': 'metric'})
    m['summary']['rows'].append(spec)
    assert problems(m) == []
    spec['verdict_of'] = {'reference': 'condition', 'condition': 'condition', 'verdict': 'no_such_column'}
    assert refused(m, 'no_such_column')
    spec['verdict_of'] = {'reference': 'condition'}
    assert refused(m, 'verdict_of is')


def test_the_rule_outcome_of_a_reading_computed_beside_reaches_the_card_as_a_line_of_its_own(tmp_path):
    """LA open issue (`verdict.by: rule` on beside readings): the rule's table holds the beside window's rows, and the card groups the
    rule lines by the window, so each window gets its line. The two rule-judged measures with a beside reading are listed here; any
    other that gains one has to appear in this test."""
    sided = {n for n, m in MEASURES.items() if isinstance(m.get('verdict'), dict) and m['verdict'].get('by') == 'rule'
             and any(o.get('computed') == 'beside' for sp in (m.get('readings') or {}).values() if isinstance(sp, dict) for o in sp.get('options') or [])}
    assert sided == {'boundary_peak_fraction', 'boundary_per_boundary_change'}
    m = MEASURES['boundary_per_boundary_change']
    table = tmp_path / 'reading.tsv'
    table.write_text('window_bp\tcondition\treading\n200000\tTrt\tweakened_beyond_replicates\n500000\tTrt\tuncertain\n')
    source, lines, notes = cards()._reading_lines(m, [{'table': 'boundary_classes/reading.tsv', 'path': 'reading.tsv'}], tmp_path, None, {})
    assert any('200 kb' in x.replace('\u202f', ' ') or '200000' in x or '200kb' in x for x in lines), lines
    assert any(('500' in x) and 'uncertain' in x for x in lines), lines


# ---- item 4: each replicate's sign against the reference's replicate range --------------------------------------------------------


def counts(ctl, trt, quantity='internal_over_external'):
    rows = [dict(sample=f'c{i + 1}', condition='Ctl', chrom='chr18', start=58700000, end=67700000, region_source='given', **{quantity: v})
            for i, v in enumerate(ctl)]
    rows += [dict(sample=f't{i + 1}', condition='Trt', chrom='chr18', start=58700000, end=67700000, region_source='given', **{quantity: v})
             for i, v in enumerate(trt)]
    return pd.DataFrame(rows)


def test_each_replicate_gets_its_sign_and_whether_it_lies_in_the_reference_replicate_range():
    """Q14 (L43): two replicates a side, the card gave the mean and the lowest and highest sample and no per-replicate sign."""
    levels, contrasts = ms.summarize({'region_contact_counts/samples.tsv': counts([10.0, 12.0], [14.0, 10.5])},
                                     MEASURES['region_contact_counts']['summary'], measure='region_contact_counts', reference_condition='Ctl')
    rows = contrasts[(contrasts['test'] == ms.PER_REPLICATE) & (contrasts['quantity'] == 'internal_over_external')].set_index('statistic')
    assert set(rows.index) == {14.0, 10.5}
    assert rows.loc[14.0, 'effect'] > 0 and 'outside_replicate_range' in rows.loc[14.0, 'flags'] and 'replicate:t1' in rows.loc[14.0, 'flags']
    assert rows.loc[10.5, 'effect'] < 0 and 'within_replicate_range' in rows.loc[10.5, 'flags'] and 'replicate:t2' in rows.loc[10.5, 'flags']
    assert (rows['p'] == '').all() and set(rows['n_cond']) == {1} and set(rows['n_ref']) == {2}
    assert not (contrasts['test'] == 'none').all()      # the group row beside them is the n <= 2 description, untouched


def test_the_card_prints_the_per_replicate_lines_and_keeps_them_out_of_the_group_tests():
    summary, blocks = card_blocks('region_contact_counts', {'region_contact_counts/samples.tsv': counts([10.0, 12.0], [14.0, 10.5])},
                                  reference_condition='Ctl')
    lines = block(blocks, 'Per replicate')
    [ratio] = lines
    assert 't1 14: above the Ctl mean, outside the Ctl replicate range' in ratio
    assert 't2 10.5: below the Ctl mean, inside the Ctl replicate range' in ratio
    tests = [line for title, ls in blocks if title.startswith('Tests without a verdict') for line in ls]
    assert tests and not any('replicate range' in line and 't1' in line for line in tests)


def test_a_single_reference_sample_has_no_range_and_says_so():
    levels, contrasts = ms.summarize({'region_contact_counts/samples.tsv': counts([10.0], [14.0, 10.5])},
                                     MEASURES['region_contact_counts']['summary'], measure='region_contact_counts', reference_condition='Ctl')
    rows = contrasts[contrasts['test'] == ms.PER_REPLICATE]
    assert len(rows) and all('no_reference_range' in f for f in rows['flags'])


# ---- the class lint: every reading computed beside reads what its primary reads -----------------------------------------------------

# A reading whose table has no twin among the primary's tables (adjacent_switching/steps.tsv is the reading's own table), and the readings
# whose rows the primary already holds are not compared; every other reading must carry each non-beside quantity its table delivers.
NO_TWIN = {('compartment_switching', 'switch_reference:adjacent'), ('boundary_insulation_change', 'boundary_source:held_out'),
           ('anchor_motif_orientation', 'anchor_peak_rule:all'),
           # 4b PS: the derivative peak is a remark beside the P(s)-peak headline; its maxima table has no primary twin by design
           ('decay_curve', 'second_diagonal:derivative_remark'),
           # 4b STRP: AA x BB / AB^2 is another column of the classes table (the primary reads the corner ratio of strength.tsv); the
           # paired reading rule gives it its own quantity, so no row of the primary is its twin
           ('compartment_strength', 'strength_formula:class_product'), ('compartment_strength', 'e1_grouping:sign'),
           # 4b TADP
           ('tadcompare_boundary_classes', 'condition_handling:pooled_condition')}      # the pooled run's own table (type_counts), the primary reads the per-pair tables


def _columns(m):
    out = {}
    for item in m.get('delivers') or []:
        out.setdefault(item['table'], set()).update(item.get('columns') or [])
    return out


def _value(spec):
    return spec.get('value') or spec.get('count')


def test_every_reading_the_summary_tags_carries_the_quantities_its_primary_has_on_the_tables_it_reads():
    """P8 (every declared reading delivered), extended: a reading with one row of several is not the same reading card as the primary
    (Q06: the order line exists only where the quantities of one line are all there). The twin of a reading's table is the primary's
    table that shares at least 80 % of its columns with it; a quantity the reading's table does not deliver is not asked for."""
    wrong = []
    for name, m in MEASURES.items():
        rows = ((m.get('summary') or {}).get('rows') or []) if isinstance(m.get('summary'), dict) else []
        columns = _columns(m)
        primary = [r for r in rows if not r.get('reading')]
        tags = {r['reading'] for r in rows if r.get('reading') and not r['reading'].startswith(('test:', 'leave_out:'))}
        for tag in sorted(tags):
            for table in {r['table'] for r in rows if r.get('reading') == tag}:
                have = {_value(r) for r in rows if r.get('reading') == tag and r['table'] == table}
                twins = {r['table'] for r in primary}
                share = lambda p: len(columns.get(p, set()) & columns.get(table, set())) / max(1, len(columns.get(p, set())))
                twin = table if table in twins else max(twins, key=share, default=None)
                if twin is None or share(twin) < 0.8:
                    if (name, tag) not in NO_TWIN:
                        wrong.append((name, tag, table, 'no twin among the primary rows'))
                    continue
                need = {_value(r) for r in primary if r['table'] == twin and not r.get('beside')} & columns.get(table, set())
                if need - have:
                    wrong.append((name, tag, table, sorted(need - have)))
    assert wrong == []


def test_a_reading_may_carry_several_row_specs_but_not_the_same_quantity_twice():
    from tests.core.engine.test_summary_schema import OWN, measure, problems, refused
    m = measure()
    m['summary']['rows'].append(dict(OWN, value='metric'))        # another quantity of the same reading: a row of its own
    assert problems(m) == []
    m['summary']['rows'].append(dict(OWN))                        # the same one again
    assert refused(m, 'already has a row')
    m = measure()
    m['summary']['rows'][0]['per_replicate'] = 'yes'
    assert refused(m, 'per_replicate')
