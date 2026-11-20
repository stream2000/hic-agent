---
title: From a saved run to a library asset
status: current
source: "src/hicagent/library/load.py (query_status); src/hicagent/api.py (saving, defines); docs/reference/delivery-and-save.md"
---

# From a saved run to a library asset

A flow that ran to completion is saved in the workspace's writable layer, so the next request in that workspace can
match it. Promotion is the review that turns such a saved flow into an asset of a shared set.

## What the engine does by itself

- **Saving.** A query file or composition that compiled, computed and delivered is saved under the workspace's
  `local/queries/<name>/`, with a run record (dataset, parameters with their sources, input objects, output hashes).
  Scripts the agent wrote are saved with it, unreviewed ([delivery and save](../../reference/delivery-and-save.md)).
- **Status.** The engine computes a template's status from its content: `candidate` until its current version has
  run, then `ran`; `shipped` for a template of an enabled set; `reviewed` only when its `review.yaml` records a
  passing review of exactly this version ([tests and environment](../../reference/tests-and-env.md#template-status)).
  Changing the template, an operator or a script it uses changes the version, so the status goes back.
- **Workspace measures.** A flow script with `defines` publishes a measure revision in the workspace; the receipt
  names the revision and its frozen source ([workspace candidate
  measures](../../reference/delivery-and-save.md#workspace-candidate-measures)).

## What a reviewer checks before an asset enters a set

1. List every computation the source run performed and the phrase of the request it answers. Leave debugging
   residue, extra sensitivity runs and format conversion out of the default path; put needed sensitivity analyses
   behind switches that are off by default.
2. Map each step to an existing operator ([writing operators](operators.md)). Add an operator only for a general
   computation that is missing, with its parameters, columns and method provenance. Keep calculations and
   threshold-based verdicts apart.
3. Ask the engine with the original request and find the closest template. If only parameters or switches differ,
   extend it; a new template is for a new class of requests.
4. Turn fixed windows, seeds, tolerances and sample roles into parameters or switches, each with a default that has a
   stated basis. A measure's parameters follow the [measure parameter rules](../../reference/measure-parameters.md):
   each has a level and a source, and a new measure has a golden reference.
5. Run the candidate with the source run's parameters and compare each conclusion; explain every difference as a
   changed definition or a bug.
6. Run it on another dataset, from an empty workspace and without an agent, and confirm it works by changing
   parameters alone.
7. Check that the template's steps are operators, that its outline fits on one screen, and that no script hides the
   whole request.

Remove sample names, condition names, paths, evaluation ids and fixed narratives; keep the scientific computation.
The library holds only what real users will reuse: no user data, no published conclusions, nothing written for one
evaluation question.
