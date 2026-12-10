---
title: Quick start
status: current
source: "src/hicrun/setup/demo.py; src/hicrun/register.py; src/hicrun/setup/ask.py; src/hicrun/cli.py; a run of hic demo"
---

# Quick start

After [installing](install.md): check the setup, describe your contact maps, ask your agent, read what it ran.

## 1. Check the setup

```sh
hic doctor
```

Each line that is not ready ends with the command that fixes it. `Ready: nothing blocks a run` means you can go on.

From here your agent can take over: start it in your project folder (`cd <project>`, then `claude` or `codex`) and
tell it where your contact maps are and what you want to know. The commands below are what it runs; you can type them
yourself too.

## 2. Describe your samples

Work in your project folder: the folder where you run `hic` and your agent; results go into `./hic` there. Give the
contact maps where they are. `hic register` records which file is which sample, condition and replicate (a sample
sheet) as a dataset, without copying the files:

```sh
hic register rad21 maps/UT_rep1.mcool maps/IAA_rep1.mcool \
  --assembly mm10 --replicates biological
```

Names such as `UT_rep1` give the condition and the replicate. [Your own data](your-data.md) covers names, replicates,
public URLs and the design fields.

/// note | No maps at hand

`hic demo` downloads two public Micro-C maps of mouse ES cells (chr1 and chr12; RAD21 degron untreated and after
auxin, which removes cohesin; Hsieh et al. 2022, GEO GSE178982), describes them as the dataset `demo_rad21` and runs
one composite analysis: do A/B compartments change when cohesin is removed? It also checks the install end to end.
It takes about 10 minutes the first time, most of it downloading the maps, one container image and the mm10 genome
(`hic demo --plan` says what is left to download). The examples below use it.

///

## 3. Ask your coding agent

The agent runs on the machine with the data, where you installed HiCAgent: ssh in (or open the folder with VS Code
or Cursor Remote-SSH) and start it there. To stay in the app on your laptop instead, see
[From your laptop's app](serve.md#from-your-laptops-app); the agent on the server can do more (see
[Install](install.md)).

/// tab | In your agent's chat

Open Claude Code or Codex in your project folder and ask, for example:

```text
In the demo_rad21 dataset, do A/B compartments change when cohesin is removed?
```

The agent reads `hic guide`, finds the composite analysis with `hic list` and `hic describe`, runs it, reads the
result page and answers. Results and the history stay in `./hic` in that folder.

///

/// tab | From the terminal

```console
$ hic demo --ask
hic ask: claude 2.1.340 (Claude Code) (the first logged in; logged in)
  session 20261210-100703-50f8: ~/my-project/hic/sessions/20261210-100703-50f8
  access: acceptEdits in the session and work folders; hic's analysis commands and reading commands allowed
  working (Ctrl-C stops the agent); each hic call is shown as it starts:
  [00:03] hic guide
  [00:06] hic list compartment; hic samples demo_rad21
  [00:08] hic describe compartment_comparison --detail
  [00:11] hic query compartment_comparison demo_rad21 reference=
  …
  [03:18] hic query compartment_segregation demo_rad21 reference=
  …
  done: 8 hic command(s); 2 call(s) in ~/my-project/hic/RUNLOG.md

## Answer: yes, compartment strength roughly doubles in IAA, but the layout barely moves. This is shown for these two maps only, not tested as a difference between conditions

I ran `compartment_comparison` (UT as reference, IAA compared, 100 kb, chr1 and chr12). The UT map has 3.8× the cis contacts of the IAA map, so I reran the segregation part at equal depth (`compartment_segregation depth_draws=1`). The equal-depth result matched the full-depth one.
…
```

`hic demo --ask` puts the demo's question to your agent through `hic ask` (`hic ask "<question>" --data rad21` for
your own), headless: the screen shows each `hic` call the agent makes, then its answer. Here the agent followed the
Choices line of the first result page and read the segregation again at equal depth. The question, the calls, the
agent's transcript and the answer are kept as a session.

///

## 4. Read the result page

Every call prints a **result page**. This is the one `hic demo` prints, shortened where marked `…`, with what each
block is for:

<div class="annotated" markdown>

<div class="anno-row" markdown>
<div class="anno-code" markdown>

```text
# query compartment_comparison: 1 problem
IAA vs UT, demo_rad21, 100 kb. 14 steps ok. Folder: ~/my-project/hic/queries/compartment_comparison-de20a61d
```

</div>
<div class="anno-note" markdown>

**Heading.** What ran, on which data, and its status: `ok`, the number of problems, or `failed`.

</div>
</div>

<div class="anno-row" markdown>
<div class="anno-code" markdown>

```text
## Problems
1. Design (one unit a condition, 2 of 2 conditions: UT, IAA). One unit a condition for UT, IAA: a reading compared or ordered between these conditions has no test over biological units. This is a difference between these maps; to say it is a difference between the conditions needs biological replicates.
   -> say it as a difference between these maps; …
```

</div>
<div class="anno-note" markdown>

**Problems.** What stops a value from being read as it is, with this call's numbers and `->` what to do. Here: one
map per condition, so no test between conditions is possible.

</div>
</div>

<div class="anno-row" markdown>
<div class="anno-code" markdown>

```text
## Choices
reference=UT, condition=IAA (yours); depth_draws=0 [maps differ in depth: 3.8× (median cis contacts of UT and IAA); rerun with depth_draws=1 to read at equal depth] (default, the data decide); class_set=both (default, a decision)
```

</div>
<div class="anno-note" markdown>

**Choices.** The parameters you gave, and the defaults that settle a data-dependent choice. Here the data put one default in
question: the maps differ 3.8× in depth, and the line gives the call that reads them at equal depth.

</div>
</div>

<div class="anno-row" markdown>
<div class="anno-code" markdown>

```text
## Result
### switching (UT -> IAA, one map each)
| reading | value | basis or range |
|---|---|---|
| switched, all bins | 4.4% (133 of 3,026) |  |
| E1 r per chromosome (median) | IAA vs UT 0.966 |  |
…
### segregation (IAA minus UT, no test)
| reading | IAA minus UT | note |
|---|---|---|
| saddle strength, own E1 classes (log2 change) | +1.06 (A +0.547, B +0.516) | no test |
| saddle strength, pooled-map classes (log2 change) | +0.964 | no test |
| saddle strength, fixed UT classes (log2 change) | +0.805 | no test |
…
```

</div>
<div class="anno-note" markdown>

**Result.** One table per question: one value a row (the `reading` column names it) and what the value rests on.
Rows that answer different questions about one thing stand side by side (here, segregation on three class sets).

</div>
</div>

<div class="anno-row" markdown>
<div class="anno-code" markdown>

```text
## More
REPORT.md (every line in full, the steps, every table) - values.tsv (one row per sample) - steps.tsv (14 steps, each with its result file)
```

</div>
<div class="anno-note" markdown>

**More.** The files behind the page: the full report, the per-sample table, each step's own result page.

</div>
</div>

</div>

The demo then sums up in one line:

```text
In short: After cohesin loss (IAA) 4.4% of bins switch between A and B and A and B segregate more (saddle strength +1.06 log2); one map per condition, so this is a difference between these two maps, not yet between conditions.
```

[Reading a result page](results.md) explains each block in full.

## 5. Look at it in the browser

```sh
hic ui
```

Run in your project folder, `hic ui` serves its history on `http://127.0.0.1:8765`: each session with its question
and answer, each call with its result page, problems and figures. On a remote machine, forward the port
(`ssh -L 8765:127.0.0.1:8765 <host>`).

**Next:** [Your own data](your-data.md).
