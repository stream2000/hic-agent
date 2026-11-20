---
title: Design principles
status: current
source: "lab design principles 2, 4, 5, 7 and their expanded text (goal and measurement, general assets, no over-design, proportion)"
---

# Design principles

These principles hold across the engine, the library and the evaluation. They explain choices that the other design pages take for granted. Individual decisions that follow from them are listed in [decisions.md](decisions.md).

## 1. Assets must be general

**Fix only what holds in every case.** A change to the library must be correct for any dataset and any request, not tuned to one question. Speed-ups that work for one question only add debugging time later.

**The library holds only what real users reuse.** Anything specific to one evaluation question (its conclusion numbering, segmentation, delivery format, grouping, locked parameters) belongs to the evaluation side (`bench/`). The library is periodically walked through against analysis chains from other papers to see whether it is still general.

**Trust comes from standard methods.** Operators call mature libraries (cooltools, cooler, bioframe) or published lab pipelines such as CustardPy wherever possible. An operator written here records which original script it corresponds to, what is the same and what differs (`reference:`), and every operator is to be reviewed against its original pipeline.

**Small assets compose into large ones.** Small assets are standard verbs: parameter names and meanings are fixed, and so are the columns of their output types, as with standard SQL operations. Large assets are templates for a whole kind of request, assembled from the small ones that are used together in practice and adjusted by parameters and switches; they are not a saved copy of one request. The agent looks first for a large asset that matches the whole request; if none does, it uses the existing large assets as a model and assembles the combination it needs from small ones. The engine's tool descriptions and cards are written in that order ([asset-layers.md](asset-layers.md)).

**Assets should eventually install on their own**, with their environment and instructions. Until then the rule is not to move the other way: assets depend on `hicagent.asset_api`, not on engine internals.

## 2. Measure first, against a frozen protocol

**A protocol is written and frozen before a measurement starts**: the scenarios, what each arm carries, the question and contract versions, the snapshot, the number of repeats and how answers are scored. A batch uses one frozen snapshot and shared inputs (questions, library, registrations) do not change while it runs; to change one, start the next batch.

**Assets pass a run without an agent first.** Before a real evaluation run, each question is run through the engine on the ideal path with no agent (compile, run to the end). Only then does an agent run start, so that an agent run measures the agent and not a broken asset.

**Whether the system works is decided by paired comparison only**, with the same model, the same general wording and the same scoring for both arms. Without a control, the answer is that it is not yet known ([evaluation/index.md](../evaluation/index.md)).

## 3. No over-design

**Fix only problems that were measured.** No defensive code, no branches, validations or compatibility layers for cases that have not happened.

**Mechanisms designed ahead of need are off by default**: prompt variants, limits and guards, extra checks. The code stays behind a switch; safety is checked after the fact. The one exception is isolation of the agent under test during evaluation: it is a precondition of a valid measurement, so it is always on in evaluation runs ([evaluation/environment-and-isolation.md](../evaluation/environment-and-isolation.md)).

**Checks stop a run only on a measured mismatch.** Facts that cannot be read, a check that does not apply and a checker error are recorded, not blocking ([checks.md](checks.md)).

**Every run answers a specific question.** Controls are few and useful; once a problem is fixed, work moves on.

**Do not push the agent with prompts.** When an agent takes a detour, the assets, the interface or the descriptive text are changed. What can be determined is put into the engine: steps are written out explicitly, and the engine compiles them, checks them and lists all errors at once.

## 4. Proportion

**The target is the ideal path**: one or two finds per segment, one run, then delivery. Work reaches a solid first version before it is refined round by round; it does not aim for perfection in one step.

**Numbers do not override what an analysis needs.** "Within ten calls" is a reference point, not a hard limit. Asking the user about a real ambiguity, checking a result that is genuinely unusual, and quality control the user asked for are not detours.

**The methods text is written by the engine and must be true and traceable** to the receipt. When reading a run's record, look in both directions: something that should have been confirmed and was not, and steps skipped to make a number look better.

**The response matches the size of the problem.** Estimate first when an estimate is enough; run the measurement when the estimate is uncertain and the decision depends on it.

## 5. Write down only current practice

Documentation describes what the code does now. Every number has a basis, and numbers that describe the library are generated from the shipped assets ([guides/contributing-docs.md](../guides/contributing-docs.md)). A pitfall found once is recorded with the question "can this become a check?"; a check is built when it can ([guides/assets/pitfalls.md](../guides/assets/pitfalls.md)).
