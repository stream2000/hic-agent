---
title: Interaction design
status: current
source: "src/hicrun (USAGE.md, page.py, result.py, runlog.py, api.py, describe.py, cli.py); the runs counted in section 8"
---

# Interaction design

This page describes what hicrun shows the agent while it works on a task: which output it sees at each step, what
it decides there, and why the outputs are cut the way they are. How a measure is designed (one meaning per name,
sourced parameters, main and beside readings, method notes) is in the asset set's `MEASURE-DESIGN.md`. How a run is
scored is in [evaluation.md](evaluation.md). The portal is for people and is not covered here.

The page follows the usual order of an architecture document: goals, context, names, the solution as a whole, each
part with its responsibility, a walk through one task, the decisions and their reasons, the evidence, a review of
the code against the design, and how to change it.

## 1. Goals

1. **One responsibility per output.** Each output the agent sees exists for one decision, and holds only what that
   decision needs. A text has one home. Other outputs point to it and do not copy it.
2. **Make later iteration easy.** To change what the agent knows at a given step, it should be obvious which output
   to edit, and the edit should not touch the others. A new measure or query gets the whole interaction by filling
   the fields it already has.
3. **Put the weight on the choices, not on the answer text.** An analysis is trustworthy because the right asset ran
   with the right parameters, by the standard tool, recorded in the ledger. Each call's status and findings have to
   reach the agent at the moment it decides whether to build on the result. How the final answer is worded is the
   agent's job.

Non-goals:
- steering the wording of the final answer;
- raising a score;
- a log viewer, log levels or more log files;
- preparing for remote deployment, since the agent runs on the same host and may read the source.

## 2. Context

**Who reads what.** Two kinds of reader see these outputs:
- the tested agent, during the task;
- people afterwards: judges, the portal, anyone auditing a run.

The two need different things. The agent needs what changes its next step. People need the whole record of a call.
Writing one file for both readers was the main source of noise before this design.

**How agents actually work.** These facts come from the 62 runs (section 8) and decide most of the design:
- Agents run most measure calls inside their own Python scripts. Queries run in the background, because a query
  takes 30 minutes or more.
- So the printout of a call rarely reaches the agent. What it reads is what it opens on its own.
- It reads the asset definition page before a call, often whole.
- It writes its final answer from tables its own scripts build out of our per-sample values tables.

**Constraints.**
- The content-keyed job cache is fixed. Nothing written for the agent may enter a job key or a result folder's name.
- Recipe code is not edited for wording, because editing a recipe changes its job keys.
- Outputs are printed or written whole. When an output is long, the fix is the order of its parts, not paging.

## 3. Names

Every name says what it belongs to. These are the names used in the code, the usage guide, the task prompt and our
own discussion; the Chinese name of each is in the Chinese mirror, [zh/interaction-design.zh.md](zh/interaction-design.zh.md).

| Step | Output | Name |
|---|---|---|
| Before the task | The text sent to the agent: task, data, working conditions | task prompt |
| Before the task | `src/hicrun/USAGE.md` | hicrun usage guide |
| Planning | `hic list [keyword]`: every query and measure, one line each, by analysis keyword | asset list |
| Planning | `hic describe <name> ...`: what tells a few candidates apart | brief entries |
| Before a call | `hic describe <name> --detail`, for a query, a measure or a method note: the definition page without the brief entry | asset definition page |
| After a call | `RESULT.md` in the call's folder, printed whole when the agent's call ends | call result |
| After a call | `<work>/RUNLOG.md`, one line per call the agent made | run log |
| Inside a call result | Gates, readings and forks as records: Problems holds the gates, Result a table per section with its forks (5.5) | decision page |
| Inside a call result | A reading read two or more ways, each branch with its numbers and conclusion: open (F1..Fk), settled or agree | fork |
| Inside a query's call result | The query's readings per section as Markdown, in the Result section (headed "For your answer" in REPORT.md), for a query not given as records | result answer block |
| Taking numbers | `values.tsv`, one row per sample | per-sample values table |
| Taking numbers | `comparison.tsv`, one row per test | comparison table |
| Record for people | A measure's `CARD.md` | measure card |
| Record for people | The `CARD.md` that `hic compare` writes | comparison card |
| Record for people | A query's `REPORT.md`: its result answer block, then every table | query report |
| End | The agent's final text | final answer |

Retired, not to be used: "asset search results" and "analysis family table" (`hic find` and `hic catalog`, both
deleted), `hic describe --brief` (now `hic describe`; the whole page in one print is gone), "first screen", "headline", "What to report", "report" for the final answer,
"card" with no scope, and "run log entry" (the run log holds one line per call since the call result).

## 4. Solution overview

The task has three checkpoints, and the agent passes them on every path. Each checkpoint has one output.

```text
 task prompt + hicrun usage guide            (once: what the library is, the three checkpoints)
        │
        ▼
 ① before a call   hic list ──► hic describe a b c ──► hic describe <name> --detail
                   asset list   brief entries        asset definition page
        │            decides: which parts, which asset for each, which parameters, how to read it
        ▼
    call (hic measure / compare / query, or the same in Python; often in the background)
        │
        ▼
 ② call ends       RESULT.md printed whole on stdout (kept in the call's folder; one line in RUNLOG.md)
                   call result
        │            decides: can the result be used, rerun or change a parameter, what qualifies its numbers
        ▼
 ③ taking numbers  values.tsv / comparison.tsv
                   per-sample values table / comparison table
        │            decides: which numbers go into the analysis
        ▼
 final answer      written by the agent, from its own tables

 records for people (no job for the agent): measure card, comparison card, query report
```

Five rules hold the design together.

1. **Each checkpoint has one output.** Everything that can be said before the numbers exist is on the asset
   definition page. Everything about one call is in its call result. The numbers are in the tables. A text that
   fits one of these is written there and nowhere else.
2. **Each output leads with what its checkpoint decides.** For a call result, that is the heading with its status
   first, then the problems, then the choices, then where the answer is.
3. **The agent sees each text in one form.** A call result is the file `RESULT.md`; the call prints that file whole,
   so the printed text and the file are the same. The run log only lists the calls.
4. **Records for people carry no job for the agent.** They are full and they are kept, but no step of the task
   depends on opening them.
5. **Queries may decide; measures lay out the choices.** A query's result answer block names the main reading for
   each section. It takes that reading, its qualifiers and its thresholds from what the measures and method
   notes already register.

## 5. The parts

Each part below gives its responsibility, what it holds, what it leaves to others, and why.

### 5.1 Task prompt and hicrun usage guide

- **Responsibility:** say once what the library is and how to work with it, in three checkpoints.
- **Holds:**
  - the three levels (verified query, measure, compare) and what a compare row counts;
  - how to plan with the asset search results and the asset definition page;
  - "after each call, read its result", with the fixed form of a call result (heading and status, Problems,
    Choices, Result, Files) and the form of a run log line;
  - where the numbers are;
  - the commands, the Python calls, and how depth is handled.
