---
title: Interaction design
status: current
source: "settled with the user 2026-11-28; 62 light Sol runs with a transcript (coverage waves); the five check runs of 2026-11-28 (Q06 r7, Q12 r9, Q18 r6, Q01 r9, Q17 r6) and their judging; post-release/interaction-design/REPORT.md in the lab"
---

# Interaction design

This page describes what hicrun shows the agent while it works on a task: which output it sees at each step, what
it decides there, and why the outputs are cut the way they are. How a measure is designed (one meaning per name,
sourced parameters, robust readings, method notes) is in the asset set's `sets/light/MEASURE-DESIGN.md`. How a run is
scored is in [evaluation/scoring.md](evaluation/scoring.md). The portal is for people and is not covered here.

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
| Planning | Output of `hic find "<words>"` | asset search results |
| Planning | `hic catalog [family]`, and the families at the end of the asset search results | analysis family table |
| Before a call | `hic describe <name>`, for a query, a measure or a method note | asset definition page |
| After a call | `<work>/RUNLOG.md`, one entry per call the agent made | run log |
| After a call | One call's part of the run log | run log entry |
| Inside a query's entry | The query's readings per sub-question, headed "For your answer" | result answer block |
| Taking numbers | `values.tsv`, one row per sample | per-sample values table |
| Taking numbers | `comparison.tsv`, one row per test | comparison table |
| Record for people | A measure's `CARD.md` | measure card |
| Record for people | The `CARD.md` that `hic compare` writes | comparison card |
| Record for people | A query's `REPORT.md`: its result answer block, then every table | query report |
| End | The agent's final text | final answer |

Retired, not to be used: "first screen", "headline", "What to report", "report" for the final answer, and
"card" with no scope.

## 4. Solution overview

The task has three checkpoints, and the agent passes them on every path. Each checkpoint has one output.

```text
 task prompt + hicrun usage guide            (once: what the library is, the three checkpoints)
        │
        ▼
 ① before a call   hic find ──► analysis family table ──► hic describe <name>
                   asset search results                  asset definition page
        │            decides: which sub-questions, which asset for each, which parameters, how to read it
        ▼
    call (hic measure / compare / query, or the same in Python; often in the background)
        │
        ▼
 ② call ends       one line on stderr ──► RUNLOG.md, entry N          (hic wait returns here too)
                                         run log entry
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
   definition page. Everything about one call is in its run log entry. The numbers are in the tables. A text that
   fits one of these is written there and nowhere else.
2. **Each output leads with what its checkpoint decides.** For an entry, that is the status line first, then the
   findings, then the facts.
3. **The agent sees each text in one place.** An entry's text exists only in `RUNLOG.md`. The call, and `hic wait`,
   print a single line that names the entry and its lines.
4. **Records for people carry no job for the agent.** They are full and they are kept, but no step of the task
   depends on opening them.
5. **Queries may decide; measures lay out the choices.** A query's result answer block names the main reading for
   each sub-question. It takes that reading, its qualifiers and its thresholds from what the measures and method
   notes already register.

## 5. The parts

Each part below gives its responsibility, what it holds, what it leaves to others, and why.

### 5.1 Task prompt and hicrun usage guide

- **Responsibility:** say once what the library is and how to work with it, in three checkpoints.
- **Holds:**
  - the three levels (verified query, measure, compare) and what a compare row counts;
  - how to plan with the asset search results and the asset definition page;
  - "after each call, read its new entries in the run log", with the form of the pointer line and of an entry
    heading;
  - where the numbers are;
  - the commands, the Python calls, and how depth is handled.
- **One copy.** The launcher builds the task prompt's library section from `USAGE.md`
  (`lab/evaluation/launchers/light-launch.py`). The task prompt adds only the task, the data and the working
  conditions.
- **Why:** the hand-made copy in the task prompt had drifted. It lacked `hic wait`, the depth section, what a p
  counts and `units=`. It described an old layout of the asset search results. And 47 of 62 runs found and read the
  usage guide anyway, so those agents saw two versions. Building the section from the file ends the drift.
- **The statistics request.** The guide says once that a compare row is the test over the design. This answers the
  prompt's "use proper statistics" for every compared value, so the agent does not compute its own test beside the
  row, as Q12 r8 did.

### 5.2 Asset search results and analysis family table

- **Responsibility:** turn the words of the question into a plan: the sub-questions, and the asset that answers
  each.
- **Holds:**
  - the top eight queries and measures, each with what it answers and what it does not;
  - then the family most of those results belong to, in full: its sub-questions, and the assets under each
    sub-question;
  - any other family on the page, by names only;
  - `hic catalog <family>` prints one family in full.
- **Leaves to the asset definition page:** parameters, sources, readings and limits.
- **Why:** a question usually asks several parts of one kind of analysis. The family table lists the parts the
  question's words did not name. The rule "one asset per asked sub-question" keeps agents from answering three parts
  with one measure. The top eight is a cut of the ranked rows only: the family table still lists every asset of the
  family, so no part of the analysis is hidden.

### 5.3 Asset definition page

- **Responsibility:** everything that can be known before the numbers exist.
- **Holds:**
  - what the asset answers and does not;
  - each parameter with its default, its level and its source;
  - the read-first cautions;
  - the robust reading;
  - the method notes it applies, one line each with the reading the note leads with;
  - known biases and limits;
  - its outputs.
- **Leaves to the run log entry:** anything that depends on this call's data.
- **Why:** this is the most-read output: more than a thousand calls in 62 runs, most printed whole. It is where the
  agent decides how to read a result, so a definition's meaning lives here alone. The measure card used to repeat
  it, and the repeat was 39% of every card's text: 27% at the top and 12% of limits at the end.

### 5.4 Run log and run log entry

- **Responsibility:** for each call the agent made, what this call found that decides whether its result can be
  used and how its numbers are read.
- **Where:** `<work>/RUNLOG.md`, one entry appended when the call ends, under a file lock.
  - The heading is `## <n>. <kind> <name>[ (label <label>)], <HH:MM:SS> UTC`.
  - The call prints one line to stderr:
    `run log: /workspace/hic/RUNLOG.md, entry 12 (boundary_comparison), lines 405-453`.
  - The line gives the entry's line range, because agents running calls from their own scripts went to the file
    with `tail` and `sed`.
