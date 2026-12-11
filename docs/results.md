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

The page opens with the question as its title and the session's state after it: grey when it ended well, amber with a
problem, red when it failed. A **summary card** under the title gives how long it took, the agent and model, the
data, the number of calls and of problems (coloured only when there are some), the cost and, on a row of its own, the
session's folder on the server, to copy into a shell. The list on the **left** holds the page's sections in the order
you read them, then each call with a dot for its state and its time:

- **Overview**: the answer the agent wrote, laid out by question and joined to the run's records.
    - **In short** (when there are several questions): the conclusion of each, as the agent wrote it, with a link.
    - **One section per question**: the conclusion first (its values marked), the figure it rests on with *What was
      done* and *What it depends on* beside it, then the agent's tables. Each number the agent cites carries a small
      marker, the number of the call it comes from: click it and that call's **record** opens in place. Under each
      figure and table, *Computed on* says, from the records, on which maps, chromosomes, resolution and depth its
      calls computed, and which settings the agent changed.
    - **Records behind this answer**, at the foot of each section: one chip per call the section cites. A record gives
      what the call computed on, the choices set by the agent or by a library rule (the rest counted as defaults),
      what to keep in mind, its main reading and a link to its page. A call that failed and was run again is the
      *Earlier try* of the call that ran it again, and neither is counted as failed; a caveat of the design several
      calls share (one unit a condition) is said once.
    - **Calls no answer uses, and the run as a whole**, folded at the end: the other calls' records, questions stopped
      before an answer, the figures the answer does not show, the run in a few lines, how to take it home.
- **Figures**: every figure of the session: those drawn from the calls' tables, the agent's own, the calls' own.
- **Calls**: each call with its analysis, data, result and time.
- **Files**: the session's folder ([below](#looking-at-the-files-of-a-session)); on the pages of `hic ui` and `hic serve`,
  not in a copy.
- **Log**: the agent's steps, a list on the left and the step you choose on the right: a command with what it printed,
  or a message as the agent wrote it. A command that ran a hic call shows the call's dot and links to it.

![A session page: the title with its state, the summary card, the list of sections and calls on the left, and the answer by question with the records behind it](images/session-page.png)

Each call opens on its own page, with the session's list still on the left: its result page (below), its tables and
figures, its files.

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

## Looking at the files of a session

The pages of `hic ui` and `hic serve` show a session's files under Files in its list: the folder as its README lists it
(the answer, the scripts, figures and tables the agent made, the report, the log) and each call's files (the result
page, its tables and figures, its jobs' tables). A picture is shown, code and logs read as text with line numbers, a
table shows its first 200 rows with its row count, Markdown is rendered, and anything else gives its size and a
download link. Nothing can be changed there. "On the server" in the summary card is the same folder, to open in a
shell ([What is recorded](serve.md#what-is-recorded)).

![The files of a session](images/files-view.png)

**Next:** [Finding an analysis](analyses.md).
