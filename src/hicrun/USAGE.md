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
  - Registered pairs get an exact sign-flip test.
  - When a side has two units or fewer, it shows the values and gives no p.
  - Every p is given with the smallest p the design allows.

  A compare row is the test over the design. You do not need to compute your own test beside it.

Work in three steps: plan before a call, read the run log after it, take the numbers from the tables.

## 1. Before a call: plan with the asset search results and the asset definition page

A question usually asks several parts of one kind of analysis. The library groups its queries and measures into
**analysis families**: for each family, the standard sub-questions and which query or measure answers each.

1. `hic find "<words of the analysis>"` ranks queries and measures and then appends the table of the family most
   results belong to, and any other family by names, so a part the words did not name is listed too. `hic catalog`
   lists every family; `hic catalog <family>` prints one in full.
2. Write down which sub-questions your question asks. Assets under one sub-question are alternatives (one answers it,
   another is a robustness reading); different sub-questions complement each other, and each asked part needs its own.
3. If a verified query runs those sub-questions, run it; otherwise take one measure per sub-question.
4. `hic describe <name>` before you call it: what it answers and does not, the parameters to set for your question
   with their sources, the method notes, the robust reading, the known biases and limits.
5. If you leave an asked sub-question out, say why in your answer.

Describe the analysis, not the dataset: `hic find "loop strength change between conditions"`,
`hic find "contact decay slope by distance range"`, `hic find "contacts between two named regions"`.
Cell names, treatments and accessions match nothing. A placed asset prints as

```text
[measure] <name> (score 6): <title>
    answers: <the question it answers, against its neighbours>
    not for: <what it does not answer, and which asset does>
== <family title> [family <id>; whole family: hic catalog <id>] ==
3. <sub-question id>: <sub-question> [run by <query>]
   - <asset>: <the question it answers>
```

A further family on the page prints as its title line and `<n>. <sub-question id>: <query>, <asset>, ...`; `hic
catalog <id>` or `hic describe <asset>` gives what each answers. Assets not placed in a family are listed by name at
the end of `hic catalog`; for them, plan the parts yourself the same way.

Example: "How do loops change in <condition B> against <condition A>?" `hic find "loop change between conditions at
fixed loops"` lists the loop measures. Plan: one fixed loop set from both conditions' calls (`reference_loops`); are
the loops still called (`loop_retention`); how strong are they at the fixed positions (`loop_strength`); which single
loops change, with a test over the design (`object_change` with `objects=`). Then describe each, call it, and read its
run log entry; the anchor motif orientation is left out because the question does not ask about it.

## 2. After a call: read its new entries in the run log

Every `hic query`, `hic measure` and `hic compare`, and the Python calls behind them, appends one entry to the run log,
`$HICRUN_WORK/RUNLOG.md` (`/workspace/hic/RUNLOG.md`), when it ends. The call prints only one line naming the entry:

```text
run log: /workspace/hic/RUNLOG.md, entry 12 (boundary_comparison), lines 405-453
```

After each call, read its new entries in `RUNLOG.md` before you build on the numbers. Each entry starts with `## <number>. <kind> <name>[ (label <label>)], <HH:MM:SS> UTC`. Decide there whether the result
can be used, whether to rerun or change a parameter, and what changes how its numbers are read:

- **Status.** One line when nothing is wrong. Otherwise each problem is named: failed jobs with their first error
  line, balancing recovered or not converged, a read layer finer than a map's resolution, maps left out. The depth
  ratio of the compared maps, and whether the measure was redone at equal depth (columns `<name>_equal_depth`).
- **Changed parameters**, with their defaults, and defaults that were resolved (a layer, a normalization).
- **Findings of this call**: method-note flags, the registered reading run beside it, what its p counts, what n
  counts.
- **Facts**, merged across samples: a fact that holds for many samples is printed once with their number; a fact
  about one map comes first.
- **A comparison's entry**: its design and each contrast's primary test row (test, n and what n counts, effect, p,
  the smallest p the design allows, q).
