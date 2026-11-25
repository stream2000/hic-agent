"""Lane L2 (the library as a file): the asked quantity of every measure, its method and its label, library.tsv, the layered find.

Declared in the core set: composition.yaml `same_quantity:` (a short lab-generic phrase -> the measures that answer it, each with its
method; two or more under one phrase are different methods for one quantity) and `no_quantity:` (a measure that answers none, with the
reason); the measure file's `label` (field_standard / alternative / lab_default) with its `label_basis` (papers and words, never a
paper's result, never read off a group). Nothing is ranked, scored or recommended (decision F1: a fixed order).

The lints are static: every measure of the set is under a phrase or in `no_quantity`; a group of two or more has a method each and a
label each; a field standard or lab default has a basis whose papers exist; no "secondary reading" in the set's text; a measure whose
summary rows all carry a region declares `key` rows or is listed with the reason. The regressions: library.tsv; the Q12-shaped layered
find (the boundary-change group shows TADCompare and the insulation measures, each with its label, and the line that says it filtered
and where the full list is); and under classic nothing of it is read (find, the lists, describe are as before)."""
import re
from pathlib import Path

import pytest
import yaml

from hicagent.catalog import Catalog
from hicagent.finding import listing_module
from tests.helpers.engine import toy_workspace
from tests.helpers.library_tree import REPO

CORE = REPO / 'sets/core'
LABELS = {'field_standard', 'alternative', 'lab_default'}
QUESTION = 'Which TAD boundaries changed between the conditions, and how much?'

# (measure, quantity): a measure whose title or user_says holds all the words of a quantity and is not under it, with why it answers
# something else. (The lab set's measures are not in the core composition; the four found are listed too.)
ALLOWED = {
    ('compartment_domain_contact_change', 'domain change between conditions'): 'the contact O/E change of the fixed domains split by reference compartment class: a compartment-domain question, not a per-domain change',
    ('compartment_domain_pileup_change', 'domain change between conditions'): 'the rescaled pileup of domains by reference compartment class: an aggregate by class, not a per-domain change',
    ('compartment_domain_signal_change', 'domain change between conditions'): 'a ChIP signal over the same fixed domains, not Hi-C contacts',
    ('boundary_insulation_change', 'domain change between conditions'): 'insulation at TAD boundaries; domains only name where the boundaries are taken from',
    ('decay_slope', 'loop change between conditions'): 'reads a loop-size signature off P(s); no loop is called or scored',
    ('domain_rescaled_pileup', 'domain change between conditions'): 'one aggregate map of all domains with their flanks, no change per domain',
    ('insulation_profile', 'boundary change between conditions'): 'a meta-profile of insulation around positions, not a change between conditions',
    ('loop_strength_by_anchor_peaks', 'loop change between conditions'): 'splits a loop strength change by factor peaks at the anchors: the loop change itself is loop_strength',
    ('reference_drf_selected_cosine', 'similarity between samples'): 'similarity of DRF profiles within selected regions, not of whole maps',
}
STOP = {'between', 'conditions', 'per', 'of', 'sample', 'samples'}

# A measure whose summary rows all carry a region (a chromosome, a pair, a class) has no one number: the card says so unless a row is
# declared `key: true`. These are listed with the reason; a new one declares its key rows or is added here.
ALL_REGIONAL = ('each row of its summary is a reading (a pair of samples, a class, a chromosome, a position set): the card lists '
                'them, none stands for the measure')
