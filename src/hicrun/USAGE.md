# Verified Hi-C analyses: `hic` and `import hicrun`

This is a library of Hi-C analyses whose steps are already verified. Each one has a written definition. Use them
before you write your own code for the same thing. They work at three levels:

- **Verified query.** Answers one type of question end to end, for example comparing A/B compartments between
  conditions. It is a fixed composition of measures and comparisons.
- **Measure.** One defined quantity, for example the compartment eigenvector, the saddle strength, or the A/B contact
  ratio. Each measure has a recipe that calls the standard tool (cooltools, cooler) in a registered image. Every
  parameter has a default and a source (a paper or a tool default), and the definition lists its limits.
- **Compare.** Compares one value between conditions using the dataset's design from the registration:
  - It counts independent biological units, so libraries of one registered unit (one donor) are averaged first.
  - A library with no registered unit counts as its own unit, so n counts libraries, and each test row's `p_counts`
    says so. If the libraries are technical repeats of one source, pass `units='pooled'` (a condition's replicate
    libraries become one unit) or `units=<registry field>`.
  - Cohort or batch strata get a rank-sum within each stratum and van Elteren's test across strata.
  - Registered pairs get an exact sign-flip test. When one unit holds two registered pairs (two cultures of one donor,
    each with its own control), each side is averaged over the unit's pairs first (on log2 for a log2 ratio), the
    test counts one difference per unit, and the row's scope says `<n> registered pairs in <k> units` with the pairs
    averaged in its note. Two cultures count as two units only when the registration gives them different units.
  - When a side has two units or fewer, it shows the values, says where each condition value lies against the
    reference units' range (inside, above, below), and gives no p.
  - Every p is given with the smallest p the design allows.
  - When each batch (or enzyme, or other stratum) has one map per condition, the row prints beside the change the
    reference condition's difference between the strata, as a yardstick, and how many strata change by more than it.
    `comparison.tsv` carries both (`strata_difference_at_reference`, `strata_larger`); a change larger than the
    yardstick in no stratum is a problem.
  - `pair_by='chrom'` (Python) compares a table with one row per sample and chromosome: the change is paired by
    chromosome within each map, then summarized (median, how many chromosomes rise and fall, a 95 % interval over
    chromosomes). The interval is between chromosomes of the same maps, not between biological units.
    `pair_by=('chrom1', 'chrom2')` reads one row per chromosome pair (trans); `weight=<column>` weighs the rows
    (pixels, contacts), and the interval is a jackknife that leaves out one chromosome at a time. The paired summary
    is in `comparison.tsv` (`paired_*` columns) and in `paired_<key>.tsv`. With strata, the paired row ends with
    whether the change is larger than the strata difference (yes, no, or in part: k of K).

  A compare row is the test over the design. You do not need to compute your own test beside it.

Work in three steps: plan before a call, read its result after it, take the numbers from the tables.

## 1. Before a call: find the assets

A question usually asks several parts of one kind of analysis. Find the queries and measures for them with three commands:

1. `hic list` prints every query and measure, one line each (`<name>: <title>`, a query marked `(query)`), grouped by
   analysis keyword (TADs and boundaries, compartments, loops, ...); an asset with two keywords is in both groups, and
   the method notes come last. `hic list <keyword>` prints one group. Write down which parts your question asks.
2. `hic describe <name> <name> ...` is for deciding which assets to use. It gives, for each candidate, what it answers
   and what it does not (and which asset does that, or that the library has none and which tool in the images does); a
   query also lists the measures it runs. Pick one query or measure per part; if a verified query runs the parts you
   need, run it.
3. `hic describe <name> --detail` is for running one: once you have decided to call an asset, read it before you write
   the call. It gives the parameters to set for your question with their sources, the decisions in the measure, the
   main reading and what to read beside it, the method notes, the known biases and limits, the call (a query's steps in
   full), the other parameters, the output tables and the sources.

If you leave an asked part out, say why in your answer.

```text
$ hic list loops
## Chromatin loops, their anchors and stripes  [loops]
anchor_motif_orientation: CTCF motif orientation at loop anchors
...
$ hic describe loop_calls loop_strength
loop_calls [measure]: <title>
  Answers: <the question it answers, against its neighbours>
  Not for: <what it does not answer, and which asset does>
...
```

Example: "How do loops change in <condition B> against <condition A>?" `hic list loops`; `hic describe reference_loops
loop_retention loop_strength object_change anchor_motif_orientation`. Plan: one fixed loop set from both conditions'
calls (`reference_loops`); are the loops still called (`loop_retention`); how strong are they at the fixed positions
(`loop_strength`); which single loops change, with a test over the design (`object_change` with `objects=`). Then `hic
describe <name> --detail` each before its call, call it, and read its result; the anchor motif orientation is left out
because the question does not ask about it.

## 2. After a call: read its result

