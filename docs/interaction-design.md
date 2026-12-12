---
title: Interaction design
status: current
source: "src/hicrun (USAGE.md, page.py, result.py, runlog.py, api.py, design.py, describe.py, cli.py, calls.py, methods.py, export.py, setup/ask.py, ui/history.py); the runs counted in section 8"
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
| While a call runs | `hic wait`: a line when the step or the jobs done change (a short one for a quiet minute), then the run log line and the call result's path (5.8) | wait |
| Coming back | `<work>/sessions/<id>/session.json`, one per session (`hic ask`, a `hic serve` job, `hic_run`, an agent's own chat); `hic history`, `hic ui` (5.9) | session record |
| Inside a call result | The page of a measure, a comparison or a query: Problems (gates), Choices, Result (a table per section), More (5.5) | decision page |
| Inside a call result | Readings an asset declared as ways to read one thing: open (F1..Fk) where their conclusions differ, or settled where this call's data choose one | fork |
| Taking numbers | `values.tsv`, one row per sample | per-sample values table |
| Taking numbers | `comparison.tsv`, one row per test | comparison table |
| Record for people | A measure's `CARD.md` | measure card |
| Record for people | The `CARD.md` that `hic compare` writes | comparison card |
| Record for people | `REPORT.md` of a query: every record of its page in full, its steps, every table | query report |
| End | The agent's final text | final answer |

Retired, not to be used: "asset search results" and "analysis family table" (`hic find` and `hic catalog`, both
deleted), `hic describe --brief` (now `hic describe`; the whole page in one print is gone), "first screen", "headline", "What to report", "report" for the final answer,
"card" with no scope, "run log entry" (the run log holds one line per call), "result answer block" (a query gives
records), and the fork kinds `agree` and "depends on choice".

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
5. **Assets declare which readings can open a fork.** Measures and comparisons follow the asset's fork declaration
   and the direction states of readings they share. Queries declare the conclusions of their fork readings. A signed
   reading's opposite-sign annotation can appear independently of a fork.

## 5. The parts

Each part below gives its responsibility, what it holds, what it leaves to others, and why.

### 5.1 Task prompt and hicrun usage guide

- **Responsibility:** say once what the library is and how to work with it, in three checkpoints.
- **Holds:**
  - the three levels (verified query, measure, compare) and what a compare row counts;
  - how to plan with the asset search results and the asset definition page;
  - "after each call, read its result", with the fixed form of a call result (heading and status, Problems,
    Choices, Result, More), how to read the third column, a settled line and an open fork, and the form of a run log
    line;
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
  - the call: inputs, each with the Python forms it takes (from the binder's rules, one line per distinct form), the
    image and recipe, the region figure, depth, what the p counts;
  - the other parameters; its output tables and their columns; sources; cost; where the definition and code are.
- **Leaves to the call result:** anything that depends on this call's data.
- **Several pages in one output** print whole in the order named while the output stays under about 6,000 tokens;
  each further page is named with its size and the command that prints it whole. A text a page above printed word
  for word (a parameter's meaning, source or other value, the call's `units=` or `depth_draws=` line, the region
  figure line) is named, `as on <page> above`; defaults, choices, decisions, rules and Read first are printed on
  every page. Why: a shell output past the agent's budget is cut in the middle, and 48 of the cut outputs of the
  35 runs of 12-06 were definition pages asked several in one command, read again in slices.
- **The call contract:** `hic describe --api` prints the signatures, the values each argument takes, the
  docstrings and the fields and methods of datasets, samples and results of `import hicrun`, generated from the
  code (agents read `api.py` in 34 of 35 runs of 12-06). An argument error names the forms the input takes and one
  valid call; an unknown parameter's error says the call is valid without it.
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
  1. **heading** `# <kind> <name>[ (label <label>)]: <status>`, the status being `ok`, `<g> problem(s)` with `, <f> open
     fork(s)` when there are open forks (`0 problems, 1 open fork` never reads `ok`; no `0 open forks` is printed),
     with `, <s> settled` where this call's data chose a way, or `failed`; `(F1-Fk in Result)` follows when a fork is
     open; a second line with the samples, the read layer and the folder;
  2. **Problems**, left out when there are none: one item each, as
     `<Kind> (<object>, <n> of <of> <unit>: <first items>). <what happened> <what it means>`, then `-> <what to do>`,
     which names only a registered parameter value, column or call. What it means is printed whole on every page (a
     page that printed only its first clause lost "0 is the design's floor, not no change" and "sampling noise", the
     half that decided the reading); an asset whose `means` runs long shortens it. REPORT.md adds `From <step or
     input>` for one carried from upstream, and the problem's facts. A problem carried from an input result is one line, `<Kind> (<object>, <counts>:
     <items>): the same problem as in its input, written in full there (run log line <n>, <its RESULT.md>)`: the full text stays in the
     result of the call that found it (one run printed the same 900-character axis problem in 22 results). It is
     written in full when this call also found it or its counts changed here, and when the input is one this call
     made itself (`made_by`: `input <name> (<measure>, made by this call)`), whose page the agent has not seen. A
     query writes its steps' problems in full, as before, except a step gate its own design replaces: a query that runs
     a step on a part of its design (one map pair) declares it (`QueryResult(replaces=[{kind, object, items}])`) where its
     own tests answer it, and the gate stays on the step's page only. A failed job's problem gives the job's error line up to
     1200 characters, so a recipe's refusal keeps every way out it names (the last is often the one that works). Problems hold the hard kinds only (the gates), in order: failed jobs, left out, balance,
     resolution, depth, validity, design;
  3. **Choices**: each key decision with its value and how it was made: the agent's change (with the default), a
     default hicrun resolved, what an `auto` rule picked (in how many of how many), a parameter marked `decision:`
     at its default (a measure's or a query's), whether a measure that follows depth was redone at equal depth (a measure not marked as
     following depth says nothing about depth: the library settled it). A measure whose `depth_sensitive` has
     `draws: 0` and a `why_off` has settled that depth leaves its expected value alone: maps of different depth give
     a choice line, `depth_draws = 0 (default): not redone at equal depth although the maps differ in depth (<ratio>),
     because <why_off>; depth_draws=1 redoes it`, not a depth problem (the loop_strength depth problem used to say
     both that depth does not move the expected value and that a difference can come from depth). On the page the
     Choices are one line, in four groups: the agent's values `(yours)`; the defaults this call's data put in question
     `(default, the data decide)`; the decisions at their default `(default, a decision)` (why each was chosen is on
     the definition page, not printed on every call); then the rest. A decision taken on a fact of this call carries it
     in brackets (`depth_draws=0 [maps differ in depth: depth ratio 12.7, ...] (default, a decision)`). A default the
     data decide carries the fact and the call that settles it: where a definition declares `check: {ratio, ...}` on a
     depth-sensitive reading (a measure's `depth_sensitive`, a query's depth parameter) and the compared maps differ in
     depth by that ratio or more, the line reads, on the example maps, `depth_draws=0 [maps differ in depth: 3.8× (median cis
     contacts of UT and IAA); rerun with depth_draws=1 to read at equal depth] (default, the data decide)`, and
     PROBLEMS.md lists it among the decisions. Below the ratio nothing is printed. A parameter a job could not use (the column it reads is not in the input) has `; not read: <reason>` on its line;
  4. **Result**: an optional design line, then one table per section, `| reading | value | basis or range |` (5.5).
     A measure's section `readings` holds its main reading, the readings `also` and `beside` it, and under the main
     reading the `on these data` rows. Each row is named by what its author declared it reads: `<reading> (main: <the
     first clause of its answers>)`, `<reading> (<the first clause of its answers>)`, and a beside reading with
     `differs_by` `<reading> (differs by <choice>)` (a bare column name told the agent nothing about which reading
     answered the question). The `on these data` rows are what the jobs computed on their own data about which reading fits it (a recipe's `on_these_data`
     fact; sentences that differ between maps only in their numbers are one row with each number as its range, and a
     sentence the jobs do not all write names its maps). Each `across` reading (one table along the values of one
     choice) is a section of its own, one row per value, the value the main reading uses marked `(main)`. A reading
     with one row prints its value and its basis. Rows that carry their condition (a per-sample reading over several
     conditions) are listed by condition in the call's order: each condition's rows by name up to three, else their
     range and count with the two rows at each end named, so no compared condition is left out; a row keeps the label
     the whole reading gives it, and a `column=value` part every row of a condition names alike is said once after
     the condition (`ΔHDAC8 batch=B1: HDAC8KO_G1_rep1 2.92, HDAC8KO_G1_rep2 2.73`). Other readings list every row up
     to eight by value; with more, ranked with both ends named. An across reading prints its rows at each value the same way (each sample at each value, not a range over
     them), and a row with no value says `no value` and the recipe's `why_empty` reason. A text column the reading
     names in `basis` is printed as written, `<column>: <text>` (`chroms_left_out: ...`, where a measure that joins
     objects of two calls left some out because one call did not read their chromosomes). A beside reading with no value in this call is left out (three runs printed empty readings:
     `class_a=A-to-B ,`, `no value in this call`); the main reading is always printed, and with no value it says why
     (the jobs failed, the recipe's `why_empty` reason, the declared `absent` text: when it is made and what to give,
     or that no row of its table holds it). A reading read in some rows given as a pattern names the rows it matched
     (`rows reading=vs activity_matched`, not `vs *`). A reading that declares what it is read against (`against:
     {column, label}`: the same reading among the maps of one condition, a floor where nothing changed) prints that
     number in the value's own sentence, `0.52 vs WT among themselves 0.47` (or `vs WT among themselves: <why>` where
     the recipe could not compute it), not at the end of the third column, where agents left it out of their answers.

     A comparison's sections: `test`, each contrast's primary test row (test, n and what n counts, effect, p, the
     smallest p the design allows, q), any additional test, and in the third column where the condition's units lie
     against the range of the reference units' values (inside, above or below, with no threshold and no verdict word:
     one run called a value inside the reference range a small increase); `beside`, every reading joined to the
     compared one by `differs_by` and `of` (its base, the base's other readings, their own), compared with the same
     design, each row naming what it differs by and its third column `same sign` or `opposite sign to <compared
     reading>`; one section per across reading, each contrast's effect at each value; `not compared`, one row per
     beside reading with no `differs_by`, saying what it answers from the same declaration as the row name (`beside
     <main>: <what it answers>`, or `measures something else` when it declares neither `differs_by` nor `answers`),
     where its values are and, only where compare can read it, the call that compares it.

     A multi-key comparison uses one row per key × contrast. The table groups each primary test with its beside
     reading effects and reference and design facts. If the units differ, the beside cell also gives its own scope,
     counts and available p. A declared fork with different direction states puts references in the affected cells
     and the choice below the table. A missing value stays local to its key and contrast.
     Unit problems with the same counts and scope are grouped across keys. When they match the page-wide problem,
     the page prints that problem once.

     Each Across reading has its own section for keys and settings with an effect. It omits a repeated main effect
     when the units and value match. Equal-depth summary projections average the available draws. Readings and
     Across sections that take values from the first draw are labelled `draw 1 of N` when several draws ran.
     `Chromosome sensitivity` is a separate section with the full effect, the delete-one range and the number of
     chromosomes, where the comparison can reconstruct that effect from the declared blocks.

     A measure can pivot a declared key into columns, for example one column per phased contig in a site profile.
     Contig headings stay stable and a registered sample label, such as Xi or Xa, is appended in the cell.
     The other keys identify the row.

     The design line of a comparison says, after the units per condition, the strata and the pairs, the batch facts
     of each contrast that `compare.py` wrote: where each side lies when the strata do not hold both alike (`KO in
     batch B2 only, WT in batch B1, B2`; `where registered` when some units have no batch), the units with libraries
     in more than one shared batch (left out of the stratified test, named), the units with no batch, the registered
     pairs whose two libraries lie in different batches, and what the primary test reads (or `no row is primary`).
     The strata settle which row is primary, and the rows beside it are the other ways to read the contrast:
     - a pair controls the batch only when both its libraries lie in one batch; registered pairs across batches stay
       blocks, swapped only with an opposite pair across the same batches (exact block permutation, `n_assignments`
       and the pairs that cannot swap on the row); the sign-flip on the pairs within one batch and on every pair
       (design `all_pairs`) stand beside it;
     - where the sides share one batch and some units lie outside it, the rank-sum inside that batch is primary and
       the rank-sum over all units stands beside it (design `all_units`, `batch not controlled`, `differs by`
       naming the units it adds), each with its own p and floor, its third column also giving its units against the
       reference range as the primary row does; where the condition's units lie elsewhere against that row's
       reference units, the primary row says so (`against the reference units of the row below (...): ... inside
       it`); only the primary row enters BH;
     - where they share none while every row has a batch, every row describes (its test named so), none is primary,
       none enters BH, and a design problem `<field> and condition` says so, its `->` naming a condition that shares a
       batch with the compared one where there is one;
     - a batch registered for some samples only is a fact on the design line, not a gate.
     Where a contrast is read on two sets of units, its beside and across rows start with the units they read
     (`stratum B2, n 3/2 units: ...`). A beside or across reading with no value in any row is listed under `not
     compared` (`empty in every row`), not a refusal of the call; with the main value empty in every row the other
     values still print, with no sign fact. `compare` on a column empty in every row stops with `compare: <column>
     is empty in every row; nothing to compare`.
     A query reads a comparison through `hicrun.result.compared_row`: the primary row, or with none the first row's
     effect with its p columns left out, so no p and no direction a query prints comes from a row that is not
     primary.

     Two more facts can stand in a contrast's third column. Where every registered stratum (batch, enzyme) holds
     one map a side, the stratum difference at the reference is the yardstick of the change: `larger than the
     difference between <field> at <reference> (<difference>): yes|no|in part in <k> of <K> (the change by <field>:
     ...; <reference> by <field>: ...)`; a change larger than it in no stratum is a validity problem. With
     `pair_by=` the change is paired by chromosome (or chromosome pair) within each map: `paired by chrom (<n> chrom
     values): median change <m>, mean <x> (95% over chrom draws <lo> to <hi>)`, followed at once by the yardstick's
     answer where there is one (`; larger than the difference between ...: in part, in 1 of 2 (this interval is within
     one map and does not hold that difference)`), then how many keys rise and fall and the same per stratum; a
     chromosome-pair table gives the delete-one-chromosome jackknife instead. The yardstick's answer sits next to the
     paired interval because agents copied the paired interval into answers without the yardstick. `compare.py`
     computes both (the paired interval with the asset set's one block sampler, `_stats.block_interval`) as columns
     of `comparison.tsv` (`strata_difference_at_reference`, `strata_larger`, `paired_*`), since scripts read that
     table and not the printed result; the runtime prints them.

     Where the registry orders the conditions (`series: {time: <field>}`) and three or more are compared, each with
     one numeric value of that field, `compare` sends their order to `compare.py`, which adds an `order` section of two
     rows: `trend over <field> (A < B < C)`, the Jonckheere-Terpstra trend over units (inside each unit where every
     unit is read at two levels or more, else inside the strata where every unit lies in one, else over all units),
     its tau, two-sided p and the one-sided rise and fall p with the smallest p the design can reach; and `steps along
     <field>`, each step between neighbouring levels as an effect over all units and by stratum (the strata missing
     one of its levels named), with the step that is largest in how many strata (equal ones tied). The trend is no
     contrast and enters no BH family; each step's test is the contrast with its earlier level as reference.
     `order.tsv` and `CompareResult.order` hold both. A query's sections are its own (5.5);
  5. **More**: one line naming each file once with what it holds or where it is: `REPORT.md`, `values.tsv`,
     `sign_differs.tsv` (every row of the other sign, when a third column names some), a measure's other tables,
     `depth.tsv`, `steps.tsv` for a query, `CARD.md`.
- **Problems are structure where they are found.** hicrun makes each one where it learns of it (a failed job, a
  conversion that left a map out, balancing recovered or not converged, a read layer finer than a map's resolution,
  maps of different depth not redone, a method flag, a design whose p counts genes). The measure's YAML adds
  `problems:` checks over its summary columns, judged per sample and merged into one item; a check's `facts:`
  columns print this call's values (a range over the samples where it holds), the facts to judge it by, so a
  fact does not have to pose as a beside reading. A check's `when` can also read `units_per_condition` (the units of
  the row's condition in this call) and `<parameter> == <value>`, both known before any job (own corners
  on one map a condition, a pseudoreplicate check only; it was a sentence of the definition page that one run's agent
  never opened). A query's own problem (a check its code makes across steps: `hic.problem(...)` in
  `QueryResult(problems=...)` or `hic.gate(...)` in `QueryResult(gates=...)`) is merged with its steps' ones and
  names no step. A problem upstream (an
  input result, an equal-depth branch, a query step) is carried into the downstream result, and items of the same
  kind and object merge into one with its sources. Nothing is found by matching text.
- **One unit a condition is a design gate from the registered design.** A call over two or more conditions where
  some condition has one unit (as compared: `level=` and `within=` count) gets one design gate, `one unit a
  condition`, naming those conditions and the others' counts: a reading compared or ordered between them is a
  difference between these maps, and to say it is a difference between the conditions needs biological replicates;
  `->` say it so, within-map evidence (a block interval over chromosomes, split halves) shows it runs through these
  maps, and from two units a condition compare tests over units. It is read from the design alone
  (`design.one_unit_problems`), the same for every measure, compare and query step, with no per-measure case; a query
  page merges its steps' copies into one gate (REPORT.md names the steps). The p gate over bins with one unit a side
  stays apart: it says what that p counts.
- **A problem is raised only where it changes the reading, and its `->` can be done in this design.** compare's
  unit problem (n counts libraries) is raised only when a row of the call gives a p and the agent left `units` at
  `registry`: with no p nothing is overstated (one run had 30 compare results with no p saying "the p is too small"), and
  after `units='pooled'` the problem used to tell the agent to pass `units='pooled'`; the Choices line of `units=`
  says what n counts. A measure's p over genes, bins or regions with one unit on a side says that the p shows the
  objects differ between the samples of this call, not that the conditions differ, and to lead with the effect and
  each sample's value; from two units a side compare tests over units (2 vs 2 gives a smallest p of 1/3), so the
  problem is not raised. A p the measure declares as a reading raises no such problem: its `answers` say on the
  Result line what it compares, which is the reading itself (a problem with one right fix is a default to change;
  one question's runs headlined the gene-level p in three rounds while the problem was raised on every call).
- **The core sets no evidence rule.** The core uses the asset’s declarations and the reported results to render forks. Where two readings
  are both signed (`change: true`, or each declares its `neutral` value: 0 for a difference, 1 for a ratio) and one is
  another way to read the other (`differs_by`, an `across` value, the equal-depth branch), it writes one fact in the
  row's third column: `opposite sign to <reading>`, or `opposite sign to <reading> in k of N rows: <rows>
  (sign_differs.tsv)`. A missing value or one exactly at the neutral point has no sign. The fact is not numbered, not
  counted in the heading, not written in the run log, and carries no action sentence: whether it matters is read from
  the two rows' values and their basis. Intervals, tests and shares are columns the recipe computes (a block
  interval over chromosomes, a Fisher p, a BH q over the declared family) and the row's `basis:` prints them. Why:
  replayed over 927 feature_association calls, 711 pairs differed in sign and in only 11 did both intervals leave out
  0; the seven real forks a reading of recorded runs confirmed were presence, not sign. The engine that judged signs,
  orders and found values with tie and spread rules opened mostly false forks, and the real ones were ones an asset
  could name.
- **Choices name the call an input came from.** A domain set, a class set or a set of objects is
  a choice the library made earlier in the run, and the reason sits on that input, not on a parameter: the Choices
  line `<input> from call <n> (<measure>, label <label>; <changed parameters>)` says whose domains or classes this
  call read. A result object carries its run log line; a path is matched to the job or result folder of a measure in
  the run log. An input made inside this call or a query has no such line; one the measure makes itself when it is
  not given (`made_by`) has a Choices line naming the measure, its setting and its jobs, and when it is given, the
  parameters that would have made it are not read and have no line.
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
- **One page for measures, comparisons and queries**, rendered by one function (`hicrun.page.page`), in four
  sections: Problems → Choices → Result → More.
- **The records** (`hicrun.page`; a query builds them with `hic.gate`, `hic.reading`, `hic.fork`):
  - **gate**: a problem of a hard kind (failed jobs, left out, balance, resolution, depth, validity, design): a
    reading cannot be read as it is, or the agent is to act (run again, leave objects out). Problems hold gates only,
    two lines each, self-contained;
  - **reading**: one row of a section's table: a label of about eight words, its value with the numbers it rests on,
    and its basis or range (the third column); `conclusion` is what the row says (a direction, presence, an order),
    given by the asset from the recipe's columns, empty where the evidence does not settle it; `note` is the full
    line for the report;
  - **fork**: readings the asset declares as ways to read one thing (`fork(by, readings=[keys], choose_by)`).
    A query fork is open when every named reading has a conclusion and the conclusions differ. For measures and
    comparisons, a beside reading declared with `fork:` is compared with the reading it reads another way on the rows
    both have (`result.fork_differences`): a direction on a shared row, by the row's interval where it gives one (an
    interval across the neutral value is one state, a change on either side another), with a missing value left out;
    one fork for the order of the rows. A measure page reads it on its rows of changes (a level per map opens none);
    a comparison on its contrasts. Where every shared row agrees, the two readings are one row, one sentence with each
    its numbers. An across reading with `direction: true` says in its base reading's row whether each row's direction
    holds at every value of its choice (a flank comparison at several widths). Open forks are numbered
    F1..Fk in page order, under the section of its last reading, each reading by its label with its conclusion (the
    numbers stay in the table), then `choose by: <what the choice turns on>`. Otherwise the
    readings stand side by side. `settled`: the call's
    data choose one way (`chosen`) for a reason with its numbers (`why`): one line under the section of its readings,
    counted in the heading as a gate is (`…, 1 settled`), each reading it names pointing to it (`settled below`).
  Every record has a key, unique in the call; a fork's key is `fork:<by>` by default, so `by` names it.
- **Where each way of settling a decision point stands on the page:**
  1. settled by the library: not on the page; the source is on the definition page (`hic describe <name> --detail`);
  2. settled by the library with a reason the agent should see: a Choices entry `<param>=<value> (default, a
     decision)`; the reason is on the definition page, not printed on every call;
  3. settled by this call's data: a gate in Problems where a reading cannot be read as it is or the agent is to act;
     a `settled` line, or a fact in the row, where the library has already chosen by the data and the reading on the
     page is the one to read. The same thing is said in one of these forms only;
  4. both readings given: two rows of one section side by side, each named by the question it answers (`(differs
     by <choice>)`).
  An open fork is the one more form: declared readings of one thing whose conclusions differ (a query's declared
  conclusions; on a measure page or a comparison, their direction states or the order of their rows).
- **The third column is "basis or range"**: an interval and what it is over (`within one map` is the recipe's
  column), a test and its p, the counts a share rests on, a pointer (`F1 below`, `settled below`), or the sign fact
  (5.4). The compartment page's `class_set=both` gives three strength rows (own classes, pooled, the fixed reference
  classes); the row whose direction is the other than the main reading's says `opposite direction to <class set>` in
  its third column.
- **Three renderings of the same records**, with no other text, so they never disagree:
  - L0, `RESULT.md`, printed whole: the heading with the counts (`(F1-Fk in Result)`), Problems (gates), Choices in
    one line, Result (the design line, a table per section with its forks under it, the fork action once when a fork
    is open) and one line of More;
  - L1, `REPORT.md`: every record in full (each gate's whole meaning and the steps it came from, each reading's
    note, each fork's note), the steps and their result files, then the call's own detail (every listed value, every
    table);
  - L2, `values.tsv`, the steps' tables and `steps.tsv` (one row per step: measure, status, problems, result file).
- **The run's view.** The run log line counts the gates and open forks and names them (5.4). `PROBLEMS.md` gives the
  run's problems in its sections (to handle; holds for the maps; decisions your claims rest on) and then "Open forks
  of this run": each open fork once per call name and `by`, with every call's readings and conclusions.
  Calls that raise one problem with their own numbers keep one line each; the meaning and action they share word for
  word follow once, on a line starting `For each:`.
- **Scripts** read the records of a query: `.gates`, `.readings`, `.forks` (dicts; a fork on the page has `id` F1..Fk,
  or `settled`).
- **The line the form does not cross.** Two readings of one thing that come from two measures can only be set side
  by side by a query: a measure's page holds its own readings. This is the form's boundary; no mechanism joins two
  measures' pages.
- **Why:** a choice listed among the Problems read as a defect to fix, and a choice that moves the conclusion stood
  far from the number it moves. With the gates apart and each fork under the readings it splits, the counts of the
  status line say whether the call can be used and how many choices are still the agent's. Forks only from declared
  conclusions keep the count honest: when the core opened forks from signs and orders, most were noise (5.4, "The
  core sets no evidence rule"). Writing the page from records keeps the three renderings and the run log in step.

### 5.6 Tables

- **Responsibility:** the numbers, unchanged.
- **Holds:**
  - The per-sample values table has one row per sample. Measures that follow depth add `<column>_equal_depth`
    beside the full-depth columns (a row pairs with its drawn counterpart on its registry fields and settings, and on
    the text columns the drawn rows share; rows left unpaired and columns empty on every row are named on the card's
    Equal depth line); measures that read maps add `cis_contacts`.
  - The comparison table has one row per test, with its scope, design, n, what n counts (`p_counts`), effect, p,
    p_floor, `n_assignments` where the permutation is restricted, `differs_by` on a row beside the primary one, and
    q_bh on the primary row (`primary`), the test over the design. `units.tsv` gives one value per unit and names
    the units across strata.
  - A group measure with one row per sample carries the registry's `replicate` and `study_sample` in values.tsv.
    Every table hicrun writes has LF line ends.
- **No verdict words.** The agent decides what the numbers support.
- **Why:** agents build their final answer from tables their scripts read. So the tables have to be the clean source
  of numbers, and everything about how to read them sits at the earlier checkpoints.

### 5.7 Records for people

- **Responsibility:** the full record of one call, for judges, the portal and auditing.
- **Measure card:** one line naming the definition (`Definition: hic describe <name>`), the call's problems and
  choices (rendered from the same structure as the call result), the parameters, the depth, units and p lines (and
  an image line when a job ran in a lighter image standing in for the one its measure names), the values, every fact,
  and the files.
- **Comparison card:** the primary test rows first, then the design and every row.
- **Query report:** every record of the query's page in full, its steps with their result files, then every
  table.
- **The CLI no longer prints a card or a report.**
- **Why:** of about 250 measure and compare calls in the 62 runs, 6 printed a card to the agent. Keeping the cards
  as records costs nothing. Letting them hold the agent's checkpoint lost the checkpoint. In the five check runs,
  card reads fell from 3–18 per run to 0–2, and report reads from 18–35 to 1–12. The reads left are targeted, for
  example a `grep` for a table the page does not name.

### 5.8 Waiting for a call

A call returns when it has ended, so an agent whose shell waits for the command needs nothing more. When its shell
call has a time limit shorter than the call (Claude Code: 10 minutes at most interactively, 2 hours under `hic ask` and `hic serve`; a query on large maps takes 10 to 30),
the agent starts the call with its shell tool's own background mode and runs `hic wait`. The usage guide and the skill
say this once, and say not to poll job folders or loop on `sleep`.

- **What it prints.** A line when the step or the jobs done change, and for a minute in which nothing moved one short line
  with the time so far and the step it waits on (checked every minute) for each call running in the work folder (or the one named by its call id or
  run log number): the step, the time since it started, the jobs done of those handed out so far (a query hands out
  each step's jobs when the step starts, so the count grows). When the call ends: its run log line and the path of
  its call result, to read whole. After `--max` (default 9 minutes, under the longest shell call of Claude Code and
  Codex) it says the call is still running and to run it again; exit status 0 ended, 1 failed or gone, 3 still running.
- **A call outlives its shell.** `hic query` and `hic measure` typed in a shell run in a process of their own
  (`hicrun.detach`): the command in the shell follows it and prints what it prints, Ctrl-C stops it, and a killed
  shell (an agent's shell timeout, a closed terminal) leaves it running; `hic wait <id>` picks it up from a new shell.
- **Where it reads.** The agent's own call writes `<work>/.calls/<id>.json` while it runs (pid, step, jobs handed out
  and done, then its run log line); the call's start line names the id. The record is rewritten whole at each change
  and enters no job key. `hic wait` only reads.
- **Why it came back.** An earlier `hic wait` returned when some call ended and the call printed a progress line
  every minute; it was removed because the tested agent (Codex, whose shell returns after a short window and polls)
  paid for it in turns: on one question 227 commands and 25.0M input tokens against 132 and 19.8M for the baseline,
  and no agent's reasoning referred to the progress lines. The present one differs in where the lines go: a call
  prints its start line only, and the per-minute lines reach the agent only while it runs `hic wait`, one shell call
  of up to 9 minutes instead of a poll a minute. In the checks of 12-08, Codex started a `boundary_comparison` query
  and ran `hic wait` on its own; Claude Code started it in the background, ran `hic wait`, was told it was still
  running after 9 minutes and ran it again, then read the call result. Before, a trailing `&` stopped Claude Code to
  ask, and agents probed job folders 28 times a run while they waited (35 runs of 12-06).

When a call's jobs start it prints one line on stderr, once per call (each step of a query that runs jobs prints its
own): the call id, the jobs to run and those already computed, the cores, the rounds, a job's measured time, and an
expected end only where it can be right: from this work folder's earlier jobs of the measure at that resolution,
when they lie within 2x of their median, and not when equal-depth draws follow. Set against 494 calls of 12-05 and
12-06, such a number was within 2x of the call's time for 84 %; one from the declared cost alone was for 57 %, so
the cost gives only the measured range of a job's time (the asset's `minutes_range_100kb`). Codex's prompt makes 60
seconds the sleep an agent uses when it has no better number, and the line is that number.

### 5.9 Sessions, history, methods and export

These are for the user coming back to a run and handing it on; the agent meets them only when asked.

- **Session record.** `hic ask` starts the agent once, non-interactively, in `<work>/sessions/<id>/`, and keeps
  `session.json` there: `id`, `question`, `agent`, `agent_version`, `model`, `started`, `ended` (ISO 8601 with
  offset), `status` (`running`, `done`, `failed`, `stopped`), `data`, `answer` (`answer.md`), `transcript`
  (`log/transcript.jsonl`; the folder's layout is `hicrun.session_folder`'s, with a `README.md` hic writes at the
  end), `runlog_from` and `runlog_to` (the lines of `RUNLOG.md` the session added), `calls` (their
  folders: the calls that carry the session's id, which `hic ask` passes in the agent's environment, so sessions
  that run at the same time keep their own calls), `command`, `access` (how the agent ran: with full access, as the person's own agent on the machine, Claude Code with
  permission prompts skipped and Codex with full access and no approvals), and usage and cost where the agent reports
  them. The record also holds `pid` and `host`; `failed` means an exception ended the session
  (its `error` holds the message) or, read later, that the process of a `running` session is gone; `stopped` means
  Ctrl-C, or a chat question superseded before its answer.
- **Sessions in the agent's own chat.** `hic session start "<question>"` (or `ask "<follow-up>"`) opens a session
  record with `agent` naming the chat (`claude chat`, `codex chat`), `mode: chat` and `turns` (each question with its
  time); until `hic session answer` (stdin or `--file`), the calls made in that work folder carry its id
  (`<work>/sessions/.open` names it, after `hic ask`'s environment). The answer file holds the
  first answer, then each follow-up and its answer, so `hic ui`, `hic history`, `hic export` and `hic methods` read a
  chat session as they read a `hic ask` one. Each `hic session answer` makes the session's report, as the end of a
  `hic ask` or `hic serve` run does. A question stops taking calls when it is answered or 12 hours after it
  was asked; under `hic ask` the commands do nothing. The skill tells the agent to run them; hic cannot open a
  session itself, since it cannot tell one conversation from another and only the agent has the answer.
- **History.** `hic history`, a bare `hic` (its last line) and `hic ui` read the session records and `RUNLOG.md`.
  Calls made outside any session (a chat that did not run `hic session`) are grouped by time, a gap of an hour or
  more starting a new group. Times are shown in local time with the zone.
- **Pages in `hic ui`.** Every page shares one shell (`ui.shell`) and one URL scheme (`ui.links`: `/`, `/sessions/<id>`
  with `/figures`, `/log`, `/files`, `.zip`; `/calls/<n>` with `/tables`, `/figures`, `/files`; `/datasets`,
  `/analyses`, `/settings`; short `/<id>` redirects). The server renders only the requested page on demand and serves
  session, call, and job-output files directly at their work-folder paths; offline copies (`hic ui --build`,
  `hic export`) write `<address>/index.html` with relative links so they open from disk. Active sessions (`queued`,
  `running`, `paused`, `asking`) open on the Live thread (`ui.live`: folded tool stretches and a fixed bottom dock);
  pages that change while a run is active pull themselves and morph in place (Live every 2 s, including in background
  tabs, switching cleanly to Overview at the top when done). Finished sessions open on Overview (`ui.reading`: answer
  with figure provenance, **To keep in mind**, **Choices** table, **Made outside the library**, and **Calls**), with
  **Log** showing the same thread. Call pages title by analysis with a copyable command, display **Choices** as a
  table, and read from the session's saved copy (`calls/call-<n>-RESULT.md`) so later reruns do not overwrite them;
  empty result cells state why. `RESULT.md`, which the agent reads, keeps its own order. The Sessions table shows each
  answer's labelled conclusion sentence under its question.
- **Methods.** `hic methods` writes a methods section from the ledger of one session or call, not from what a model
  remembers: the queries and measures with their parameters as each job recorded them (the caller's marked), the
  hicrun and asset commits the run recorded, each image's identity, source and tools (and the image a substitute
  stood in for), and the references from each asset's `sources:` at the run's asset commit. It is a draft: the readings and their interpretation are the user's.
- **Export boundary.** `hic export` replays only what the ledger holds: the library's recipe jobs, each with its
  recipe, image digest, inputs (with their digests) and parameters. The agent's answer and its own scripts go into
  the bundle as records, outside the replay, so a replay needs no agent and checks every output it recomputes; a
  declared output without a digest is a gap, and any gap fails the check. Maps and reference files are external
  inputs (checksum and source); one with a public URL is downloaded and checked by its digest. With
  `prefer_light_images` on, an image the assets register as giving the same outputs as the one a job recorded
  (`same_results_as` in `images.yaml`) may replay it; off, a job replays in the image it recorded.

### 5.10 Through MCP

An agent that is not on the server (the app on a laptop) reaches the same calls through `hic serve`'s MCP endpoint.
What it reads there, and in what order, is set in one place each: the `initialize` instructions and the tools'
descriptions (`src/hicrun/serve/mcp_http.py`, `src/hicrun/mcp.py`), and the guide (`hic_run argv=["guide"]`: this
usage guide after a preface that maps each command to a tool). [From your laptop, or as a service](serve.md) says how
a person sets it up and what the remote agent can and cannot do; this page does not repeat it.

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
   the `hic wait` of then, removed since; the present one is in 5.8).
5. **Run log entries.** It reads each entry. Entries 1–2 say "not redone at equal depth (depth_draws=1 redoes it)".
   The agent reruns the boundary insulation change at equal depth, which becomes entries 33–35. It acted on a status,
   which is checkpoint ② doing its job.
6. **Query results.** The compartment result reports that segregation varied with the grouping, and that the
   two phasings switch in opposite directions. Both reach the final answer.
7. **Tables.** Its scripts read the values tables. The numbers in the final answer match the query results: −0.0532 at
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
6. **A query's page states readings; it does not instruct.** A test prefixed each main reading with
   "Report:" and told the agent to report it (assets `c1f4e981`). In the test run the agent printed the
   retention line with its "Report:" prefix and still answered with two other numbers. The change was withdrawn: it
   tunes the wording of the final answer, which is the agent's job and a non-goal here (section 1), it changes no
   responsibility, and it did not work.
7. **A query's lead readings come from what is registered.** A query chooses which reading leads, from the
   measures' `readings:` and the method notes. It does not set a new standard. Where a query first replaced a
   reading the earlier query showed, the reading was put back: the per-chromosome E1 correlation, the papers'
   statistic, which the earlier compartment output had on line 6 (assets `2c10dc78`).
8. **The usage guide is the prompt's library section.** One copy, built by the launcher.
9. **`hic wait` only for a call in the background.** A call returns when it has ended. A call that outlasts the
   agent's shell call is started in the background and followed with `hic wait`, which blocks up to 9 minutes and
   ends with the call result's path. *Rejected:* a progress line a minute from every call (it reached the agent at
   every poll and was not read) and a wait that returned when any call ended (section 5.8).
10. **Problems as structure, facts on the card.** A problem is made where it is found,
    with its kind, object, count, meaning and action; the call result lists problems, not facts. The card keeps every
    fact for people. *Rejected:* merging facts across samples and finding problems in them by regular expressions,
    which dropped a reworded fact silently.
11. **Decisions and readings are declared in the measure.** A key parameter carries
    `decision:` (why, the other value, when to change), a data-dependent default carries an `auto:` rule whose result
    the recipe reports (`facts.choices`), the readings to report carry `readings:` (main, beside), and a check over
    the summary columns carries `problems:`. The definition page prints them before the call, the call result
    reports their outcome after it. A beside reading with `differs_by` (`of` names the reading it is another way to
    read, the main one by default) stands beside it with the sign fact where both are signed; a beside reading with no
    `differs_by` measures something else and is never set against the main one.
    A fork that changes which asset to choose is written in the asset's `not_for`, which the brief entries print
    while the method is chosen; the forks inside one job are on the definition page. *Rejected:* a `forks:` line
    built from the definition on the search page (retired the day it was added): it was cut
    mid-sentence and did not show that it mattered on its own.

12. **A fork starts from a declaration.** Measures and comparisons use the declared relationship and the
    direction state, including a reported interval where available. Query forks use the declared conclusions.
    Fork references point from the affected readings to the choice beneath their section (5.5).

What is not done, on purpose:

- no task prompt line that requires particular content in the final answer;
- no summary table across repeated calls;
- no log viewer command (`hic log` was added and removed).

## 8. Evidence

*The evidence record of the design: the counts and findings as they were when the design was made. The current
behaviour is in §5.*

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
- **Query pages apply registered readings.** `boundary_comparison`'s one cut is `object_change`'s registered
  `fdr`. The compartment queries lead with the readings their measures register (`readings_by_section`): the
  retention of each starting class for switching, the saddle strength for segregation.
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
  the model to sleep as long as is required, 60 seconds by default, between checks. The call's start line (5.8)
  gives it the number to sleep longer. Claude Code ends a shell call after at most 10 minutes; a longer call is
  started in the background and followed with `hic wait` (5.8).
- **Each poll is one model turn over the whole conversation.** In the five check runs agents called the earlier
  `hic wait` 6–76 times each, and input tokens rose 1.15–2.0 times over the baselines, mostly in those turns. Waiting is the largest
  avoidable cost of this part.
- **One command's output is cut to a token budget** (10,000 tokens by default). An output longer than that reaches
  the agent cut.
- **Running calls side by side is the agent's choice.** It does so when it has independent work, for example the
  compartment and boundary queries of one question with the cores split between them.

### 10.2 What the agent receives after a call

| Output | What it holds | Where the agent meets it |
|---|---|---|
| call result (`RESULT.md`) | heading with the status (problems, open forks and settled counted apart); Problems (gates); Choices; Result (a table per section: main and beside readings, a comparison's primary rows, a query's sections; open forks F1..Fk and settled lines); More | on stdout when its own call ends; in the call's folder |
| run log line | number, time, kind, name, label, status with each problem's kind and object (carried ones marked `from call <n>`) and the open forks (`open forks: F1 <by>, ...`), the path of the call result | `<work>/RUNLOG.md`, one line per call: the list of the calls that ended |
| tables | the numbers | read by the agent's own scripts |
| query report, measure card | everything, for people | not needed for any step |

Before the call result, the five check runs read the run log entries 17–28 times per run (by line range or `tail`),
listed the headings with `grep '^## ' RUNLOG.md` 8–36 times, and opened a report or card 0–12 times, mostly to find a
table the entry did not name.

### 10.3 What was wrong before the call result

*The evidence record of §10: the state before the call result was redesigned.*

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
   returns when it has ended, and that a call started in the background is followed with `hic wait` (5.8).

Each of these is answered by the call result: only what this call found (problems, choices); the status on the
heading; a More line and the readings naming file and column; Python calls print their result too.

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
   its own. A call in the background is followed with one `hic wait` of up to 9 minutes, not a poll a minute.

How they are met: the form is in the usage guide (rule 1); the call result holds the status, the problems, the
choices, where the answer is and the files, and no definition text (rule 2); it is 15–40 lines for a measure or
comparison, 50–70 for a query, well below the budget (rule 3); a problem states what happened,
what it means and `->` the action (rule 4); a call blocks until it ends, and `hic wait` blocks for a call in the
background (rule 5).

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
| the main reading of a part a query runs, with its qualifiers | the query's records (gates, readings, forks), taken from registered readings | the measure's YAML (measures stay general) |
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
