"""GenomeDISCO consumes raw cis maps and delivers the tool's pair scores."""
import gzip
from itertools import combinations

import pandas as pd

from hicagent.schema import StepContext
from tests.helpers.library import defaults, matrix_input, operator_module, shipped, write_cooler


class GenomeDISCO:
    def __init__(self, work):
        self.work = work

    def run(self, command, fields):
        pairs = (self.work / "pairs.tsv").read_text().splitlines()
        assert pairs == ["\t".join(pair) for pair in combinations(["map0", "map1", "map2"], 2)]
        with gzip.open(self.work / "map1.tsv.gz", "rt") as stream:
            rows = [line.split() for line in stream]
        assert [int(row[4]) for row in rows] == [6] * 6
        assert all(row[0] == row[2] == "chr1" for row in rows)
        scores = self.work / "disco" / "scores"
        scores.mkdir(parents=True)
        for token, values in {"chr1": [.8, .7, .9], "genomewide": [.801, .701, .901]}.items():
            (scores / f"reproducibility.{token}.txt").write_text(
                "#Sample1\tSample2\tGenomeDISCO\n"
                + "".join(f"{pair}\t{value}\n" for pair, value in zip(pairs, values))
            )
        return None, []


def test_raw_cis_export_and_original_names_in_pairwise_and_summary_rows(tmp_path):
    samples = []
    for i, name in enumerate(["sample A", "sample B", "sample C"], 1):
        path = write_cooler(tmp_path / f"{i}.cool", {"chr1": 3, "chr2": 3}, lambda a, b, _: (a + 1) * 0 + 3 * i,
                            internal=False)
        samples.append(matrix_input(path, name, internal=False))
    ctx = StepContext(tmp_path / "staging", tmp_path, 1, {}, "test", GenomeDISCO(tmp_path))
    params = defaults(shipped(), "replicate_genomedisco", chroms=["chr2"])
    result = operator_module("replicate_genomedisco").run(ctx, {"matrices": samples}, params)
    scores = pd.read_parquet(result.files["similarity"]).set_index(["sample_a", "sample_b", "chrom"])
    assert scores.loc[("sample A", "sample C", "chr2"), "genomedisco"] == .7
    assert scores.loc[("sample B", "sample C", "ALL"), "genomedisco"] == .901
    assert len(scores) == 6
