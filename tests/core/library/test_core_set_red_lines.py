"""Red-line check: the shipped core set (`assets/sets/core/`, every file of every type) holds no evaluation question id, no sample
name registered in a lab or coverage registry, and no evaluation or run path. Those belong to the lab set, the registries and the
evaluation repositories, never to what a stranger's checkout ships.

The violations left are listed in KNOWN (file, kind, token, the lines they stand on at this commit, why they stay).
The test fails on a violation that is not listed and on a listed one that is gone, so the list only shrinks. The lines are a
record for the reader and are not compared (an edit elsewhere in the file must not break this test); the count per
(file, kind, token) is.

Registered sample names (REGISTERED_SAMPLES) are the keys under `samples:` of the lab registries (the registry directory of the
coverage wave and the integration repository's `data/registry/`), 207 names. Left out, because they are also ordinary words or
public biology names that a method description may use: `Control` and `untreated` (a condition word), `GM06990` and `GM12878`
(cell lines, named in the papers the library cites). Every other name stays on the list, and is matched as a whole token: a letter
or digit on either side makes it another word (so `Control_1` does not match `Control_12`).
"""
import gzip
import re

from tests.helpers.library_tree import REPO

CORE = REPO / 'sets' / 'core'

QUESTION_ID = re.compile(r'(?<![A-Za-z0-9_])Q[0-9]{2}(?![A-Za-z0-9_])')
EVALUATION_PATH = re.compile(r'/work3/|/work2/|coverage-wave|holdout|hicagent-runs')

LEFT_OUT = {'Control', 'untreated', 'GM06990', 'GM12878'}
REGISTERED_SAMPLES = sorted(set('''
6M_1 6M_2 9Y_1 9Y_2 Auxin2days_R1 Auxin2days_R2 BRD3162 BRD3162N BRD3170N BRD3179 BRD3179N BRD3187 BRD3187N BRD3328N BRD3378
BRD3409N BRD3412 BRD3462 BRD3462N CN_rep1 CN_rep2 CN_rep3 CN_rep4 CN_rep5 CN_rep6 CTCFKD_1 CTCFKD_120h CTCFKD_2 CTCFKD_626_628
CTCFKD_72h CTCFKD_merged Control_1 Control_2 Control_3 Control_4 Control_5 Control_6 Control_merged E70_1 E70_2 ESCO1KD_1 ESCO1KD_2
ESCO1KD_merged ES_rep1 ES_rep2 ES_rep3 ES_rep4 FHC-1 FHC-2 FLS_TNF_412 FLS_TNF_415A FLS_TNF_415B FLS_TNF_420 FLS_TNF_424
FLS_TNF_427 FLS_TNF_429 FLS_Unstim_412 FLS_Unstim_415A FLS_Unstim_415B FLS_Unstim_420 FLS_Unstim_424 FLS_Unstim_427
FLS_Unstim_429 Growing_1 Growing_2 HCT116-0h-1 HCT116-0h-2 HDAC8KO_G1_rep1 HDAC8KO_G1_rep2 IMR90_rep1 IMR90_rep2 JQ1_minus
JQ1_plus LS174T-1 LS174T-2 MGH1904 MGH2231 MGH2834 MGH3535 MGH5328 MGH8416 Mau2KD NIPBLKD_1 NIPBLKD_2 NIPBLKD_24h NIPBLKD_48h
NIPBLKD_72h NIPBLKD_merged NIPBLKD_si8 NIPBL_R1 NIPBL_R2 NIPBL_Rad21_KD NPC_rep1 NPC_rep2 NPC_rep3 NPC_rep4 PDS5ABKD PDS5AKD_48h
PDS5AKD_72h PDS5AKO_G1_rep1 PDS5AKO_G1_rep2 PDS5A_HDAC8_DKO_G1_rep1 PDS5A_HDAC8_DKO_G1_rep2 PDS5BKD PDS5BKO_G1_rep1
PDS5BKO_G1_rep2 Pds5AB_RNAi RKO-1 RKO-2 RPE1_WT RPE1_delXa RPE1_delXi Rad21KD_1 Rad21KD_2 Rad21KD_3 Rad21KD_merged SW480-1 SW480-2
Senescent_1 Senescent_2 TAM_R1 TAM_R2 UNTR_R1 UNTR_R2 Untreated_R1 Untreated_R2 WAPLKD WT_G1_rep1 WT_G1_rep2 WT_G1_rep3 WT_G1_rep4
WT_G1_rep5 WT_G2 WT_ProM WT_S Wapl_Pds5AB_RNAi Wapl_RNAi Washoff2days_R1 Washoff2days_R2 cortex_rep1 cortex_rep2 hESC_rep1
hESC_rep2 mESC_rep1 mESC_rep2 treated_180min_withdraw treated_180min_withdraw_combined treated_20min_withdraw
treated_20min_withdraw_combined treated_40min_withdraw treated_40min_withdraw_combined treated_60min_withdraw
treated_60min_withdraw_combined treated_6hr treated_6hr_combined untreated_combined
'''.split()))
# GEO accessions and the HCT116 RAD21-mAC run names are registered sample names too (GSM2745839..GSM2745859; the HCT116_RAD21mAC_*
# runs): matched by shape, so a new run of either family cannot slip in.
SAMPLE_SHAPES = [re.compile(r'(?<![A-Za-z0-9_])GSM27458(?:39|4[0-9]|5[0-9])(?![A-Za-z0-9_])'),
                 re.compile(r'(?<![A-Za-z0-9])HCT116_RAD21mAC_[A-Za-z0-9_]+')]
