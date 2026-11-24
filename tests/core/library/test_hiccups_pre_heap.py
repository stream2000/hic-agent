"""hiccups_loops, cooler route: the Java heap of Juicer pre and HiCCUPS is sized from the input, and every chromosome
and resolution that gets no normalization vector or no calls is stated (data_notes -> run page, cards, detail limits),
never dropped. The Juicer and HiCCUPS texts below are real: the `-v` lines of Juicer pre are from a repro on the Q09
Control mcool (chr1, chr4), the HiCCUPS lines from its run on that repro's .hic (record
/work3/Users/qijun/hicagent-runs/labrun/2026-11-22/preheap-hc-probe-202020-castanet-7d346854), the memory-skip lines
are the Q03 r1 lines as quoted by the coverage lead (that entry.log was cleaned up with its run)."""
import json
import stat
import sys

import pytest

from hicagent import memory
from hicagent.library.load import module_at
from tests.helpers.library import SET

hiccups = module_at(SET / 'operators/hiccups_loops.py')
GB = 2 ** 30

Q03_PRE = '''Start preprocess
Calculating contact matrices took: 48841 milliseconds
Calculating norms for zoom BP_25000Not enough memory, skipping chr1
Not enough memory, skipping chr2
c1 chr3 c2 chr3
KR normalization of chr3 at BP_25000 took 7333 milliseconds
Calculating norms for zoom BP_10000Not enough memory, skipping chr1
Not enough memory, skipping chr2
Not enough memory, skipping chr3
c1 chr9 c2 chr9
Calculating norms for zoom BP_5000c1 chr1 c2 chr1
KR normalization of chr1 at BP_5000 took 40448 milliseconds
'''

Q09_V = '''Calculating norms for zoom BP_25000c1 chr1 c2 chr1
KR normalization of chr1 at BP_25000 took 14534 milliseconds
c1 chr2 c2 chr2
c1 chr4 c2 chr4
KR normalization of chr4 at BP_25000 took 7333 milliseconds

Finished writing norms
'''

HICCUPS_CHR4 = '''WARNING: sun.reflect.Reflection.getCallerClass is not supported. This will impact performance.
WARN [2026-11-22T11:20:22,450]  [Globals.java:138] [main]  Development mode is enabled
Reading file: t.hic
Using the following configurations for HiCCUPS:
Config res: 10000 peak: 2 window: 5 fdr: 10% radius: 20000
WARNING - You are using the CPU version of HiCCUPS.
The GPU version of HiCCUPS is the official version and has been tested extensively.
The CPU version only searches for loops within 8MB (by default) of the diagonal and is still experimental.
Using 4 CPU thread(s)
Unable to assess map sparsity; continuing with HiCCUPS
Running HiCCUPS for resolution 10000
Data not available for chr4 at 10000 resolution
Running HiCCUPS for resolution 5000
Data not available for chr4 at 5000 resolution
Running HiCCUPS for resolution 25000
52%
972 features written to file: out/h/enriched_pixels_25000.bedpe
HiCCUPS complete
'''


# ---- reading Juicer pre's output ---------------------------------------------------------------------------------

def test_the_joined_zoom_and_skip_lines_of_a_real_log_give_each_skip_its_resolution():
    skips, failed, zooms, odd = hiccups.parse_pre_output(Q03_PRE)
    assert skips == [('chr1', 25000), ('chr2', 25000), ('chr1', 10000), ('chr2', 10000), ('chr3', 10000)]
    assert failed == zooms == odd == []


def test_a_zoom_that_follows_a_skip_on_the_same_line_does_not_end_up_in_the_chromosome_name():
    skips, *_ = hiccups.parse_pre_output('Not enough memory, skipping chr7Calculating norms for zoom BP_10000'
                                         'Not enough memory, skipping chr8\n')
    assert skips == [('chr7', None), ('chr8', 10000)]


def test_successful_verbose_lines_of_pre_state_nothing():
    assert hiccups.parse_pre_output(Q09_V) == ([], [], [], [])


