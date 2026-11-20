---
title: Paired design
status: current
source: "docs/BENCH.md:31-70 (freeze); DESIGN at 739de6c0 (first request main, second request control); bench/harness/reuse.py; bench/harness/sandbox.py"
---

# Paired design

Every comparison is paired: two arms answer the same request with the same model under test, the same agent harness and reasoning effort, the same question text and submission instructions, the same read-only inputs, the same dataset registration, the same scientific Python environment, the same simulated user, on the same machine in the same time window. Both arms have a shell and can read and write files.

## The main comparison: the first request

| Arm | What it carries |
| --- | --- |
| Coding agent | Nothing beyond the shell and the scientific environment |
| Engine agent | The engine's operations over MCP, one fixed version of the general asset library, and an empty workspace for the dataset |

The request is the first of its kind for both arms. The library may have been extended for public scientific questions of the same field, but every asset in it must be general (correct for any dataset), have a stated source and be frozen before the batch; nothing in it may be specific to the question being asked, and the library never reads the evaluation side ([design/principles.md](../design/principles.md)). This comparison asks whether reviewed, executable measure definitions make a first answer more accurate and cheaper than an agent working from its own knowledge.

## The control: a second, similar request

A scenario is two requests in sequence: the first does one kind of analysis, the second does a similar but different one. The second relates to the first in one of three ways:

| Relation | Example | What it asks |
| --- | --- | --- |
| Other parameters | The same question with another boundary window, threshold or endpoint of a recovery fraction | Can a saved workflow run with only its parameters changed? |
| Other conditions or samples | After an overview of many conditions, the time points of one depletion against the controls | Can the first workflow be reused with only the conditions changed? |
| Another dataset | The same analysis on a second paper's data | Can the workflow be reused across papers with only the data changed? |

An exact repeat of the first request is only a lower bound for interaction overhead and is not part of the claim.

| Arm | What it carries on the second request |
| --- | --- |
| Coding agent with its previous scripts | The scripts and notes its own first run left, mounted read-only at `/workspace/prior/`; it copies them into its working directory to change them |
| Engine agent | The engine over MCP, a fixed version of the library, and an empty workspace for the dataset |

**Both arms carry knowledge only, never results.** The coding agent gets scripts and notes, not tables, intermediate data or results; the engine side gets the library, not the first run's workspace. When one request is split into several segments, each arm keeps its own working directory for that request, which is symmetric already. A setting where both arms keep results (the engine keeps its workspace, the coding agent its whole working directory) is a different experiment: run it symmetrically, label it separately, and never put it in one table with the main setting.

The engine side is reported in two columns that cannot stand in for each other:

- **Self-accumulated:** the frozen library plus the workflows its own first run saved (only new or changed `query.yaml` files and the scripts they declare, not that run's expanded plan, "ran" records or product identities). If the first run saved nothing new, the self-accumulated addition is empty.
- **After promotion:** the library after promotion ([guides/assets/promotion.md](../guides/assets/promotion.md)), which must not read held-out questions or evaluation answers and is frozen before the measurement. Scenarios used during development count as a development set only.

### Carrying the previous scripts

The harness copies the coding agent's previous work by fixed rules (`bench/harness/reuse.py`, `bench/harness/sandbox.py`):

- the caller names the source run explicitly; the harness never guesses the latest one;
- the source must be a finished coding-agent run with the same model on the same chain;
- only scripts and notes under that run's `result/` are copied (`.py`, `.sh`, `.bash`, `.r`, `.R`, `.md`, `.txt`, `.rst`), with limits on single-file and total size;
- tables, JSON, notebooks, binaries, hidden paths, symbolic links, reference answers, judging material and session transcripts are never copied;
- what was copied and what was skipped, with hashes, is recorded in the run record.

## Repeats and versions

Each scenario is run several times. The question uses general wording: it says what is wanted, as a real user would, without resolution, window, formula or tool, and without asking the agent to reproduce a paper; the same submission instructions follow it in both arms. Work starts on small data restricted to a few chromosomes and moves to full data after the whole path runs.

Every run records the version of its skill set: the engine commit, the library digest and, when previous scripts are carried, the digest of their manifest. Results under different versions can then be compared task by task.

## The protocol is frozen first

A batch uses one frozen code snapshot, one library version and one protocol written before it starts. Shared inputs (questions, library, registrations, submission contract) do not change while it runs; a change starts the next batch. Fixes are made on branches and merged together between batches.
