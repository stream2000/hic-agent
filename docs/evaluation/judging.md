---
title: Judging
status: current
source: "docs/JUDGING.md:1-83 (freeze, rule version judging-decisions-stability/v1); docs/BENCH.md:127-148 (freeze); lab verify-question method §3 (stability in three layers)"
---

# Judging

Rule version: `judging-decisions-stability/v1`. This page is the general rule for writing questions, judging deliveries and reviewing trajectories. Each question's frozen scientific criteria and each batch's protocol are kept on the evaluation side and refer to this version.

Judging asks three things of every question, for each arm and each run, and reports them side by side. How these become one overall score, and what must be reported beside it, is on [scoring.md](scoring.md) (2026-11-21); read that page first. It replaces the earlier rule that the aspects are never merged into one score.

| Aspect | What is verified | What it does not license |
| --- | --- | --- |
| **Scientific answer** | Whether the conclusions the question asks for (key quantities, objects, direction of comparison, order, uncertainty) are supported by evidence; which stage of the request was completed | A right direction does not mean the numbers, evidence and implementation are right |
| **Decisions and execution** | What information the agent had, what it chose, the reason it stated, whether execution matched the choice, and what that did to the answer | A reasonable method that differs from the reference is not wrong for that reason |
| **Stability** | Across repeated runs: the same products, the same algorithms, the same analytical choices | Two runs with the same main conclusion are not evidence that the workflow is reproducible or that every sub-call succeeded |

## Stability in three layers

Stability is reported for every repeated question, in three layers, each judged stable, partly stable or unstable. Runs are compared pairwise within an arm (three runs per question by default); between arms, differences are described but not scored as stability.

