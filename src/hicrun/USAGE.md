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
  - When a side has two units or fewer, it shows the values, says where each condition value lies against the
    reference units' range (inside, above, below), and gives no p.
  - Every p is given with the smallest p the design allows.

  A compare row is the test over the design. You do not need to compute your own test beside it.

Work in three steps: plan before a call, read its result after it, take the numbers from the tables.

## 1. Before a call: plan with the asset search results and the asset definition page

A question usually asks several parts of one kind of analysis. The library groups its queries and measures into
**analysis families**: for each family, the standard sub-questions and which query or measure answers each.

1. `hic find "<words of the analysis>"` ranks queries and measures and then appends the table of the family most
   results belong to, and any other family by names, so a part the words did not name is listed too. `hic catalog`
   lists every family; `hic catalog <family>` prints one in full.
2. Write down which sub-questions your question asks. Assets under one sub-question are alternatives (one answers it,
   another is a robustness reading); different sub-questions complement each other, and each asked part needs its own.
   Read each hit's `forks:` line: the choices in that analysis that can change a conclusion, each named once: a
   parameter and its other values (one your question sets: what it decides), or what a beside reading differs by and
   what that other reading answers. Decide each for your question, or report both readings and say which one each
   claim uses; `hic describe` gives each reading and where it is.
3. If a verified query runs those sub-questions, run it; otherwise take one measure per sub-question.
4. `hic describe <name>` before you call it: what it answers and does not, the parameters to set for your question
   with their sources, the decisions in the measure, the method notes, the main reading and what to read beside it,
   the known biases and limits.
5. If you leave an asked sub-question out, say why in your answer.

Describe the analysis, not the dataset: `hic find "loop strength change between conditions"`,
`hic find "contact decay slope by distance range"`, `hic find "contacts between two named regions"`.
Cell names, treatments and accessions match nothing. A placed asset prints as

```text
[measure] <name> (score 6): <title>
    answers: <the question it answers, against its neighbours>
    not for: <what it does not answer, and which asset does>
    forks: <parameter> = <default> (or <other values>); <parameter you set> (you set it): <what it decides>; <what a beside reading differs by>: <what it answers> / +N more — hic describe <name> gives each reading
== <family title> [family <id>; whole family: hic catalog <id>] ==
3. <sub-question id>: <sub-question> [run by <query>]
   - <asset>: <the question it answers>
```

The `forks:` line is printed only for an asset that declares a fork; `hic describe <name>` explains each. A further family on the page prints as its title line and `<n>. <sub-question id>: <query>, <asset>, ...`; `hic
catalog <id>` or `hic describe <asset>` gives what each answers. Assets not placed in a family are listed by name at
the end of `hic catalog`; for them, plan the parts yourself the same way.

Example: "How do loops change in <condition B> against <condition A>?" `hic find "loop change between conditions at
fixed loops"` lists the loop measures. Plan: one fixed loop set from both conditions' calls (`reference_loops`); are
the loops still called (`loop_retention`); how strong are they at the fixed positions (`loop_strength`); which single
loops change, with a test over the design (`object_change` with `objects=`). Then describe each, call it, and read its
result; the anchor motif orientation is left out because the question does not ask about it.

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

Read it before you build on the numbers:

- **The heading** gives the status: `ok`, `<k> problem(s)` or `failed`.
- **Problems** lists only what you have to handle or state in your answer, most serious first: failed jobs, maps left
  out, balancing not converged, a read layer finer than a map's resolution, maps of different depth not redone at
  equal depth, a rule that could not run, a declared check that fired, a reading whose sign depends on a choice, a
  design whose p does not count biological units. Each says on how many objects it happened, what it means, and after
  `->` what you can do (a parameter value, a column to report, or a call). A problem is raised only where it changes
  how you read the result: a comparison with no p raises no unit problem, nor one after you set `units=`; a measure
  that says why depth leaves its expected value alone gives depth as a choice; a p the measure lists as a reading is
  read on its Result line, which says what it compares. "Depends on choice" counts a sign as a direction only where
  this call's own spread keeps it apart from 0 (its interval, the block interval first, or the values per unit of the
  two sides; a range of two values a side, such as two library pairs, is no spread): two readings whose spread both
  hold 0 raise nothing; one apart from 0 and one not is written as a change under one choice and none under the
  other; a flip prints each side's interval, and one with no spread in the call says it cannot tell the sign from
  noise. A query's counts of one thing under two choices (switches A->B against B->A under each axis) have a direction
  only where its stated test sets them apart from equal (compartment_comparison: two-sided binomial, p < 0.05), so 1
  against 0 is no direction. A problem carried from an input result is
  one line, `From input <name>: the same problem, written in full there (run log line <n>, <its RESULT.md>)`, with
  its kind, object and counts; it is written in full here only when this call also found it or its counts changed.
  A query writes its steps' problems in full, naming the steps. The section is left out when there is nothing.
