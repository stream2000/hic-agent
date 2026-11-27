---
title: Run environment and isolation
status: current
source: "docs/BENCH.md:149-223 (freeze); bench/arms/*.yaml; bench/harness/sandbox.py; bench/harness/probe.py; bench/user_sim/server.py"
---

# Run environment and isolation

An evaluation run measures the agent, so everything around the agent is fixed, recorded and the same for both arms. This page lists what the environment must provide, how the agent under test is isolated, the readiness checks before a batch, and what each run records.

## Harness and model

- **One agent harness for every arm**, run non-interactively, at a pinned version. It loads no user-level or project-level settings, instruction files, skills or plugins; the only MCP server is the one the arm specifies; it keeps its own shell and file read/write tools; its streaming JSON output is saved whole; no session is kept. The harness, its version and its switches are written in the arm configuration (`bench/arms/*.yaml`), and the state the harness actually starts in is verified by `python -m bench.harness.probe`.
- **One model under test per batch**, at one reasoning effort, the same for both arms, written into the protocol and every run record. After the model under test changes, earlier pairs are development records only and never share a table with new results.
- **Model endpoints come from configuration**, never from the arm files: the base URL and the key are read from the environment or the configuration file (`config.example.yaml`).
- **Long chains are segmented.** Each segment is a new session with a new home directory; segments share only the working directory and the delivery directory.

## Budgets

| Questions | Budget | Basis |
| --- | --- | --- |
| Short questions | 100 turns, 5400 seconds and 4 million tokens per question, shared across its segments | `bench/arms/*.yaml` |
| Long chains | 120 turns, 14400 seconds and 6 million tokens per segment, multiplied by the number of segments and shared across the whole chain (not reset per segment) | `bench/arms/chain_budget.yaml` |

Tokens include input, output, cache creation and cache reads. Every arm has the same budget. While the path is being made to run, budgets are recorded but do not end sessions (`enforce: false`); an evaluation that truncates by budget turns enforcement on. Exceeding a budget is reported apart from the scientific delivery.

## The simulated user

Every arm has the same question channel, `ask_user(question)`. The responder holds the simulated-user script of the chain's reproduction card and maps each question to an entry by a frozen matching rule: Unicode compatibility normalisation, case folding, removal of non-alphanumeric characters, then the longest complete match among the registered keywords. It returns the matched answer verbatim; a question it cannot match gets one default reply and counts as one extra intervention. After each run a person reviews the matches line by line, and misses by the matcher are listed apart (`bench/user_sim/server.py`).

Replies between segments are fixed text that does not depend on the agent's previous segment; if a segment ends with an incomplete delivery, the next segment's question is still sent and the report records "incomplete delivery at end of segment". Questions and replies use general wording and never choose methods or parameters for the agent; the methods and parameters the agent actually used are reported under the frozen submission contract and verified by the judge against calls and products ([judging.md](judging.md)).

## Isolation

In evaluation runs the agent under test is always isolated. Isolation is a precondition of a valid measurement: the agent can read only what it is allowed to read, the same for both arms. Development and debugging runs may run without it.

Isolation uses Apptainer. The harness turns an allow-list into `apptainer exec --containall --no-home --no-mount hostfs --pid` plus one read-only or writable bind per entry, over a root file system that has only empty mount points (`bench/harness/sandbox.py`; `--isolation apptainer` on each entry point, or `sandbox: apptainer` in the arm configuration).

| Path | Access |
| --- | --- |
| The question's inputs (real data mounted read-only one by one, without exposing parent directories) | read-only |
| This run's working directory and delivery directory (shared by its segments) | writable |
| A fresh home directory per segment | writable |
| The scientific Python environment and the harness executable | read-only |
| Engine code (`src/hicrun/` and `bin/hic` only), the library used in this run, the dataset registration and reference files | read-only, engine arm only |
| The previous run's scripts and notes | read-only at `/workspace/prior/`, previous-scripts arm only, without exposing the source run's path |
| Reference answers, judging and evaluation code, design documents, other questions and runs, other segments' questions, the user's home directory, the rest of the inputs and runs roots | not mounted |

The process shares the host's network so that it can reach the model endpoint. The size and modification time of every input are recorded before and after each run.

Evaluation runs are started under a process supervisor so that they survive the end of the launching session. Runs whose wall-clock times are compared run on the same machine in the same time window.

## Readiness checks before a batch

Each item must pass before a batch starts:

1. **The protocol is written and frozen** ([paired-design.md](paired-design.md)): the question it answers, the scenarios, what each arm carries, question and contract versions, snapshot and library digests, machine and resources, number of repeats, scoring.
2. **Assets pass the ideal-path check without an agent** (`bench/harness/ideal_path.py`): the library's workflow is called directly as the question asks, and the delivery is checked. Gaps such as a grouping that does not fit, wrong column names or a missing source are caught here, not by a real run.
3. **Coverage table.** For every unit of work in the question, which template or operator covers it; uncovered units are marked, and the agent has a way forward (it can write a script step).
4. **Judging is validated** once on a delivery known to be right and once on a delivery known to be wrong.
5. **Every metric to be read out can be read.** To report "matched a saved workflow", the library must really contain what the first run saved; to report cost, per-request usage records must exist.
6. **Launch rehearsal:** the environment matches its lock file, isolation is in effect, inputs are readable, the engine arm's dataset workspace is empty. Two minutes after launch: the unit is alive, the isolated processes are running, the first model reply has appeared. A batch that fails this does not start.

## What each run records

One directory per run: `runs/<arm>/<model>/<question>/<repeat>/`.

| File | Content |
| --- | --- |
| `run.json` | Question and question-set version; arm and the hash of its configuration; model; harness version; library path and content hash; environment lock hash; engine version; host; per segment start and end, end reason, turns, tokens; for the previous-scripts arm, the source and the copy manifest |
| `stage<n>/transcript.jsonl` | The harness's streaming output, verbatim |
| `stage<n>/launch.json` | The actual mounts and command line |
| `tool_calls.jsonl` | Every tool call: tool name, argument summary, start and end, whether it errored |
| `work/` | The whole working directory |
| `result/` | The delivery |
| `user_sim.jsonl` | Every question, the entry matched, the reply |
| `inputs_state.json` | Input file state before and after the run |
| `judgement.json` | The judging output |

Paired runs also record the supervisor unit's start, end and CPU use; per-request model usage; the engine commit, library digest and, for the previous-scripts arm, the manifest digest; and the machine's load at launch.

A question set has `tasks/<question>/` (`task.yaml`, each segment's question text, read-only inputs), `gold/<question>/` (reference answers, judging ranges and construction manifests, never visible to the agent), `runs/` and `report/`.
