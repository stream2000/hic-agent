---
title: Open evaluation questions
status: current
source: "lab evaluation mainline, settled conventions and open questions (de-quoted); freeze issue list, evaluation section"
---

# Open evaluation questions

How to make "more accurate" measurable is the main open problem of the evaluation. "Cheaper" is easy to measure; "more accurate" is not. Questions that name a well-known paper's direction can be answered without looking at the data; questions that ask for a number get numbers that move with the method and are hard to judge right or wrong; and comparing only time and cost rewards the arm that answers from memory or skips a sub-question.

This page lists what is settled and what is still open. Settled conventions are already reflected in [judging.md](judging.md), [verify-questions.md](verify-questions.md) and [long-chains.md](long-chains.md); the open questions are not answered by any page yet.

## Settled conventions

**Every question starts from a reference solution.**

1. Each question has a reference solution: a scientifically sound method written as a runnable script that delivers explicit products. Its source (the paper, a standard tool or a lab pipeline) is recorded. The script is independent of the assets: it imports neither `hicagent` nor `assets`.
2. The key products are defined when the question is written: the few tables or figures of the reference solution that directly give the conclusion (a per-sample table of the main quantity, an effect table with units, ratio tables, the control ruler).
3. Judging looks at two things: whether the conclusion is broadly right (direction and magnitude against the reference values and tolerances), and whether the delivered products suffice to support it (does the delivery contain the equivalent of each key product, with units and the ruler stated). A right conclusion with insufficient products is not a complete pass.
4. The reference solution is decomposed into parts (reference sets, per-sample quantities, effects, derived decision quantities, quality control), each matched to a defined measure and marked present, missing, computed wrongly or delivered with a defect. Missing parts are what the library must add.
5. A combination of parts that holds for a whole class of questions (for example any series ordered by time or dose) is saved as a question template that says which judgments it answers and which quantities are its main evidence.
6. Multi-step analyses where one step depends on the previous step's result use the segmented question format: the agent continues from its own products of the previous segment.

**Reproduce the standard method first; support both uses.**

1. No new questions with planted effects on simulated data: an effect planted strongly enough to avoid false calls holds under every legal method, so they cannot tell methods apart, and their answer is not the product of any real analysis.
2. First, reproduce a paper's standard method and deliver its standard products (verify questions): real data and the paper's standard workflow, judged on following the method and on matching the paper's products within tolerances ([verify-questions.md](verify-questions.md)).
3. Both uses of the library are supported and evaluated separately: **verify**, a workflow designed and checked against known products, run as it is with few open parameters; and **open analysis**, where users combine standard measures in their own words and the engine computes them by their definitions and runs their checks.
4. Tool versions follow the latest available release; everything else follows the paper. When today's software differs from the paper's, the reference uses the latest version as the standard product and reports how far the authors' saved older results are from it. Definitions, parameters, thresholds, inputs and steps follow the paper; steps the paper does not describe fully follow the authors' scripts.
5. Judging reports stability by default, in three layers (choice, algorithm, product), for three runs per arm ([judging.md](judging.md)).

## Open questions

### What to measure

1. What does "more accurate" mean: a right conclusion, solid evidence, or both? Which of these makes an analysis trustworthy for a user?
2. If the plan is right, is the conclusion necessarily right? What lies between a right plan and a right conclusion?

### Questions

3. What kind of question cannot be answered right without the data, yet does not penalise another reasonable method? How can "no answering from memory" and "no false wrong" be satisfied at once?
4. What is the minimum evidence for a solid conclusion? Who sets it, by what consensus, and how fine can it be before it prescribes the method to the agent?
5. Which data should questions be built on? Small slices are noisy; altered data (for example swapped labels) may be unfair or read as "something is wrong with the data"; can unpublished data be used?
6. How is a question set organised: which chain first, how many questions per scenario, how development and held-out sets are split, and when the set is frozen?

### Judging

7. Which parts can a program judge, and which need a model? How are model-judging criteria written and calibrated so that judging does not drift back to "it sounds reasonable"?
8. How does the evaluation side independently recompute the method and parameters an agent reports? How are incomplete reports scored? How many common methods must the references cover?
9. How is completeness reported together with time and cost, so that doing less cannot look faster?
10. How are the reference answers themselves validated? Could they share an error with the library they are compared against?

### Interaction and parity

11. When is each segment judged, by whom, and from which artefacts?
12. What may the simulated user answer, and what not? How is it scored when the agent should ask or should refuse?
13. How is the "previous" context made equal between arms on the second request? The coding agent carries scripts; the engine side carries run history and the writable layer. Are these comparable in information?

### Reporting

14. At what granularity are results reported: scenario, family of conclusions, paired difference? How many repeats, and how is a pending judgment reported? At what point can "more accurate" be claimed?

### Conditions of comparison

15. Translating the arms' preambles and the question texts into English changes what the agents under test see. English versions are a new experimental condition; results obtained before the translation are not pooled with results after it.