- **Choices** gives the key decisions of this call and how each was made: your change (with the default), a default
  hicrun resolved, what an `auto` rule picked (in how many of how many), and the measure's or query's marked
  decisions.
- **Result** says where the answer is: the main reading and the readings to report beside it, with this call's
  numbers (a beside reading with no value in this call is left out; a main reading with none says why, such as
  failed jobs). Each value of the main reading is followed by its own row's interval, the block interval first; rows
  the key does not tell apart are numbered (`#1`, `#2`). A reading read in some rows of a table names them (`rows reading=vs activity_matched`). A comparison gives its design line and each contrast's primary test row (n and what it counts, effect, p,
  the smallest p the design allows, q); with no test (two units or fewer on a side) the row is followed by
  `values: reference <condition> <values> (range <low> to <high>); <condition> <value> inside it, <value> above it`,
  a description with no threshold. Under each row come the other ways to read the same thing, compared on the same
  design (`beside <reading> (differs by <choice>): effect, p; same sign | opposite sign`); an opposite sign is a
  problem, "depends on choice", judged as above. Readings of the measure that measure something else are not compared;
  `hic describe` lists them. A query gives its **result answer block**: one part per
  sub-question, with the main reading and its numbers, the qualifiers written as the sentence to carry beside the
  number they qualify, the readings that agree, a design line and a "Not run" line. Carry the parts your question
  asks, with their qualifiers, into your answer.
- **Files** lists the tables and what each holds.

In Python the result object holds the same: `.problems`, `.choices`, `.text`, `.status`, `.result_path` (and
`.readings` on a measure). A call made inside a query or inside another call prints nothing; the outer call's result
covers it. A script that makes many calls prints each call's result: send its output to a file and read it, or read
each `RESULT.md`. The run log, `$HICRUN_WORK/RUNLOG.md` (`/workspace/hic/RUNLOG.md`), lists your calls, one line each
when the call ends: `<n>. <HH:MM:SS> <kind> <name>[ (label <label>)]: <status>[ (<problems>)] — <its RESULT.md>`.
After `<k> problems` it names each problem by kind and object, with its count, for example
`3 problems (validity: genomic_objects_not_independent 1/1 jobs; depends on choice: regions 4/6 samples, from call 6;
design: units)`: `from call 6` marks a problem carried from the input made by run log line 6, whose result holds it
in full. A long list ends with `+N more`. A call that failed gives its error there. The measure card (`CARD.md`), the comparison card and the query report (`REPORT.md`) are
records for people: the query report starts with the same answer block, then every table.

## 3. Taking numbers: the tables

- The per-sample values table, `values.tsv`, holds one row per sample (`result.values()` in Python).
- The comparison table, `comparison.tsv`, holds one row per test, with its scope (all strata, one stratum, or
  registered pairs), n, what n counts (`p_counts`), effect, p, p_floor and q_bh. The primary row of each contrast is
  the test over the design.
- A p inside a measure's tables may count bins, genes, regions or circular shifts rather than biological units: the
  measure's definition page (`hic describe`, "p and q count") says which.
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

## Depth

- Every measure that reads maps counts each sample's total and cis contacts and its map resolution (Rao et al. 2014:
  the smallest stored bin size with at least 80 % of bins holding at least 1,000 contacts). The call's result gives the
  depth ratio between the compared maps and names the maps whose map resolution is coarser than the read layer.
  `values.tsv` gets `cis_contacts` (per sample) or `cis_ratio_a_over_b` (per pair). Numbers only; nothing is refused.
  `hic measure map_depth <dataset>` or `hic samples <dataset> --depth` gives the full table.
- Measures whose numbers follow depth (counts and sets of called features) redo themselves on maps drawn to equal
  depth when the compared depths differ, and put `<column>_equal_depth` beside the full-depth columns.
  `depth_draws=1` asks for it on any measure that reads maps; `depth_draws=0` turns it off.

## More

- You may change a parameter. The change, and its default, are listed under Choices in the call's result and recorded in the ledger. Give your
  reason.
- If no query or measure covers what you need, compute it yourself as usual and say so. The images in `/opt/images`
  are available.
- A call returns when it has ended; a query can take 30 minutes or more.
- Results are stored under `$HICRUN_WORK` (`/workspace/hic`). If you ask for the same job again, the stored result is
  reused.