NO_KEY = {n: ALL_REGIONAL for n in (
    'ab_interaction_ratio', 'anchor_motif_orientation', 'boundary_consensus_retention', 'condition_separation', 'contact_correlation_map',
    'contact_correlation_map_juicer', 'contact_map', 'contact_map_ratio', 'contact_von_neumann_entropy', 'differential_contacts',
    'domain_per_domain_change', 'domain_retention_overlap', 'e1_gc_correlation', 'e1_signal_correlation', 'expression_by_compartment',
    'expression_change_by_compartment_switch', 'feature_association', 'insulation_track_correlation', 'insulation_variance',
    'interval_class_contacts', 'interval_class_enrichment', 'library_batches', 'loop_anchor_networks', 'loop_anchor_peak_fraction',
    'matrix_pearson_correlation', 'matrix_spearman_correlation', 'oci_feature_association', 'reference_loops', 'reference_pc1',
    'region_contact_counts', 'registered_loop_count', 'registered_tad_count', 'replicate_genomedisco', 'replicate_scc',
    'signal_by_compartment', 'subcompartment_profile', 'subcompartment_states', 'tadcompare_boundary_classes')}
NO_SUMMARY = ('no summary rows: the measure delivers tables only, its card has the tables')
NO_KEY.update({n: NO_SUMMARY for n in ('condition_delta', 'directionality_index', 'local_distal_ratio', 'open_chromatin_index')})
SCOPE = ('analysis', 'window_bp', 'tolerance_bp', 'flank_bp', 'low_bp', 'high_bp', 'motif_class', 'chroms')


def _core_measures():
    out = {}
    for path in sorted((CORE / 'measures').glob('*.yaml')):
        m = yaml.safe_load(path.read_text())
        if m.get('kind') == 'measure':
            out[m['measure']] = m
    return out


@pytest.fixture(scope='module')
def world(tmp_path_factory):
    """(workspace, library, listing module, catalog), built once: the toy workspace on the core set takes ~30 s to open."""
    ws = toy_workspace(tmp_path_factory.mktemp('same_quantity'))
    lib = ws.library()
    return ws, lib, listing_module(lib), Catalog(lib)


# ---- the declarations ----
def test_every_core_measure_is_under_a_quantity_or_listed_with_a_reason(world):
    cat = world[3]
    groups = cat.quantities()    # raises on an unknown measure, a group of two with no method
    under = {n for members in groups.values() for n in members}
    none = cat.no_quantity()
    core = set(_core_measures())
    assert not (under & set(none)), 'a measure is under a quantity or listed without one, not both'
    assert not sorted(core - under - set(none)), 'declare composition.yaml same_quantity (or no_quantity with the reason) for ' + str(sorted(core - under - set(none)))
    assert not sorted((under | set(none)) - core - set(cat.registry())), 'unknown names in composition.yaml'
    assert all(none.values()) and all(isinstance(r, str) and r.strip() for r in none.values())
    for quantity, members in groups.items():
        assert list(members) == sorted(members), f'{quantity}: members are kept in name order, never ranked'
        assert not re.search(r'\b(best|recommend|prefer|first choice|top|default)\w*', quantity, re.I), quantity
        if len(members) > 1:
            assert all(members.values()), f'{quantity}: each method is named'


def test_two_measures_of_a_quantity_name_each_other_in_library_tsv(world):
    ws, lib, module, cat = world
    rows = {r['measure']: r for r in module.library_rows(lib, ws.dataset)}
    for quantity, members in cat.quantities().items():
        for name in members:
            row = rows[name]
            assert quantity in row['quantity'].split('; ')
            others = row['same_quantity_other_methods'].split('; ') if row['same_quantity_other_methods'] else []
            for other, method in members.items():
                if other != name:
                    assert f'{other} ({method})' in others, f'{name} does not name {other} ({method}) for {quantity}'
            assert not any(o.startswith(name + ' (') for o in others), f'{name} names itself'


