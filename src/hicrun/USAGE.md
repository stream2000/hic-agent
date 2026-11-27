# Verified Hi-C analyses: `hic` and `import hicrun`

This is a library of Hi-C analyses whose steps are already verified. Each one has a written definition. Use them
before you write your own code for the same thing. They work at three levels:

- **Verified query.** Answers one type of question end to end, for example comparing A/B compartments between
  conditions. It is a fixed composition of measures and comparisons, and it writes a `REPORT.md`. In that report every
  number links to its table and to the definition behind it.
- **Measure.** One defined quantity, for example the compartment eigenvector, the saddle strength, or the A/B contact
  ratio. Each measure has a recipe that calls the standard tool (cooltools, cooler) in a registered image. Every
  parameter has a default and a source (a paper or a tool default), and the definition lists its limits. A measure
  writes a `CARD.md` with the values, the facts to read (failed jobs, weakly oriented arms, balancing notes), its
  limits and its files.
- **Compare.** Compares one value between conditions using the dataset's design from the registration:
  - It counts independent biological units, so libraries of one registered unit (one donor) are averaged first.
  - A library with no registered unit counts as its own unit, so n counts libraries; the card says so on its first
    lines, and each test row's `p_counts` names what was counted. If the libraries are technical repeats of one
    source, pass `units='pooled'` (a condition's replicate libraries become one unit) or `units=<registry field>`.
  - Cohort or batch strata get a rank-sum within each stratum and van Elteren's test across strata.
  - Registered pairs get an exact sign-flip test.
  - When a side has two units or fewer, it shows the values and gives no p.
  - Every p is given with the smallest p the design allows.

## Commands

```bash
hic find "<words of your question>"    # verified queries first, then measures
hic describe <name>                    # definition, parameters (default, source, alternatives), limits
hic datasets                           # registered datasets
hic samples <dataset> [--depth]        # samples: condition, unit (and its basis), cohort, pairs, resolutions; --depth adds contacts
hic query <name> <dataset> reference='<condition>' condition='<condition>' [key=value ...]
hic measure <name> <dataset> --samples a,b [key=value ...]
hic compare <table.tsv> <dataset> --value <column> --reference '<condition>' [--units registry|pooled|samples|<field>]
hic ledger                             # everything computed in this work folder
hic wait [--timeout 300]               # a hic call running in the background: wait for a job to finish, fail or start, instead of polling files
```

## Python

Use Python when you combine the steps yourself:

```python
import hicrun as hic
ds = hic.dataset('<dataset>')
out = hic.query('compartment_comparison', ds, reference='...', condition='...')
print(out.report())
e1 = out.results['e1']                        # each step's result: .card(), .values(), .tables(), .folder
s = hic.measure('compartment_strength', ds, samples=[...], track=e1, n_groups=38)   # changed parameter: recorded
hic.compare(s, ds, value='strength', reference='...')
hic.compare('/workspace/my_values.tsv', ds, value='my_score', reference='...')   # your own per-sample table
```

## Depth on every card

- Every measure that reads maps puts a `Depth` line on its card's first screen: each sample's total and cis contacts,
  its map resolution (Rao et al. 2014: the smallest stored bin size with at least 80 % of bins holding at least 1,000
  contacts), the depth ratio between the compared maps, and whether the read layer is finer than a sample's map
  resolution. `values.tsv` gets `cis_contacts` (per sample) or `cis_ratio_a_over_b` (per pair). Numbers only; nothing
  is refused. `hic measure map_depth <dataset>` gives the full table.
- Measures whose numbers follow depth (counts and sets of called features) redo themselves on maps drawn to equal
  depth when the compared depths differ, and put `<column>_equal_depth` beside the full-depth columns (the card's
  `Equal depth` line says how). `depth_draws=1` asks for it on any measure that reads maps; `depth_draws=0` turns it
  off.

## How to read the outputs

- Read the facts to check in `CARD.md` and `REPORT.md` before you build on a number. Failed jobs are listed there and
  are never left out silently.
- `values.tsv` holds one row per sample. `comparison.tsv` holds one row per test, with its scope (all strata, one
  stratum, or registered pairs), n, what n counts (`p_counts`), effect, p, p_floor and q_bh.
- A p inside a measure's tables may count bins, genes, regions or circular shifts rather than biological units: the
  card's `p and q count` line says which.
- The tables contain no verdict words. You decide what the numbers support.
- You may change a parameter. The change, and its default, are recorded in the card and the ledger. Give your reason.
- If no query or measure covers what you need, compute it yourself as usual and say so. The images in `/opt/images`
  are available.
- A long call prints a progress line to stderr every minute. If you run it in the background, use `hic wait` to
  follow it rather than listing job folders, logs or processes: it returns when a job changes (at most 540 s) and
  shows each running job's last log line and its typical duration.
- Results are stored under `$HICRUN_WORK` (`/workspace/hic`). If you ask for the same job again, the stored result is
  reused.