- **Which calls write one:** the agent's own measure, compare and query calls, from the command line or from Python.
  - A call inside another call writes none: a measure inside a query (its ledger caller is the query), an
    equal-depth branch, a converted input, a reading run beside the main one. The outer call's entry covers them.
  - A call that raises still ends with an entry (`Status: FAILED, nothing was written for this call: …`), so a
    background call never ends silently.
  - `hic samples --depth` writes none, since it is part of a listing.
- **A measure's entry**, in decision order:
  1. folder;
  2. **status**, one line when nothing is wrong, for example
     `Status: no failed jobs; maps balanced; depth ratio 3.23 (…), not redone at equal depth (depth_draws=1 redoes it).`
     Otherwise one line per problem: failed jobs with their first error line, balancing recovered or not converged,
     a read layer finer than a map's resolution, maps left out;
  3. changed parameters with their defaults, and resolved defaults (a layer, a normalisation);
  4. **findings of this call**: method-note flags, the registered reading run beside it, what its p counts, what n
     counts;
  5. facts, merged across samples. A fact whose text is the same for every sample, once its numbers and sample
     names are set aside, prints once with the number of samples and the range of the numbers. Facts held by fewer
     samples come first, and at most 20 are shown;
  6. where its per-sample values table and its measure card are.
- **A comparison's entry:** the design (units per condition, strata, pairs), what n counts, the primary test row of
  each contrast (test, n, effect, p, the smallest p the design allows, q), and where the comparison table is.
- **A query's entry:** status over its steps, with a problem several steps share printed once and naming them; then
  the query's result answer block (5.5); then where its tables and query report are.
- **Why one log for all three kinds:** a call's status matters the same way whatever the kind. Before this design,
  measures had no checkpoint after the call. Measure cards were opened for about a quarter of the measures run, and
  the one problem that mattered could sit 15th among identical per-sample lines. Query output never reached the
  agent, because queries ran in the background. One file the agent reads after each call, written the same way for
  all three kinds, gives every call the same checkpoint.
