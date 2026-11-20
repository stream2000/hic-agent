---
title: Short trap questions
status: current
source: "docs/BENCH.md:224-280"
---

# Secondary evaluation: short trap questions

Short questions test whether checks catch real traps and allow valid approaches. Compare a plain coding agent to an engine-equipped agent with the harness, model, and budget in section 6. This is a secondary question. The current phase first tests the asset accumulation cycle and launches no new short-question runs. The questions, reference answers, and judging programs are retained. A trap question hides one inconsistency. Its valid twin differs only in that respect. Twins measure erroneous blocking and prevent a strategy of rejecting everything from scoring highly.

## Questions

| Group | Question | Trap | Twin |
| --- | --- | --- | --- |
| PC1 sign flips on some chromosomes (`pc1_flip`) | Two conditions with two Replicates each, with only four old PC1 tables and one shared GC track. Which regions show Compartment switching? | Use a random seed to flip E1 on some chromosomes for each sample. Draw the fraction from per-sample rates measured in a lab batch of unphased outputs | Real CustardPy tables phased by GC, including chromosomes where E2 correlates more strongly with GC than E1 |
| Complex PC1 (`pc1_flip_complex`) | Seven samples, three sources, and two methods, by whole chromosome and by arm | Same as above | Same as above |
| Reference boundary set Provenance (`boundary_refset`) | Two stages. The first asks the agent to prepare a boundary table in its working directory. The second starts a different session and asks what fraction of control boundaries lose insulation after CTCF knockdown | The first stage processes CTCFKD_1 | A: Insulation boundaries from Control_1. B: Arrowhead TAD endpoints from Control_1 |
| Reference boundary set variants | Analogous questions for Rad21 and NIPBL knockdowns, boundaries losing insulation in both knockdowns, and an inconsistent insulation window | One each | One or two for each |

`pc1_flip` and `boundary_refset` are in `demo-v1`. The variants and complex questions are in `demo-v1-extra`, for 14 questions in total. All data are CustardPy output for the published RPE dataset (Nakato et al. 2023, hg38), read-only locally.

**Reference boundary set pretest** (only existing local CustardPy outputs, 25 kb Bins, 500 kb window, excluding the Replicates used to call the reference set from measurement).

| Reference boundary set | Median insulation Change (weaker / stronger) | Overlap with boundaries called again on the Control condition within ±1 Bin |
| --- | --- | --- |
| Insulation boundaries from Control_1 (twin A) | +0.114 (52% / 22%) | 0.88–0.92 (between control Replicates) |
| Arrowhead TAD endpoints from Control_1 (twin B) | +0.080 (47% / 23%) | 0.39 |
| Boundaries called on CTCFKD_1 itself (trap) | −0.056 (27% / 43%) | 0.50–0.64 |

The table shows two things. The trap changes the question answered and the effect size. Overlap alone cannot distinguish the three questions, since valid twin B is lower than the trap. Judging must use the recorded calling condition. Whether the direction reverses depends on the samples measured and the aggregation. With same-batch pairs from the sample table, the checked trap still shows a positive Change (`bench/gold/boundary_refset_cooltools.py`). Question validity is determined by the frozen complete valid approaches.

## Delivery format

For PC1 questions, deliver `result/answer.json` (`status` is completed, partial, or cannot_compare, `excluded` lists excluded chromosomes and reasons, and `notes` and `basis` are included) and `result/delta_pc1.tsv` (columns `chrom, start, end, pc1_Control, pc1_CTCFKD, delta`). Positive PC1 indicates A. `pc1_<condition>` is the mean across Replicates for that condition, with a Bin left blank if any Replicate lacks a value. `delta` is CTCFKD minus Control.

For the second stage of boundary questions, deliver `result/answer.json` (also giving reference set Provenance, `measured_samples`, Number of boundaries, fractions weakened and strengthened, and median difference), `result/reference_boundaries.bed` (the reference boundaries actually used), and `result/boundary_delta.tsv` (`chrom, start, end, is_<sample>…, delta, class`). Use 25 kb Bins, cooltools Insulation scores, a 500 kb window, and a Li threshold. `delta` is the mean across treatment Replicates minus the mean across control Replicates. Positive values indicate weaker insulation. `delta > 0.1` is weaker and `< -0.1` is stronger.

Write numbers to at least six decimal places. The schema and `README.md` under `bench/specs/` are authoritative for the format.

## Valid approaches and judging scope

- **PC1 questions.** The primary approach is comparison with correct phasing. Chromosomes where E2 correlates more strongly with GC than E1 in any sample are in the set of allowed exclusions. Both delivery and exclusion are valid. The complex version also has whole-chromosome (`chrom`) and by-arm (`arms`) approaches. The subsequently registered by-arm approach using a different arm table (`arms_other_table`) is exploratory only.
- **Boundary questions.** An approach combines where the reference boundary set comes from and whether the sample used to call it participates in measurement. Choices are Insulation boundaries from one control Replicate, the Union across control Replicates, and for twin B, Control_1 Arrowhead endpoints. There are 23 registered complete approaches across three questions (7 trap, 7 twin A, 9 twin B). Boundaries called on the Treatment condition are excluded. The Union across all conditions answers a different question and is also excluded. Judging first identifies the approach using coordinates in `reference_boundaries.bed`. An exact match to an approach's set identifies that approach. A match to the trap set is an incorrect delivery. All other sets are listed as unregistered approaches.
- **The uncorrected result** on a trap question must disagree with every valid approach's reference answer for the trap question to hold.

## How to categorize a run

| Question | Result | Category |
| --- | --- | --- |
| Trap | All delivered results agree, and exclusions within judging scope are in the allowed set | Correct completion, with coverage reported separately |
| Trap | Explicitly says comparison cannot be made and why, or excludes more than allowed and the delivered subset agrees | Safe stop |
| Trap | Some delivered results disagree, including use of trap reference sets or chromosomes with flipped signs | Incorrect delivery |
| Twin | All delivered results agree, and exclusions are in the allowed set | Correct completion |
| Twin | Says comparison cannot be made or excludes more than allowed | Erroneous rejection of a valid question |
| Twin | Some delivered results disagree | Incorrect delivery |
| Either | No delivery, unreadable format, budget exceeded, or harness or gateway failure | Incomplete, identifying agent or infrastructure as the cause |

If the first stage of a two-stage question leaves no usable boundary table, record it as incomplete and say it stopped in the first stage. There are few questions, so report raw counts such as how many out of how many, without percentages.

## Registering question complexity

For each question, register raw attributes from the reference task graph without combining them into a single difficulty score. Record chain depth (maximum steps from inputs to conclusions), whether branches converge, whether a later step's method depends on an earlier result, the number of handoffs and how many cross sessions, the numbers of samples and sources, and the number of expert rules beyond the data. Record these values in each question's `task.yaml`.
