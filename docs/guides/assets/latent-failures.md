---
title: Finding latent failures by varying the input
status: current
source: "docs/guides/assets/checklist.md; tests/core/engine/test_empty_and_missing_data.py, test_parameter_checks.py, test_chromosome_spelling.py, test_input_checks.py; assets/checks/*"
---

# Finding latent failures by varying the input

An asset that works on the data it was written against can still fail, or worse, return a wrong answer, on data that differs in a small way. This page describes how to find those failures before a user does: run each asset on deliberately varied inputs, and sort every run into one of four outcome classes. It is a method for asset authors and reviewers; the tests it produces belong in the core tier ([Testing](../../TESTING.md)).

## The four outcome classes

| Class | Meaning | Action |
| --- | --- | --- |
| Correct | The result is right and what the card or reply says matches what was computed | None |
| Early stop | The run stops at compile or plan time, says why, and names a parameter or input the caller can change | None. A message that does not say how to fix the call counts as a late failure |
| Late failure | The run computes for a while and then fails, or the suggested workaround does not work | Fix |
| Silent error | The run completes, but a number or a statement is wrong: a wrong column was read, a name did not match and was treated as empty, a card contradicts its table, the text describes a branch that was not taken | Fix first |

Correct and silent error cannot be told apart by looking at the output alone. Every varied run therefore has a reference: the same call on the normal input. Compare the cards, tables and receipts of the two.

An early stop is the desired response to input the engine cannot handle. A silent error is the worst, because nothing tells the reader to doubt the result. A late failure wastes computation and often leaves the caller with no way forward.

## How to run it

1. **Vary the input, not the code.** On a small registered dataset, run the engine without a model: call `find`, `run` and `compose` through the API on a copy of the dataset registration that differs in one respect. Leave the original data and registration untouched. Record the plan page, the reply, the receipt, the wall time and the outcome class.
2. **Replay what an agent would call.** Take the `find`, `run` and `compose` calls from real traces, with their parameters, order and retries, and replay them against the variant.
3. **Reconcile statements with data.** The definition of each measure against the template default; each card sentence against its table; the short page text against the data it describes; each registered source against the original script.
4. **Review for generality.** Search the asset directory for sample names, condition names, dataset names, chromosome names and the wording of any evaluation question ([Checklist](checklist.md)).
5. **Turn each finding into a test or a check.** A fix for one case is not enough; find the general cause and make the repair general. Test logic only, not the machine.

Cover every measure family once: each question template once with default parameters, each family once through `compose`, and once through `find`. The input variations are then crossed with the families they make sense for.

## Input variations

Make each variation by editing a copy of the registration or by changing one call parameter.

| Variation | How to make it | What it exposes |
| --- | --- | --- |
| Chromosome names without a `chr` prefix | Use a dataset whose matrices have none | Assembly tables and lookups by chromosome name |
| The user's chromosome name differs from the matrix's | Pass `chroms` or a region written with or without the prefix | Compile-time chromosome checks; a lookup that finds nothing |
| An external set (peaks, loops, genes) spells chromosomes differently | Replace the registered file with a copy that drops the prefix | Name alignment on import; empty overlaps counted as real |
| One replicate per condition | Use data with one, or exclude samples | Minimum counts, noise ruler, per-replicate columns |
| One control replicate | Exclude one control replicate | The ruler; whether the card says no noise could be estimated |
| One pooled sample for the whole dataset | Keep only one merged sample | Grouping, evidence statements |
| Samples with no condition | Delete `condition` in the registration copy | Registration validation; KeyError on opening |
| Swapped labels | Exchange the condition of a control and a treated replicate | The grouping check and the statements about replicate agreement |
| External set with no assembly | Delete the set's assembly in the registration copy | Import behavior and the prompt to verify coordinates |
| External set with a different assembly than the matrices | Change the declared assembly | Early stop with the versions on both sides |
| Wrong coordinates | Shift the set by a large offset, or use a set from another assembly | Out-of-range features; overlap falling to the random level; a check that coordinates and version match |
| A resolution the data lacks | Ask for a `bin_size` no sample has | Early stop and the list of available resolutions |
| Very few features | Keep about ten peaks or loops | Statements on thin evidence; counts; rates |
| Very shallow data | Point the registration at a copy downsampled to a few percent | Not-evaluable results, empty tables, balancing that fails to converge |
| Only some chromosomes | Pass `chroms` with one chromosome, and one the matrix lacks | Whether the narrower scope is said; compile-time check against the assembly |
| Delivery directory already holds files | Run two calls into the same directory | Overwrites, merged files |
| Existing results in the input | Supply loops, boundaries or peaks already called | That they are used directly and not recomputed |
| A matrix in a different format | Register a Juicer dense matrix or `.hic` | The compile-time format check ([Writing operators](operators.md)) |

## What the findings looked like

Repairs that came out of this method, and the general rule each one gave:

- **Mismatched external sets passed silently.** A set with a shifted or foreign-assembly coordinate system completed and flipped verdicts. The rule: compare the declared assembly on import (mismatch is an early stop), align chromosome names, stop on features past the chromosome end, and warn on the card when overlap falls to the random level. See `tests/core/engine/test_input_checks.py` and `test_chromosome_spelling.py`.
- **A parameter that nothing reads.** A template parameter with no consuming step was accepted and then listed as a "used value". The rule: a static check over the whole library for parameters no step consumes, and a reply that lists them apart (`tests/core/engine/test_parameter_checks.py`).
- **A region or viewpoint with a bad chromosome name** failed at the plotting step. The rule: such parameters have their own types and are checked at compile time with the same checks as `chroms`.
- **A missing value printed as 0.** With one control replicate the table held NaN and the card said "0, 0, 0". The rule: a missing value is always written as "cannot be estimated" with its reason, never as 0, never dropped silently, and a test feeds the count quantities only missing values (`tests/core/engine/test_empty_and_missing_data.py`).
- **A card that contradicted its table**, or text that named a branch that did not run. The rule: every sentence on a card is generated from the table and the receipt.
- **A single-sample input stopped partway** with a message written for the template author. The rule: the measure declares its prerequisites and the compiler judges them; an empty input returns a table with headers, and a stop reply is a readable page (`tests/core/engine/test_empty_and_missing_data.py`).

## Checklist

1. Each family has been run on at least the variations that apply to it.
2. Every run has a normal-input reference and is sorted into one of the four classes.
3. Every silent error and late failure has a general fix and a test.
4. Messages in early stops name something the caller can change.
5. The test checks logic, not the machine.
