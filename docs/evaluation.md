---
title: Evaluation and citation
status: current
source: "the evaluation the maintainers run; its questions, rubrics and run trajectories are in the public benchmark archive"
---

# Evaluation and citation

HiCAgent is evaluated on questions taken from published Hi-C analyses. Each question is put to the same coding agent
with and without HiCAgent, with the same model, the same prompt, the same data, the same container images and the
same machine:

- with HiCAgent, the agent also has `hic` and the library (`hic list`, `hic describe`, `hic measure`, `hic query`);
- without it, the coding agent alone writes its own analysis.

Both meet the question for the first time, and neither carries results of an earlier run. A question gives the
user's words, the data and its scale; it carries no sub-questions, checklist or answer format.

**What is judged.** Each answer is read against the paper's own analysis: its method, its conclusions and the method
errors a reviewer would reject, with a rubric written for the question before any run was read. A 0-100 score checks
each step of the reasoning, not only the final answer, and a wrong conclusion weighs far more than a missing one.
The judge also reads how the conclusion was reached: which data-dependent choices the agent made, whether it said so,
and whether the evidence was computed by the run itself. Questions are run more than once, and the report says how
stable these choices and the conclusions were across the repeats. The paper is the standard; the other setup's numbers
are context.

**What is published.** The questions with their data registries, rubrics and reference notes, the judge-agreement
verdicts and the trajectory of every scored run (session transcript, call log and result pages) are in the benchmark
and run archive: <https://hicagent.japaneast.cloudapp.azure.com/benchmark/>. Question and scoring files carry a canary
string so that they can be excluded from model training data. The command-line tool and the library never read them,
and nothing in the library is written for one question.

## Citation

*HiCAgent: a Hi-C analysis library with deterministic decision trees for AI agents* (manuscript in preparation).
Until the paper is out, please cite the software:

> HiCAgent: Hi-C analyses for AI agents. <https://hicagent.japaneast.cloudapp.azure.com/> (2026).

The [paper page](https://hicagent.japaneast.cloudapp.azure.com/paper/) has the current citation.

## Changes

What changed in each release, and which changes can change a result: [Changelog](../CHANGELOG.md).
