# Verified Hi-C analyses: `hic` and `import hicrun`

This library provides verified Hi-C analyses backed by standard tools in `/opt/images`. Use it before writing your own code for the same analysis:

- **Query**: an end-to-end composition of measures and comparisons for one question type (e.g. comparing A/B compartments).
- **Measure**: one defined quantity computed in a registered image with documented defaults, sources, and limits.
- **Compare**: tests a value across conditions using the dataset's registered design (averages libraries within each biological unit, stratifies by cohort/batch, uses exact sign-flip for registered pairs, reports `p_floor`, and omits `p` when a side has <= 2 units). Do not recompute your own test beside it. Use `units='pooled'` or `units=<field>` for technical repeats, and `pair_by='chrom'` (or `('chrom1', 'chrom2')`, optional `weight=<col>`) in Python for per-chromosome tables.

## Workflow

1. **Find and inspect assets before calling**:
   - `hic list [keyword]` — list all queries, measures, and method notes.
   - `hic describe <name> ...` — choose assets (what each answers and does not; a query's steps). Prefer a verified query when one covers your parts.
   - `hic describe <name> --detail` — read before calling (parameters, defaults/sources, decisions, readings, limits, output tables).
2. **Read `RESULT.md` and `RUNLOG.md` before using numbers**:
   - Every call writes `RESULT.md` (printed on stdout) and appends one summary line to `$HICRUN_WORK/RUNLOG.md`.
   - **Status**: every call (measure, `compare`, query) reads `ok`, `<g> problem(s), <f> open fork(s)` or `failed`; the run log line names both.
   - **Problems**: hard gates only (failed jobs, excluded maps, broken axis, validity, design caveat), for measures, `compare` and queries alike.
   - **Choices**: defaults, `auto` picks, and your parameter changes (you may override any parameter; state your reason).
   - **Result**: main readings and intervals, then the forks of a reading read two ways. Open forks `F1..Fk` (under the readings they split) mean valid choices move the conclusion; each branch names its conclusion — report the branch the question asks for and why, or each branch with its numbers. `settled` lines: the conclusion moves, but this call's data exclude a branch (the chosen one and why, the other's numbers kept). `agree` lines: alternative choices give the same conclusion.
   - A sign or order that turns along a choice where the call gives no spread is a fork only between the compared conditions and beyond a tie (under 2 %); otherwise it is a fact line, not a fork.
   - **Full detail**: `REPORT.md` / `CARD.md` and `steps.tsv` hold complete tables and step breakdowns; `PROBLEMS.md` collects run problems and open forks. The Files section lists each file and where it is; a table's columns are on `hic describe <name> --detail` (or its header).
   - Before writing your final answer, scan `$HICRUN_WORK/RUNLOG.md` once: carry every problem or open fork that touches a claim into your answer with its numbers.
3. **Take numbers from the tables**:
   - `values.tsv` (`result.values()`): one row per sample.
   - `comparison.tsv`: one row per contrast over the registered design (`n`, `p_counts`, effect, `p`, `p_floor`, `q_bh`).
   - A `p` inside a measure's own tables may count bins, genes, or regions rather than biological units (`hic describe <name> --detail` states which). Tables contain no verdict words.

## Commands

```bash
hic list [keyword]                      # queries, measures, and method notes
hic describe <name> ...                 # choose assets: what each answers / does not
hic describe <name> --detail            # parameters (default, source), decisions, limits
hic datasets                            # registered datasets
hic samples <dataset> [--depth]         # conditions, units, cohorts, pairs, resolutions, notes, registered files
hic query <name> <dataset> reference='<cond>' condition='<cond>' [key=value ...]
hic measure <name> <dataset> --samples a,b [key=value ...]
hic compare <table.tsv> <dataset> --value <col> --reference '<cond>' [--units registry|pooled|samples|<field>]
hic ledger                              # everything computed in this work folder
```

- `hic query` accepts only parameters listed on its page (`label=`, `units=`, `cores_per_job=` belong to `hic measure`; `depth_draws=` only where the query lists it).
- Pass registered files shown by `hic samples <dataset>` by their path.

## Python

```python
import hicrun as hic
ds = hic.dataset('<dataset>')
out = hic.query('compartment_comparison', ds, reference='...', condition='...')
e1 = out.results['e1']                  # step result: .values(), .tables(), .folder
s = hic.measure('compartment_strength', ds, samples=[...], track=e1, n_groups=38)
hic.compare(s, ds, value='strength', reference='...')
```

- **Query steps & tables**: `out.results` maps step name to step result (`list(out.results)` or `steps.tsv` lists the names). On any measure result: `.values()` reads `values.tsv` (`<col>_equal_depth` holds equal-depth summary columns); `.tables('<name>')` returns `{label: Path}` across jobs; `.table('<name>', label='<sample>')` returns one `Path` (`label=` is required for per-sample measures); `.equal_depth` lists the equal-depth `MeasureResult` objects (one per draw, empty if not drawn).
- Result attributes: `.status`, `.problems`, `.choices`, `.forks`, `.text`, `.result_path` (plus `.gates` on measures, compare and decision-page queries; `.readings` on measures and decision-page queries; `.results` on queries). A fork is a dict: `id` (F1..), `status` (open / settled / agree), `by`, `branches` (name, value, conclusion), `chosen`, `why`.
- **Pass the `hic.measure` result object to `hic.compare`**, not a table rebuilt from `values.tsv`: only the result object carries beside readings and across tables. For your own table (including `pair_by='chrom'`), pass a TSV file path — not a Python list. A measure given a result as input reads the table that input's line in `--detail` names (e.g. `halves=` reads a `compartment_split_half` result's halves table).
- Inputs read *by content* (e.g. `mask=`) take a file path from another call and are cache-keyed by file content.

## Depth, Caching, and Runtime

- **Depth**: every map measure records `cis_contacts` and Rao map resolution. Depth-sensitive feature calls (loops, boundaries, domains) automatically equalize depth when depths differ (main = `<col>_equal_depth`, full depth beside); pass `depth_draws=1` to request equal-depth on other measures (full stays main: the depth-matched null; a track given as a result object is redone on the drawn maps, a file stays as given) or `depth_draws=0` to disable it. The compartment queries do not draw by default (`depth_draws=0`); `depth_draws=1` adds equal-depth rows beside full depth for the strength read on each map's own E1.
- **Cores & time**: a call runs jobs in parallel up to `HICRUN_CORES` (default: all CPUs; `cores_per_job=` overrides per-job cores). Concurrent calls do not share that cap — when running `k` calls at once, set `HICRUN_CORES=<cores/k>` on each. Queries can take 30+ minutes.
- **Caching**: results live under `$HICRUN_WORK` (`/workspace/hic`) and reuse matching cached jobs and any shared heavy-job store (`jobs.tsv` marks `heavy_store`).
- **Gaps**: if no asset covers a needed step, compute it yourself with `/opt/images` and say so.