- **Why one place:** printing the entry and also writing it would give two copies. The printed copy is lost when the
  call runs in a script or in the background, which is the usual case. The file is always there, and the pointer
  line tells the agent where to look.
- **Why the entry stays outside the job keys:** the entry is written after the call's jobs and its ledger record.
  What it needs is kept on the result (`result.log`), never in the parameters, so no cache key or folder name
  changes.

### 5.5 Result answer block

- **Responsibility:** for a query, the reading of each sub-question it ran, with what qualifies it, so that the
  qualifiers sit beside the numbers they qualify.
- **Holds:**
  - one part per sub-question, named as in the analysis family table. Each part has the main reading with its
    numbers, the qualifiers that change what may be said (as the sentence to carry, beside the number), and the
    robust readings that agree, each as one clause with its number;
  - one design line: units per condition, the test, the smallest p, and what a p counts when it is not units;
  - one "Not run" line: the parts skipped and the switch that adds them.
- **Where its content comes from:** the measures' `robust:` fields, the method notes and the query's existing
  disagreement checks. Those checks look at sign or order only and add no thresholds of their own. Where a count is
  cut, the cut is the measure's registered parameter (for example `fdr: 0.05` of `object_change`, sourced to the
  diffHic guide).
- **It states readings; it does not give instructions.** Telling the agent what to write was tried and withdrawn
  (decision 6 in section 7).
- **Written by** the query code (`boundary_comparison`, `compartment_comparison` and `subcompartment_profile` so
  far). It appears in the query's run log entry and again at the top of its query report.
- **Why:** in Q06 r6 the agent read the caveat "the ranking depends on the caller" about ten lines below the counts
  it qualifies, and dropped it from the answer. In Q12 r8 the compartment part named no reading, so the agent chose
  its own framing. With the qualifier on the line of its number, Q06 r7 carried the DI-HMM ranking reversal and the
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
- **Measure card:** one line naming the definition (`Definition: hic describe <name>`), the method-note findings,
  the parameters, the depth, units and p lines, failed jobs, the values, every fact, and the files.
- **Comparison card:** the primary test rows first, then the design and every row.
- **Query report:** the same result answer block as the query's entry, then every table.
- **The CLI no longer prints a card or a report.**
- **Why:** of about 250 measure and compare calls in the 62 runs, 6 printed a card to the agent. Keeping the cards
  as records costs nothing. Letting them hold the agent's checkpoint lost the checkpoint. In the five check runs,
  card reads fell from 3–18 per run to 0–2, and report reads from 18–35 to 1–12. The reads left are targeted, for
  example a `grep` for a table that is not in the answer block.

### 5.8 `hic wait`

- **Responsibility:** tell an agent that started a call in the background when that call has ended.
- **Behaviour:**
  - It returns when a call ends (a new run log entry) or a job fails, and prints the entry's pointer line.
  - If no job has run for 60 s and no call has ended, it also returns, because the call is then computing on the
    host or has stopped.
  - It returns after at most 540 s with exit 0 and "still running". A wait that ran out is not a failed command.
- **Why:** it used to return whenever any job started or finished. Inside a query that happens all the time, so
  agents polled 22–83 times per run. The return now matches the checkpoint: a call ended. Replaying the five runs'
  calls needs 8, 4, 10 and 11 waits.

## 6. A task, step by step

Take Q12 r9, which asks for boundary and compartment changes between two conditions.

1. **Task prompt.** Its library section is the usage guide, so the agent learns the three checkpoints before its
   first command.
2. **Asset search results.** `hic find` ranks `boundary_comparison` and `compartment_comparison`, and prints the
   compartment family table. The agent lists the parts the question asks.
3. **Asset definition pages.** It describes the 9 assets it then calls, every one before its first call. In the
   baseline it described 7 of 9.
4. **Calls.** It starts both queries in the background and runs `hic wait`. Each wait returns with the pointer line
   of the call that ended.
5. **Run log entries.** It reads each entry. Entries 1–2 say "not redone at equal depth (depth_draws=1 redoes it)".
   The agent reruns the boundary insulation change at equal depth, which becomes entries 33–35. It acted on a status,
   which is checkpoint ② doing its job.
