---
title: Datasets and queries
status: current
source: "docs/DESIGN.md:183-226"
---

# Datasets

A person registers a batch of data once in advance, making it a **Dataset** that subsequent requests refer to. Registration includes the following.

- **Sample table.** Each sample's name, condition, Replicate, and whether it is an independent biological Replicate and on what basis.
- **Metadata for every file.** Path, size, modification time, and content hash, plus columns, weight attributes, and chromosome lengths at each resolution of a matrix.
- **Condition aliases.** Names a request might use for a condition, for example "NIPBL 24 hours" for `NIPBLKD_24h`.
- **Defaults.** Examples include which samples are controls, which resolution to use, and which samples to exclude. Someone who understands the data records defaults so the user need not be asked each time. An explicit choice in the request takes precedence, and the results state which choice was used.

Registration does the expensive work of reading file headers, calculating hashes, and recording metadata. At request time the engine reads the registration and only checks whether size or modification time changed. If so, it identifies the file and a person updates the registration. Find and Run choose matrices by Dataset and condition names and do not accept matrix file paths. External interval files missing from the registration, such as a user-supplied Loop table or ChIP-seq Peaks, can be declared in Run and imported read-only. Registration is preparation before a request and outside the agent's operations. In evaluation it is part of the question, with identical content given to every approach. [`engine/data-and-workspace.md`](../reference/data-and-workspace.md), "Importing external files"

Each Dataset has a **workspace**, a persistent directory holding registered data, calculated per-sample outputs, identity records, and receipts for that Dataset. The workspace persists after a run. A query starting with raw matrices may take hours of computation. Previous per-sample outputs in the same workspace, such as Insulation scores, E1 (PC1), and Expected contacts, are still there. A new request computes only new samples and steps.

# What a query is

A query is an explicit **flat step manifest** that answers an analysis Question. It specifies the following.

- **What Question it answers** in one sentence, **original wording of Questions it can answer** with several phrasings, **when to use or avoid it**, and **what data it needs** (number of conditions, whether Replicates are needed, and resolution). The agent matches using the first three. The engine verifies the last.
- **Inputs.** Expressed using Dataset concepts such as which conditions and which Control condition. The engine expands these to the matrices of specific samples. "Compare NIPBL at 24, 48, and 72 hours against six controls" fits in one call and the engine expands it to 30 samples.
- **Parameters.** The few items the caller can fill in. Each is defined once in the query with its type, default, and the basis for the default.
- **Steps.** An ordered sequence, each an operator or a **script step** written by the agent with declared input and output types and parameters and marked "unreviewed." Each step draws from the inputs or an earlier step's outputs.

These conventions let a query be reviewed once and rerun as written.

- **Structural scientific decisions are fixed in the steps.** Examples are which samples to call reference boundaries on and whether the samples used to call the reference set take part in measurement. The manifest is what gets reviewed. Changing these decisions requires a different query. Many scientific choices concern how steps connect, such as pooling and then calling or calling and taking the Union. The steps therefore remain explicit. Decisions about how to calculate a valid quantity (Primary readout, Bias correction, Baselines, and criterion) go in a Measure definition shared by all queries. A query only selects Measures and fills open parameters.
- **Numerical choices are parameters.** Resolution, window, threshold, chromosome scope, and view are typed parameters with defaults and their bases. Hardcoding them in the workflow or operator would prevent use on another species or Dataset.
- **The scientific Question layer uses a complete Question as its unit.** A query answers the whole Question from raw matrices to conclusions. With three layers, the query is thin. Operators perform the computation and Measure definitions determine how quantities are calculated. Assets are organized by what users ask for. Small queries that do one or two steps, such as calling boundaries on one sample, are meant to be included.
- **Execution has one layer.** A query can include an entire sequence of steps from a small query by name. The engine expands it in place into flat steps before the run, and each parameter remains defined once across the query.
- **Checks accompany operators.** Each operator declares its checks (section 7), and the engine positions them without the query author attaching them individually.
- **The final step directly produces a deliverable summary of conclusions.** It outputs tables and JSON with fixed fields. The agent need not write another script to assemble intermediate files into an answer.
- **Skip completed calculations.** Each step has a reuse key calculated only from its operator, inputs actually read, and parameters actually used. A step with previously registered output is skipped. Rerunning with a changed parameter on a later step reuses all earlier steps.
- **If intermediate results are already available**, such as an external Insulation score table, an input can declare that it replaces a step's output when supplied. That step does not execute.
- **Batch work takes one call.** A step can specify one execution per sample, so 30 samples take one call.
- **Content determines versions.** A query's version comes from the content hashes of the expanded manifest and the operators, checks, and scripts it uses. It is never set manually.
- **The operator library avoids duplication.** There is one operator per computation, so the list the agent receives is unambiguous.

See [`engine/query-format.md`](../reference/query-format.md) for the full manifest format and an example.

## Two uses: verify and free analysis

- **Verify: a workflow designed against the answer.** A verify query follows a published or lab standard method and is checked against known outputs such as paper Source Data, supplementary tables, or intermediates saved by the authors. Verification requires running on the paper's data and matching within registered tolerances. It corresponds to a database verified query. A match executes it as written, with fixed structural decisions and few open parameters. A prompt can explicitly name the standard method. The evaluation then checks whether the agent followed it and stated any deviations.
- **Free analysis: composing standard Measures.** Measure definitions form a semantic layer for users to draw on freely. Users can choose Measures, add or remove them from a query, or compose them for their question (currently using `compose`). Composition leaves Primary readouts, Baselines, criteria, and checks unchanged. The delivery states that the composition itself has not been reviewed, and conclusions follow each Measure's own criterion.
- Both are needed. Verify makes standard analyses accurate and reproducible, and free analysis applies the right definitions to questions without a prewritten query. The near-term priority is making verify work.
