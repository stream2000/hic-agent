"""find says, beside the caller's files, which of them are on another genome build than the dataset (LT-27). The checks are the
import's own (assembly_check.fit for BED and BEDPE rows, fit_lengths for a bigWig header), run on the head of the file; a
file that fits the dataset's build gets no line. Synthetic assemblies: hg38 and hg19 of one 100 kb chromosome, hg19's TSSs
SHIFT bp off hg38's."""
import numpy as np
import pandas as pd

from hicagent import assembly_check, importing
from hicagent.assembly_check import caller_file_line
from tests.helpers.external_sets import SHIFT, SPACING, at, candidates


def bed(path, frame):
    frame.to_csv(path, sep='\t', header=False, index=False)
    return path


def test_a_bed_on_the_other_build_gets_one_line_and_one_on_the_datasets_build_none(tmp_path, monkeypatch):
    monkeypatch.setattr(assembly_check, 'TSS_WINDOW', 300)
    cands = candidates(tmp_path)
    on_hg38 = bed(tmp_path / 'mine.bed', at(range(1000, 99_000, SPACING)))
    on_hg19 = bed(tmp_path / 'other.bed', at(range(1000 + SHIFT, 97_000, SPACING)))
    assert caller_file_line(on_hg38, 'bed', cands, 'hg38') == ''
    said = caller_file_line(on_hg19, 'bed', cands, 'hg38')
    assert said.startswith('fits hg19; this dataset is hg38: it would stop at compile') and 'liftOver the file to hg38' in said
    assert caller_file_line(on_hg19, 'bed', cands, 'hg19') == ''                  # the same file on its own build: nothing


def test_a_bedpe_is_read_at_both_anchors_and_a_set_the_check_cannot_place_says_so(tmp_path, monkeypatch):
    monkeypatch.setattr(assembly_check, 'TSS_WINDOW', 300)
    cands = candidates(tmp_path)
    left, right = at(range(1000 + SHIFT, 50_000, SPACING)), at(range(51_000 + SHIFT, 97_000, SPACING))
    n = min(len(left), len(right))
    loops = pd.DataFrame({'c1': 'chr1', 's1': left.start[:n], 'e1': left.end[:n], 'c2': 'chr1', 's2': right.start[:n], 'e2': right.end[:n]})
    assert 'fits hg19' in caller_file_line(bed(tmp_path / 'loops.bedpe', loops), 'bedpe', cands, 'hg38')
    scattered = at(sorted(np.random.default_rng(0).integers(500, 99_500, 40)))     # not enriched at TSSs: concludes nothing
    said = caller_file_line(bed(tmp_path / 'scattered.bed', scattered), 'bed', cands, 'hg38')
    assert said.startswith('assembly not placed') and 'hg38' in said


def test_a_bigwig_is_placed_by_its_header_lengths_and_an_unreadable_file_is_said_not_raised(tmp_path, monkeypatch):
    cands = candidates(tmp_path, length_a=100_000, length_b=120_000)
    monkeypatch.setattr(importing, 'bigwig_chroms', lambda path: {'chr1': 120_000})
    assert caller_file_line(tmp_path / 'x.bw', 'bigWig', cands, 'hg38').startswith('fits hg19; this dataset is hg38')
    monkeypatch.setattr(importing, 'bigwig_chroms', lambda path: {'chr1': 100_000})
    assert caller_file_line(tmp_path / 'x.bw', 'bigWig', cands, 'hg38') == ''
    assert caller_file_line(tmp_path / 'nothing.bed', 'bed', cands, 'hg38').startswith('assembly not checked')
    assert caller_file_line(tmp_path / 'x.txt', 'txt', cands, 'hg38') == ''        # another format: not this check's
    assert caller_file_line(tmp_path / 'x.bed', 'bed', {}, 'hg38') == ''           # a library with no candidates: no line


def test_the_inputs_line_of_find_names_the_build_of_each_file_that_is_not_the_datasets(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from hicagent.mcp_server import caller_inputs_line
    from tests.helpers.library import shipped
    monkeypatch.setattr(assembly_check, 'TSS_WINDOW', 300)
    cands = candidates(tmp_path)
    mine = bed(tmp_path / 'mine.bed', at(range(1000, 99_000, SPACING)))
    other = bed(tmp_path / 'other.bed', at(range(1000 + SHIFT, 97_000, SPACING)))
    (tmp_path / 'inputs.tsv').write_text(f'path\n{mine}\n{other}\n')
    dataset = SimpleNamespace(external_sets={}, raw={'assembly': 'hg38'}, assembly_check=cands)
    text = caller_inputs_line(tmp_path, shipped(), dataset)
    assert 'Build of the listed files against this dataset (hg38)' in text
    assert 'row 3 other.bed: fits hg19; this dataset is hg38' in text and 'mine.bed: fits' not in text
    dataset.assembly_check = {}                                                       # no candidates: the section is absent
    assert 'Build of the listed files' not in caller_inputs_line(tmp_path, shipped(), dataset)
