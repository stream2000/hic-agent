---
title: Evaluation
status: current
source: "the evaluation the maintainers run (questions, judging and runner kept out of the public trees)"
---

# Evaluation

HiCAgent is evaluated on questions taken from published Hi-C analyses. Two agents answer each question with the same
model, the same prompt, the same data, the same images and the same machine:

- one also has hicrun and the asset set (`hic list`, `hic describe`, `hic measure`, `hic query`);
- the other is a coding agent with nothing else, writing its own analysis.

Both meet the question for the first time, and neither carries results of an earlier run. A question gives the
user's words, the data and its scale; it carries no sub-questions, checklist or answer format.

**What is judged.** Each answer is read against the paper's own analysis: its method, its conclusions and the method
errors a reviewer would reject. It is read per asked part: done, not done (said or not), or wrong, and a wrong
conclusion weighs far more than a missing one. The way the conclusion was reached is judged with it: which choices
the agent made where the data could not settle them, whether it said so, and whether the evidence was computed by
the run itself. Each question is run more than once, and the report says how stable the choices, the algorithms and
the products were across the repeats. The paper is the standard; the other agent's numbers are context.

**What is not published.** The questions, their judging sheets, scoring points and a local runner are kept by the
maintainers, out of the public trees, so that the answers stay out of what an agent could read. The runtime and the
asset set never read them, and nothing in the asset set is written for one question.