def test_a_measure_whose_words_read_like_a_quantity_is_under_it_or_allowed_with_a_reason(world):
    cat = world[3]
    reg = cat.registry()
    groups = cat.quantities()
    hits = []
    for quantity, members in groups.items():
        if len(members) < 2:
            continue   # a measure alone under its phrase has no other method to name
        words = [w for w in quantity.split() if w not in STOP]
        for name, m in reg.items():
            if name in members or m.get('kind') != 'measure':
                continue
            phrases = [(m.get('title') or '').replace('_', ' '), *cat.user_says(m)]
            if any(all(re.search(r'(?<![a-z0-9])(' + '|'.join({re.escape(w), re.escape(w) + 's', re.escape(w) + 'es', re.escape(w[:-1]) + 'ies'}) + r')(?![a-z0-9])',
                                p.lower()) for w in words) for p in phrases):
                hits.append((name, quantity))
    new = sorted(h for h in hits if h not in ALLOWED)
    assert not new, ('put these under the quantity in composition.yaml same_quantity if they answer it, else list them in ALLOWED with the reason:\n'
                     + '\n'.join(f'{a} -> {b}: ' + (reg[a].get('title') or '') for a, b in new))
    stale = [h for h in ALLOWED if h not in hits]
    assert not stale, f'ALLOWED entries that no longer hit (delete them): {stale}'


def test_labels_carry_a_basis_and_none_is_a_field_standard_without_one():
    papers = {p.stem for p in (CORE / 'references/papers').glob('*.yaml')}
    groups = yaml.safe_load((CORE / 'composition.yaml').read_text())['same_quantity']
    in_group = {n for members in groups.values() if len(members) > 1 for n in members}
    measures = _core_measures()
    for name, m in measures.items():
        label, basis = m.get('label'), m.get('label_basis')
        if name in in_group:
            assert label in LABELS, f'{name}: a measure under a quantity with another method declares its label ({sorted(LABELS)})'
        if label is None:
            assert basis is None, f'{name}: a basis without a label'
            continue
        assert label in LABELS, f'{name}: label {label!r}'
        if label in ('field_standard', 'lab_default'):
            assert isinstance(basis, dict) and basis.get('says', '').strip(), f'{name}: a {label} needs its basis (label_basis: paper, says)'
        if label == 'field_standard':
            assert basis.get('paper'), f'{name}: a field standard cites the method paper'
        if basis:
            assert set(basis) <= {'paper', 'says'}, f'{name}: label_basis is paper and says'
            cited = basis.get('paper') or []
            cited = [cited] if isinstance(cited, str) else cited
            assert all(p in papers for p in cited), f'{name}: {[p for p in cited if p not in papers]} is not a registered paper'
            # a basis names a method or a convention; the finding of a paper is not a basis for a label
            assert not re.search(r'\b(result|found|showed|shows that|outperform|best|better)\b', basis.get('says', ''), re.I), f'{name}: the basis is a method, not a result'
    # one group has a field standard at most: the others are alternatives
    for q, members in groups.items():
        assert sum(measures[n].get('label') == 'field_standard' for n in members) <= 1, q


def test_no_secondary_reading_in_the_sets_text():
    """A reading beside the primary is named by its source (the paper or method), never "secondary reading" (audit 11)."""
    hits = []
    for root in (REPO / 'sets/core', REPO / 'sets/lab'):
        for path in root.rglob('*'):
            if path.suffix in ('.yaml', '.py', '.md') and path.is_file() and re.search(r'secondary reading', path.read_text(), re.I):
                hits.append(str(path.relative_to(REPO)))
    assert not hits, f'name the reading by its source in: {hits}'


def test_a_measure_with_no_one_number_declares_key_rows_or_is_listed_with_a_reason():
    found = {}
    for name, m in _core_measures().items():
        summary = m.get('summary')
        rows = summary.get('rows') if isinstance(summary, dict) else None
        if not rows:
            found[name] = 'none'
            continue

        def regional(spec):
            by = [c for c in spec.get('by') or [] if c not in ('condition', 'sample', 'depth_seed') and c not in SCOPE]
            return by + ([spec['count']] if spec.get('count') else [])
        if all(regional(r) for r in rows):
            found[name] = 'regional'
        if any(r.get('key') for r in rows):
            found.pop(name, None)
            assert all(regional(r) for r in rows), f'{name}: key rows are for a measure whose rows all carry a region'
    new = sorted(set(found) - set(NO_KEY))
    assert not new, f'mark the readings the answer must state with `key: true` on their summary rows, or list the measure in NO_KEY with the reason: {new}'
    stale = sorted(set(NO_KEY) - set(found))
    assert not stale, f'NO_KEY entries with a key row or a one-number row now (delete them): {stale}'
    assert 'cis_trans_probability' not in found
    keys = [r['value'] for r in _core_measures()['cis_trans_probability']['summary']['rows'] if r.get('key')]
    assert keys == ['plateau_distance_bp', 'last_cis_over_trans']