- **A query's entry**: status over its steps, then its **result answer block** ("For your answer"): one part per
  sub-question, with the main reading and its numbers, the qualifiers that change what may be said, written as the
  sentence to carry beside the number they qualify, the robust readings that agree, one design line and a "Not run"
  line. Carry the parts your question asks, with their qualifiers, into your answer.
- **Where the tables are.**

A call made inside a query writes no entry of its own; the query's entry covers it. A failed call ends with an entry
too. The measure card (`CARD.md`), the comparison card and the query report (`REPORT.md`) are records for people: the
query report starts with the same result answer block, then every table.

## 3. Taking numbers: the tables

- The per-sample values table, `values.tsv`, holds one row per sample (`result.values()` in Python).
- The comparison table, `comparison.tsv`, holds one row per test, with its scope (all strata, one stratum, or
  registered pairs), n, what n counts (`p_counts`), effect, p, p_floor and q_bh. The primary row of each contrast is
  the test over the design.
- A p inside a measure's tables may count bins, genes, regions or circular shifts rather than biological units: the
  run log entry's "p and q count" line says which.
- The tables contain no verdict words. You decide what the numbers support.

## Commands

```bash
hic find "<words of the analysis>"     # verified queries first, then measures; then the family table
hic catalog [family]                   # analysis families: sub-questions and which query or measure answers each
hic describe <name>                    # asset definition page: what it answers, parameters (default, source), limits
hic datasets                           # registered datasets
hic samples <dataset> [--depth]        # samples: condition, unit (and its basis), cohort, pairs, resolutions; --depth adds contacts
hic query <name> <dataset> reference='<condition>' condition='<condition>' [key=value ...]
hic measure <name> <dataset> --samples a,b [key=value ...]
hic compare <table.tsv> <dataset> --value <column> --reference '<condition>' [--units registry|pooled|samples|<field>]
hic ledger                             # everything computed in this work folder
hic wait                               # a call running in the background: wait until it ends (its run log entry) or a job fails
```

## Python

Use Python when you combine the steps yourself:

```python
import hicrun as hic
ds = hic.dataset('<dataset>')
out = hic.query('compartment_comparison', ds, reference='...', condition='...')   # then read its run log entry
e1 = out.results['e1']                        # each step's result: .values(), .tables(), .folder
s = hic.measure('compartment_strength', ds, samples=[...], track=e1, n_groups=38)   # changed parameter: recorded
hic.compare(s, ds, value='strength', reference='...')
hic.compare('/workspace/my_values.tsv', ds, value='my_score', reference='...')   # your own per-sample table
```

## Depth

- Every measure that reads maps counts each sample's total and cis contacts and its map resolution (Rao et al. 2014:
  the smallest stored bin size with at least 80 % of bins holding at least 1,000 contacts). Its run log entry gives the
  depth ratio between the compared maps and names a sample whose map resolution is coarser than the read layer.
  `values.tsv` gets `cis_contacts` (per sample) or `cis_ratio_a_over_b` (per pair). Numbers only; nothing is refused.
  `hic measure map_depth <dataset>` or `hic samples <dataset> --depth` gives the full table.
- Measures whose numbers follow depth (counts and sets of called features) redo themselves on maps drawn to equal
  depth when the compared depths differ, and put `<column>_equal_depth` beside the full-depth columns.
  `depth_draws=1` asks for it on any measure that reads maps; `depth_draws=0` turns it off.

## More

- You may change a parameter. The change, and its default, are recorded in the run log and the ledger. Give your
  reason.
- If no query or measure covers what you need, compute it yourself as usual and say so. The images in `/opt/images`
  are available.
- A long call prints a progress line to stderr every minute. After starting a call in the background, run `hic wait`:
  it returns when that call ends and names its run log entry (or when a job fails), so you do not need a short
  timeout or to list job folders, logs or processes. It shows each running job's last log line and its typical
  duration; after 540 s it returns (exit 0, "still running") with the call still running, and you run it again.
- Results are stored under `$HICRUN_WORK` (`/workspace/hic`). If you ask for the same job again, the stored result is
  reused.