- **One copy.** The launcher builds the task prompt's library section from `USAGE.md`. The task prompt adds only the task, the data and the working
  conditions.
- **Why:** the hand-made copy in the task prompt had drifted. It lacked `hic wait`, the depth section, what a p
  counts and `units=`. It described an old layout of the asset search results. And 47 of 62 runs found and read the
  usage guide anyway, so those agents saw two versions. Building the section from the file ends the drift.
- **The statistics request.** The guide says once that a compare row is the test over the design. This answers the
  prompt's "use proper statistics" for every compared value, so the agent does not compute its own test beside the
  row, as one run did.

### 5.2 Asset list and brief entries

- **Responsibility:** turn the question into a plan: the parts it asks, and the asset that answers each.
- **Holds:**
  - `hic list`: every query and measure, one line each (`<name>: <title>`, a query marked `(query)`), grouped by the
    analysis keywords of the asset set (`keywords.yaml`), queries first in a group, an asset with two keywords in
    both groups, the method notes last; `hic list <keyword>` prints one group;
  - `hic describe a b c`: for each candidate its title, what it answers (`question`) and what it does not
    (`not_for`: the nearest thing it does not answer and the asset that does, or that the library has none and the
    tool in a registered image); a query also lists the measures it runs; a method note gives its reading to report.
