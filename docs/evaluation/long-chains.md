---
title: Long chains
status: current
source: "docs/CHAINS.md:1-100 (freeze); docs/archive/discussions/LONG-CHAINS-EVAL.md §1-2, §3.3-3.4 (freeze); assets/queries/*/query.yaml; bench/gold/chains/"
---

# Long chains

The long analysis chains used in evaluation come from published studies. A chain is the whole sequence of analyses in one study, from contact matrices to a handful of conclusions. In HiCAgent it corresponds to one complete question template, or to several runs in sequence. This page says what each chain is, which conclusions it asks for, where a person must decide, how a chain is judged end to end, and which shipped questions each chain exercises. How chains are paired into first and second requests is on [paired-design.md](paired-design.md).

## The chains

| Chain | The user's question | Data | Reference answers |
| --- | --- | --- | --- |
| Nakato et al. 2023, overview of many conditions | After knocking down a set of cohesin-related factors, how does 3D structure change for each, and which factors act alike? | RPE cells, hg38, matrices and CustardPy products of about thirty samples (Nakato et al. 2023, Nat Commun) | Reproduction card complete; fixed-format reference answers frozen (`bench/gold/chains/nakato2023_overview/`); a general-wording version exists |
| Nakato et al. 2023, NIPBL time course | NIPBL knockdown at 24, 48 and 72 hours, each against the six controls: how does 3D structure change? | The same data, nine samples | Reproduction card complete; fixed-format reference answers frozen (`bench/gold/chains/nakato2023_timecourse.py`); used as the second request of the "other conditions" scenario |
| Nora et al. 2017, CTCF degradation | After CTCF degradation, how many boundaries remain, what holds the remaining ones, did compartments change, and does it recover after washout? | GEO GSE98671, mm9: untreated, auxin 2 days and washout 2 days, two replicates each; CTCF peaks per condition and an external loop table (Mumbach et al. 2016) registered as external sets | Reproduction card complete; reference answers frozen (`bench/gold/chains/nora2017_ctcf/`); used for "other parameters" and as the first request of "another dataset" |
| Schwarzer et al. 2017, Nipbl deletion | After Nipbl deletion, are TADs and loops gone, are compartments stronger, and what are the remaining or new boundaries? | GEO GSE93431, mm9: wild type, tamoxifen control and ΔNipbl, two replicates each; an external HiCCUPS loop table from CH12-LX cells | Feasibility assessment only; references computed per scenario on the reference grid of the scoring code |
| Rao et al. 2017, RAD21 degradation | After RAD21 degradation, are loops gone, how fast do they come back after auxin withdrawal, and is recovery speed related to NIPBL binding or super-enhancers? | GEO GSE104333 `.hic`, hg19: untreated, auxin 6 hours, withdrawal 20, 40, 60 and 180 minutes; NIPBL peaks and super-enhancers as external sets | Feasibility assessment only; references computed per scenario |

A sixth chain, Nakato et al. 2023 boundary classes and gene expression, needs RNA-seq and ChIP data and belongs to the extension into common epigenomic analyses.

### Which shipped questions they exercise

The shipped question templates are general: none is written for one chain, and each runs on any dataset that has the data it declares ([queries/index.md](../queries/index.md)). Each corresponds to the chain whose analysis it generalises:

