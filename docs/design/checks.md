---
title: Check semantics
status: current
source: "docs/DESIGN.md:258-296 (freeze); docs/engine/checks.md (freeze); src/hicagent/checks.py; src/hicagent/executor.py; src/hicagent/compiler.py"
---

# Check semantics

A check is a question the engine asks about a run's inputs or intermediate results before it lets a conclusion rest on them: do these matrices share an assembly, was this expected table computed from the matrix it is applied to, did the downsampling step actually thin anything. This page explains what checks are for and how their outcomes are read. Field-level details (the manifest, the judging function, every shipped check) are in [reference/checks.md](../reference/checks.md); how to write one is in [guides/assets/checks.md](../guides/assets/checks.md).

## Three rules

Three rules decide how checks behave.

1. **Going through the engine must stay the easiest path for the agent** ([one-analysis.md](one-analysis.md)). Every legitimate run a check blocks is a reason for the agent to work around the engine and write its own script, which loses every check at once. Checks are therefore narrow: they stop only what they can show to be wrong.
2. **The engine stops only on measured evidence.** Not knowing, not finding the fact, or the checker failing are never reasons to stop. They are recorded instead.
3. **A decision is written in one place.** A parameter, a sequence of steps, a conclusion each exist once. A check reads the identity records the engine already keeps; it does not restate a rule that lives elsewhere.

## Checks travel with operators

Each operator declares the checks it needs, and a data type can carry checks too (for example, every step that reads two or more matrices checks that they share a reference genome). When the engine compiles a plan, it places each check where it can be answered:

- a check that reads only registered data runs before any computation, while the plan is being compiled;
- a check on a step's inputs runs before that step;
- a check on a step's outputs runs after each job of the step (`after: true`), or once across all jobs of the step (`after: step`), for questions such as "did any job of this downsampling step thin its source".

The author of a query does not attach checks one by one; they come with the steps the query uses. Each check runs once per run and place.

A check reads facts from the identity records of inputs and intermediate objects, not the data files. Every fact carries where it came from (read from the data, recorded by the engine, declared by the user). The source is recorded, not used as a gate: a check decides for itself whether the source matters to its question.

## Three outcomes

A check judges each unit it is about (a sample × chromosome, an expected table × field, a whole downsampling step) and returns one of three results per unit. The engine folds them into one result for the check.

| Result | When | What the run does |
| --- | --- | --- |
| **Pass** | No unit mismatches and at least one unit was checked and meets the requirement | Continues. Units that could not be checked are named on the same line, and the outputs carry `some_unchecked` |
| **Mismatch** | At least one unit was measured and does not meet the requirement | Stops, with one sentence: what was measured, what is required, and which parameter of this query to change before rerunning |
| **Unchecked** | Every unit lacks the facts it needs, the check does not apply to these inputs, or the checker itself raised an error | Continues. The receipt records which check did not run and why (for an error, only its summary) |

A mismatch found while compiling the plan returns `needs_input` before anything starts. A mismatch found during computation stops the run at that check with `stopped`; later steps are skipped and outputs already registered are kept. Both carry the measurement, the requirement and the hint.

This is how SQL treats a `CHECK` constraint: a result of UNKNOWN does not reject the row. The difference is that "unchecked" is written into the result and into the labels of the products, so it is never mistaken for a pass.

### Hints must be actionable

A hint names only parameters and inputs the query declares, for example "rerun with `reference_condition=Control`" or "rerun with `exclude_chroms=[chr9]`". If the value is fixed in this query, the hint says another query is needed. Every check that can stop a run has a test case that follows the hint as written: the trap input must mismatch and return the registered hint, and the input changed as the hint says must pass.

### A stop can be accepted

A caller who has read the mismatch can rerun with `accept: [check name]`. The check still runs, the run continues, the receipt marks the check `accepted` with the units and values that mismatched, and the outputs carry `some_accepted`. The answer opens with a "Read this first" line saying what was accepted and what it means for the conclusion (taken from the check's `if_accepted`, or "these units do not meet its requirement" when the check gives none). A dataset registration may accept a check by default (`defaults.accept`); the answer then says the acceptance came from the dataset registration, not from this call.

### No threshold without a basis

If a check could only call a mismatch by a threshold nobody can justify, it is not a check. The operator reports the measured value as a statistic instead, and the reader judges it.

## Product labels

Every product the engine registers carries two labels that answer two different questions.

- **Origin** (a property of the assets): did it come from a reviewed query, a query that has run, a candidate query (including a query file not yet saved and steps the agent scripted itself), or no query at all? Registered raw data is its own, highest tier and does not lower what is computed from it. A product's origin is the lowest origin among the run's query and all of its inputs, and a scripted step counts as a candidate.
- **Check status** (a property of the run): did the run that produced it pass every check (`all_passed`), leave some unchecked (`some_unchecked`), or accept a mismatch (`some_accepted`)? A later run that reuses the product records its own check status in its own receipt.

Confidence is therefore stated as it is: what was not checked says so, what was accepted leaves a trace, and "all passed" is given only to runs where every check passed.