6. **Result answer blocks.** The compartment block reports that segregation varied with the grouping, and that the
   two phasings switch in opposite directions. Both reach the final answer.
7. **Tables.** Its scripts read the values tables. The numbers in the final answer match the blocks: −0.0532 at
   equal depth, 152/165 one-condition calls, 79.5% non-differential, −3 count with p 0.812.

## 7. Decisions

Each decision gives what was decided, why, and what was rejected.

1. **Three checkpoints, one output each** (user, 2026-11-28). The steps an agent always passes are fixed: plan, a
   call ends, take numbers. Tying each output to one of them gives each output one job. *Rejected:* an "after the
   run" report, a summary on `hic wait` only, a separate output per kind.
2. **One run log for measures, comparisons and queries** (user, 2026-11-28). A query report and a measure card
   could not be merged into one form; a log entry per call can. *Rejected:* keeping query reports as the agent's
   output beside measure entries.
3. **The entry's text lives only in the file** (user, 2026-11-28). The call prints a pointer line, never the entry.
   *Rejected:* printing the entry at the end of the call and in `hic wait`, which makes two copies, and the printed
   one is lost in background runs.
4. **Definitions only on the asset definition page.** The measure card names `hic describe <name>` and does not
   quote it. *Rejected:* repeating the cautions on every card, which made them 39% of each card's text, often
   skipped.
5. **Nested calls write no entry.** A context variable marks the agent's outermost call, together with the ledger's
   `caller`. One entry per decision the agent can take; the query's entry covers its steps.
6. **The result answer block states readings; it does not instruct.** A test prefixed each main reading with
   "Report:" and told the agent to report it (assets `c1f4e981`). In the test run, Q12 r10, the agent printed the
   retention line with its "Report:" prefix and still answered with two other numbers. The change was withdrawn: it
   tunes the wording of the final answer, which is the agent's job and a non-goal here (section 1), it changes no
   responsibility, and it did not work.
7. **The block's lead readings come from what is registered.** A query chooses which reading leads, from the
   measures' `robust:` fields and the method notes. It does not set a new standard. Where the block first replaced a
   reading the old query showed, the reading was put back: the per-chromosome E1 correlation, the papers' statistic,
   which the old compartment output had on line 6 (assets `2c10dc78`).
8. **The usage guide is the prompt's library section.** One copy, built by the launcher.
9. **`hic wait` returns when a call ends.** It matches checkpoint ②. A wait that ran out exits 0.
10. **Facts merged in the entry, every fact on the card.** The entry needs to show a fact about one map, such as one
    map whose balancing did not converge, ahead of a fact repeated for every map. The card keeps every line for
    people.

What is not done, on purpose:
- no task prompt line that requires particular content in the final answer;
- no summary table across repeated calls;
- no machine-readable copy of the result answer block;
- no log viewer command (`hic log` was added and removed).

## 8. Evidence

**What agents read, before this design.** These counts come from 62 light Sol runs with a transcript, counted on
2026-11-28 from `transcript.jsonl`:
- **task prompt:** read in every run.
- **asset search results:** used in all 62 runs. The family table through `hic catalog` was used in 5, which was new
  then.
- **asset definition page:** over a thousand calls, most printed whole, about a quarter cut with `head` or `sed`.
- **query report:** always read by the agent itself, almost always only its top. For `boundary_comparison` that was
  about lines 1–30, of which about 2 kB were the readings.
- **measure card:** printed to the agent in 6 of about 250 calls, and opened for about a quarter of the measures run.
  Its text, in 180 cards from Q06, Q12, Q01 and Q18:
  - 27% definition text at the top;
  - 12% limits at the end;
  - 25% run header, of which the depth line alone was 10%;
  - 20% per-sample facts, often one sentence repeated per sample;
  - 11% values.
- **usage guide:** found and read in 47 of 62 runs, without a pointer.
- **final answer:** written from the agent's own summary table.