- **Leaves to the asset definition page** (`hic describe <name> --detail`, read once an asset is chosen and before
  its call is written; it leaves out what the brief entry gave, so the two parts do not repeat): parameters, sources, decisions, readings and limits; the forks inside one
  job (a beside reading, a parameter's decision).
- **Why:** a question usually asks several parts of one kind of analysis, and the agent has to see every asset that
  could answer one. `hic find` used to rank assets by word overlap and appended an analysis family table
  of sub-questions. A recall pilot found two kinds of miss: an asset listed with its distinguishing sentence cut, and
  an asset ranked eighth or lower (54 of 140). In six real runs the family table was where 4 of 52 assets first
  appeared, a find page was 9 to 11 kB, and its `forks:` line was cut mid-sentence. A whole list has no rank and no
  cut (about 10 kB for the set). The agent already wanted to read a batch of candidates: in one run it described five
  in one tool call (40.8 kB), the client cut the output, and it read the rest back with `sed`; a brief entry is about
  0.5 kB. The fork that changes which asset to choose is in `not_for` (the other way is visible where the method is
  chosen); readings computed side by side in one job and a parameter's decision do not change
  that choice and stay on the definition page. The families' guides were checked sentence by sentence: what was not
  already in an asset's `question` or `not_for` was moved there, and the advice that holds for every analysis (plan
  each asked part, say why one is left out) is in the usage guide.
  The definition page is read in two parts: the brief entry to choose, the rest with `--detail` before a call. In the four real runs after the three-step change each still had one step cut at the
  client's 40 kB, all from several whole pages printed in one step; with the two parts a plan-only run read 79 kB
  before its first call against 129 kB (no step cut, no text read twice), and no information left the pages: each
  section is in the part where it is used (a query's steps in full under `--detail`). The guide does not say how many
  names to give at once: in the real runs the agent sent several describe commands in one step either way, and when a
  step is cut it reads the cut pages again, so nothing is lost but bytes (one run: one cut step, 39 kB read twice).

### 5.3 Asset definition page

- **Responsibility:** everything that can be known before the numbers exist.
- **Printed by** `hic describe <name> --detail`, headed by a line that says what it leaves to the brief entry.
- **Holds,** in the order a call is composed, each thing once:
  - what it does (`says`; what it answers and does not are in the brief entry, not repeated here);
  - the parameters the question sets (`level: question`), each with its default, its options and their source;
  - the decisions: the parameters marked `decision:` (why this value, what the other would do, when to change it)
    and the `auto:` rules (what the rule reads, and what it falls back to), each with its source and other values;
  - the main reading and the readings to read beside it (`readings:`; a query's `readings_by_section`);
  - one list of what to read first: the read-first cautions, the method notes it applies (one line each with the
    reading the note leads with) and its known biases and limits, an exact repeat left out;
  - the call: inputs, the image and recipe, the region figure, depth, what the p counts;
  - the other parameters; its output tables and their columns; sources; cost; where the definition and code are.
- **Leaves to the call result:** anything that depends on this call's data.
- **Why:** this is the most-read output: more than a thousand calls in 62 runs, most printed whole. It is where the
  agent decides how to read a result, so a definition's meaning lives here alone. The measure card used to repeat
  it, and the repeat was 39% of every card's text: 27% at the top and 12% of limits at the end. The page used to
  print a decision parameter twice (under Decisions and under Parameters), the read-first cautions apart from limits
  that often repeated them, and the outputs and cost as Python dicts.

### 5.4 Call result and run log

- **Responsibility:** for each call the agent made, what this call found that decides whether its result can be
  used and how its numbers are read, and where the answer is.
- **Where:** `RESULT.md` in the call's folder, written for every call. The agent's own call prints it whole on
  stdout when it ends (Python calls too). The run log, `<work>/RUNLOG.md`, gets one line per call under a file lock:
  `<n>. <HH:MM:SS> <kind> <name>[ (label <label>)]: <status>[ (<problems>; <open forks>)] — <its RESULT.md>`. After
  the counts the line names each problem as `<kind>: <object> <n>/<of> <unit>`, one carried from an input marked `from call <n>`
  (the run log line of the call whose result holds it in full) or `from input <name>`, in the order RESULT.md lists
  them, cut at about 240 characters with `+N more` (the cut keeps the problems RESULT.md puts first), then the open
  forks as `open forks: F1 <by>, F2 <by>` (cut at 160 characters). `runlog.entries()` gives `status` and `problems`
  apart; an older line without the list still parses.
  Why: the agents of the first decision-point runs chained calls in Python scripts, sent stdout to logs and read the
  results with `tail` and the run log (one run read the run log 79 times and opened 5 of 98 result files, another 95
  times and 1 of 52); a line that said only "1 problem" told them nothing, and `tail` cut off the Problems at
  the top of every result but the last.
- **Form**, the same for the three kinds, usually 15–40 lines:
  1. **heading** `# <kind> <name>[ (label <label>)]: <status>`, the status being `ok`, `<g> problem(s), <f> open
     fork(s)` (both counts whenever either is not 0, so a call with an open fork and no problem never reads `ok`) or
     `failed`; a second line with the samples, the read layer and the folder;
  2. **Problems**, left out when there are none: one item each, as
     `<Kind> (<object>, <n> of <of> <unit>: <first items>). <what happened> <what it means>`, then `-> <what to do>`,
     which names only a registered parameter value, column or call, and `From <step or input>` for one carried from
     upstream. A problem carried from an input result is one line, `<Kind> (<object>, <counts>: <items>). From input
     <name>: the same problem, written in full there (run log line <n>, <its RESULT.md>)`: the full text stays in the
     result of the call that found it (one run printed the same 900-character axis problem in 22 results). It is
     written in full when this call also found it or its counts changed here. A query writes its steps' problems in
     full, as before. Problems hold the hard kinds only (the gates), in order: failed jobs, left out, balance,
     resolution, depth, validity, design. A `depends on choice` is an open fork under the Result (5.5);
  3. **Choices**: each key decision with its value and how it was made: the agent's change (with the default), a
     default hicrun resolved, what an `auto` rule picked (in how many of how many), a parameter marked `decision:`
     at its default (a measure's or a query's), whether a measure that follows depth was redone at equal depth (a measure not marked as
     following depth says nothing about depth: the library settled it). A measure whose `depth_sensitive` has
     `draws: 0` and a `why_off` has settled that depth leaves its expected value alone: maps of different depth give
     a choice line, `depth_draws = 0 (default): not redone at equal depth although the maps differ in depth (<ratio>),
     because <why_off>; depth_draws=1 redoes it`, not a depth problem (the loop_strength depth problem used to say
     both that depth does not move the expected value and that a difference can come from depth). A decision not set
     (a declared `depends on choice` whose condition is only a parameter's value, such as a band left unset) is
     written on that parameter's line, not under Problems: it is a value to choose, not two readings that differ.
     A parameter a job could not use (the column it reads is not in the input) has `; not read: <reason>` on its line;
  4. **Result**: the main reading and each reading beside it, with this call's numbers and whether the beside
     reading has the sign of the main one. Right under the Main line, `On these data: ...` gives what the jobs computed
     on their own data about which reading fits it or whether two readings agree (a recipe's `on_these_data` fact):
     sentences that differ between maps only in their numbers are one line with each number as its range, and a
     sentence that differs otherwise names its maps. It is printed once, under the main reading, not again under an
     also reading. A reading that declares the value its spread sets it apart from (`neutral: 1` for an
     observed/expected ratio) is counted `apart from 1`, and a fork between two such readings is read by the side of 1
     each lies on. A beside reading with no value in this call is left out (three runs
     printed empty readings: `class_a=A-to-B ,`, `no value in this call`); the main reading is always printed, and
     with no value it says why (`the jobs failed`, that no row of its table holds it, or, for a reading made only
     under some calls, its declared `absent` text instead of its answer: when it is made and what to give). A reading read in some
     rows given as a pattern names the rows it matched (`rows reading=vs activity_matched`, not `vs *`). A comparison gives its design line and each contrast's primary test row
     (test, n and what n counts, effect, p, the smallest p the design allows, q), and every reading joined to the
     compared one by forks (`differs_by`, `of`: its base, the base's other forks, its own forks and theirs) compared
     with the same design, each with the choices it differs by on the way and whether its effect has the same sign. Beside readings
     with no `differs_by` measure something else and are not compared (in one run the region's outside contacts,
     compared beside its inside contacts, gave four "depends on choice" problems for what was a different
     question); they are not named in the result either (in ten runs the line naming them never led to a
     comparison the agent had not planned). A row with no test (two units or fewer on a side) is followed by a `values:` line: the
     reference units' values and range, and each condition value inside, above or below it, with no threshold and no
     verdict word (one run called a value inside the reference range a small increase). A reading along the values of
     one choice (`readings.across`) adds one line under the reading it varies: `Across: <column> across <choice>
     (<file>, <column>; the main reading uses <choice> <value>): <value> <number>; ...; same sign as at <choice> <value> in
     every row at <k> of <n> values`; a value that turns the reading is one `depends on choice` problem, `<column>
     across <choice>`, listing every value's numbers for the rows that turn. A level read per sample with no
     direction (an O/E per class, one map a condition) is set against along the choice by the order of its conditions
     within each group of rows: the line says `Order of condition within each group as at <choice> <value>: <value>
     in <k> of <K> pairs`, and an order that turns where neither side has a spread is a kind of its own, `order turns,
     no spread`, in one `depends on choice` that lists the turned pairs compactly (eight at most, each with its two
     values; the mean where a condition has several samples). A turn of sign or order only where the call gives no
     spread on either side is no `depends on choice`: the Across line says it with every turned row's numbers (`turns
     at <value> ... where this call gives no spread on either side`), a fact, not a fork; in a query given as records
     it is a fork only between the compared conditions and beyond a tie (5.5). An across reading that declares `ranks: false` (its
     values are other scales or subsets, such as distance ranges, not choices) sets no order of conditions against;
     its line says so, and compare sets the effect at each value against the main one. In a comparison each contrast
     gets one line of its effect at each value (`across <choice> (<file>): <value> effect <e>; ...`), which ends with
     the values that turn the contrast (`differs at ... (a fork below)`), then the values whose effect has the other
     sign while neither effect is set apart from 0 by the call's spread (`the other sign at ..., no fork`), and
     says `same sign as at <value> at every value` only when neither list has a value; with two or more contrasts
     one line names the contrast of largest |effect| at each value (a fact: compare has no test of one contrast
     against another).

     Two more indented lines can follow a contrast's test row. Where every registered stratum (batch, enzyme) holds
     one map a side, the stratum difference at the reference is the yardstick of the change: `larger than the
     difference between <field> at <reference> (<difference>): yes|no|in part in <k> of <K> (the change by <field>:
     ...; <reference> by <field>: ...)`; a change larger than it in no stratum is a validity problem. With
     `pair_by=` the change is paired by chromosome (or chromosome pair) within each map: `paired by chrom (<n> chrom
     values): median change <m>, mean <x> (95% over chrom draws <lo> to <hi>)`, followed at once by the yardstick's
     answer where there is one (`; larger than the difference between ...: in part, in 1 of 2 (this interval is within
     one map and does not hold that difference)`), then how many keys rise and fall and the same per stratum; a
     chromosome-pair table gives the delete-one-chromosome jackknife instead. The yardstick's answer sits on the
     paired line because agents copied the paired interval into answers without the line above it. Both are columns
     of `comparison.tsv` (`strata_difference_at_reference`, `strata_larger`, `paired_*`), since scripts read that
     table and not the printed result. Where samples carry registered batches, rows of a reading that ranks are ordered
     within a batch only, and the main reading's Result line says how many pairs in no common batch were not
     ordered. Then the forks (5.5): the open ones numbered F1..Fk with the fork action once, a settled section and
     an agree section. A query gives its decision page or its result answer block (5.5);
  5. **Files**: one line per file, what it holds.
- **Problems are structure where they are found.** hicrun makes each one where it learns of it (a failed job, a
  conversion that left a map out, balancing recovered or not converged, a read layer finer than a map's resolution,
  maps of different depth not redone, a method flag, a design whose p counts genes). The measure's YAML adds
  `problems:` checks over its summary columns, judged per sample and merged into one item; a check's `facts:`
  columns print this call's values (a range over the samples where it holds), the facts to judge it by, so a
  fact does not have to pose as a beside reading. A check's `when` can also read `units_per_condition` (the units of
  the row's condition in this call) and `<parameter> == <value>`, both known before any job (own corners
  on one map a condition, a pseudoreplicate check only; it was a sentence of the definition page that one run's agent
  never opened). A query's own problem (a check its code makes across steps: `hic.problem(...)` in
  `QueryResult(problems=...)`) is merged with its steps' ones and names no step (switching read on one map a side
  was a line of the answer block). A problem upstream (an
  input result, an equal-depth branch, a query step) is carried into the downstream result, and items of the same
  kind and object merge into one with its sources. Nothing is found by matching text.
- **A problem is raised only where it changes the reading, and its `->` can be done in this design.** compare's
  unit problem (n counts libraries) is raised only when a row of the call gives a p and the agent left `units` at
  `registry`: with no p nothing is overstated (one run had 30 compare results with no p saying "the p is too small"), and
  after `units='pooled'` the problem used to tell the agent to pass `units='pooled'`; the Choices line of `units=`
  says what n counts. A measure's p over genes, bins or regions with two or fewer units a side says that the p shows
  the objects differ between the pooled samples, not that the conditions differ, and to lead with the effect size and
  each sample's value (an earlier `->` asked for the values per unit and `hic.compare`, which one RNA library per
  stage could not give). A p the measure declares as a reading raises no such problem: its `answers` say on the
  Result line what it compares, which is the reading itself (a problem with one right fix is a default to change;
  one question's runs headlined the gene-level p in three rounds while the problem was raised on every call).
- **"Depends on choice" counts a direction only where the call's own spread settles it.** A row's sign is a
  direction when every interval the row gives for that value excludes 0 (`<column>_block_low/_high` first, then
  `<column>_low/_high` and `<column>_ci_low/_high`, each also with the column's initials such as `md_block_low`,
  else the row's `block_low/high`, `ci_low/high` or `pair_min/max`) and, on a compare row, the two sides' values per
  unit do not overlap. No threshold is added: only spread the call measured. The two sides' evidence must be alike: a
  range over fewer than three library pairs (`n_pairs`), or fewer than three values per unit on a side, is no spread,
  as `replicates_are_the_unit` gives no test with fewer than three units a side (in one run
  `vs_flanks_bp_weighted` 0.036 over two library pairs was "apart from 0" against the main reading's block interval
  -0.024 to 0.018). The block interval is read first because a measure's object bootstrap (`<column>_low/_high`)
  treats the objects as independent; the main reading prints each row's own interval, carried with the row, not
  looked up by its label (`matched_culture_E1`, two rows of one label, printed the second row's
  interval for both). A flip prints each side's interval (ICF 0.0087 against -0.0154 gave the values only). Opposite signs where neither is apart from 0, or
  where one holds 0 and the other has no spread, raise nothing; one apart and one holding 0 is written as a change
  under one choice and none under the other; opposite signs with no spread on either side are reported, saying the
  call cannot tell the sign from noise (the fork is not hidden because the data cannot settle it). Earlier, spearman
  0.0052 (interval -0.032 to 0.040) against pearson -0.0041, vs_flanks 0.011 (block -0.010 to 0.036) against the
  comparison set -0.0045, and S4 -0.021 (block -0.021 to 0.037) against 0.999 were each reported as a fork and helped
  no decision.
- **A fork can read otherwise than by sign: presence, order, aligned sense, a least difference.**
  The conclusion asked can turn with a choice without a sign: a maximum found on raw counts and not on balanced ones,
  the larger of two classes or site sets, or the order of stages, under equal and full depth or under two statistics,
  two forks of opposite meaning (a flatter near slope and a lower far/near ratio), a difference under one bin read as
  a direction. The evidence rule stays the call's own:
  - presence: one reading has a value on a row and the other's cell on the same row is empty; a reading with no
    value on any row was not made in this call (an input not given), and a row missing from one table (a failed job,
    a reading not made for it) is not compared, so neither is a fork;
  - order (a reading declares `ranks: <column>`): rows that differ only in that column, and in columns that only
    follow it (the sample of each stage), are apart when their first intervals do not overlap or a declared test of
    rows sets them apart (`test: {rows: {count, total}}`: Fisher's exact test of the shares; `{rows: {count}}`: an
    exact binomial at equal odds; 0.05 as for the switch counts below). Both orders apart and reversed is
    "depends on choice"; one apart and the other not is an order under one choice and none under the other; neither
    apart raises nothing, and the main reading's Result line states only the order the call settles (shares from
    two sites, Fisher p = 1, were ranked in seven runs). A value twice in a group (replicates) is left to compare;
  - aligned sense: a fork declared `sense: opposite` has its sign turned before agreement, flips and order are read,
    in the measure and in compare;
  - least difference: `least_difference` (a number or a column such as `bin_size`) puts a difference no larger than
    it, of a value or between two rows, with the intervals that hold 0; it never makes a row apart. No larger, not
    smaller: values on a bin grid differ by whole bins, so a one-bin difference is the smallest step there is
    (one anchor bin or less is no direction). compare reads it too: an effect within it is said to have no direction
    on its row (`compare(value='loop_length_median_bp')` read +10 kb at 25 kb anchors as longer);
  - a declared test of a value (`test: {binomial: [a, b]}` for a difference of two counts, `test: {p: column}`) is
    evidence like an interval. A reading with a binomial has the direction of the larger of its two counts, whether
    its value is their difference or one of them (differential_contacts' calls up against calls down under two
    offsets; the sign of a count alone never turns). Where the test does not set a value apart, the problem says
    "not apart from 0", not that an interval holds 0 (one run gave the caller fork's 5 and -76 as signs alone;
    with the test, 149 against 144 is not apart, p = 0.815, and 189 against 265 is, p = 0.0004, so it reads as a
    change under one caller and none under the other);
  - equal depth: the main reading of the equal-depth branch (its first draw) is set against the main reading as a fork
    by depth, on the rows the two share (it was only written beside as `<column>_equal_depth`).
  - found along a series: where a found / not-found fork is read on a dataset that registers a series (a time
    course), the problem adds the first time each reading finds the value in each series, since the onset is what
    such a question asks and a run read one late time point of the fork and missed that the other reading finds it
    earlier.
  A fork sentence names its first 12 rows one by one and counts the rest (`+N more`); every row stays in the table
  it names (a chromosome-pair reading listed 83 of 253 pairs in 10 kB before).
  The fields are on the reading, so the rules are general; a measure that declares none reads as before. A fork's
  Result line names the reading it is set against (`Same sign as bcv_abundance_pooled`, not the main reading, for a
  fork `of:` another one), and a fork that declares `ranks` prints its own order too; the order line counts the pairs
  it leaves out by apart and not apart, so a hidden pair is not read as an order. The definition page names
  the forks it sets against their base by direction and how (sign, which count is larger, or the sign read the other
  way), not every reading of a `change: true` measure (the counts of differential_contacts are no change).
- **Choices name the call an input came from.** A domain set, a class set or a set of objects is
  a choice the library made earlier in the run, and the reason sits on that input, not on a parameter: the Choices
  line `<input> from call <n> (<measure>, label <label>; <changed parameters>)` says whose domains or classes this
  call read. A result object carries its run log line; a path is matched to the job or result folder of a measure in
  the run log. An input made inside this call or a query has no line.
- **Counts set against each other need the same least evidence.** A query's counts of one thing under two choices
  have a direction only where its own test sets them apart from equal: the compartment queries give a switch
  direction only where chromosome draws of the switched bins set A->B and B->A apart from equal (the exact binomial
  of the two counts is a description; no parameter of the query sets an alpha). Two axes with no direction raise no flip; one with a direction beside one without is written as such
  (one run carried "depends on the axis" from 1/0 against 0/1 into the answer). This replaces the special case of
  0/0.
- **A validity problem's `->` names the number to report.** A method note's `flag_report:` names the columns that
  hold it (`perm_z_mean`, `z`, `p_perm` for an off-centre permutation null) and what they say; the problem's `->` is
  `report <columns> of these rows (values.tsv): <what they say>` when the call's values hold them, else the note's
  page (with `->` pointing to `hic describe genomic_objects_not_independent`, one question's runs did not report the
  shift in three rounds; another, told in one sentence, did each time).
- **Which calls write a line and print:** the agent's own measure, compare and query calls, from the command line or
  from Python. A call inside another call prints nothing and writes no line: a measure inside a query (its ledger
  caller is the query), an equal-depth branch, a converted input, a reading run beside the main one. Its result file
  is still written, and the outer call's result carries its problems. A call that raises ends with a line giving the
  error, so a background call never ends silently. `hic samples --depth` writes none.
- **Why printed whole and kept as a file:** the agent reads what a call prints. A call run in a script or in the
  background prints into the script's output, which the agent can send to a file; the result file is there either
  way, and the run log line points to it. An earlier pointer line made the agent open the file at a line range, and
  the entry it pointed to was mostly text repeated at every call (10.3).
- **Why it stays outside the job keys:** the result is written after the call's jobs and its ledger record. What it
  needs is kept on the result object (`result.problems`, `.choices`, `.readings`), never in the job parameters, so
  no job key changes.

### 5.5 Decision page: gates, readings and forks

- **Responsibility:** what a call found, as keyed records, so that each qualifier stands on the line of the number it
  qualifies, a choice that moves the conclusion is apart from a problem that stops the reading, and one fact is
  written once.
- **The records** (`hicrun.page`, `hic.gate`, `hic.reading`, `hic.fork`):
  - **gate**: a problem of a hard kind (failed jobs, left out, balance, resolution, depth, validity, design): whether
    a reading can be used as it is or the call is to be run again. Problems hold gates only, two lines each,
    self-contained. `reads=[(kind, object, measure)]` names step `depends on choice` problems the gate makes moot
    (the A/B axis choice where every condition sample lost the pattern): the report gives them under the gate, and
    they open no fork;
  - **reading**: one row of a section's table: a label of about eight words, its value with the numbers it rests on,
    and the test against the samples' own variation where the call has one;
  - **fork**: a reading read two or more ways, each branch with its numbers and its conclusion (a direction, a sign,
    an order). `open` when the branches reach other conclusions: numbered F1..Fk in page order, under the readings it
    splits. `settled` when they do but this call's data choose one: `chosen` names the branch and `why` the reason
    with its numbers (the other A/B axis sets orthogonal vectors against each other in every map), one line of the
    settled section with the other branch's numbers kept. `agree` when every branch reaches the same conclusion: one
    line of the agree section; an agree fork whose branches name different conclusions is refused when it is built.
    A fork's `reads` takes the step problems it reads both ways (`depends on choice` or `design` only) out of
    Problems; a validity problem or a fact of the maps always reaches Problems.
- **One model for measures, comparisons and queries.** A measure's or a comparison's Problems hold its gates only;
  each `depends on choice` it finds (a beside or across reading set against the main one, a declared fork) is an open
  fork under its Result lines; a beside reading with the same sign on every paired row is one agree line; a fork
  carried from an input is one line pointing to the call that wrote it in full. A query given as records
  (`QueryResult(gates=, readings=, forks=, design=, subject=, columns=, more=, detail=, compared=)`) gets the
  decision page: each step problem goes to the fork or gate that reads it, a `depends on choice` nothing reads becomes
  a fork of its own, every other step problem a gate. A query given as an answer block keeps it (below), with its
  steps' `depends on choice` problems as open forks under the block.
- **A turn with no spread.** A step reading read along the values of a choice whose sign or order turns only where
  the call gives no spread on either side is a fork only between the two conditions the question compares
  (`compared=(reference, condition)`) and only beyond a tie: the two values on each side differ by 2 % or more of the
  larger (`TIE_SHARE`; split halves of one map differ by several percent). The other turns (a tie, a condition the
  question does not compare) are facts in REPORT.md, "Turns along a choice with no spread (facts, not forks)".
- **Three renderings of the same records**, with no other text, so they never disagree:
  - L0, `RESULT.md`, printed whole: the heading with both counts (`(F1-Fk in Result)`), Problems (gates), Choices in
    one line, Result (the design line, a table per section with its open forks under it, the fork action once, the
    settled and agree sections) and one line of More;
  - L1, `REPORT.md`: every record in full (notes, the step problems each fork or gate reads, each gate's steps), the
    steps and their result files, then the query's own detail (every listed value, every table);
  - L2, `values.tsv`, the steps' tables and `steps.tsv` (one row per step: measure, status, problems, result file).
- **The run's view.** The run log line counts both and names the open forks after the problems (5.4).
  `PROBLEMS.md` gives the run's problems in its four sections and then "Open forks of this run": each open fork once
  per call name, with every call's branches and numbers.
- **Scripts** read the records: `.gates`, `.readings`, `.forks` (dicts; a fork's `id` is F1..Fk, or `settled`,
  `agree`). A record's text names a fork as `{F:<key>}`, and the page writes its number.
- **Why:** a `depends on choice` listed among the Problems read as a defect to fix, and a choice that moves the
  conclusion stood far from the number it moves. With the gates apart and each fork under the readings it splits,
  the two counts of the status line say whether the call can be used and how many choices are still the agent's.
  Writing the page from records keeps the three renderings and the run log in step.

**The result answer block** (queries not given as records: `boundary_comparison`, `subcompartment_profile`):

- **Responsibility:** for a query, the reading of each part it ran, with what qualifies it, so that the
  qualifiers sit beside the numbers they qualify.
- **Holds:**
  - one part per section, named as in the query's `readings_by_section` (`**<section>**`). Each part has the main reading with its
    numbers, the qualifiers that change what may be said (as the sentence to carry, beside the number), and the
    readings beside it that agree, each as one clause with its number;
  - one design line: units per condition, the test, the smallest p, and what a p counts when it is not units;
  - one "Not run" line: the parts skipped and the switch that adds them.
- **Where its content comes from:** the measures' `readings:`, the method notes and the query's existing
  disagreement checks. Those checks look at sign or order only and add no thresholds of their own. Where a count is
  cut, the cut is the measure's registered parameter (for example `fdr: 0.05` of `object_change`, sourced to the
  diffHic guide).
- **It states readings; it does not give instructions.** Telling the agent what to write was tried and withdrawn
  (decision 6 in section 7).
- **Written by** the query code (`boundary_comparison` and `subcompartment_profile`; the compartment queries give a
  decision page). It is the Result section of the query's call result, and the top of its query report.
- **Why:** in one run the agent read the caveat "the ranking depends on the caller" about ten lines below the counts
  it qualifies, and dropped it from the answer. In another the compartment part named no reading, so the agent chose
  its own framing. With the qualifier on the line of its number, the next run of the first question carried the DI-HMM ranking reversal and the
  held-out dips into its answer nearly word for word.

### 5.6 Tables

- **Responsibility:** the numbers, unchanged.
- **Holds:**
  - The per-sample values table has one row per sample. Measures that follow depth add `<column>_equal_depth`
    beside the full-depth columns; measures that read maps add `cis_contacts`.
  - The comparison table has one row per test, with its scope, n, what n counts (`p_counts`), effect, p, p_floor
    and q_bh. The primary row of each contrast is the test over the design.
- **No verdict words.** The agent decides what the numbers support.
- **Why:** agents build their final answer from tables their scripts read. So the tables have to be the clean source
  of numbers, and everything about how to read them sits at the earlier checkpoints.

### 5.7 Records for people

- **Responsibility:** the full record of one call, for judges, the portal and auditing.
- **Measure card:** one line naming the definition (`Definition: hic describe <name>`), the call's problems and
  choices (rendered from the same structure as the call result), the parameters, the depth, units and p lines, the
  values, every fact, and the files.
- **Comparison card:** the primary test rows first, then the design and every row.
- **Query report:** the same result answer block as the query's call result, then every table.
- **The CLI no longer prints a card or a report.**
- **Why:** of about 250 measure and compare calls in the 62 runs, 6 printed a card to the agent. Keeping the cards
  as records costs nothing. Letting them hold the agent's checkpoint lost the checkpoint. In the five check runs,
  card reads fell from 3–18 per run to 0–2, and report reads from 18–35 to 1–12. The reads left are targeted, for
  example a `grep` for a table that is not in the answer block.

### 5.8 Waiting for a call

A call returns when it has ended, so the agent waits for it as for any long command. `hic wait`, a command that
returned when some call in the work folder ended, was removed. It did not lower the cost of waiting: on one
question, the run with the fixed `hic wait` made 21 waits but 227 commands and 25.0M input tokens, against
132 commands and 19.8M in the baseline, which waited on its own commands. The agent's shell, not hicrun, decides how
often it looks (section 10.1). The progress line a call printed to stderr every minute was removed with it: it reached
the agent's context at every poll (up to 76 times in a run), no agent's reasoning or message in six runs referred to
it, and agents that wanted progress counted the run log headings or the job folders' `result.json` files.

## 6. A task, step by step

Take a run that asks for boundary and compartment changes between two conditions. It ran before the call result,
so step 5 reads run log entries; the call result now holds the same status as its heading and Problems.

1. **Task prompt.** Its library section is the usage guide, so the agent learns the three checkpoints before its
   first command.
2. **Asset search results.** `hic find` (since deleted; now `hic list` and `hic describe`) ranked
   `boundary_comparison` and `compartment_comparison`, and printed the compartment family table. The agent lists the
   parts the question asks.
3. **Asset definition pages.** It describes the 9 assets it then calls, every one before its first call. In the
   baseline it described 7 of 9.
4. **Calls.** It starts both queries side by side, each in its own shell command, and waits for them (with
   `hic wait`, removed since).
5. **Run log entries.** It reads each entry. Entries 1–2 say "not redone at equal depth (depth_draws=1 redoes it)".
   The agent reruns the boundary insulation change at equal depth, which becomes entries 33–35. It acted on a status,
   which is checkpoint ② doing its job.
6. **Result answer blocks.** The compartment block reports that segregation varied with the grouping, and that the
   two phasings switch in opposite directions. Both reach the final answer.
7. **Tables.** Its scripts read the values tables. The numbers in the final answer match the blocks: −0.0532 at
   equal depth, 152/165 one-condition calls, 79.5% non-differential, −3 count with p 0.812.

## 7. Decisions

Each decision gives what was decided, why, and what was rejected.

1. **Three checkpoints, one output each.** The steps an agent always passes are fixed: plan, a
   call ends, take numbers. Tying each output to one of them gives each output one job. *Rejected:* an "after the
   run" report, a summary on `hic wait` only, a separate output per kind.
2. **One form of call result for measures, comparisons and queries.** A query report and a
   measure card could not be merged into one form; a call result per call can. *Rejected:* keeping query reports as
   the agent's output beside measure results.
3. **The call result is printed whole and kept as a file.** It replaced the
   pointer line and the long run log entry: the printed text and the file are one text, short enough to read whole,
   and the run log is an index of one line per call. *Rejected:* the pointer line with the entry only in the file
   (the agent had to go and read it at a line range, and most of each entry repeated earlier ones).
4. **Definitions only on the asset definition page.** The measure card names `hic describe <name>` and does not
   quote it. *Rejected:* repeating the cautions on every card, which made them 39% of each card's text, often
   skipped.
5. **Nested calls print nothing.** A context variable marks the agent's outermost call, together with the ledger's
   `caller`. One printed result per decision the agent can take; the query's result covers its steps and merges
   their problems.
6. **The result answer block states readings; it does not instruct.** A test prefixed each main reading with
   "Report:" and told the agent to report it (assets `c1f4e981`). In the test run the agent printed the
   retention line with its "Report:" prefix and still answered with two other numbers. The change was withdrawn: it
   tunes the wording of the final answer, which is the agent's job and a non-goal here (section 1), it changes no
   responsibility, and it did not work.
7. **The block's lead readings come from what is registered.** A query chooses which reading leads, from the
   measures' `readings:` (formerly `robust:`) and the method notes. It does not set a new standard. Where the block first replaced a
   reading the earlier query showed, the reading was put back: the per-chromosome E1 correlation, the papers'
   statistic, which the earlier compartment output had on line 6 (assets `2c10dc78`).
8. **The usage guide is the prompt's library section.** One copy, built by the launcher.
9. **No `hic wait`.** A call returns when it has ended; how often the agent looks is its shell's
   matter. The command and the per-minute progress line were removed (section 5.8).
10. **Problems as structure, facts on the card.** A problem is made where it is found,
    with its kind, object, count, meaning and action; the call result lists problems, not facts. The card keeps every
    fact for people. *Rejected:* merging facts across samples and finding problems in them by regular expressions,
    which dropped a reworded fact silently.
11. **Decisions and readings are declared in the measure.** A key parameter carries
    `decision:` (why, the other value, when to change), a data-dependent default carries an `auto:` rule whose result
    the recipe reports (`facts.choices`), the readings to report carry `readings:` (main, beside), and a check over
    the summary columns carries `problems:`. The definition page prints them before the call, the call result
    reports their outcome after it. A fork (a beside reading with `differs_by`; `of` names the reading it is
    another way to read, the main one by default) of the other sign, with a value where the other has none, or with
    its rows in the other order is a problem, "depends on choice"; a beside reading with no `differs_by` measures
    something else and is never set against the main one.
    A fork that changes which asset to choose is written in the asset's `not_for`, which the brief entries print
    while the method is chosen; the forks inside one job are on the definition page. *Rejected:* a `forks:` line
    built from the definition on the search page (retired the day it was added): it was cut
    mid-sentence and did not show that it mattered on its own.

What is not done, on purpose:
- no task prompt line that requires particular content in the final answer;
- no summary table across repeated calls;
- no machine-readable copy of the result answer block;
- no log viewer command (`hic log` was added and removed).

## 8. Evidence

**What agents read, before this design.** These counts come from 62 runs with a transcript, counted from their
`transcript.jsonl`:
- **task prompt:** read in every run.
- **asset search results:** used in all 62 runs. The family table through `hic catalog` was used in 5, which was new
  then.
- **asset definition page:** over a thousand calls, most printed whole, about a quarter cut with `head` or `sed`.
- **query report:** always read by the agent itself, almost always only its top. For `boundary_comparison` that was
  about lines 1–30, of which about 2 kB were the readings.
- **measure card:** printed to the agent in 6 of about 250 calls, and opened for about a quarter of the measures run.
  Its text, in 180 cards from four questions:
  - 27% definition text at the top;
  - 12% limits at the end;
  - 25% run header, of which the depth line alone was 10%;
  - 20% per-sample facts, often one sentence repeated per sample;
  - 11% values.
- **usage guide:** found and read in 47 of 62 runs, without a pointer.
- **final answer:** written from the agent's own summary table.

**The five check runs** (five questions, one run each, against each question's latest run):

| Question | Checkpoint ① described first | Checkpoint ② run log read after calls | Cards / reports read | Qualifiers in the answer | Score (reference only) |
|---|---|---|---|---|---|
| 1 | 7 of 7 (6 of 7) | every call | 2 / 6 (3 / 18) | yes | 98.1 (98.4) |
| 2 | 17 of 17 (0 of 24) | every call | 0 / 1 (15 / 25) | yes, as before | 98.1 (97.5) |
| 3 | 3 of 3 (1 of 1) | every call | 0 / 2 (13 / 24) | design qualifier, yes | 74.1 (74.1) |
| 4 | 9 of 9 (7 of 9) | 16 of 17 calls | 0 / 12 (18 / 35) | two new; one not carried | 97.5 (97.5) |
| 5 | 4 of 4 | every call | 1 / 0 (13 / 22) | yes, the point of the question | 91.9 (87.1) |

Baselines are in brackets. No new errors. Question 4 handed in while its optional DI-HMM caller was still running; that
choice belongs to the query's design (section 11). Jobs reading only registered files kept their cache keys: 56 of
56, 40 of 40 and 7 of 7.

## 9. Review of the code against the design

A review read the code (core and assets) against the goals in section 1.
What holds:

- **Each output has one job.** Definitions are only on the asset definition page. Run-specific facts reach the agent
  only through its call result (then: its run log entry). Numbers are only in the tables. The CLI prints no card or report.
- **The entry never reaches a job key.** `runlog.write` runs after the ledger record, and its inputs are on
  the result object, not on the parameters.
- **The answer blocks apply registered readings.** `boundary_comparison` checks sign only, and its one cut is
  `object_change`'s registered `fdr`. The compartment queries' decision pages lead with the readings their measures
  register (`readings_by_section`): the retention of each starting class for switching, the saddle strength for
  segregation.
- **Retired words.**
  - Removed from the usage guide, the CLI help, `MEASURE-DESIGN.md` and the `data.py` docstring.
  - Left in a few recipe notes (`decay_curve.py`, `site_pairs.py`, `gene_classes.py`), since editing a recipe changes
    its job keys.

Where the code still mixes jobs, and the change each one needs:

1. **`runlog.py` does two things.** It keeps the file (numbering, the lock, the pointer line, line ranges) and it
   builds the entry text of each kind (`measure_entry`, `compare_entry`, `query_entry`, fact merging). These change
   for different reasons. A new entry line should not touch the file code, and the reverse. *Change:* keep
   `runlog.py` for the file, and move the entry builders into their own module.
2. **A measure's depth status is derived twice.** The card's depth line comes from the parameters (`_depth_line`).
   The entry's comes from `result.log` (`_depth_status`). *Change:* derive it once on `result.log`, and let the card
   and the entry render the same data.
3. **Status problems are found by matching fact text.** `measure_problems` finds unconverged balancing and maps left
   out with regular expressions over free-text facts. A reworded fact would silently drop from the status line.
   *Change:* have hicrun mark these as problems where it produces them (`_map_weights`, the equal-depth draws, the
   conversions). The pattern stays only for facts that come from recipe output, which cannot be reworded without
   changing job keys.
4. **Method notes call their lead reading `report:`.** The field and the page's "Report:" heading use "report" for
   the reading that leads. *Change:* rename the field to `reading:` the next time the method notes are edited.

None of these changes what the agent sees. They make the next change smaller. Items 1–3 were done with the call
result: the entry builders and the fact matching are gone, problems are made where they are found, and
the depth status is derived once and rendered into the card and the call result.

## 10. After a call: how the agent waits and what it reads

A call ends with its call result (5.4), printed whole. This section sets down how the agent runs and
waits for a call, what it receives, what was wrong with the outputs before the call result, and the rules the call
result meets.

### 10.1 How the tested agent runs a call

- **hicrun calls are synchronous.** `hic measure`, `hic compare`, `hic query` and their Python forms return when the
  call has ended. Nothing in hicrun is asynchronous.
- **The tested agent's shell hands control back before the command ends.** Codex `exec` (its unified exec tool)
  runs each shell command in a session and returns to the model after a short attachment window, with the output so
  far. To see more, the model polls the session. Codex gives no notice when a command ends; its own instructions tell
  the model to wait with long timeouts and to lengthen them at each wait.
- **Each poll is one model turn over the whole conversation.** In the five check runs agents called `hic wait` 6–76
  times each, and input tokens rose 1.15–2.0 times over the baselines, mostly in those turns. Waiting is the largest
  avoidable cost of this part.
- **One command's output is cut to a token budget** (10,000 tokens by default). An output longer than that reaches
  the agent cut.
- **Running calls side by side is the agent's choice.** It does so when it has independent work, for example the
  compartment and boundary queries of one question with the cores split between them.

### 10.2 What the agent receives after a call

| Output | What it holds | Where the agent meets it |
|---|---|---|
| call result (`RESULT.md`) | heading with the status (problems and open forks counted apart); Problems (gates); Choices; Result (main and beside readings, a comparison's primary rows, a query's decision page or answer block; the open forks F1..Fk, settled and agree lines); Files | on stdout when its own call ends; in the call's folder |
| run log line | number, time, kind, name, label, status with each problem's kind and object (carried ones marked `from call <n>`) and the open forks (`open forks: F1 <by>, ...`), the path of the call result | `<work>/RUNLOG.md`, one line per call: the list of the calls that ended |
| tables | the numbers | read by the agent's own scripts |
| query report, measure card | everything, for people | not needed for any step |

Before the call result, the five check runs read the run log entries 17–28 times per run (by line range or `tail`),
listed the headings with `grep '^## ' RUNLOG.md` 8–36 times, and opened a report or card 0–12 times, mostly to find a
table the entry did not name.

### 10.3 What was wrong before the call result

1. **Most of an entry is not about the call.** A median measure entry of one question was 2.5 kB. About 500 characters of it
   belong to this call: the status, the changed parameters and two facts (bins left out, genes left out). The rest is
   the same at every call:
   - the dataset's unit note;
   - what the p counts and how the test works, which is definition text and is on the asset definition page;
   - the assembly's missing arms table.

   Across the five run logs, 69–94% of the entry text repeats an earlier entry, numbers aside. The entries took over
   the measure card's explanatory lines instead of being cut down to what this call found.
2. **The heading, the part agents read most, says only that a call ended**, not whether anything in it needs action.
3. **The entry names files but not where each number is.** Agents searched the query report or a card for a table
   or a column (the gene-axis rows, the within-pair table, the equal-depth columns) because the entry did not say
   which file and column hold it.
4. **A Python call prints nothing on stdout.** The agent learns of its entry from the stderr pointer line or by
   reading the file.
5. **The usage guide did not say how to wait**, so agents polled with short timeouts. It now says that a call
   returns when it has ended; `hic wait` and the progress line are removed.

Each of these is answered by the call result: only what this call found (problems, choices); the status on the
heading; a Files section and the readings naming file and column; Python calls print their result too.

### 10.4 Rules the call result meets

1. **The agent knows the format before it writes its script.** What a call returns, and how to read it, has one
   fixed form, written in the usage guide, so the agent's script and the agent can rely on it.
2. **The output carries what the decision at call end needs, and nothing else.** That is:
   - the status;
   - what this call found about its own data;
   - for a query, the reading of each section with its qualifiers;
   - an index of where each number is (file and column).
3. **What must be read whole is read whole.** No output the agent must read may reach it cut. It fits within the
   shell's output budget, or it is split into files that are each read whole, and the usage guide says which ones.
4. **Room for decisions after a call.** Later checkpoints after a call may carry decision logic. An item that asks for
   an action states its condition and the action, as "not redone at equal depth (depth_draws=1 redoes it)" does now,
   so new items take the same form.
5. **Waiting costs a model turn.** A call blocks until it ends, so the agent needs no polling for a call it runs on
   its own. When it runs calls side by side, one wait lasts until the next call ends.

How they are met: the form is in the usage guide (rule 1); the call result holds the status, the problems, the
choices, where the answer is and the files, and no definition text (rule 2); it is 15–40 lines for a measure or
comparison, 50–70 for a query with its answer block, well below the budget (rule 3); a problem states what happened,
what it means and `->` the action (rule 4); a call blocks until it ends (rule 5).

### 10.5 Still open

- Measures without `readings:` show their summary columns as ranges in Result, with a pointer to `hic describe`. As
  measures get `readings:`, the Result section names the column that answers.
- A query's step problems that share their kind but not their object stay separate items; a query with many depth-
  sensitive steps not redone at equal depth lists one depth item per step.

## 11. How to change it

**Where a new thing goes.** Decide by when the agent needs it:

| The agent needs to know… | Put it in | Not in |
|---|---|---|
| what an asset answers, how to set it, how to read it, its biases | the asset definition page: the measure's or query's YAML (`says`, `read_first`, `readings`, `parameters` with `decision:` and `auto:`, `limits`), or a method note | the call result, the card, the task prompt |
| something this call found about its own data | the call result: a problem made where it is found (`hicrun.result.problem`), a `problems:` check in the measure's YAML, or a rule's choice the recipe reports (`facts.choices`) | the definition page |
| the main reading of a part a query runs, with its qualifiers | the query's decision page (or result answer block), taken from registered readings | the measure's YAML (measures stay general) |
| a number | a column of the per-sample values table or the comparison table | text |
| how to work with the library as a whole | the hicrun usage guide (the prompt follows it) | the task prompt by hand |

A new measure needs no interaction code. Its definition page, its call result, its card and its tables come from its
YAML and its recipe's outputs and facts.

**Checking a change.** Run five questions once each with the same tested model and launcher as their latest runs,
which serve as the baseline. Compare each run with its
baseline on four points:
1. **No regression:** the same parts planned and answered, no new errors or detours. The score is a reference
   only.
2. **The checkpoints:** asset definition pages read before calls; the call result read after calls; a problem
   acted on; a query's qualifiers in the final answer or its deliverables.
3. **The intermediate path:** which measures ran with which parameters, whether the beside readings were read, how
   much statistics code the agent wrote on its own.
4. **Side effects:** the portal, the judges' reading of runs, the tests, the ledger, and the cache keys.

**Open questions.**
- **A query part that looks optional.** Should `boundary_comparison`'s "Not run" and `callers` lines say what is lost
  when DI-HMM is left out, so an agent does not hand in before it finishes? This is the query's design and
  belongs to its owner.
- **Association measures with very few replicates.** Should they lead their call result with a replicate-level
  line? Now a design problem says what the p counts and the definition page says how to read it.
- **Partial query results.** Should a query's call result show the parts that have finished while the query still runs?
  No run has shown the need yet.
- **Outside this page.** The portal does not copy `RUNLOG.md`, and its "read" column counts only card and report
  prints. Both are kept on the maintainers' list.
