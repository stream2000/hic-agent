---
title: What evaluation must read out
status: current
source: "docs/BENCH.md:1-30 (freeze); docs/DESIGN.md:336-346 (freeze); docs/CONTRIBUTION.md and DESIGN at 739de6c0 (first request as the main comparison)"
---

# Evaluation

> **Read [scoring.md](scoring.md) first.** It is how we score: the analysis, not the closing summary; wrong weighs far more than missing; evidence computed by the run itself; stability inside the score; and how a whole two-arm batch is judged and reported.

The evaluation answers one question: does an agent that uses the engine with the general asset library reach correct conclusions more often, faster and at lower cost than a coding agent doing the same analysis itself? This section describes how that is measured: what is read out, how the paired comparison is designed, the metrics, reference answers and judging, the run environment, and the question sets. The claim under test and the decisions behind the protocol (rows E1–E27) were written down in the old engine's design pages, which are in git history at tag `legacy-engine-final-20261127`.

The questions in use, their scoring points and a local runner are in `eval/` of the lab's copy of this repository; they are not published, so that the answers stay out of public trees. These pages were written for the old engine; its evaluation code (arms, harness, simulated user, reference pipelines, judges) is in the frozen `hicagent-bench` repository, and paths under `bench/` on these pages are paths there.

Two things are not on these pages. The scoring stance and procedure are on [scoring.md](scoring.md), the judging rules in force are on [judging.md](judging.md), and each batch's concrete arrangements (scenarios, what each arm carries, question and contract versions, snapshot and library digest, number of repeats, scoring) are in the protocol frozen before that batch starts.

## The comparisons

**The main comparison is on the first request.** An agent with the engine and the general asset library is compared with a coding agent that has nothing but a shell and the same scientific Python environment. Both meet the question for the first time. The library may be extended to answer public scientific questions, but only with general assets, with stated sources and a frozen version; it must contain nothing written for the question being asked, and it never reads the evaluation side.

**The second request is a control.** After a first request, a similar but different second request is asked: the engine side carries its library (including what the first run saved), the coding agent carries its own scripts and notes from the first run. This tests the accumulation loop (run → save → promote → reuse) against the everyday practice of reusing one's previous scripts ([paired-design.md](paired-design.md)).

Both comparisons use the same model under test, the same agent harness, the same general wording, the same simulated user and the same machine and time window. Both sides carry knowledge only, never the results of an earlier run, and the agent under test runs in isolation ([environment-and-isolation.md](environment-and-isolation.md)).

## What is read out

| Question | How it is read | Questions used |
| --- | --- | --- |
| Is the first answer more accurate? | Per asked part in each run: done, not done (stated or not), borrowed, wrong; one overall score always reported with those counts and under two other weightings ([scoring.md](scoring.md), [judging.md](judging.md)) | First requests of the long chains and verify questions ([long-chains.md](long-chains.md), [verify-questions.md](verify-questions.md)) |
| Is it cheaper? | Wall-clock time and task cost per request, from the request to the delivered conclusions ([metrics.md](metrics.md)); the cost of building assets is reported separately and not counted | The same |
| Is it stable? | Across repeated runs of the same question in the same arm: are the products identical, were the same algorithms used, were the same analytical choices made ([judging.md](judging.md)) | Every repeated question |
| Does accumulation help on the next request? | On the second request: accuracy and cost against the coding agent with its previous scripts; whether workflows saved by the first run, or promoted afterwards, were matched and used directly. Reported in two columns, self-accumulated and after promotion | Second requests of each scenario ([paired-design.md](paired-design.md)) |
| Do checks catch traps without blocking legitimate methods? | Five raw counts on trap and twin questions | Short trap questions ([trap-questions.md](trap-questions.md)) |

**Stability leads with the engine's reproducibility.** The same template on the same data produces byte-identical products across repeats (the ledger records each job's recipe and image digests, inputs, parameters and output digests: `src/hicrun/ledger.py`), so the product layer of the engine arm is read directly from content hashes. The choice and algorithm layers are read from what each run did and said, the same way for both arms.

## Expectations written in advance

- A second request differs from the first on purpose (other parameters, other conditions, another dataset), so resubmitting the earlier delivery cannot score.
- On the second request, the coding agent with its previous scripts may be as accurate, or faster. Either outcome is reported as it is.
- Whether the system works is decided only by the paired comparison. Absolute numbers of one arm, comparisons with an earlier batch, or comparisons with a coding agent on different wording cannot answer it; without a control, the answer is that it is not yet known.
- With few repeats, each raw value and each paired difference is reported, and no average improvement is claimed. Questions adjusted while watching runs are a development set; the final claim must hold on frozen held-out questions and full data.

## Question sets

Two kinds of question come first:

- **Reproducing a standard method (verify).** Real data and the standard pipeline of a paper: did the agent follow the standard method, and do its key products match the paper's within a tolerance? The reference is recomputed from the raw data by independent scripts ([verify-questions.md](verify-questions.md)).
- **Open analysis.** The same data and standard quantities, with a question that matches no prepared workflow: are the definitions right and did the checks take effect?

Questions on simulated data with planted effects proved too easy to separate methods: effects planted strongly enough to avoid false calls let both arms get nearly every conclusion right. They are kept as tests of the machinery, not as evidence about accuracy.

Real analyses come from published papers as long chains of requests ([long-chains.md](long-chains.md)); short trap questions test checks ([trap-questions.md](trap-questions.md)). Open methodological questions about the evaluation itself are collected on [open-questions.md](open-questions.md), and known limitations on [limitations.md](limitations.md).