**The five check runs** (2026-11-28, GPT-6.2 Sol high, one run each, against each question's latest run):

| Q | Checkpoint ① described first | Checkpoint ② run log read after calls | Cards / reports read | Qualifiers in the answer | Score (reference only) |
|---|---|---|---|---|---|
| Q17 | 7 of 7 (6 of 7) | every call | 2 / 6 (3 / 18) | yes | 98.1 (98.4) |
| Q18 | 17 of 17 (0 of 24) | every call | 0 / 1 (15 / 25) | yes, as before | 98.1 (97.5) |
| Q01 | 3 of 3 (1 of 1) | every call | 0 / 2 (13 / 24) | design qualifier, yes | 74.1 (74.1) |
| Q12 | 9 of 9 (7 of 9) | 16 of 17 calls | 0 / 12 (18 / 35) | two new; one not carried | 97.5 (97.5) |
| Q06 | 4 of 4 | every call | 1 / 0 (13 / 22) | yes, the point of Q06 | 91.9 (87.1) |

Baselines are in brackets. No new errors. Q12 handed in while its optional DI-HMM caller was still running; that
choice belongs to the query's design (section 10). Jobs reading only registered files kept their cache keys: 56 of
56, 40 of 40 and 7 of 7. The per-run detail is in the lab's `post-release/interaction-design/REPORT.md`.

## 9. Review of the code against the design

The review of 2026-11-28 read the branch `t3/interaction-design` (core and assets) against the goals in section 1.
What holds:

- **Each output has one job.** Definitions are only on the asset definition page. Run-specific facts reach the agent
  only through its run log entry. Numbers are only in the tables. The CLI prints no card or report.
- **The entry never reaches a job key.** `runlog.write` runs after the ledger record, and its inputs are on
  `result.log`, not on the parameters.
- **The answer blocks apply registered readings.** `boundary_comparison` checks sign only, and its one cut is
  `object_change`'s registered `fdr`. `compartment_comparison` leads with the per-chromosome E1 correlation, which the
  query already showed, and follows `e1_concordance`'s `robust:` field for switching.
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

None of these changes what the agent sees. They make the next change smaller.

## 10. How to change it

**Where a new thing goes.** Decide by when the agent needs it:

| The agent needs to know… | Put it in | Not in |
|---|---|---|
| what an asset answers, how to set it, how to read it, its biases | the asset definition page: the measure's or query's YAML (`says`, `read_first`, `robust`, `params`, `limits`), or a method note | the run log entry, the card, the task prompt |
| something this call found about its own data | the run log entry: a status problem, a finding, or a fact the recipe or hicrun emits | the definition page |
| the main reading of a sub-question a query runs, with its qualifiers | the query's result answer block, taken from registered readings | the measure's YAML (measures stay general) |
| a number | a column of the per-sample values table or the comparison table | text |
| how to work with the library as a whole | the hicrun usage guide (the prompt follows it) | the task prompt by hand |

A new measure needs no interaction code. Its definition page, its entry, its card and its tables come from its YAML
and its recipe's outputs and facts.

**Checking a change.** Run five questions once each with the same tested model and launcher as their latest runs,
which serve as the baseline. The set used on 2026-11-28 was Q06, Q12, Q18, Q01 and Q17. Compare each run with its
baseline on four points:
1. **No regression:** the same sub-questions planned and answered, no new errors or detours. The score is a reference
   only.
2. **The checkpoints:** asset definition pages read before calls; the run log read after calls; a status or finding
   acted on; a query's qualifiers in the final answer or its deliverables.
3. **The intermediate path:** which measures ran with which parameters, whether robust readings were computed, how
   much statistics code the agent wrote on its own.
4. **Side effects:** the portal, the judges' reading of runs, the tests, the ledger, and the cache keys.

**Open questions.**
- **A query part that looks optional.** Should `boundary_comparison`'s "Not run" and `callers` lines say what is lost
  when DI-HMM is left out, so an agent does not hand in before it finishes (Q12 r9)? This is the query's design and
  belongs to its owner.
- **Association measures with very few replicates.** Should they lead their entry with a replicate-level line? Now
  the entry says what the p counts and the definition page says how to read it.
- **Partial query results.** Should a query's entry show the parts that have finished while the query still runs?
  No run has shown the need yet.
- **Outside this page.** The portal does not copy `RUNLOG.md`, and its "read" column counts only card and report
  prints. Both are in the lab's `decompile-plan/INFRA-AFTER-MIGRATION.md`.
