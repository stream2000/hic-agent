---
title: Attaching checks to the steps that use them
status: current
source: "docs/reference/checks.md (library checks); development notes (not public); assets/checks/*; assets/operators/*.yaml (checks:); types/ (combine_checks)"
---

# Attaching checks to the steps that use them

A check is an asset that judges facts about a step's inputs or outputs and either lets the run continue or stops it with a hint. This page is about where to attach a check and how to prove it works. The manifest and the judging function are in the [Checks reference](../../reference/checks.md); the reasoning behind check semantics is in [Check semantics](../../design/checks.md).

## What a check may decide

- **Stop only on a measured mismatch.** A check stops a run only when it read the facts and they do not meet the requirement. Missing facts, an input the check does not apply to, or an error in the check itself end as *unchecked*: the run continues and the receipt says which check did not run and why. Every unneeded stop is a reason for an agent to leave the engine.
- **No threshold without a basis.** If the verdict would depend on a number you cannot source, do not write a check. Have the operator return the measurement as a statistic and list it under `report`, so the reader sees it.
- **A check that passes whatever the data looks like is not a check.** Before writing one, ask what input would make it fail. A merge check that says "can be merged" when every sample carries the same condition label is an example of a check that cannot fail on the wrong input.
- **Report-only is not enough for a known failure.** If a measured abnormality makes the result wrong, make it a mismatch with a hint. The compartment-axis check catches a supplied PC1 with nonpositive Spearman correlation with GC. For a computed axis it reports the chosen ranks and weakest measured correlation.

## Attach the check to the step that is actually used

Checks are not listed in a query. They are attached to operators and to types, and the compiler places them. Attach each check to the steps the main path of the shipped questions uses. A check attached only to a path no question takes never fires.

**On an operator**, in its registration:

```yaml
    checks:
      - {check: rebalance_like, 'on': [matrix, like], after: true}
      - {check: depth_draw_thinned, 'on': [matrix], after: step}
```

- `on` lists the input slots (or, with `after`, output slots too; outputs win name conflicts) the check reads. Write `'on'` in quotes in YAML. If an optional input in `on` is absent, the check is skipped.
- With no `after`, the check runs before the step, on its inputs.
- `after: true` runs it after each job, on that job's outputs and inputs.
- `after: step` runs it once after all jobs of the step, with each name standing for all the job's objects. Use it when the judgment needs every job at once, for example whether a downsampling step thinned any sample.

**On a type**, with `combine_checks` in `types/`. Any step that reads at least two objects from inputs carrying the type gets the checks listed there. The shipped types carry `reference_consistent` (shared chromosome lengths agree) and `bins_consistent` (inputs share one resolution). A step that deliberately combines resolutions, such as a delivery or summary table, sets `combine_checks: []` on the operator or script step to keep only the checks it lists.

The checks shipped in `assets/sets/core/checks/` and where they are attached:

| Check | Judges | Attached to |
| --- | --- | --- |
| `reference_consistent` | Shared chromosomes have the same lengths across inputs | types (`combine_checks`) |
| `bins_consistent` | Inputs share the same resolution | types (`combine_checks`) |
| `pc1_orientation` | Spearman orientation with GC or gene density per region | `compartment_call`, `compartment_external_track` (after each job), `reference_drf_profiles` |
| `expected_matches` | The expected table matches the matrix that consumes it | `saddle` |
| `loop_expected_matches` | The expected table used for loop calling matches the matrix | `call_loops` |
| `rebalance_like` | Rebalancing parameters equal those recorded on the `like` matrix's weight column | `rebalance_matrix` (after each job) |
| `shared_cutoff_used` | With a shared threshold wired, every boundary call used it | `call_boundaries` (after each job) |
| `depth_draw_thinned` | A draw step thinned at least one sample and region | `downsample_matrix` (after the step) |
| `depth_draw_common_target` | All draws use the same reference set, so samples reach the same depth | `downsample_matrix` (after the step) |

## One trap case per check

Every check ships a `tests/cases.yaml` with these cases, and the check's manifest points at it (`tests: {trap, twins, hint_replay}`):

- **Trap.** Inputs that must produce a mismatch carrying the registered hint. Build it from a real way the check's failure occurs. For `depth_draw_thinned` the trap is a draw where each matrix is drawn to its own depth, so nothing is thinned.
- **Hint followed (`replay`).** The same inputs after doing exactly what the hint says. This must pass. If you cannot follow the hint with this template's parameters, the hint is wrong.
- **Twin.** A near-identical input that is fine and must pass, so the check does not stop legitimate runs. For `depth_draw_thinned` the twin is a given target depth that thins only one region of one sample, which is enough.
- **Missing facts.** With none of the facts the check reads, the result must be unchecked, not a mismatch.

A hint is one sentence that tells the caller how to rerun with this template's own parameters and inputs ("rerun without `reference_set`", "set `bin_size` to a shared resolution"). A parameter fixed as a literal in the template cannot appear in a hint; the hint then says another template is needed. Names in braces in a hint are replaced at compile time with the template's parameter and input names; when a check is attached in several places with different bindings, write the template parameter names directly.

Put the trap in the same change as the check. A check without a trap case, or whose trap case is not run, has no evidence that it fires.

## Early or late failure

Put the check where the failure costs least.

- **Before the step**, on registered inputs, when the fact is known from the identity records: assembly, resolution, matrix format, which condition a reference set was called on. A mismatch then stops the run with status `needs_input` before anything is computed, and the hint says what to change.
- **After a job or step** only when the judgment needs the output: whether balancing followed the recorded parameters, whether an orientation rule held for each computed track, whether anything was actually downsampled. A mismatch stops the run at that check, skips later steps and keeps the results already registered.
- **Make an expensive late failure an early one.** A step that runs for many minutes and then fails on an input problem that was knowable at compile time is a defect in the assets. The map-format rule is the model: each operator declares `matrix_formats`, and the compiler refuses an unsupported format before any step runs ([Writing operators](operators.md)). When a late failure appears, ask whether a fact available before the run could have predicted it, and move the check there.
- **Compare an object id with `facts.same_object(a, b)`, not `==`.** An id carries the reuse key of the step that made the object; a step recomputed under a new version can make identical content under a new id while a step downstream, reused by content, still holds facts naming the old id. `same_object` is true for equal ids or equal content hashes (`expected_matches` reads `source_matrix` this way).
- **Place it where it can see both sides.** A check that compares a table with the matrix that consumes it reads both inputs of the consuming step (`expected_matches` on `saddle`), not one of them.

A mismatch can be accepted by the caller (`accept: [check name]`); the run continues and the answer says what was accepted and what that means for the conclusion. Write `if_accepted` in the manifest for any check where acceptance changes how a conclusion should be read.

## Checklist

1. Every check sits on a step the shipped questions use, and I can name the question and the step.
2. Each check has a trap, a hint-replay, a twin and a missing-facts case, and they run in the tests ([Checks reference](../../reference/checks.md)).
3. The hint can be done with the template's parameters.
4. The check stops only on measured mismatch; a threshold without a basis is a reported statistic instead.
5. The check is as early as the facts allow.
6. The check could fail on wrong input; it does not pass for every data shape.
