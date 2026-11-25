"""A per-chromosome external method (an R script that runs a package once for each chromosome) leaves a contig below its
minimum out with one line and goes on with the others; a contig too small for the package does not fail the step, so it does not
fail the measure (EC-ly0: chrM, one bin, "Matrix 1 is too small to convert to full", two steps failed and three later ones did
not run). The rule is one shared file, operators/_chrom_guard.R; its pure functions are run here with Rscript."""
import json
import re
import shutil
import subprocess

import numpy as np
import pytest

from tests.helpers.library import shipped, write_cooler

GUARD = 'operators/_chrom_guard.R'
RSCRIPT = shutil.which('Rscript')


def _per_chromosome_r_operators():
    """{operator: R text}: the core operators run by Rscript that take a `chroms` list and call an analysis once for each of them."""
    library, found = shipped(), {}
    for name, op in library.operators.items():
        impl = op.spec['impl'].partition(':')[0]
        path = library.root / 'operators' / impl
        if path.suffix != '.R' or not path.is_file() or 'chroms' not in (op.spec.get('params') or {}):
            continue
        text = path.read_text()
        if re.search(r'lapply\(chroms|for \(chrom in chroms\)|for \(k in seq_len\(nrow\(paired\)\)', text):
            found[name] = text
    return found


def test_every_per_chromosome_r_operator_shares_the_guard_and_declares_its_minimum():
    library = shipped()
    found = _per_chromosome_r_operators()
    assert {'tadcompare_boundaries', 'tadcompare_pairs'} <= set(found), sorted(found)       # the lint sees the class
    for name, text in found.items():
        spec = library.operators[name].spec
        assert '_chrom_guard.R' in (spec.get('sources') or []), f'{name}: list _chrom_guard.R in `sources`'
        assert spec.get('min_n', {}).get('bins'), f'{name}: declare `min_n: {{bins: ...}}` (the contig minimum)'
        assert '_chrom_guard.R' in text and 'split_chroms(' in text, f'{name}: leave contigs out with split_chroms(), not by failing'
        assert 'skipped_chroms' in text and 'data_notes' in text, f'{name}: say the contigs left out in stats (skipped_chroms, data_notes)'


def _r(code):
    done = subprocess.run([RSCRIPT, '--vanilla', '-e', f'source("{shipped().root / GUARD}"); {code}'], capture_output=True, text=True)
    assert done.returncode == 0, done.stderr[-500:]
    return done.stdout


@pytest.mark.skipif(not RSCRIPT, reason='needs Rscript')
def test_a_one_bin_contig_is_left_out_with_a_line_and_the_other_contigs_are_kept():
    out = _r('g <- split_chroms(c("chr1", "chrM", "chrX"), c(500L, 1L, NA), min_bins_for(15), 40000L);'
             'cat(g$keep, sep = ","); cat("|"); cat(g$left_out_chroms, sep = ","); cat("|"); cat(g$left_out, sep = ";"); cat("|");'
             'cat(left_out_note(g$left_out)); cat("|"); cat(is_too_small("Matrix 1 is too small to convert to full"), is_too_small("other"))')
    keep, left, lines, note, small = out.split('|')
    assert keep == 'chr1,chrX'                     # a chromosome the file does not hold is kept: the package reports that, as an error
    assert left == 'chrM' and lines == 'chrM (1 bin of 40000 bp; the method needs at least 31)'
    assert note.startswith('Left out: chrM (1 bin of 40000 bp') and 'other chromosomes are computed' in note
    assert small == 'TRUE FALSE'
    # nothing short: nothing is said
    assert _r('g <- split_chroms(c("chr1"), c(500L), 31L, 40000L); cat(length(g$left_out), length(g$left_out_chroms), left_out_note(g$left_out))') == '0 0 '


@pytest.mark.skipif(not RSCRIPT, reason='needs Rscript')
@pytest.mark.skipif(subprocess.run([RSCRIPT or 'false', '-e', 'q(status = !requireNamespace("rhdf5", quietly = TRUE))'],
                                   capture_output=True).returncode != 0, reason='needs rhdf5')
def test_the_bins_of_a_contig_are_read_from_the_cooler_and_the_one_bin_chrM_is_the_one_left_out(tmp_path):
    path = write_cooler(tmp_path / 'm.mcool', {'chr1': 80, 'chrM': 1}, lambda i, j, bins: np.where(j - i < 3, 5.0, 0.0), resolution=40000)
    obj = json.dumps({'path': str(path), 'internal': '/resolutions/40000'})
    out = _r(f'library(jsonlite); o <- fromJSON(\'{obj}\'); n <- c(chrom_bins(o, "chr1"), chrom_bins(o, "chrM"), chrom_bins(o, "chrZ"));'
             'cat(n, "|"); g <- split_chroms(c("chr1", "chrM"), n[1:2], min_bins_for(15L), 40000L); cat(g$keep, "|", g$left_out)')
    assert out.split('|')[0].split() == ['80', '1', 'NA']
    assert out.split('|')[1].strip() == 'chr1' and 'chrM (1 bin of 40000 bp' in out.split('|')[2]