Every `hic query`, `hic measure` and `hic compare`, and the Python calls behind them, writes its **result**,
`RESULT.md` in the call's folder, and prints it whole on stdout when the call ends. It is short (usually 15–40 lines;
a query's is longer by its answer block) and always has this form:

```text
# measure compartment_eigenvector (label fetal_vs_adult): 1 problem
6 samples at 100 kb. Folder: /workspace/hic/compartment_eigenvector/fetal_vs_adult-ab12cd34ef

## Problems
1. Validity (axis, 3 of 6 samples). The axis rule had no gene table, so E1 was used. E1 may not follow the A/B pattern.
   -> genes=<gene table> lets the rule run; axis=gc picks by GC

## Choices
- axis = auto: no gene table -> E1 in every one of 6 samples
- chroms = 'autosomes+X' (your change; default 'autosomes')

## Result
Main: A_fraction (values.tsv): 0.31 to 0.39 over 6 rows
Beside: <column> (<table>): ... Answers: <what it answers>. Same sign as the main reading in 6 of 6

## Files
values.tsv  one row per sample: sample, A_fraction, regions_off_axis, ...
e1.tsv      one per sample (jobs.tsv; result.tables('e1')): E1, E1_raw/E2_raw/E3_raw, GC
CARD.md     every fact of this call, for people
```

Read it before you build on the numbers. Each line says what it means; the parts are:

- **The heading** gives the status: `ok`, `<k> problem(s)` or `failed`.
- **Problems** lists what changes how you read this result, most serious first: failed jobs, maps left out, a rule
  that could not run, a declared check that fired, a design whose p does not count biological units, two readings that
  read otherwise (`Depends on choice`). Each gives its object and on how many of how many, this call's numbers, where
  its threshold comes from, what the numbers show and what they do not, and after `->` what you can do. A fork is two
  ways to read one question, differing by a choice, each with what it answers: give the reading the question asks for
  and why, or both where the question does not settle it. A problem carried from an input is one line that names the
  run log line whose result holds it in full. With no problems the section is left out.
- **Choices** gives the key decisions of this call and how each was made: your change (with the default), a default,
  what an `auto` rule picked, the marked decisions, and each input an earlier call made (`domains from call 12
  (arrowhead_domains, label wt; resolution=25000)`).
- **Result** says where the answer is, with this call's numbers, each value with its own interval (the block interval
  first). `Main` is the main reading; a call that makes several comparisons (each stratum, every map against every
  other) has a Main line for each, read for its own question. `On these data:` lines right under it give what the jobs
  computed on their own data about which reading fits these maps or whether two readings agree (one line, each number
  as its range over the maps); read them before you choose a reading. A reading made only under some calls says, when
  it has no value, when it is made and what to give. `Beside` is another way to read the same question
  (`differs by <choice>`) and ends with how often it agrees with the main reading. `Also` is a reading of another
  question, set against nothing; `Against <row>` sets every row against the one it names. `Across <choice>` reads the same number at each value
  of one choice the call computed; a value that turns it (its sign, or the order of the conditions) is listed under Problems with every value's numbers. Order lines give only the
  orders this call's evidence settles. A comparison gives its design line and each contrast's test row (n and what it
  counts, effect, p, the smallest p the design allows, q); with too few units for a test, a `values:` line describes
  where each value sits. A query gives its **answer block**: one part per section (`**<section>**`) with the main
  reading and its numbers, the qualifiers written as the sentence to carry beside the number they qualify, the
  readings that agree, a design line and a "Not run" line. Carry the parts your question asks, with their
  qualifiers, into your answer.
- **Files** lists the tables and what each holds.

The library calls a value apart from 0, or two rows apart, only on independent units: an interval over chromosome
arms or chromosomes (the block interval) or over replicates. A test of items on one map (bins, boundaries, sites) is
printed beside it as a description. With one map a condition the evidence is the chromosomes of one map paired, and
the line says so.

In Python the result object holds the same: `.problems`, `.choices`, `.text`, `.status`, `.result_path` (and
`.readings` on a measure). A call made inside a query or inside another call prints nothing; the outer call's result
covers it. A script that makes many calls prints each call's result: send its output to a file and read it, or read
each `RESULT.md`. The run log, `$HICRUN_WORK/RUNLOG.md` (`/workspace/hic/RUNLOG.md`), lists your calls, one line each
when the call ends: `<n>. <HH:MM:SS> <kind> <name>[ (label <label>)]: <status>[ (<problems>)] — <its RESULT.md>`.
After `<k> problems` it names each problem by kind and object, with its count, for example
`3 problems (validity: genomic_objects_not_independent 1/1 jobs; depends on choice: regions 4/6 samples, from call 6;
design: units)`: `from call 6` marks a problem carried from the input made by run log line 6, whose result holds it
in full. A long list ends with `+N more`. A call that failed gives its error there. The measure card (`CARD.md`),
the comparison card and the query report (`REPORT.md`) are records for people: the query report starts with the same
answer block, then every table.

