---
title: Reading a result page
status: current
source: "src/hicrun/result.py; src/hicrun/page.py; src/hicrun/design.py; src/hicrun/ledger.py; src/hicrun/ui/; a run of hic measure"
---

# Reading a result page

## The session page

`hic ui` and `hic serve` show each question you asked as a session page. A bar across the top leads to Sessions (every
question asked, the running ones first), Datasets and Analyses; under `hic serve`, New question on the right opens the
Submit page, beside Settings.

The page opens with the question as its title and a state badge: grey when done, green while running, amber with a
problem or waiting for a reply, red on failure.

**While running** (`queued`, `running`, `paused`, `asking`), the page opens on **Live** — a conversation thread showing
your question, the agent's messages, and folded tool stretches (the active stretch stays open). A **dock** at the
bottom shows the current step, running `hic` calls with job progress, queue position, or the agent's question with a
reply box. The page updates in place and switches to **Overview** once the run finishes.

**Once finished**, a **summary card** under the title shows duration, agent and model, data, calls, distinct problems
(linked to **To keep in mind**), cost, and the server folder to copy. The left sidebar lists the sections and each call
with its status dot and duration:

- **Overview** (**Live** while running):
    - **The answer**: rendered as written. Call citations like `(call 9)` link to the call list below; figures carry
      their number, a source tag (library call, agent script, or added by the agent), and a one-line provenance note.
    - **More figures of this session**: figures not embedded in the answer (folded; open if there is no answer).
    - **To keep in mind**: each distinct library problem once, naming its calls, with remediation steps folded.
    - **Choices**: table of analysis choices (setting, value, who set it, what the alternative does, and calls);
      agent-set values first, library defaults folded.
    - **Made outside the library**: the agent's own scripts (inputs and outputs) and figures or tables without a
      recorded script — review these as you would a colleague's code.
    - **Calls**: one line per call with inputs, agent-set parameters, status, and a link to its result page.
