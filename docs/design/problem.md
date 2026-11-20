---
title: The problem
status: current
source: "docs/DESIGN.md:5-37"
---

# The problem

## Similar analyses start from scratch each time

Hi-C studies usually reach conclusions by chaining several analysis steps into a comparison. One analysis calls a set of Insulation boundaries in the Control condition and then checks whether insulation at those boundaries weakens in the Treatment condition. Another calculates E1 (PC1) for each sample and then compares which regions switch A/B compartments between two conditions. The same lab repeatedly does similar analyses when adding a time point, trying a different knockdown, or reproducing a paper.

Each time, the analyst or agent has to decide again which resolution to use, which sample to call the reference set on, how to orient PC1, which chromosomes to exclude, and what threshold to use. Sound judgments from the previous analysis stay in its scripts and notes. They do not carry over automatically. A reused script is still just code. It does not remember the inputs and assumptions under which it ran correctly.

## A kind of error that is hard to detect

The most dangerous errors in these analyses produce no error message. A key fact about an input goes unrecorded beside the data, the filename and format are valid, and the program returns a plausible result. The examples below occurred in practice or were measured on local data.

| Example | What happened | Source |
| --- | --- | --- |
| PC1 sign flips on some chromosomes | In a batch of lab cooltools outputs without a phasing track, PC1 was negatively correlated with gene density on 360 of 682 tracks across 31 samples and 22 autosomes. Every sample had flipped chromosomes. In CustardPy output phased by GC for the same project, 0 of 660 tracks were negatively correlated | CustardPy survey, section 3.1, measured |
| Reference set provenance lost | The question asked what fraction of control boundaries lose insulation after CTCF knockdown. With boundaries called on the Control condition, the median change in insulation was +0.114 (52% weakened, 22% strengthened). With boundaries called on the Treatment condition itself, it was −0.056 (27% weakened, 43% strengthened). The boundary table itself does not record where the boundaries were called | Pretest in the survey of chained analyses, measured on local RPE data |
| Multiplicative and divisive weights confused | HiCExplorer's KR weights are multiplicative. cooler and cooltools treat them as divisive and return a meaningless matrix without an error | cooltools issues #173 and #558 |
| Reference assemblies mixed | Two cool files in mm9 and mm10 were compared for reproducibility | cooler issue #249 |

The surveys behind these examples (CustardPy usage, 130 verified real cases, chained analyses) are kept with the development notes and are not part of this repository.

These examples have three things in common.

1. **The expert judgment already exists, but has not become something executed every time.** The analyst knows that PC1 needs phasing by GC. The notebooks for that project apply it and the batch scripts omit it. Most of what gets written down is tool documentation about commands and parameters. Judgments that determine conclusions, such as which sample to choose a reference set from, what to use as a Baseline, or what counts as Beyond replicate variation, depend on the experimental design. Tool authors cannot answer them, so their manuals do not contain them.
2. **The risk arises where components are joined.** Results from a single batch using the same workflow rarely have internal problems. Errors concentrate where results from different sources, times, or steps are combined.
3. **Conclusions come from chaining steps, and there are many ways to chain them.** Across seven verified papers in the survey of chained analyses, 109 units of conclusion used 102 distinct step sequences. A single workflow covering everything cannot be written in advance. A workflow that has already been run can be made directly runnable the next time.

## Rewriting the method on the spot introduces uncertainty

When no workflow exists, a coding agent writes code on the spot and often replaces a standard library calculation with its own implementation. It assembles its own merge, changes how it balances, implements Expected itself, or reads an existing result from elsewhere instead of recomputing it. This is often faster, but the calculation has departed from the agreed method and the conclusions become questionable. In the Nakato 2023 multi-condition overview, the coding agent merged only autosomes and balanced only intra-chromosomal contacts. It was much faster than the agreed method and matched the reference answer on just 4 of 19 conclusions. All 19 agreed when calculated by the prescribed method.

Calculations in assets therefore call mature libraries (cooler, cooltools, hicreppy) and the lab's standard CustardPy workflows wherever possible. A custom Operator (analysis step) records the script it corresponds to in the original workflow, which methods match, and what was changed. It is written once, checked, and reused in later analyses. [`engine/operators.md`](../reference/operators.md), "Operator registration"
