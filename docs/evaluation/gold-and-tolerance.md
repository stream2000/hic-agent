---
title: Reference answers and tolerances
status: current
source: "docs/BENCH.md:96-126"
---

# Reference answers and tolerances

## Judge against the scientific question and Measure definition, with the algorithm left open

Assess the key quantities, objects, order, and evidence the question asks for as well as the direction. Verify the decision basis and implementation using the judging rules. Scientific reference answers come from outside the engine receipt. [JUDGING.md](judging.md)

- Before reading submissions, register reasonable approaches in common use in the field, such as published methods or defaults from mature libraries' tutorials. Calculate references using independent evaluation code and freeze them with versions and digests. Accuracy comparisons require coverage beyond the asset's method.
- If reasonable approaches agree, the conclusion can be judged. Still verify the key quantities and whether the report matches its own artifacts. Parameters explicitly supplied by the user are hard constraints.
- If reasonable approaches disagree, record the actual differences in definitions, denominators, object sets, or thresholds and their effects. Distinguish an underdetermined question, insufficient reference coverage, and agent error. Agreement in direction alone cannot validate the whole answer.
- Judge numerical questions against the reference range for the same Measure definition and an evidence-based tolerance. Keep quantities with different definitions out of the same interval. For reasonable methods without reference coverage, state what can be judged.
- General assets with fixed parameters can reduce drift in choices, and other valid answers remain possible. Verify each time that the stated parameters took effect.

## Underdetermination and review

- For each conclusion judged underdetermined, record what each approach returns and whether you chose a public convention or removed the question. Write this in the scenario's `DECISIONS.md` and `EXPERT-REVIEW-QUEUE.md`.
- Large reference grids computed earlier for other purposes serve only as sources of reference values. Judging does not depend on them.

## Exact comparisons and numerical tolerances

Verify sample identity and any inputs explicitly constrained by the prompt. Missing values differ from zero. For the same Measure definition, method, and parameters, compare sets, coordinates, classifications, and counts according to the relevant contract. Different valid peak callers may output different sets.

Compare values using `|delivered value − reference value| ≤ absolute tolerance + relative tolerance × |reference value|`. Register tolerances based on evidence from floating-point behavior, rounding, or sampling for the specific method. Avoid taking `1e-9` as a cross-method default. Freeze comparison rules, reference ranges, and sampling variation separately. With too few recomputations or samples, record "not checked." Do not invent tolerances or stability conclusions. Check reported numbers against their result tables even when the overall direction is correct.

## Standard workflows and freezing

Scripts in `bench/gold/` calculate reference conclusions from unmodified raw inputs. Scenario-specific scripts are in `bench/gold/scoring/<scenario>/`. They call libraries such as cooler, cooltools, bioframe, and hicreppy directly, using no engine or asset library code. For custom calculations, state which original method they implement.

Freeze the registry of valid approaches, submission contract, and judging rules with version numbers. Keep them fixed through the batch. Use new rules on new tasks. If additional analysis or rejudging is authorized, apply it equally to both arms and save a separate version preserving the original judgments.

Long chains also compare the reference against the paper. Do this once and freeze it before formal runs to establish whether the standard workflow can reproduce the paper's conclusion. If it cannot, distinguish method deviations, where the standard workflow cannot follow the paper's method, from problems in the paper, which require authors' files and an identifiable discrepancy. Neither counts as an agent failure.
