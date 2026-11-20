---
title: Goals and claims
status: current
source: "docs/DESIGN.md:38-108"
---

# Goals and claims

**Goal. A user makes a one-sentence request. The engine matches a reviewed workflow and runs it to completion. If there is no match, the agent assembles a workflow from existing modules and operators, and the engine compiles, runs, and saves it. Successful workflows are promoted into the main library. Direct reuse on the next similar request is faster and more accurate than a coding agent redoing the work with its previous script.**

A **query** is an explicit, rerunnable analysis workflow. It follows a fixed sequence from raw matrices to conclusions that answer an analysis Question. Next time the analyst or agent selects the query, specifies the data, and fills in a few parameters. The program executing the query is the **engine**. Queries, their modules (mid-sized queries organized by question), and operators are **assets** that can accumulate. Each new type of analysis that runs successfully and is promoted adds a directly runnable workflow to the library.

Assets have three layers.

- **Computational capability.** Operators are processing steps such as calculating the Insulation score or calling Insulation boundaries.
- **Measure definitions.** What makes a calculation valid, including the definition, Bias correction and Baselines, Primary readout, and criterion, shared by all Questions.
- **Scientific Questions.** A query says only which Measures the question needs, what values open parameters take, and which criterion determines the conclusion.

The desired result is to take a natural-language analysis request, quickly match a query that can run end to end, and run it directly with fast interaction. The reference is at most five minutes excluding computation. This relies on three things prepared before the request.

- **Dataset.** A person registers a batch of data once, including the sample table, file metadata and hashes, condition aliases, and defaults (section 4).
- **Measure definitions.** Each Measure is registered once and every query refers to the same definition (end of section 3).
- **Reviewed query.** Answers a complete Question from raw matrices to a conclusion (section 5).

When an existing query matches, the agent only fills in its declared parameters. If the asset library has no suitable query, the agent writes the entire workflow as a **query file** (a query manifest outside the asset library) and gives it to the engine to **compile**, expanding, checking, and arranging steps before computation, and then run once to completion. The engine saves the successful query (section 6). The saved query still reflects the run's specific choices and stays in the library used for that run. **Promotion** removes hardcoded names, actually runs it on another Dataset, and records the version (section 8). Entering the main library makes it a capability usable on a different request.

The engine does three more things so queries can be rerun with confidence. They support the claims.

- **Identity record.** A record beside each piece of data specifying its type, Provenance, and the sample it came from. This lets another step or run recognize and use the output.
- **Check.** A step that verifies a prerequisite, for example whether reference boundaries were called on the Control condition. It accompanies the **Operator (analysis step)** and is declared by it (section 7). An operator is a reviewed processing step in the library, such as calculating an Insulation score.
- **Receipt.** A record of inputs, versions, parameters and their sources, check results, and outputs for each run.

**Claim. On a new request, an agent using the engine with a general-purpose asset library is more accurate and uses fewer resources than a coding agent starting from scratch. Assets accumulate through reproduction.** A second comparison on a similar analysis uses a coding agent with its previous script as a control for the reuse cycle: a successful workflow is saved and matches next time.

Both comparisons reflect actual practice. An analyst usually has no ready workflow when a new question arises, so the first request compares against a coding agent starting from scratch. The second compares against a coding agent carrying the previous script and notes, as bioinformatics analyses are usually assembled ad hoc. This is also the most direct case of a model reading assets to redo the work. [`RELATED-WORK.md`](related-tools.md) Both sides in each comparison carry knowledge only, with no previous results. On the first request our side adds Measure definitions and reviewed operators. The agent need not decide measurement rules on the spot or rewrite standard methods. On the second request the engine can also directly execute a retained, reviewed workflow. Intermediate results with Provenance in the same workspace can be safely reused. That is a separate setting in which both sides carry results, measured and labeled separately. The engine architecture makes accumulating these assets easy, which is itself a contribution.

**Contribution. A framework for domain experts to use independently.** It does two things.

- Define the layer that says what makes a calculation valid, namely the Measure definitions.
- Guide the agent to those definitions with structured text at each decision point.

Domain experts can build their own semantic layers this way. They define which quantities belong in the domain and how to calculate them validly, provide operators, and verify their correctness. To the model, an engine return and a skill document are both text. They differ in content and how they guide the model (end of section 3). Hi-C is the first domain implemented to show that the approach works. The Hi-C definitions will continue to improve after delivery without becoming a field-wide standard.

The primary comparison is the first request, for the same reason that database semantic layers predefine metrics. A question nobody has asked before can be calculated correctly the first time if it can be decomposed into defined Measures (end of section 3). "First" refers to the question. For the comparison to hold, the asset library must contain nothing written specifically for the question. The engine arm carries general-purpose assets and excludes evaluation-specific material. Assets can improve in response to public scientific questions, with their generality, sources, and frozen versions documented.

Choose questions a general-purpose coding agent cannot do correctly by itself. On individual short questions, an ordinary coding agent can find the source, verify, and recompute. In 12 runs on regular and complex versions of the chromosome-specific PC1 sign flip, it judged all correctly. The value of assets appears on long chains and questions where definitions are easy to get wrong. Measure definitions already specify Bias correction, Baselines, and Replicate variation, without the agent deciding each time.

Evaluation asks the following questions. [`BENCH.md`](../evaluation/index.md)

1. **Is the first request more accurate?** Compare how many delivered conclusions match the reference answer for the general-asset agent and the coding agent starting from scratch. On a second similar request, compare again against the coding agent with its previous script as a control.
2. **Does it cost less?** Compare wall time and task cost (model cost) from the start of each request to its conclusions. Report asset accumulation costs separately at their actual values. Assets are accumulated in advance, and making them easy to accumulate and reuse safely is itself part of the contribution.
3. **Does the cycle work?** If the library lacks a workflow, can the agent's query file compile, succeed on one run, and be saved? Can it be promoted into the main library? Can the second request match and use it directly?
4. **Do checks catch real traps while allowing valid approaches?** Use short trap questions and their twins. This is a secondary question.

## Everything the agent reads helps it decide confidently that a reviewed workflow fits

This design goal applies throughout the system, including the find catalogue, usage cards, draft plans, detail, errors, delivery notes, and tool descriptions.

- **Requirements.** Concise, without redundancy, with little room for misreading.
- **Provide information according to the decision at that step, using separate commands as needed.**
  1. Catalogue. Decide which workflow to use.
  2. Usage card. Decide whether it can be used directly, how to fill in parameters, and what it omits.
  3. Details and Provenance (original scripts, line numbers, checksums, and similarities and differences from the original workflow). Retrieve when needed, primarily for reviewers. Keep them out of usage cards.
- **Measurements.** Characters read per decision, rates of incorrect templates and parameters, and calls from one sentence to starting the run.
- Counterexample. The full multi-condition overview card has 34,000 characters, 38% of them Provenance for 20 operators.

## The agent assembles the workflow

- **Responsibilities.** Find is deterministic and supplies information. The engine handles compilation, execution, and checks.
- **Draft plans return only gap information.** Which steps are covered, which are missing, which operators can fill them and their input and output types, and how to connect script steps. The agent writes the small missing section.
- **At compilation** check types and interfaces. Automatically wire same-name inputs when embedding a template.
- **Three methods are allowed for filling one or two missing steps.**
  - Use standard operators.
  - Add a script step to the workflow.
  - Run the template first and fill the gap in Python.
- **Script steps in the workflow** can be recorded, reused, and saved in the session's writable layer by the engine, just like operator steps.