def test_a_failed_balance_a_skipped_zoom_and_an_unrecognised_memory_line_are_each_read():
    text = ('Calculating norms for zoom BP_5000c1 chr1 c2 chr1\n'
            'FAILED KR normalization of chr4 at BP_5000 took 812 milliseconds\n'
            'FAILED SCALE normalization of chrX at BP_10000 took 9 milliseconds\n'
            'skipping zoomBP_1000\n'
            'Exception in thread "main" java.lang.OutOfMemoryError: Java heap space\n')
    skips, failed, zooms, odd = hiccups.parse_pre_output(text)
    assert skips == [] and failed == [('KR', 'chr4', 5000), ('SCALE', 'chrX', 10000)] and zooms == ['1000']
    assert odd == ['Exception in thread "main" java.lang.OutOfMemoryError: Java heap space']


def test_a_memory_line_that_is_not_a_skip_is_stated_with_what_it_says():
    notes = hiccups.pre_notes(*hiccups.parse_pre_output('Warning: low memory, results may be partial\n'), 'KR', 16, {})
    assert len(notes) == 1 and 'low memory, results may be partial' in notes[0] and 'does not read' in notes[0]


def test_skips_become_one_note_per_resolution_with_the_heap_and_what_each_chromosome_needs():
    skips, failed, zooms, odd = hiccups.parse_pre_output(Q03_PRE)
    notes = hiccups.pre_notes(skips, failed, zooms, odd, 'KR', 126, {'chr1': 178_000_000, 'chr2': 150_000_000})
    assert [n.split(' at ')[1].split(':')[0] for n in notes] == ['25 kb', '10 kb']
    assert notes[0].startswith('Juicer pre had too little heap to compute KR for chr1 (about 166 GB), chr2 (about 140 GB) at 25 kb')
    assert 'the heap was 126 GB' in notes[0] and 'HiCCUPS called no loops on them at 25 kb' in notes[0]
    assert 'chr3' in notes[1] and notes[1].count('chr1') == 1


def test_failed_balances_and_skipped_zooms_have_their_own_notes():
    notes = hiccups.pre_notes([], [('KR', 'chr4', 5000), ('KR', 'chr5', 5000)], ['1000'], [], 'KR', 16, {})
    assert 'could not compute KR for chr4, chr5 at 5 kb' in notes[0] and 'FAILED KR' in notes[0]
    assert 'skipped zoom 1000' in notes[1]


# ---- reading HiCCUPS' output --------------------------------------------------------------------------------------

def test_hiccups_giving_up_on_a_chromosome_at_a_resolution_is_read_from_its_own_line_and_nothing_else_is_flagged():
    missing, dropped, regions, other = hiccups.scan_hiccups_output(HICCUPS_CHR4)
    assert missing == [('chr4', 10000), ('chr4', 5000)] and dropped == [] and regions == 0 and other == []


def test_other_places_hiccups_gives_up_are_stated():
    text = ('No data in map region\nNo data in map region\nUnable to remove low mapQ entries for chr9\n'
            'You do not have KR normalized maps available for this resolution/region.\n'
            'java.io.IOException: Norm could not be found\n\tat juicebox.data.HiCFileTools.triggerNormError(X.java:1)\n'
            'Error in calculateFDR binBL=3\nWarning Hi-C map is too sparse to find many loops via HiCCUPS.\n')
    missing, dropped, regions, other = hiccups.scan_hiccups_output(text)
    assert missing == [] and dropped == ['chr9'] and regions == 2
    assert other == ['You do not have KR normalized maps available for this resolution/region.',
                     'java.io.IOException: Norm could not be found', 'Error in calculateFDR binBL=3',
                     'Warning Hi-C map is too sparse to find many loops via HiCCUPS.']
    notes = hiccups.hiccups_notes(missing, dropped, regions, other, set(), 'KR')
    assert any('dropped every loop of chr9' in n for n in notes) and any('2 times' in n for n in notes)
    assert sum('printed a line that reads like an error' in n for n in notes) == 4


def test_a_vector_gap_that_pre_already_stated_is_not_said_twice():
    missing, *_ = hiccups.scan_hiccups_output(HICCUPS_CHR4)
    notes = hiccups.hiccups_notes(missing, [], 0, [], {('chr4', 10000)}, 'KR')
    assert len(notes) == 1 and 'chr4 at 5 kb' in notes[0] and 'Data not available' in notes[0] and 'no KR vector in the map' in notes[0]