- **Figures**: all files in the session's `figures/` folder, numbered to match `hic_job`, each with its provenance note.
- **Files**: read-only browser for the session folder and its calls ([below](#looking-at-the-files-of-a-session); live
  server only).
- **Log**: the full conversation thread, with raw log files folded at the bottom.

![A session page: the title with its state, the summary card, the list of sections and calls on the left, the answer as the agent wrote it and one line per call below](images/session-page.png)

Each call opens at `/calls/<n>` with the session sidebar intact, titled by its analysis with a copyable command:
**Problems** (handling folded), **Result**, **Figures**, **Choices** table, and **About this run** (with **Full
report** and **Call card** folded), plus **Tables**, **Figures**, and **Files** tabs.

## A call's result page

Every call on your contact maps (`hic measure`, `hic query`, `hic compare`) writes its **result page**, `RESULT.md` in
the call's folder, prints it whole when it ends and adds one line to the run log. Your agent reads it whole before it
uses a number: the problems and choices that qualify a value are not in its row. The examples are from the [example maps](your-data.md#example-data).

### The four blocks

**Problems** lists only what stops a value from being read as it is, or asks you to act: failed jobs, data left
out, balancing, resolution, depth, validity, design. Each gives what this call found with its numbers, what it means,
and `->` what can be done (a parameter value, a column, another call). Act on it, or carry it into the answer with its
numbers.

**Choices** is one line with every analysis choice that can change the conclusion, each marked by who made it:

| Marker | Meaning |
|---|---|
| `(yours)` | a value given on the call |
| `(default, a decision)` | a default that settles an analysis choice; `hic describe <name> --detail` says why this value, what the other does and when to change it |
| `(default, the data decide)` | a default this call's data put in question, with the fact and the call to run in brackets: run it before resting a claim on the value |
| `(laboratory default, …)` | a value set with `hic settings`, with who set it, when and why ([Defaults and the library](customize.md)) |

**Result** has one table per question, headed `reading | value | basis or range`: each row is one value, and a
"reading" is one row of the result table, named in the first column. The third column holds what the value rests on (an interval and what it is over, a test and its p, the counts behind a share). The library prints the
numbers the analysis computed and judges no direction: the conclusion is the reader's. Besides plain rows, a table
can show:

- two rows **side by side** that answer different questions about one thing; read both, or the one the question asks;
- `opposite sign to <reading>`: this row has the other sign than another way to read the same thing;
- `settled: …`: this call's data chose one of two ways to read a thing, with the reason and its numbers;
- `F1 open: …` and `choose by: …`: two declared ways to read one thing reach different conclusions here; give the one
  the question asks for, with the reason, or both. An "open fork", as the run log calls it, is an analysis choice
  the call left open.

**More** names the files behind the page.

### Depth and comparisons

A map's `depth.tsv` and the Depth line on `CARD.md` keep cis contacts and Rao map resolution. Only local
per-bin readings raise the problem for finer bins. Aggregates such as compartments and P(s) keep the
record. On pile-ups read the named window count and, without a draw, the lowest and highest cis counts,
maps and ratio. This range has no cutoff. At fixed loop positions depth can change noise while leaving
mean O/E stable. Choices explains the default. Add `depth_draws=1` to check it beside full depth.
Feature counts can draw automatically. Calibrated checks in Choices say when to rerun.

The card names inputs recomputed per draw. Read object counts on each draw's tables. For three or more
conditions `depth_targets.tsv` gives `condition_a`, `condition_b`, `group_target_cis`, `pair_target_cis`,
`pair_chromosomes` and `samples`. For just one pair rerun with that row's `--samples` and any map-derived
inputs remade on those maps. Comparison Depth gives whole-map stored totals and cis counts. The trans share
uses nuclear chromosomes and includes short cis in the denominator.

- Each effect has its own interval where available. A change interval containing zero leaves direction
  unresolved. An absent estimate stays missing. Agreement within intervals requires the same units and
  mutual inclusion of the estimates, pair by pair. Overlap alone is insufficient.
- Read changes within strata beside the spread of reference levels across strata. For every measure,
  including `decay_ratio`, a Validity problem appears if no absolute change exceeds that spread.
  `PROBLEMS.md` counts contrasts exceeding it in all, some or none, separately from problem counts.
- Paired rows in `comparison.tsv` give contributing `stratum_effects` and `stratum_weights` as JSON.
  Weights before normalization count complete pairs or, for restricted permutations, use `r*c/(r+c)`
  for r reference and c condition units. A `log2_ratio` component averages log2 differences. Rank shifts
  are separate. A matching ordered step uses the primary paired estimate, reversing it when needed.
  For `pair_by=('chrom1','chrom2')`, select a class and contact type and supply one row per sample
  and chromosome pair. Resolve repeated windows or flanks first.

### Reading the same maps several ways

**Compartments.** Supply a `compartment_baseline` result made on the reference samples as `track=` to
`compartment_strength` across conditions for fixed and own E1 (`strength_own`) at full depth. A time series
on own E1 can add `strength_pooled`. The card times making and reading the extra input together when it runs.
In `compartment_comparison` and `compartment_segregation`, `depth_draws=1` matches the reference and primary
condition at the same per-chromosome cis minima for own and held-out strength
(`strength_heldout_equal_depth` beside `strength_heldout`). The page also shows the all-map target.
Other conditions stay at full depth.

Retention uses each starting class by mean sign, then unanimous starts only. Mixed outcomes lower unanimous
retention and are excluded from switches unanimous on both sides. Check each chromosome's cross-condition
Pearson r range and the lowest chromosome and map pair. In `compartment_segment_change`, each weighting
shows raw E1 (cooltools amplitude retained) then unit RMS (shape alone), with a flag for opposite directions.
One map per side gives one difference. `e1_scale` selects the comparison with contact preference, other cuts
and weighting. Both rows remain in order.

**Loops.** Choices identifies any change from the usual 10 and 25 kb dots set. A single
`dots_resolutions` entry sets the layer, so omit `resolution` or match it. On a union, check each map's
selection share and use the `loop_strength` result for `compare` or `loop_recovery(values=...)`.
Both read `by_set.tsv` automatically (`set_kind` and `caller_condition` identify the strength rows).
Agreement across callers describes each contrast. With reference B, treatment D and recovery V, read
B−D, V−D and the raw V−B (`vs_reference_direction`) separately. If B−D reverses relative to the union,
`recovered_fraction_why_empty` gives the changes. Only a defined (V−D)/(B−D) gives `overshoot`
(below 1, at 1 or past 1). The four checks in `range.tsv` are `by_set_treatment_state`,
`by_set_recovery_state`, `by_set_reference_level_state` and `by_set_overshoot_state`.

**Boundaries and profiles.** In `boundary_comparison`, read the domains section and the report's
**Fixed-domain strength by distance band** beside counts and sizes of re-called domains. Pooled TADCompare
shares describe the pooled maps. Unit comparisons supply a same-condition range when available.
In `site_stripe_profile`, after changing `near_flank`, read both amplitudes in the `default_near_100kb`
row of `bands.tsv` with its own `n_windows` (complete windows, one bin through 100 kb inclusive).

### The four forms of a decision tree

Every analysis choice is settled by a decision tree in the analysis definition, in one of four forms.
Each form has one place where you see it. All four occur in the compartment comparison of the example maps:

<div class="grid cards" markdown>

-   **A default with its source**

    Where the published analyses, the standard pipelines and the tools agree. Not printed on the call; the definition
    page gives the source (`hic describe compartment_eigenvector --detail`):

    ```text
    resolution = 100000
        source: 100 kb as in HiC-bench, the cooltools tutorial and Johnstone et al. 2020. CustardPy and ENCODE
        provide 25, 50 and 100 kb layers. …
    ```

-   **A default that says why**

    Where another value can change the conclusion. Marked on the Choices line; the reason is on the definition page:

    ```text
    class_set=both (default, a decision)
    ```

    *"The class set is set by the question, not by the data: each map's own E1 answers how strongly each map
    segregates on its own layout … the reference classes answer how much of the reference layout is left …"*

-   **A check on the data**

    Where the data decide. The analysis computes the criterion, prints the state where it acts and says so where the
    data cannot tell:

    ```text
    depth_draws=0 [maps differ in depth: 3.8× (median cis contacts of UT and IAA); rerun with depth_draws=1 to read at equal depth] (default, the data decide)
    ```

-   **Both answers, side by side**

    Where two established practices answer different questions. Both rows are on the page, each named by its
    question:

    ```text
    | saddle strength, own E1 classes (main: how strongly each map segregates on its own layout; log2 change) | +1.06 (A +0.547, B +0.516) | no test |
    | saddle strength, fixed UT classes (how much of the UT layout is left; log2 change) | +0.805 | no test |
    ```

</div>

### The files of a call

| File | What it holds |
|---|---|
| `RESULT.md` | the result page, as printed |
| `REPORT.md` | every line in full: each problem's whole meaning and the steps it came from, each row's note, a composite analysis's steps and every table |
| `values.tsv` | one row per sample (in Python: `result.values()`) |
| `steps.tsv` | a composite analysis's steps, each with its own result page |
| `comparison.tsv` | a comparison's tests over the dataset's design: `n`, the effect, `p`, its floor, which row is primary |
| `CARD.md` | an analysis's full record: parameters with their sources, image, inputs, outputs |

The columns of every table are on `hic describe <name> --detail`. In `./hic` in your project folder (`<work>` in the output), beside the calls:

| File | What it holds |
|---|---|
| `RUNLOG.md` | the **run log**: one line per call, with its status and the problems it raised; scan it before you answer |
| `PROBLEMS.md` | every problem of the run's calls once, the decision trees the values rest on and the open forks (`hic problems`) |
| `ledger.jsonl` | the **call log**: every job with its script and image digests, inputs, parameters and output digests (`hic ledger`); a run is replayed from it ([Coming back and replaying](reproduce.md)) |

A `(reused)` call has a new number and the same result path. Read original labels in `job.json`.
Folder names escape slash, colon, comma, standalone `.` and `..`, control characters (including NUL,
tab and newline) and literal escape sequences with `%XX`.

## Looking at the files of a session

The pages of `hic ui` and `hic serve` show a session's files under Files in its list: the folder as its README lists it
(the answer, the scripts, figures and tables the agent made, the report, the log) and each call's files (the result
page, its tables and figures, its jobs' tables). A picture is shown, code and logs read as text with line numbers, a
table shows its first 200 rows with its row count, Markdown is rendered, and anything else gives its size and a
download link. Nothing can be changed there. "On the server" in the summary card is the same folder, to open in a
shell ([What is recorded](serve.md#what-is-recorded)).

![The files of a session](images/files-view.png)

**Next:** [Finding an analysis](analyses.md).