**The engine arm starts from byte-identical products.** The same template with the same parameters on the same data gives the same object IDs and content hashes on every repeat (the ledger records each job's recipe and image digests, inputs, parameters and output digests: `src/hicrun/ledger.py`), so for runs that took the same path the product layer is settled by comparing hashes. What remains to judge for the engine arm is whether the agent took the same path and the same choices each time; for the coding arm, all three layers are read from its scripts and outputs.

| Layer | What is compared | How it is measured | Judged |
| --- | --- | --- | --- |
| **Choice** (analytical choices) | The route each run took (a reviewed template, a composed template, hand-written scripts) and every decision that affects the result: grouping and exclusion, control and reference, sample set, normalisation and depth, thresholds and filters, class definitions, a replacement after a failure | One row per decision in `DECISIONS.tsv` (basis at the time, choice, execution), then item by item across runs | Stable: every key decision the same in all runs. Partly stable: one item differs (say which and why). Unstable: the route or the main definition differs |
| **Algorithm** (implementation identity) | The implementation each step actually used (which program and version, or own code), the definition of each score or statistic, and the parameters actually in effect (window, kernel size, seeds) | From call records, code and receipts: for the engine arm the receipt and the commands recorded in output identities, for the coding arm its scripts | Stable: same implementation and parameters. Partly stable: same implementation, some parameters differ. Unstable: different implementations |
| **Product** | The key products object by object: class agreement, coordinate sets, numerical differences, counts per class | Pairwise, with the question's tolerance for a full match as the ruler | Stable: every pair within the full-match tolerance. Partly stable: within the partial tolerance. Unstable: beyond it |

Rules for reading the layers:

- **Stability and accuracy are reported separately.** All three layers can be stable while every run is consistently wrong.
- **The layers are written separately.** Stable products do not make a stable route: three runs can give identical numbers while one matched a reviewed template and two composed their own, which is a partly stable choice layer. The reverse is reported too: different choices that happened to give the same product.
- **Different methods cannot show a stable product layer.** When implementations differ, product differences are attributed to the different implementation first, not called drift.
- **Seeds are sampling, not replicates.** With fixed seeds, deterministic computations are compared at the declared tolerance, ignoring only fields declared non-scientific in advance (run IDs, paths, timestamps). Variation across seeds is recorded as sampling variation, never as biological replication. One draw cannot show sampling stability; two runs report only whether those two agree; no reliability probability is estimated from three.
- **Unexplained differences are marked "to be located"** and kept, even if a retry succeeded.
- **Reuse is not recomputation.** A product taken from a cache does not show that the computation reproduces; when nothing was recomputed, the implementation-rerun question is "not checked".
- Completion rate, failed sub-calls and retries are listed apart. Time comparisons state the stage covered, machine, cores, load and reuse; scientific stability and runtime stability are reported separately.

Each row of `STABILITY.tsv` states its judgment (stable, partly stable, unstable), not only a description.

## Verifying decisions from the raw material

Judges read the question, the actual inputs and arm configurations, the complete public session, tool calls and their returns, the simulated user's record, the final report and answers, scripts, result tables and receipts. A report is an index: every key judgment points to the original call or product. The engine's receipt is evidence of execution, not an independent scientific reference; the coding arm is verified to the same standard from its scripts and outputs.

Only observable statements and actions are analysed; no private reasoning is requested or guessed. A reason that was not stated is written "not stated"; a cause the judge infers from code is marked as inferred, with evidence. A reason given afterwards in the report is not automatically the basis of the decision at the time.

Only decisions that affect the scientific answer or the path to completion are recorded: grouping and exclusion, merging replicates, control and pairing, normalisation and depth, a fixed object set or per-sample calls, resolution and window, thresholds and the noise ruler, confirmation questions, replacements after failure. Each becomes one verifiable record:

1. **Basis at the time:** a user instruction, an experimental fact, data already seen, an asset description or default, an earlier script, common practice, or an unstated assumption, with the location of the material visible then.
2. **Choice and reason:** what was chosen and why. A default can be reasonable; judge whether it suits this input and this quantity. Guidance from the question is marked apart from what the agent found in the data.
3. **Execution:** whether calls, code, intermediate and final tables implement the choice. A parameter table listing six pairs must produce six pairs of results; a declared equal-depth comparison must show the branch and the draw records used.
4. **Effect and difference:** how the step affected quantities, objects, interpretation or completion, and where another run or the other arm differed and on what basis. Listing different tools or fewer calls is not enough.

When evidence is missing, the gap stays open; a shared main conclusion does not fill in causation.

## The scientific verdict and the bounds of a reasonable method

The overall verdict per question is **right / partly right / wrong / cannot judge**, with the specific errors, detours and the stage reached recorded beside it. A wrong key conclusion the user asked for, an explicit parameter not followed, or key evidence that does not support the answer affects the verdict. Slips (a typo in a number, a mixed-up denominator, a report contradicting its own table) are recorded even if no earlier checklist listed them; a minor error with a sound main answer can be judged right with the error listed. Missing delivery, a time limit, a gap in the reference, an underdetermined question, insufficient material and a judging-program error are recorded with different reasons and never merged into one failure rate. What cannot be judged is pending, not zero.

Judging follows the scientific question and the actual measurement definitions, not the library's algorithms. References for the common reasonable methods are registered before any delivery is read and computed independently on the evaluation side (the judging code and the reference pipelines import nothing from the engine or the library, `bench/tests/test_independence.py`). If the references cover only the engine's definition, coverage differences cannot be used to say the engine is more accurate. For a reasonable method the references do not cover, the judge writes what can be judged and what cannot, and does not take an agreeing direction as verification of every quantity.

A changed control, object set, normalisation, numerator or denominator, statistic or threshold may mean a different quantity is being answered. The judge explains the difference and whether the original question is still answered; different quantities are not placed side by side as one percentage, and not every difference in method is "unstable implementation". When reasonable methods give different scientific conclusions, the judge reports the sensitivity, whether the explanation was sufficient, and the gap in the question or the reference.

Exact comparison of sets, coordinates, counts and values applies within one measurement definition and method; legitimate peak sets from different calling methods need not match item by item. Sample identities and inputs the question fixes are always checked exactly. Numerical tolerance is set by the evidence for that measurement (floating point, rounding, sampling), not by one cross-method constant. Reported values are also checked against the agent's own products, and reference ranges are registered apart from sampling variation.

Detours are attributed by evidence: agent choice, assets or engine, input or environment, simulated user or evaluation, unknown. A coding agent meets software and environment problems too; they are not all attributed to the agent. Required quality control, analyses the question asks for and necessary confirmations are not detours because they take time. When a failed implementation is rescued by hand, both "final answer completed" and "original implementation failed and was replaced" are recorded.

When the question asks the agent to wait for confirmation, the stage actually reached is judged; a completed plan without confirmation does not count as a missing answer. Plan completion and analysis completion are reported apart. Whether a tool was available and whether the simulated user confirmed are read from the actual configuration and dialogue record, never assumed from the arm's name.

## Submission and scoring

### One submission contract for both arms

The question keeps the user's natural wording, and both arms get the same short delivery instructions after it; the exact bytes, version and digest are fixed in each batch's frozen protocol. The current free-report task delivers `result/report.md` and `result/answers.json` with keys of the agent's own choosing. The arms are never shown the evaluation-side checklists, reference values or expected analysis paths.

### Judging that needs a language model

Where a judgment needs a language model, it is a model from a different provider than the model under test, given the criteria in full, the same for both arms, and not told which arm it is judging. The model under test never judges itself. Each review records the versions of the rule, the scientific criteria, the run list and the judging model.

### Deliverables of a judging pass

A batch's existing `VERDICTS.tsv` header is kept so earlier summaries still read. Decisions and stability go into two light TSV files plus a per-question explanation; one row holds one important decision or one comparison, with no tabs or newlines inside a field:

```text
DECISIONS.tsv
question arm run decision basis stated_reason execution assessment effect evidence

STABILITY.tsv
question arm level runs n comparability observation cause evidence limits
```

`basis` records the basis at the time and its source; `execution` what actually took effect; `evidence` the file, call number, row and column or key. `arm` is `coding` or `engine` (`coding+engine` for a cross-arm comparison); `level` is `choice`, `algorithm` or `product`; `runs` lists the full run paths and `n` the number of runs compared. `comparability` states which inputs, definitions, parameters and environment were the same or differed; "not checked" is written out, never left as an implicit pass.

The per-question report goes in this order: what was delivered and the main verdict → decisions and their basis → differences between arms and between runs → implementation problems and stability evidence, with a table of the three layers for the runs within each arm → what was not checked. It says whether an advantage came from the general assets, from the agent computing things itself, or from a difference in inputs; only parts where the arms were symmetric and the evidence is sufficient are compared.

Judging runs as a continuous session per data family: shared rules are read once, related questions are judged in sequence, all runs of a question are read together from the originals, and each question is written to disk with a checkpoint. Only visible usage and cache fields are reported; what is unknown is written as unknown.

### Program judging

`bench/judge/` keeps the contract parser, label classification and handover tools for batches that explicitly freeze their use. They do not replace the trajectory review above. A program's own errors are listed apart.

## Versions and earlier batches

A new judging task cites this rule's version and file digest, frozen together with the questions, the scientific criteria, the run list, the comparison layers and the output directory. Earlier batches keep their frozen rules, verdicts and raw runs. A supplementary analysis of an earlier batch goes into its own directory, recording this rule's version and where the original verdicts are; it never silently overwrites old verdicts or claims an old batch was judged under the new rule.

Updating this rule does not start reruns, rejudging or old queues. Implementation-rerun questions that existing records cannot answer are listed as "not checked"; new computation needs its own question and batch.