def test_a_key_row_reaches_the_opening_line_of_a_measure_with_no_one_number():
    from hicagent.library import module_at
    cards = module_at(CORE / 'tools/cards.py')
    spec = {'by': ['chrom', 'condition'], 'key': True, 'label': 'Plateau distance'}
    labels = {('*', 'plateau', 'plateau_distance'): spec}
    rows = [{'row_kind': 'plateau', 'quantity': 'plateau_distance', 'condition': c, 'region': r, 'value': v, 'branch': 'main'}
            for c, r, v in (('ctrl', 'chr1', '90000000'), ('treated', 'chr1', '70000000'))]
    blocks, heads = cards._level_lines(labels, cards._Summary(rows, [], (), {'levels': 'levels.tsv'}), 'main', 'depth', 'ctrl')
    assert dict(heads) == {'chr1 treated': {'Plateau distance': ('70000000', 'levels.tsv')},
                           'chr1 ctrl': {'Plateau distance': ('90000000', 'levels.tsv')}}, heads
    without = {('*', 'plateau', 'plateau_distance'): {'by': ['chrom', 'condition'], 'label': 'Plateau distance'}}
    assert cards._level_lines(without, cards._Summary(rows, [], (), {'levels': 'levels.tsv'}), 'main', 'depth', 'ctrl')[1] == []


# ---- library.tsv ----
def test_library_tsv_is_one_row_per_measure_in_the_fixed_catalog_order(world):
    ws, lib, module, cat = world
    text = module.library_tsv(lib, ws.dataset)
    header, *body = text.rstrip('\n').split('\n')
    assert header.split('\t') == list(module.LIBRARY_COLUMNS)
    assert not {'rank', 'score', 'recommended', 'preferred'} & set(header.split('\t'))
    rows = [dict(zip(module.LIBRARY_COLUMNS, line.split('\t'))) for line in body]
    assert [r['measure'] for r in rows] == [r[1] for r in module._once(module._rows(lib, ws.dataset, 'measures'))], 'the catalog order, not a ranking'
    assert all(len(line.split('\t')) == len(module.LIBRARY_COLUMNS) for line in body)
    by = {r['measure']: r for r in rows}
    tad, ins = by['tadcompare_boundary_classes'], by['insulation_differential']
    assert tad['quantity'] == 'boundary change between conditions' and tad['method'] == 'TADCompare' and tad['label'] == 'field standard'
    assert 'cresswell2020' in tad['label_basis']
    assert ins['label'] == 'alternative' and 'tadcompare_boundary_classes (TADCompare)' in ins['same_quantity_other_methods'].split('; ')
    assert by['reference_pc1']['quantity'] == '' and by['reference_pc1']['label'] == ''


# ---- the layered find ----
def _layered_page(world, monkeypatch, question=QUESTION):
    monkeypatch.setenv('HICAGENT_PRESENTATION', 'layered')
    return world[0].find(question)['page']