Before writing the answer, go through the problems of the run once: each call that had one has a line in the run
log, and its RESULT.md has the full text. Where one touches a claim, carry its numbers with that claim; where one
names two readings of the question, give the one the question asks for and say why, or both, each with its numbers.
One that does not touch the question needs no line.

## 3. Taking numbers: the tables

- The per-sample values table, `values.tsv`, holds one row per sample (`result.values()` in Python).
- The comparison table, `comparison.tsv`, holds one row per test, with its scope (all strata, one stratum, or
  registered pairs), n, what n counts (`p_counts`), effect, p, p_floor and q_bh. The primary row of each contrast is
  the test over the design.
- A p inside a measure's tables may count bins, genes, regions or circular shifts rather than biological units: the
  measure's definition page (`hic describe <name> --detail`, "p and q count") says which.
- The tables contain no verdict words. You decide what the numbers support.

## Commands

```bash
hic list [keyword]                     # every query, measure and method note, one line each, by analysis keyword
hic describe <name> ...                # choosing: what each answers and does not; a query's steps
hic describe <name> --detail          # before its call: parameters (default, source), decisions, readings, limits
hic datasets                           # registered datasets
hic samples <dataset> [--depth]        # samples: condition, unit (and its basis), cohort, pairs, resolutions; --depth adds
                                       # contacts; then the registration's notes, defaults and registered files
hic query <name> <dataset> reference='<condition>' condition='<condition>' [key=value ...]
                                       # only the parameters on its page (label=, units= are hic.measure's)
hic measure <name> <dataset> --samples a,b [key=value ...]
hic compare <table.tsv> <dataset> --value <column> --reference '<condition>' [--units registry|pooled|samples|<field>]
hic ledger                             # everything computed in this work folder
```

## Python

Use Python when you combine the steps yourself:

```python
import hicrun as hic
ds = hic.dataset('<dataset>')
out = hic.query('compartment_comparison', ds, reference='...', condition='...')   # prints its result
e1 = out.results['e1']                        # each step's result: .values(), .tables(), .folder
s = hic.measure('compartment_strength', ds, samples=[...], track=e1, n_groups=38)   # changed parameter: recorded
hic.compare(s, ds, value='strength', reference='...')
hic.compare('/workspace/my_values.tsv', ds, value='my_score', reference='...')   # your own per-sample table
```

Pass the result `hic.measure` returned to `hic.compare`, not a table built from its `values.tsv`: only the result
carries the measure's beside readings and its across tables, so only then does the comparison give the beside effect
and the effect at every value of the across choice. A table you build yourself is compared as it stands.

An input that a definition says is read *by content* takes a file another call wrote, by its path (for example
common_mask's `masked_bins.tsv` as `mask=`); the call is keyed by the file's content, not its path.

## Depth

- Every measure that reads maps counts each sample's total and cis contacts and its map resolution (Rao et al. 2014:
  the smallest stored bin size with at least 80 % of bins holding at least 1,000 contacts). The call's result gives the
  depth ratio between the compared maps and names the maps whose map resolution is coarser than the read layer.
  `values.tsv` gets `cis_contacts` (per sample) or `cis_ratio_a_over_b` (per pair). Numbers only; nothing is refused.
  `hic measure map_depth <dataset>` or `hic samples <dataset> --depth` gives the full table.
- Measures whose numbers follow depth (counts and sets of called features: loop, boundary and domain calls) redo
  themselves on maps drawn to equal depth when the compared depths differ; their main reading is then the equal-depth
  value (`<column>_equal_depth`), with the full-depth reading beside it, and `hic compare` reads the same column by
  default (the full-depth reading is a beside line). `depth_draws=1` asks for it on any measure that reads maps (the
  full-depth reading stays the main one there); `depth_draws=0` turns it off.

## More

- You may change a parameter. The change, and its default, are listed under Choices in the call's result and recorded in the ledger. Give your
  reason.
- If no query or measure covers what you need, compute it yourself as usual and say so. The images in `/opt/images`
  are available.
- A call returns when it has ended; a query can take 30 minutes or more.
- A call runs its jobs side by side on up to `HICRUN_CORES` cores (default: every CPU), each job on its measure's
  `cost` cores (`cores_per_job=` changes it). Calls started at the same time do not share that count: each one uses up
  to `HICRUN_CORES`. To run k calls at once, give each `HICRUN_CORES=<cores / k>` (`HICRUN_CORES=8 hic measure ...`).
- `hic samples <dataset>` also prints the registration's notes, defaults and registered files (external sets, other
  file groups) with their paths. Pass a registered file to a measure by its path: a name is read as a file path.
- Results are stored under `$HICRUN_WORK` (`/workspace/hic`). If you ask for the same job again, the stored result is
  reused. Where the session has a shared heavy-job store, a `.hic` conversion, loop call or site-pair pile-up already
  made with the same file, parameters and image is read from it: the conversion note says how many maps were reused
  from the store, the measure's `jobs.tsv` has a `heavy_store` column for the jobs that were, and their ledger entries
  carry `heavy_store`.