# ---- the heap ----------------------------------------------------------------------------------------------------

def test_the_heap_follows_the_largest_chromosome_never_goes_below_16_gb_and_is_held_to_the_memory_seen():
    small = hiccups.heap_plan(5_000_000, 1000 * GB)
    assert small == {'need_gb': 7, 'cap_gb': 998, 'heap_gb': 16}
    big = hiccups.heap_plan(178_000_000, 1000 * GB)              # Q03 r1's chr1: 1.78e8 pixels
    assert big['need_gb'] == 175 and big['heap_gb'] == 175      # 1.78e11 bytes / 0.9667 of -Xmx, plus 2 GB
    capped = hiccups.heap_plan(178_000_000, 128 * GB)
    assert capped == {'need_gb': 175, 'cap_gb': 126, 'heap_gb': 126}
    assert hiccups.heap_plan(5_000_000, 8 * GB)['heap_gb'] == 6   # the cap forces less than the 16 GB floor
    assert hiccups.heap_plan(None, 1000 * GB) == {'need_gb': None, 'cap_gb': 998, 'heap_gb': 16}   # a native .hic
    assert hiccups.heap_plan(0, GB // 2)['heap_gb'] == 1


def _cgroup(tmp_path, own, levels, available_kb=1572864):
    """A fake cgroup tree: levels = {path: (memory.max, memory.current, page cache bytes)}."""
    root = tmp_path / 'cgroup'
    for path, (limit, current, cache) in levels.items():
        (root / path).mkdir(parents=True, exist_ok=True)
        (root / path / 'memory.max').write_text(limit + '\n')
        (root / path / 'memory.current').write_text(f'{current}\n')
        (root / path / 'memory.stat').write_text(f'anon 1\nactive_file {cache // 2}\ninactive_file {cache - cache // 2}\n')
    (root / own).mkdir(parents=True, exist_ok=True)
    (tmp_path / 'self').write_text(f'0::/{own}\n')
    (tmp_path / 'meminfo').write_text(f'MemTotal: 2097152 kB\nMemFree: 1 kB\nMemAvailable: {available_kb} kB\n')
    return dict(cgroup_file=tmp_path / 'self', cgroup_root=root, meminfo=tmp_path / 'meminfo')


def test_the_memory_to_use_is_the_least_free_over_the_finite_cgroup_levels_else_what_the_machine_has_available(tmp_path):
    # the unit's limit less what is in use, the page cache not counted as in use
    seen = _cgroup(tmp_path, 'user.slice/run.service',
                   {'user.slice/run.service': ('max', 5 * GB, 0), 'user.slice': (str(128 * GB), 40 * GB, 10 * GB), '.': ('max', 0, 0)})
    assert hiccups.visible_memory_bytes(**seen) == 98 * GB
    # a parent that has less free than the child's own limit leaves
    seen = _cgroup(tmp_path / 'b', 'a/b', {'a/b': (str(64 * GB), 4 * GB, 0), 'a': (str(32 * GB), 20 * GB, 0)})
    assert hiccups.visible_memory_bytes(**seen) == 12 * GB
    seen = _cgroup(tmp_path / 'c', 'a', {'a': ('max', 0, 0)}, available_kb=300 * 1024 * 1024)
    assert hiccups.visible_memory_bytes(**seen) == 300 * GB       # MemAvailable, not MemTotal
    assert hiccups.visible_memory_bytes(cgroup_file=tmp_path / 'none', cgroup_root=tmp_path, meminfo=seen['meminfo']) \
        == 300 * GB


def test_a_large_free_host_gives_the_heap_the_input_needs_and_nothing_caps_it_at_16_gb_or_at_the_declaration():
    """300 GiB free and a chromosome of 1.78e8 pixels (Q03's chr1): 1.78e11 bytes = 166 GiB for Juicer's rule, 175 GB with
    the 4% for the Serial GC's maxMemory (measured 0.9667 x Xmx) and the 2 GB margin; the cap is 298 GB."""
    plan = hiccups.heap_plan(178_000_000, 300 * GB)
    assert plan == {'need_gb': 175, 'cap_gb': 298, 'heap_gb': 175}
    assert plan['heap_gb'] > hiccups.MIN_HEAP_GB and plan['heap_gb'] > 64      # the declaration's cooler reservation


# ---- the declaration ---------------------------------------------------------------------------------------------

def test_the_declaration_reserves_18_gb_for_a_native_hic_and_a_fixed_64_gb_for_a_cooler_and_cannot_refuse_a_hic_up_front():
    from tests.helpers.library import shipped
    operator = shipped().operators['hiccups_loops']
    declared = memory.declaration(operator)
    # a bound .hic object has no binning: it counts no matrix
    hic = {'matrices': 0, 'chrom_bins': 0, 'formats': []}
    for units, gb in ((hic, 18.0), ({'matrices': 1, 'chrom_bins': 50_000, 'formats': ['cooler']}, 64.0),
                      ({'matrices': 1, 'chrom_bins': 50_000, 'formats': ['juicer_hic']}, 64.0)):
        form = memory.sized(declared, units)
        assert form is not None and memory.from_declaration(form, units) == gb
    # the 64 GB is a per-matrix part, so the engine's fixed-peak refusal (before any job) does not see it
    assert memory.SCALING & declared.keys()
    assert 'fits to the limit' in declared['basis']


def test_fixed_loops_declares_one_gb_for_a_loop_table_join_whatever_the_number_of_loops():
    """The windowed loop_pairs join keeps its memory to the loops' near pairs, so the declaration is one fixed peak: no unit
    (matrices, bins, pixels) follows the number of loops, and admission counts every fixed_loops job at 1 GB."""
    from tests.helpers.library import shipped
    declared = memory.declaration(shipped().operators['fixed_loops'])
    assert declared['peak_gb'] == 1.0
    for units in ({'matrices': 0, 'chrom_bins': 0, 'formats': []}, {'matrices': 3, 'chrom_bins': 90_000, 'formats': ['cooler']}):
        form = memory.sized(declared, units)
        assert form is not None and memory.from_declaration(form, units) == 1.0


# ---- the whole script, with stand-in tools -----------------------------------------------------------------------

FAKE_HICTK = '''#!{python}
import sys
args = sys.argv[1:]
if '--table' in args:
    print('chrom\\tlength\\nchr1\\t100000\\nchr2\\t90000')
else:
    for chrom, n in (('chr1', {n1}), ('chr2', {n2})):
        for i in range(n):
            print(chrom, i * 5000, i * 5000 + 5000, chrom, i * 5000, i * 5000 + 5000, 1, sep='\\t')
'''

FAKE_JAVA = '''#!{python}
import json, sys
from pathlib import Path
args = sys.argv[1:]
Path({log!r}).open('a').write(json.dumps(args) + '\\n')
if 'pre' in args:
    Path(args[-2]).write_bytes(b'hic')
    print({pre!r}, end='')
else:
    out = Path(args[-1]); out.mkdir()
    (out / 'merged_loops.bedpe').write_text('#chr1\\tx1\\tx2\\tchr2\\ty1\\ty2\\tname\\tscore\\tstrand1\\tstrand2\\tcolor\\tobserved\\n'
        'chr1\\t0\\t5000\\tchr1\\t20000\\t25000\\t.\\t0\\t.\\t.\\t0,0,0\\t12\\n')
    print({hiccups!r}, end='')
'''


def _tools(tmp_path, monkeypatch, pre, hiccups_text, n1=40, n2=10):
    log = tmp_path / 'java.log'
    for name, text in (('hictk', FAKE_HICTK.format(python=sys.executable, n1=n1, n2=n2)),
                       ('java', FAKE_JAVA.format(python=sys.executable, log=str(log), pre=pre, hiccups=hiccups_text))):
        path = tmp_path / name
        path.write_text(text)
        path.chmod(path.stat().st_mode | stat.S_IEXEC)
    monkeypatch.setattr(hiccups, 'HICTK', str(tmp_path / 'hictk'))
    monkeypatch.setattr(hiccups, 'java_command', lambda tmp, heap: [str(tmp_path / 'java'), f'-Xmx{heap}g'])
    return log


def _job(tmp_path, kind='matrix'):
    work, out = tmp_path / 'work', tmp_path / 'out'
    work.mkdir(), out.mkdir()
    source = tmp_path / 'pooled.mcool'
    source.write_bytes(b'x')
    facts = {'sample': 'S', 'condition': 'C', 'reference': {'chroms': [['chr1', 100000], ['chr2', 90000]]},
             'binning': {'bin_size': 5000}}
    job = {'params': {'resolutions': [5000, 10000], 'normalization': 'KR', 'chroms': [], 'bin_size': 5000},
           'inputs': {'matrix': [{'object_id': 'mat-1', 'type': 'matrix', 'path': str(source), 'facts': facts}]},
           'tmp': str(work), 'output_dir': str(out), 'nproc': 1, 'result': str(tmp_path / 'result.json')}
    (tmp_path / 'job.json').write_text(json.dumps(job))
    return tmp_path / 'job.json'


def test_a_small_heap_that_the_memory_seen_forces_gives_a_stated_skip_on_the_run_page_the_cards_and_the_limits(tmp_path, monkeypatch):
    """The skip lines are what Juicer prints when records x 1000 bytes do not fit the heap; the heap here is forced by
    a visible-memory reader injected into main (3 GB seen: a 1 GB heap). The same -Xmx goes to pre and hiccups."""
    from hicagent.delivery_summary import run_stated_limits
    pre = 'Calculating norms for zoom BP_5000Not enough memory, skipping chr1\nCalculating norms for zoom BP_10000Not enough memory, skipping chr1\n'
    log = _tools(tmp_path, monkeypatch, pre, HICCUPS_CHR4.replace('chr4', 'chr1'), n1=40, n2=10)
    hiccups.main(_job(tmp_path), visible=lambda: 3 * GB)
    commands = [json.loads(line) for line in log.read_text().splitlines()]
    assert [c[0] for c in commands] == ['-Xmx1g', '-Xmx1g'] and 'pre' in commands[0] and 'hiccups' in commands[1]
    assert '-v' in commands[0]
    result = json.loads((tmp_path / 'result.json').read_text())
    stats = result['stats']
    assert stats['settings']['java_heap'] == '-Xmx1g' and stats['settings']['java_heap_cap_gb'] == 1
    assert stats['settings']['java_heap_need_gb'] == 3                      # 40 pixels x 1000 bytes (1 GB, rounded up), plus the 2 GB margin
    assert len(stats['data_notes']) == 2          # both skips are at resolutions pre says; HiCCUPS' own lines add nothing new
    assert all(n.startswith('Juicer pre had too little heap to compute KR for chr1') for n in stats['data_notes'])
    gaps = result['facts']['loops']['derivation']['not_called']
    assert {(g['chrom'], g['resolution'], g['because']) for g in gaps} >= {('chr1', 5000, 'heap'), ('chr1', 10000, 'heap')}
    assert stats['not_called'] == gaps
    # what the engine does with it: Data lines, the run page and detail's limits, the card's Trust lines
    receipt = {'dataset_notes': ['balance did not converge for X', *stats['data_notes']]}
    assert run_stated_limits(receipt) == stats['data_notes']
    cards = module_at(SET / 'tools/cards.py')
    lines = cards._stated_limit_lines(receipt)
    assert len(lines) == 2 and lines[0].startswith('Not called (stated by the run): Juicer pre had too little heap')


def test_a_run_with_no_skip_states_nothing_and_keeps_the_loop_facts_as_they_were(tmp_path, monkeypatch):
    log = _tools(tmp_path, monkeypatch, Q09_V, 'Running HiCCUPS for resolution 5000\nHiCCUPS complete\n')
    hiccups.main(_job(tmp_path), visible=lambda: 1000 * GB)
    result = json.loads((tmp_path / 'result.json').read_text())
    assert 'data_notes' not in result['stats'] and 'not_called' not in result['stats']
    assert 'not_called' not in result['facts']['loops']['derivation']
    assert result['stats']['settings']['java_heap'] == '-Xmx16g'
    assert [json.loads(l)[0] for l in log.read_text().splitlines()] == ['-Xmx16g', '-Xmx16g']


def test_hiccups_giving_up_where_pre_said_nothing_is_stated_and_a_chromosome_the_call_does_not_ask_for_is_not(tmp_path, monkeypatch):
    pre = ('Calculating norms for zoom BP_5000Not enough memory, skipping chr2\n'
           'FAILED KR normalization of chr2 at BP_10000 took 3 milliseconds\n')
    _tools(tmp_path, monkeypatch, pre, 'Data not available for chr1 at 5000 resolution\nHiCCUPS complete\n')
    path = _job(tmp_path)
    job = json.loads(path.read_text())
    job['params']['chroms'] = ['chr1']
    path.write_text(json.dumps(job))
    hiccups.main(path, visible=lambda: 1000 * GB)
    notes = json.loads((tmp_path / 'result.json').read_text())['stats']['data_notes']
    assert len(notes) == 1 and notes[0].startswith('HiCCUPS found no KR vector in the map for chr1 at 5 kb and called no loops there')


def test_the_exact_line_hiccups_prints_for_a_chromosome_with_no_vector_is_read_on_both_routes(tmp_path, monkeypatch):
    line = 'Data not available for chr4 at 5000 resolution'
    assert hiccups.scan_hiccups_output(line + '\n')[0] == [('chr4', 5000)]
    assert hiccups.scan_hiccups_output(line)[0] == [('chr4', 5000)]
    # the cooler route (pre said nothing: a silent KR loss) and the native .hic route (no pre at all)
    _tools(tmp_path, monkeypatch, Q09_V, line + '\nHiCCUPS complete\n')
    hiccups.main(_job(tmp_path), visible=lambda: 1000 * GB)
    result = json.loads((tmp_path / 'result.json').read_text())
    [note] = result['stats']['data_notes']
    assert note.startswith('HiCCUPS found no KR vector in the map for chr4 at 5 kb and called no loops there')
    assert result['stats']['settings']['not_called'] == [{'chrom': 'chr4', 'resolution': 5000, 'because': 'no vector'}]
    native = tmp_path / 'native'
    native.mkdir()
    _tools(native, monkeypatch, '', line + '\nHiCCUPS complete\n')
    job = json.loads(_job(native).read_text())
    hic = native / 'x.hic'
    hic.write_bytes(b'h')
    job['inputs'] = {'hic': [{'object_id': 'hic-1', 'type': 'hic_file', 'path': str(hic),
                              'facts': {'sample': 'S', 'condition': 'C', 'reference': {'chroms': [['chr4', 100000]]},
                                        'resolutions': [5000, 10000], 'normalizations': ['KR']}}]}
    (native / 'job.json').write_text(json.dumps(job))
    hiccups.main(native / 'job.json', visible=lambda: 1000 * GB)
    result = json.loads((native / 'result.json').read_text())
    assert result['facts']['loops']['derivation']['not_called'] == [{'chrom': 'chr4', 'resolution': 5000, 'because': 'no vector'}]
    assert result['stats']['settings']['java_heap'] == '-Xmx16g'


def test_pre_that_runs_out_of_heap_ends_in_one_statement_with_the_sizes_and_what_was_skipped(tmp_path, monkeypatch, capsys):
    pre = ('Calculating norms for zoom BP_25000Not enough memory, skipping chr1\n'
           'Exception in thread "main" java.lang.OutOfMemoryError: Java heap space\n\tat juicebox.data.MatrixZoomData.getContactRecordList(X.java:1)\n')
    _tools(tmp_path, monkeypatch, pre, 'HiCCUPS complete\n', n1=40, n2=10)
    with pytest.raises(SystemExit):
        hiccups.main(_job(tmp_path), visible=lambda: 50 * GB)
    said = capsys.readouterr().err.strip()
    assert said.count('\n') == 0 and 'Java trace' in said and 'java.lang' not in said and 'getContactRecordList' not in said
    for text in ('Juicer pre ran out of Java heap for S', 'the input has 50 cis pixels at 5 kb',
                 'the largest chromosome (chr1) 40', 'The heap was 16 GB', 'could use 48 GB when it started',
                 'Skipped before it stopped: chr1 at 25 kb', 'loads a chromosome\'s whole record list'):
        assert text in said, text


def test_hiccups_that_runs_out_of_heap_is_stated_the_same_way(tmp_path, monkeypatch, capsys):
    _tools(tmp_path, monkeypatch, Q09_V, 'Exception in thread "main" java.lang.OutOfMemoryError: Java heap space\n')
    with pytest.raises(SystemExit):
        hiccups.main(_job(tmp_path), visible=lambda: 50 * GB)
    said = capsys.readouterr().err
    assert 'HiCCUPS ran out of Java heap for S' in said and 'The heap was 16 GB' in said


# ---- downstream: the card of a measure that reads the fixed reference loops ---------------------------------------

def test_a_measure_on_fixed_reference_loops_states_the_chromosomes_the_call_could_not_call():
    cards = module_at(SET / 'tools/cards.py')
    gaps = [{'chrom': 'chr4', 'resolution': 5000, 'because': 'no vector'}, {'chrom': 'chr4', 'resolution': 10000, 'because': 'no vector'},
            {'chrom': 'chr9', 'resolution': 25000, 'because': 'heap'}]
    job = {'id': 'reference.loops', 'operator': 'hiccups_loops', 'status': 'completed',
           'params': {'fixed_reference': True, 'resolutions': [5000, 10000, 25000]}, 'settings': {'not_called': gaps}}
    [line] = cards._called_gap_limits({'measure': 'loop_strength', 'depends': ['reference_loops', 'expected']}, [job])
    assert 'chr4: no loops called at 5, 10 kb (no normalization vector in the map); its positions come from 25 kb only' in line
    assert 'chr9: no loops called at 25 kb (Juicer pre had too little heap for KR); its positions come from 5, 10 kb only' in line
    assert 'reference.loops' not in line and 'read by loop_strength' in line      # F1 item 6: the measure, not the step path
    # every requested resolution lost: no positions at all
    job['settings'] = {'not_called': [{'chrom': 'chr4', 'resolution': r, 'because': 'heap'} for r in (5000, 10000, 25000)]}
    [line] = cards._called_gap_limits({'depends': ['reference_loops']}, [job])
    assert 'chr4:' in line and 'it has no positions' in line
    # not a reader of the fixed reference, a per-sample call, or a call with nothing lost: nothing said
    assert cards._called_gap_limits({'depends': ['expected']}, [job]) == []
    assert cards._called_gap_limits({'depends': ['reference_loops']}, [dict(job, params={'fixed_reference': False})]) == []
    assert cards._called_gap_limits({'depends': ['reference_loops']}, [dict(job, settings={})]) == []


def test_the_card_of_a_measure_on_fixed_reference_loops_carries_the_statement_among_its_limits(tmp_path):
    """Through card(): the statement is one of the card's limits (the brief and the full card, and the limits count)."""
    cards = module_at(SET / 'tools/cards.py')
    render = cards._catalog()
    measure = render.registry()['loop_strength']
    job = {'id': 'reference.loops', 'operator': 'hiccups_loops', 'status': 'completed',
           'params': {'fixed_reference': True, 'resolutions': [5000, 10000, 25000]},
           'settings': {'not_called': [{'chrom': 'chr4', 'resolution': 5000, 'because': 'no vector'},
                                       {'chrom': 'chr4', 'resolution': 10000, 'because': 'no vector'}]}}
    said = 'Fixed reference loop positions (read by loop_strength) leave out what HiCCUPS could not call: chr4: no loops called at 5, 10 kb'
    with_gap = cards.card(measure, {'measure': 'loop_strength'}, [], tmp_path, {}, set(), render, [], steps=[job])
    without = cards.card(measure, {'measure': 'loop_strength'}, [], tmp_path, {}, set(), render, [], steps=[])
    for page in ('brief', 'full'):
        assert any(said in line for line in with_gap[page]) and not any(said in line for line in without[page])
    assert with_gap['limits'] == without['limits'] + 1