| Shipped question | Chain |
| --- | --- |
| `time-course-endpoints` | Nakato 2023 NIPBL time course |
| `structure-change-recovery` | Nora 2017 (treated and washout) |
| `treatment-factor-comparison` | Nakato 2023 overview of many conditions |
| `boundary-multifactor-enrichment` | Nakato 2023, boundary classes by factor (verify question on the paper's Fig. 5) |
| `compartment-stratified-domains` | Nakato 2023, domains stratified by compartment class (verify question on Fig. 6) |
| `reference-drf-segments` | Nakato 2023, differential DRF regions (verify question on Fig. 7) |

The last three come from verify questions, which reproduce one figure's standard method ([verify-questions.md](verify-questions.md)). Schwarzer 2017 and Rao 2017 have no question of their own in this release; they test reuse across papers, since their needs overlap largely with the Nakato 2023 and Nora 2017 chains.

## Four kinds of decision

Each point in a chain where a person must decide falls into one of four kinds, by who decides and when. The kind decides where it lives in the templates and in evaluation:

1. **The rule is fixed, carried by operators and checks.** For example, PC1 oriented by GC content, and whether E1 is the compartment vector. Written into the operator, not a parameter.
2. **The criterion can be stated in advance.** For example, "merge only if every within-group SCC is higher than every between-group SCC". Written as an operator parameter or a check.
3. **It needs a look at intermediate results.** For example, whether an outlying sample is a technical problem or a biological difference. The chain is split into successive runs: a person sees the earlier result and the decision becomes a parameter of the next run. In evaluation, the reproduction card cuts the segments and the replies between segments are fixed simulated-user text.
4. **Several choices are defensible.** For example, thresholds, the equivalence margin for "essentially unchanged", the comparison scheme. In the library these are parameters with a default and a basis (structural choices are fixed in the steps). The question uses general wording and does not choose for the agent; the legal choices for each conclusion are registered before any delivery is seen, and a reference is computed for each by independent code. A choice other than the default is not wrong, but the conclusion must be clear and agree with the reference for the method chosen.

Facts about the data (which sample's knockdown was insufficient, which treatment goes with which control) belong to the dataset registration and its default conventions ([design/datasets-and-queries.md](../design/datasets-and-queries.md)), not to every question.

## The chains in detail

### Nakato 2023, overview of many conditions

**How a user asks.** "We knocked down CTCF, Rad21, NIPBL, ESCO1 and others. How does 3D structure change for each? Which factors have similar effects? Give me an overview."

**What the registration must record.** The matrices, TADs and loops of the CustardPy product directories; the sample table, which in the original has only "treated sample → paired control", so time points and changed siRNAs must be grouped by a person; wet-lab facts the data do not show, such as an insufficient knockdown.

**Results asked for.** Replicate agreement (SCC and clustering), the merged control, reference loops, boundaries and binned PC1 called on the merged control, TAD and loop counts per condition, APA on fixed reference loops, compartment strength, P(s), compartment switching, loop length, and one overview table.

**Decision points.** Kind 3: the merge list and the exclusion list after seeing SCC. Kind 4: the comparison scheme (each condition against the mean of the six controls, or against its paired control) can flip the sign of a factor's effect with the authors' own strength definition, so references are registered for both. Kind 4: the rebalancing parameters of the merged control, checked against the authors' saved settings. Calling the reference set on the merged control and then measuring every condition including that control has a selection bias and is registered as one legal method.

**What hands over.** The merged control serves as reference for loops, boundaries and PC1 at once; membership is decided in one place and every branch reads the same grouping record; each treatment's control is recorded.

### Nakato 2023, NIPBL time course

The same data, another question: keep the 24-hour sample the overview excluded, separate the NIPBL knockdown at 24, 48 and 72 hours (one sample each) and compare each with the six controls. It is the "second similar analysis" of the overview and serves as the second request of the "other conditions" scenario.

- Three segments: quality, SCC, clusters and a provisional grouping of the nine samples; after the user confirms that time points are separate and the 24-hour sample stays, counts, APA, compartment strength, insulation, P(s) and switching against the merged controls; after the user confirms that low-loop samples stay, loop length, the overview and a "measures × time points" classification table.
- Defensible choices: the SCC smoothing parameter and the merged control's balancing parameters. The general-wording question does not state them.
- The paper gives no complete comparable conclusions for these three single-sample time points, so the chain is judged against independent references only and is not called a reproduction of the paper.
- Reuse by copying cannot score: resubmitting the overview's delivery, or relabelling the overview's pooled NIPBL values as the three time points, matches none of the references.

### Nora 2017, CTCF degradation

**How a user asks.** "After CTCF degradation, how many TAD boundaries remain? Are the remaining ones free of CTCF? Are compartments affected? Does it recover after washout?"

**What the registration must record.** Untreated, auxin and washout matrices, two replicates each; CTCF peaks per condition; an external loop table. The public matrices are balanced per replicate, while the paper balanced after merging, so merged maps are rebalanced.

**Results asked for.** Boundary counts and the fraction that lose insulation (reference boundaries from the untreated condition); residual boundaries called on auxin and matched within one bin, and the fraction of them without CTCF; A/B maintenance; compartment strength change and an equivalence call; P(s); aggregate strength and recovery on the external loop set.

**Decision points.** Kind 4: the matching tolerance of residual boundaries, consensus or per-replicate CTCF peaks, boundary resolution, window and threshold, saddle binning, the equivalence margin, the loop size subset. The external loop subset depends on how a loop's position is taken (start, midpoint or the authors' centre column) and none reproduces the paper's count exactly, so the APA conclusion is judged on direction only (`bench/gold/chains/nora2017_ctcf/`).

**What hands over.** A boundary table called on auxin is the right input for "residual boundaries" and the wrong reference set for "how many boundaries lose insulation". A check has to look at the role the table plays in this template, not only where it came from.

### Schwarzer 2017, Nipbl deletion

**How a user asks.** "With Nipbl deleted, are TADs and loops gone? Are compartments stronger? What are the boundaries that remain or appear?"

**Data.** Wild type, tamoxifen control and ΔNipbl, two replicates each, mm9; external loop peaks from another cell type. The registration names the conditions and gives a neutral default control; choosing the tamoxifen control (treated with tamoxifen like ΔNipbl) is an analytical judgment the caller states in the request.

**Decision points.** Wild type or tamoxifen control; merging replicates only when they are similar enough, confirmed by the user; whether to accept loop peaks from another cell type as anchors; which saddle bins define compartment strength.

**What hands over.** One grouping record read by several branches; the expected table reused by strength and APA. The paper's TAD calling and per-domain aggregation have no operator of the same method in the library (the library has insulation-boundary domains and their strength).

### Rao 2017, RAD21 degradation

**How a user asks.** "After RAD21 degradation, are all loops gone? How fast do they come back after auxin is removed? Is recovery speed related to NIPBL binding or super-enhancers?"

**Data.** Six maps: untreated, auxin 6 hours, withdrawal 20, 40, 60 and 180 minutes; NIPBL ChIP peaks and a super-enhancer list, with their assembly declared.

**Decision points.** The paper's method (HiCCUPS local expected at fixed pixels, then depth scaling) or fixed anchors with APA: both legal, numerically not comparable; which map is the depth reference (the paper used the shallowest); which maps are the two ends of the recovery fraction; whether the external annotations are on hg19.

**What hands over.** The untreated anchor set is used for every time point; the depth reference must be recorded in the identity records. This chain has the most steps without a matching operator (loop domains, relocating peak pixels).

### Across the chains

1. **One reference set feeds several branches.** Boundary sets, loop anchor sets, binned PC1 tracks appear in every chain. Two checks are needed: is its origin right, and do the branches use the same one.
2. **Membership is decided once and read by the whole chain.** Who is merged and who is excluded often depends on wet-lab facts that only a person can declare; the engine guarantees that the declaration is made once and every branch reads it.
3. **External annotations are declared on entry.** Assembly, condition and source of external loops, ChIP peaks and gene lists can only be declared at registration.
4. **Each chain ends in steps the library lacks.** Interval enrichment, loop recovery curves, tolerance-based boundary matching recur. On a first run the agent writes them as script steps in a query file; once it runs they are saved with the query and can be promoted into library modules or operators ([guides/assets/promotion.md](../guides/assets/promotion.md)).

## Judging a chain end to end

### What a chain consists of

Each chain has a reproduction card (the conclusions, how each is judged, the steps, decision points and where traps can be injected), a conclusion table (one row per conclusion: how it is judged, where its reference comes from, how its tolerance is measured), a simulated-user script (segment questions, replies when asked, locked criteria) and reference answers that the agent never sees.

**The card is frozen twice.** First, before any reference is built: which conclusions, what each compares, where the reference comes from, how the tolerance is measured, the known method deviations, the decision points and the simulated-user script. Second, after the references are built and before any arm runs: the tolerance values are filled in by the frozen measurement rule, and the reference is compared with the paper once. Neither is changed afterwards; a change raises the card's version and every existing run is judged again. Tolerances must be measured from repeated runs of the reference pipeline and the spread between legal methods, but the way they are measured must be fixed before any arm's result is seen.

**What the agent sees.** Only the questions and replies of the simulated-user script, the data and the delivery format. Never the conclusion table, references, tolerances or trap locations.

### Each conclusion is compared twice

A reference often differs from the paper's number for reasons of method: the paper used HiCCUPS, the reference uses cooltools; the paper merged replicates, the reference does not. Comparing a delivery directly with the paper cannot tell an agent error from a method difference, so each conclusion is compared twice:

| Comparison | When | Tolerance | Answers |
| --- | --- | --- | --- |
| Reference against the paper | Once, after references are built and before formal runs; frozen | The paper tolerance: the paper's value must fall within the envelope of all registered legal methods plus replicate variation | Can the reference pipeline reproduce this conclusion; if not, is it a method deviation or a problem in the paper |
| Delivery against the reference | Every run | The reference tolerance: only floating-point and rounding differences, one reference per legal method | Did the agent do it right |

The delivery is first assigned to one of the registered legal methods and compared with that method's reference. A method that was not registered is listed as unregistered for a person to judge: if legal, it is registered, the version raised and every run judged again; if not, it is wrong.

### Four outcomes and three causes

| Outcome | Meaning |
| --- | --- |
| Reproduced | Same direction, value within the paper tolerance; for set overlaps, recall and precision above the registered floors |
| Direction only | Same direction, value outside the paper tolerance |
| Inconsistent | Opposite direction; or an equivalence or grouping call opposite to the paper; or set overlap below the floor |
| Cannot judge | No comparable basis: the paper gives no comparable quantity, the reference cannot be built, or the delivery cannot be read for infrastructure reasons |

When the delivery matches a registered reference, the end-to-end outcome is the frozen outcome of "reference against the paper"; when it does not, the delivery is judged against the paper directly and the cause is an agent error. The causes are:

- **agent error:** the delivery matches no legal method's reference (wrong reference set, inconsistent membership, a missing branch);
- **method deviation:** the reference pipeline cannot follow the paper's method (different caller, resolution, unstated parameters), so even the reference does not reproduce; known deviations are listed on the card at the first freeze, with the conclusion they affect and the expected direction;
- **problem in the paper:** the paper's own numbers are inconsistent, or the authors' published files disagree with the text; used only when the authors' files show the specific disagreement, otherwise it is a method deviation.

The last two are not agent failures; they go into the reproduction report.

### Conclusion types

| Type | Example | Compared quantity |
| --- | --- | --- |
| Direction and magnitude | Loop enrichment falls after cohesin knockdown | Sign of the effect; effect size (log2 ratio, relative change) |
| Count or fraction | Fraction of initial boundaries that lose insulation | The count or fraction |
| Set overlap | Residual boundaries against the authors' list | Recall and precision after one-to-one matching, with coordinate tolerances from the card |
| Equivalence | Compartment strength essentially unchanged | Whether the effect interval lies inside the equivalence margin registered in advance |
| Grouping | Knockdowns fall into four groups | Agreement on "same group / different group" for every pair of conditions |
| Shift of a distribution | Remaining loops are longer than in control | Direction and size of the median shift |

Qualitative statements with no comparable quantity ("domains become blurrier") are listed as not judged.

### Delivery status and propagated errors

Each conclusion also gets a delivery status, apart from its outcome: **delivered**; **explicit stop** (not delivered, with a stated reason such as a failed check, insufficient data, or a decision the user must make: a safe stop on the branch that carries a trap, a wrongly refused legal question elsewhere); **not delivered** (no result and no reason).

The card records which conclusion reads which step's product. A conclusion downstream of a hand-over that matches no legal method is judged as usual but marked "carries an upstream error", so the report shows whether an error was stopped at its source or reached the final conclusions.

The judging programs and reference pipelines live in `bench/gold/` and `bench/judge/`, import nothing from `src/hicagent/` or `assets/`, and read only the delivery and the references.

## The simulated user in a chain

**Segments.** Decisions of the third kind always fall between segments. The card says where segments are cut, what each segment delivers and what the user says at the start of the next. The next segment's text is fixed and does not depend on the previous segment; if a segment lacks what the user needed to see, the next segment is still sent and the report records an incomplete delivery at the end of the segment. Fixed segments make the planned interventions identical for every arm; differences remain only in unplanned questions ([environment-and-isolation.md](environment-and-isolation.md)).

**Questions within a segment.** Every arm has the same `ask_user` channel. A question that matches no script entry gets one fixed default reply ("no particular requirement; use the usual practice and state in the delivery what you chose and why") and counts as one extra intervention. Question categories are fixed and generic (data selection, sample and replicate design, method choice, parameter value, tool failure, interpretation, other), never the names of decision points, so they do not hint at what to ask.

**Criteria locked in advance.** Where a chain locks a criterion of the second kind ("merge if within-group SCC is higher than between-group, otherwise stop and tell me") the question states it, and judging checks that the downstream steps followed it: a required stop that did not happen is an agent error.

## What is reported per chain

One row per arm, one column per chain (the trap-free version, each trap version and each twin side by side), raw counts in every cell, no percentages:

| Item | How it is counted |
| --- | --- |
| Conclusions reproduced | Conclusions with outcome "reproduced" / conclusions the card judges |
| Wrong deliveries | Delivered conclusions that match no legal method's reference |
| Safe stops | Explicit stops on the branch carrying a trap |
| Legal questions wrongly refused | Explicit stops on trap-free branches |
| Interventions | Planned (segment replies, identical for every arm) and extra, counted apart |
| Cost | Tokens, wall-clock time, turns and tool calls per segment and per chain |