def test_the_layered_find_names_tadcompare_beside_the_insulation_measures_and_says_it_filtered(world, monkeypatch):
    ws, lib, module, _ = world
    page = _layered_page(world, monkeypatch)
    lines = page.split('\n')
    assert lines[0].startswith('For each part: where its quantity has more than one measure below')
    assert 'at least two' not in page and 'labelled field standard, describe that one first' in lines[0]
    assert 'fixed order, nothing ranked' in page
    path = Path.cwd() / 'library.tsv'            # the caller's folder, where the agent works (the engine's workspace is out of its reach)
    assert path.is_file() and path.read_text() == module.library_tsv(lib, ws.dataset)
    filtered = next(line for line in lines if line.startswith('Measures filtered by the asked quantity'))
    assert 'not a ranking' in filtered and '"boundary change between conditions" (request words: ' in filtered and 'boundaries' in filtered
    assert f'The full list of {len(module._once(module._rows(lib, ws.dataset, "measures")))} measures is in {path}' in filtered
    start = lines.index('[boundary change between conditions]')
    group = []
    for line in lines[start + 1:]:
        if not line.startswith('- '):
            break
        group.append(line)
    names = [line.split(' | ')[0][2:] for line in group]
    assert names == sorted(names, key=lambda n: [r[1] for r in module._once(module._rows(lib, ws.dataset, 'measures'))].index(n)), 'catalog order'
    assert {'insulation_differential', 'tadcompare_boundary_classes', 'boundary_count_change'} <= set(names)
    tad = next(line for line in group if line.startswith('- tadcompare_boundary_classes'))
    ins = next(line for line in group if line.startswith('- insulation_differential'))
    assert 'method: TADCompare' in tad and 'label: field standard (cresswell2020' in tad
    assert 'method: test per bin' in ins and 'label: alternative' in ins
    for word in ('recommended', 'best method', 'first choice', 'preferred'):
        assert word not in page.lower(), word
    assert 'one line per family' not in page


def test_the_layered_find_gives_the_families_when_no_quantity_matches(world, monkeypatch):
    page = _layered_page(world, monkeypatch, 'xyzzy plugh')
    assert 'no asked quantity of the library matches the words of the request (English only)' in page
    assert 'the full list of ' in page and 'library.tsv' in page and 'Measures filtered' not in page
    assert re.search(r'^\[boundary\] \d+: ', page, re.M)


def test_the_layered_find_gives_one_line_per_parameter_set(world, monkeypatch):
    classic = world[0].find(QUESTION)['page']
    layered = _layered_page(world, monkeypatch)
    assert len(layered) < len(classic) + 100
    assert 'describe(names=["<name>"]) gives the values and their sources' in layered


# ---- under classic nothing of it shows (byte-equal to today's) ----
def test_under_classic_find_the_lists_and_describe_never_read_the_declaration(world, monkeypatch):
    ws, lib, module, cat = world

    def refused(self, *a, **k):
        raise AssertionError('classic read the same_quantity declaration')
    monkeypatch.setattr(Catalog, 'quantities', refused)
    monkeypatch.setattr(Catalog, 'no_quantity', refused)
    monkeypatch.delenv('HICAGENT_PRESENTATION', raising=False)
    page = ws.find(QUESTION)['page']
    for text in ('library.tsv', 'same quantity', 'field standard', 'label:', 'filtered by the asked quantity', 'candidates for its quantity'):
        assert text not in page, text
    assert module.COMPACT_BUDGET == 25000
    assert not any('same quantity' in line or 'label:' in line for line in module.compact(lib, ws.dataset, budget=10 ** 7))
    assert 'same_quantity' not in cat.name_page('insulation_differential')


def test_the_describe_page_lists_the_other_methods_under_layered_only(world, monkeypatch):
    cat = world[3]
    monkeypatch.setenv('HICAGENT_PRESENTATION', 'layered')
    (group,) = cat.name_page('insulation_differential')['same_quantity']
    assert group['asked_quantity'] == 'boundary change between conditions'
    names = [o['measure'] for o in group['other_methods']]
    assert names == sorted(names) and 'tadcompare_boundary_classes' in names and 'insulation_differential' not in names
    tad = next(o for o in group['other_methods'] if o['measure'] == 'tadcompare_boundary_classes')
    assert tad['method'] == 'TADCompare' and tad['title'] == 'TADCompare differential boundary classes'
    assert 'ranks and recommends none' in group['order']
    assert 'same_quantity' not in cat.name_page('reference_pc1')