SAMPLE_NAMES = [(name, re.compile(r'(?<![A-Za-z0-9])' + re.escape(name) + r'(?![A-Za-z0-9])')) for name in REGISTERED_SAMPLES]
ANY_SAMPLE_NAME = re.compile(r'(?<![A-Za-z0-9])(?:' + '|'.join(re.escape(n) for n in sorted(REGISTERED_SAMPLES, key=len, reverse=True))
                             + r')(?![A-Za-z0-9])')   # one pass per line; the per-name patterns above only serve the pattern test

# (file under sets/core, kind, token) -> (lines at this commit, why it stays). Delete an entry in the commit that removes its violation.
# No violation is left: the last four (docstrings of three operator sources) were reworded in 4b lane F, which moved those operators' versions.
# A new one goes here only with a reason; the test fails on a listed one that is gone, so the list only shrinks.
KNOWN = {}


def lines_of(path):
    """The text lines of a file of any type; a gzip file is read decompressed, any other binary file as latin-1."""
    raw = path.read_bytes()
    if raw[:2] == b'\x1f\x8b':
        try:
            raw = gzip.decompress(raw)
        except OSError:
            pass
    return raw.decode('utf-8', errors='replace').splitlines()


def violations():
    """Counter of (file, kind, token) over the core set, and the lines each stands on."""
    found = {}
    for path in sorted(p for p in CORE.rglob('*') if p.is_file() and '__pycache__' not in p.parts):
        rel = path.relative_to(CORE).as_posix()
        for number, line in enumerate(lines_of(path), 1):
            hits = [('question id', m.group()) for m in QUESTION_ID.finditer(line)]
            hits += [('evaluation path', m.group()) for m in EVALUATION_PATH.finditer(line)]
            hits += [('sample name', m.group()) for shape in SAMPLE_SHAPES for m in shape.finditer(line)]
            if ANY_SAMPLE_NAME.search(line):   # rare: tell which names, one by one
                hits += [('sample name', name) for name, pattern in SAMPLE_NAMES if pattern.search(line)]
            for kind, token in set(hits):
                found.setdefault((rel, kind, token), []).append(number)
    return found


def test_core_set_holds_no_question_id_registered_sample_or_evaluation_path():
    """Nothing in assets/sets/core names a question, a registered sample or an evaluation path beyond the listed known violations."""
    found = violations()
    listed = {key: value[0] for key, value in KNOWN.items()}
    new = {key: lines for key, lines in found.items() if key not in KNOWN}
    changed = {key: (len(listed[key]), len(found[key])) for key in KNOWN if key in found and len(found[key]) != len(listed[key])}
    gone = [key for key in KNOWN if key not in found]
    message = []
    if new:
        message.append('violations not in KNOWN (remove them from the core set, or if it is a lab fact move it to sets/lab):\n'
                       + '\n'.join(f'  {rel}:{",".join(map(str, lines))}  {kind}  {token}' for (rel, kind, token), lines in sorted(new.items())))
    if changed:
        message.append('listed violations whose count changed (listed, now): ' + '; '.join(f'{k}: {v}' for k, v in sorted(changed.items())))
    if gone:
        message.append('listed violations that are gone: delete them from KNOWN:\n' + '\n'.join(f'  {k}' for k in sorted(gone)))
    assert not message, '\n'.join(message)


def test_the_red_line_patterns_catch_what_they_name():
    """The three patterns fire on a question id, a registered name and an evaluation path, and stay quiet on near misses."""
    assert QUESTION_ID.search('see Q07 for it') and QUESTION_ID.search('(Q11)') and not QUESTION_ID.search('Q123 and SQ07 and Q7')
    assert EVALUATION_PATH.search("path: '/work3/x'") and EVALUATION_PATH.search('the coverage-wave registry')
    assert EVALUATION_PATH.search('holdout set') and EVALUATION_PATH.search('hicagent-runs/impl') and not EVALUATION_PATH.search('/work/x')
    by_name = dict(SAMPLE_NAMES)
    assert by_name['Control_1'].search('on Control_1 chr21') and not by_name['Control_1'].search('Control_12 and aControl_1')
    assert 'Control' not in by_name and 'untreated' not in by_name and not LEFT_OUT & set(by_name)
    assert SAMPLE_SHAPES[0].search('GSM2745845') and not SAMPLE_SHAPES[0].search('GSM27458450')
    assert SAMPLE_SHAPES[1].search('HCT116_RAD21mAC_aux6h_r6')