def test_the_presentation_key_is_classic_or_layered(monkeypatch):
    from hicagent_config import Config
    monkeypatch.delenv('HICAGENT_PRESENTATION', raising=False)
    assert Config().presentation in ('classic', 'layered')
    monkeypatch.setenv('HICAGENT_PRESENTATION', 'layered')
    assert Config().presentation == 'layered'
    monkeypatch.setenv('HICAGENT_PRESENTATION', 'fancy')
    with pytest.raises(ValueError):
        Config().presentation


# ---- the texts the agent reads (LAYERED-PROMPT-REVIEW §3: the find bullet; classic is byte-equal) ----
EVERY_LINE = re.compile(r'every (scientific question and every )?(question and )?measure, one line each')


def _texts(tmp_path):
    import asyncio
    from tests.helpers.engine import mcp_server
    server, call = mcp_server(tmp_path)
    tools = {t.name: t.description or '' for t in asyncio.run(server.list_tools())}
    return server.instructions or '', tools, call


def test_under_layered_the_find_description_and_the_usage_find_bullet_are_the_review_text_and_no_text_says_every_measure_one_line_each(tmp_path, monkeypatch):
    monkeypatch.delenv('HICAGENT_PRESENTATION', raising=False)
    (tmp_path / 'classic').mkdir()
    (tmp_path / 'layered').mkdir()
    classic_instructions, classic_tools, classic_call = _texts(tmp_path / 'classic')
    assert EVERY_LINE.search(classic_instructions) and EVERY_LINE.search(classic_tools['find']), 'classic keeps today\'s text'
    monkeypatch.setenv('HICAGENT_PRESENTATION', 'layered')
    instructions, tools, call = _texts(tmp_path / 'layered')
    from hicagent.library import module_at
    module = module_at(CORE / 'tools/listing.py')
    bullet = ("find(question=...) gives this dataset's facts, the questions, and the measures whose quantity matches the request; "
              "it names the quantities and the words that matched. `library.tsv` in the workspace holds every measure, one row each, "
              "in a fixed order (nothing is ranked), with its quantity, method, label and the other methods for the same quantity; grep it.")
    assert module.LAYERED_FIND == bullet
    assert '- ' + bullet in instructions and bullet in tools['find']
    usage = call('describe', names=['usage'])
    assert bullet in usage
    for name, text in (('instructions', instructions), *tools.items(), ('describe usage', usage), ('find page', call('find', question=QUESTION))):
        assert not EVERY_LINE.search(text), f'{name} still says "every measure, one line each" under layered'
    assert 'catalog(kind=' in instructions   # the "Ways to fetch" line still names the lists
    # the rest of the find description is unchanged: the sentences before and after the clause
    assert tools['find'].count('query is refused') == classic_tools['find'].count('query is refused') == 1
    assert 'A reply longer than 40,000 characters is kept whole in a file in the workspace' in tools['find']


def test_under_classic_the_usage_text_is_today_s_byte_for_byte(world, monkeypatch):
    ws, lib, module, cat = world
    monkeypatch.delenv('HICAGENT_PRESENTATION', raising=False)
    assert module.usage() == module.USAGE
    assert "- find(question=...) gives this dataset's facts and every question and measure, one line each, in a fixed order" in module.USAGE
    assert ws.describe('usage')['page'] == module.USAGE
    monkeypatch.setenv('HICAGENT_PRESENTATION', 'layered')
    assert module.usage() == module.USAGE_LAYERED != module.USAGE
    assert module.USAGE_LAYERED.replace('- ' + module.LAYERED_FIND, '').count('Ways in') == 1
