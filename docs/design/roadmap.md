---
title: Roadmap
status: current
source: "docs/SHELVED.md:1-117 (freeze); freeze issue list, documentation section; src/hicagent/dataset.py; src/hicagent/compiler.py (matrix_formats); assets/operators/"
---

# Roadmap

This page lists what the engine and the library do not do, why, and what evidence would make each worth doing. When a change raises the question "should we also build X", look here first: what is listed here is not built. To build one of these, change the design pages first, then remove the row here.

## Not in 0.1.0

Several items below were shelved with the trigger "when the library is released" or "when people outside the group use it". 0.1.0 is that release, so their triggers are now met; they are still not part of 0.1.0. In short, 0.1.0 does **not** provide:

- a command-line tool (only the Python interface and the MCP server);
- plugin packaging for several agent front ends, distribution through community channels (MCP registries, plugin marketplaces, Bioconda, Galaxy, Nextflow), or third-party asset packs;
- asset packages that install and run on their own, outside this repository; assets depend only on `hicagent.asset_api` and the operators' declared environments, but there is no separate packaging;
- a regression runner shipped with the library itself (checks and engine behaviour are covered by this repository's tests);
- the full promotion conditions (independent expected outputs, a trap and a twin question for every query) and a stated reviewed scope (species, assay, resolution) with labels on runs outside it;
- semantic versioning of assets (versions are content hashes) and cryptographic signatures on review records;
- lineage export, versioned type contracts with compatibility rules, and replay from a receipt with a check of output hashes;
- a native `.hic` recipe for every analysis that has a standard Juicer tool (see below);
- upstream processing from FASTQ or pairs.

### Matrix formats

The engine reads three matrix formats from a dataset registration: cooler/mcool, Juicer `.hic`, and Juicer dense text
matrices. A `.hic` map runs natively where a standard Juicer or CustardPy tool exists (compartments, insulation, loop
and domain calls, contact maps) and is converted to a balanced cooler for the other operators
([reference/hic-input.md](../reference/hic-input.md)). Still open: more native recipes, added as real requests need
them, and planning a compartment selection that mixes cooler-only and `.hic`-only samples (refused for now).

## Orchestration and matching

| What | Why not | Evidence that would make it worth doing |
| --- | --- | --- |
| Deriving steps from result types: the agent names the result it wants and the engine works back from types to a whole workflow | Too ambiguous on the current library: many operators produce the same type (`metric_table`), and many take and return the same type, so working back gives ambiguity and cycles. Many scientific choices (merge then call, or call then take the union) are choices about how steps connect, which types cannot express | A type catalogue fine enough that each scientific result has its own type with one producing operator, and real requests showing that writing query files is the main source of interaction overhead |
| Generating query drafts from run records | A query file written on a first run is saved as soon as it runs; nothing needs extracting afterwards | Agents commonly carry out whole analyses by calling operators one at a time, and those analyses are worth saving |
| Semantic retrieval of queries on the engine side (embeddings, reranking, top-k) | The library fits on one screen and the agent matches by reading the list; the engine only orders the complete list by word overlap | The library grows beyond one screen of "find" |
| Conditional branches and loops in steps | Flat steps in a fixed order can be read at a glance and reviewed; decisions that need a person to look at intermediate results are made between successive runs | A reviewed query needs it and cannot be expressed as several runs |
| Decision points triggered by intermediate results with criteria written in advance (for example "stop and ask if SCC is too low") | Checks and segmentation carry this; decision points in the step list make a query something you must run to understand | As above |
| Full explanation and approval before a run, bound to a fixed plan version with drift detection | "Explain without running" already shows the compiled plan before computing, and every run recompiles against current versions | A real case of a plan changing after approval without anyone noticing |
| Full planning from the user's words to calls (inferring, defaulting or asking, whole-chain plans) | The dataset's default conventions and the query parameters carry most of it | Evaluation shows that interaction overhead is spent mainly on settling what a person must decide |

## Checks

| What | Why not | Evidence that would make it worth doing |
| --- | --- | --- |
| Stopping a run when facts are missing, the check does not apply, or the checker fails | Stopping without measured evidence turns a missing declaration or a checker bug into a failed run for the user; recording "unchecked" in the labels keeps confidence honest ([checks.md](checks.md)) | A real wrong delivery caused by "unchecked" being read as a pass |
| An allow-list of fact sources (facts from other sources treated as absent) | Legitimately inherited facts would be blocked; the source comes with each value and the check decides | A check that must accept only one source and cannot judge it itself |
| Requiring inputs to have certain known fields (`must_know`) | Duplicates checks and blocks before them | Not planned; write a check instead |
| Rejecting parameter values outside a range computed from the data | Legal values get rejected; possible values are listed by "find" and at compile time | A parameter combination, legal value by value, that is wrong together and caused an error |
| Correction objects (completion, merge, candidates, missing parameters, executability) | A whole set of objects that only yields one sentence of hint; following the hint must pass, guaranteed by regression tests | Corrections that one sentence cannot express recur |
| Running the same checks several times per run, or forcing all of them at the end | Each check is placed where it belongs and runs once | Not planned |
| Running checks in a subprocess with a timeout | A check compares a few recorded values | Checks start reading large files or calling external programs |
| A "correlation too weak" threshold (PC1 vs GC below some value is a mismatch) | No measured basis for the threshold | A second dataset that can calibrate and validate a threshold |
| "More than 1% exactly-zero bins fails" | 1% has no basis in data; the comparison operator reports the value instead | As above |
| An exception for the reference set's origin ("this time the question is which boundaries survive treatment"), letting a treated-sample reference pass | A rare question | A real analysis asks it |
| Checking that several downstream steps use the same reference set and the same grouping record | Long chains use it, but no question yet distinguishes methods by it | A long chain uses the wrong one |
| Inferred facts estimated from data with a stated confidence (for example whether weights multiply or divide) | Inference must first be shown to be accurate | When the multiply-or-divide weight check is built |
| Further shared checks: same weights, same protocol (no Hi-C vs Micro-C comparison), replicate design, insulation scores from the same method and window in every sample | The current questions do not need them, or the run's own parameters guarantee them | When a query or dataset needing them enters evaluation |
| A "same balancing source" check | How much different balancing changes conclusions has not been measured | A measurement shows a clear difference |
| Generic post-output checks: output covers the declared chromosomes; imported matrices are structurally complete | Defensive checks with no Hi-C knowledge | A real case of a run missing chromosomes or importing a corrupt matrix |
| "An imported PC1 must look like a PC1" (positive and negative per chromosome, a decidable GC correlation) | Reading by column name already blocks the commonest wrong-column error | A real case of the wrong column being read despite the column name |
| Bulk revalidation and invalidation of existing products after a check is accepted | Every run reruns its checks; old check results are never carried over | A workspace accumulates enough products that someone must audit which are still valid |

## Execution and workspace

| What | Why not | Evidence that would make it worth doing |
| --- | --- | --- |
| Expanding other queries at run time (recursively calling an upstream query when its type is given) and nested composition with parameter scopes | A run has one level; small queries are expanded at compile time. Nesting lets a child read a parent's parameters by mistake, bypasses parameter checks and splits a decision in two | Not planned |
| Hashing external files in full on every check | Hashed once at registration; afterwards size and modification time are compared | Inputs live where they can be rewritten in place with unchanged size and modification time |
| Verifying every operator output's location and symlinks then copying it; deep-copying inputs read-only | Operators are reviewed assets; copying doubles the writes | A real case of an operator rewriting its inputs or writing outside its staging directory |
| Validating serialisation of every reply and the structure of every plan | Guards against the engine's own bugs, which tests cover | Not planned |
| Plan IDs, a separate check operation, automatic background mode by query class | Every run recompiles; the caller decides about waiting | Not planned |
| Lossless leaf-level paging of receipts | Paging by check is enough | One receipt item too large for a page |
| Atomic commit of all outputs, identity records and the receipt of a run at once | One rename per object on registration is enough | A real problem from a run registering only part of its products, or resumable runs |
| A single publisher with concurrency conflict checks | One process writes to a workspace at a time | Two agents or two people need one workspace at once |
| Snapshots, run read sets and lineage export | The receipt already records inputs, versions and parameters | Exchanging lineage with other systems |
| Versioned type contracts and compatibility rules | The type catalogue has one version | A type's structure must change while old objects stay in use |
| A withdrawn status and impact queries | Review status has three values: candidate, ran, reviewed | The first time a reviewed asset must be withdrawn |
| Sequence identity of reference genomes (telling apart assemblies with equal lengths and different sequences) | Comparing names and lengths blocks the known mix-ups | Two assemblies with equal lengths and different sequences |
| Rerunning from a receipt and comparing output hashes | Regression tests cover it | An external promise that results replay |
| Resuming after interruption | A failed run reruns whole, reusing registered steps | Queries that start from pairs or FASTQ and take days |
| An SQLite index of the workspace | Scanning the directory is fast enough | Enough objects that scanning is slow |
| Sharing objects across workspaces | One workspace per dataset | Two datasets must share one reference set |
| Each resolution of a derived matrix as its own chainable object | Merged matrices register their base level only | A long chain must use another resolution of a merged matrix directly |
| Operator priorities or costs to resolve derivation ambiguity | No derivation by types (see above) | As above |
| Fact extractors and a fact cache reading facts from files on import (chromosome table, bins, weight columns, valid bins, GC correlation), keyed by content, with declared and read values recorded side by side on conflict | Registrations already carry these facts for matrices, and operators write them for products; there is no third source | Importing a matrix or track the registration lacks, whose facts can only be read from the file |
| An interface for calling single operators during exploration (products labelled as coming from no query) | Agents explore data with the shell and cooler; steps meant for the engine are written as script steps in a query file | Trying steps one by one and then turning them into a query recurs and script steps cannot carry it |
| Returning a run ID first when a run outlasts one tool call of the harness | The engine sends a progress notification every minute and harnesses set a long tool timeout, so calls are not cut | A harness that ignores progress notifications and whose tool timeout cannot be changed |

## Assets and promotion

| What | Why not | Evidence that would make it worth doing |
| --- | --- | --- |
| Manual sign-off | A workflow that ran is recorded as "ran" and usable at once; "reviewed" is written by the promotion tool after the scrub check and validation on another dataset pass, with the reviewer recorded ([guides/assets/promotion.md](../guides/assets/promotion.md)) | The library is used beyond its maintainers |
| Switching asset sets within a session (registered installed sets, list/use/add/remove) | No need yet; to compare libraries, run one process per library | A real workflow must switch libraries without restarting the session |
| Layering several asset sets as a search path | Swapping whole sets already allows comparison; templates added in a session go into the workspace's writable layer | One analysis needs templates from two libraries that cannot be merged into one |
| Isolating asset sets from each other (own process, environment or sandbox) | One set per session; asset code depends only on `hicagent.asset_api` | Asset sets from outside sources, or sets needing different dependency versions |
| A regression runner shipped with the library | This repository's tests cover check cases and engine behaviour; promotion runs a workflow on another dataset before it enters the library | The library is released separately from this repository |
| Assets that install and run on their own, each like a standardised script package with its environment (for example a container image) and instructions | Packaging now would slow iteration. The direction is kept: operators call mature libraries, add no deeper dependency on engine internals, and record the original script and environment in their reference | Assets used by others, a different engine or front end, or assets run alone in another image |
| Full promotion conditions: independent expected outputs, a trap and a twin question per query | Promotion currently requires the scrub check to pass and a complete delivery on another dataset | Assets used by others |
| Usage evidence and candidate checks: how often a sequence of steps recurs as a promotion priority; user corrections collected as candidate checks | Needs real usage records first | Once the library is in daily use |
| A worked path from failure to check: a real silent error → trap question → twin question → new check → review | Accumulation is shown first through queries saved by first runs | As a second accumulation path once the first is established |
| Reviewed scope: species, assay types and resolutions an asset was reviewed on, with labels on runs outside it | The current data are one species and one kind of experiment | A reviewed query first used on a species or assay its regression does not cover |
| Semantic versions | Versions are content hashes | Users need to know the impact of an upgrade |
| Cryptographic signatures on review records | Name, date and content hash are recorded | External distribution of reviewed assets |
| Compartment comparison with statistical tests (dcHiC and similar) | "Consistent within groups, opposite between groups" suffices for the current questions | Reproducing a published conclusion that needs a statistical test |
| Second implementations of the same operator (Juicer Arrowhead, HiCCUPS, GENOVA strength definitions) compared against each other | cooltools first; Arrowhead and HiCCUPS outputs are used as registered feature files | Point-by-point comparison with a group's existing TAD and loop calls |
| Starting from FASTQ or pairs | Work starts from existing matrices and analysis products | Data selection or upstream processing becomes a source of error |
| A second backend (hic-df, DataFusion) | hic-df has no compartment or boundary implementation | Queries starting from pairs, or analyses hic-df implements natively that need a second backend |
| Recording shell code that does not go through the engine | The right granularity is unclear | Valuable steps routinely happen outside the engine |
| Import adapters at question time for matrices and tracks the registration does not list (cool files written by hic2cool or hictk, ready eigenvector tables, CustardPy output directories) | Matrices enter through dataset registration (cooler/mcool, `.hic`, Juicer dense); at question time the engine imports only external interval files (loop tables, peak sets, boundary tables) | A user must hand over an unregistered matrix or track while asking |
| A data-finding agent and a catalogue of data sources | Unrelated to the claim | Data selection becomes a source of error |

## Evaluation

| What | Why not | Evidence that would make it worth doing |
| --- | --- | --- |
| A "queries only" arm (the same queries, no records kept across runs) | The main line compares two arms | Isolating the contribution of reuse across runs: the same engine with a switch that clears the workspace after each call, not a separate entry point |
| The final-form test: unseen questions after the library is frozen (stratified by coverage, including questions that should be refused), opponents with general skill packs, with only the paper, or with nothing, an ablation that gives our library to a coding agent as documentation, full data, enough repeats | This stage tests the accumulation loop | Once the loop holds on the development set |
| Skill-document and single-step-tool baselines; a coding agent reading this library as documentation | The main comparison is against a coding agent with nothing ([claims.md](claims.md)) | When the claim must be compared with these. The library-as-documentation arm measures the value of the definitions; against the engine it measures the value of the way they are offered ([existing-practice.md](existing-practice.md)) |
| An arm given identity records and written rules without enforcement | Meaningful only once the engine's own gain is established | Answering the objection that showing identity records to the model is enough |
| A retry-with-feedback track | Only single-attempt completion is judged | Formal evaluation |
| A held-out question set and contamination control (development and final questions separated, hidden questions held by a third party) | All current questions are development questions | The final-form test |
| Complexity curves and statistical tests | Too few questions | Formal evaluation |
| Several models under test, small local models | One model under test | After the main result holds |
| Several discriminating inputs per question | One dataset per question | Formal evaluation |
| A second reference implementation not based on cooltools | References are first compared with ready CustardPy outputs | Formal evaluation |
| A model-based simulated user and automatic question classification | A frozen string-matching rule plus manual review is enough | Current wording coverage is insufficient and affects conclusions; the model and prompt are then frozen separately and not mixed with earlier results |
| Further chained questions (origin of loop anchor sets, shared binning reference for compartments, replicate membership, boundaries changed by several treatments) | Each needs its query and a dry run first | When those queries exist |

## Interface and distribution

| What | Why not | Evidence that would make it worth doing |
| --- | --- | --- |
| A command-line tool | Only the Python interface and the MCP server | People need the engine without an agent |
| Plugin packaging for several agent front ends | One front end connected is enough | A second front end must be supported |
| Third-party asset packs | Security of running arbitrary code, version compatibility, review cost | Outside contributors |
| Community channels (MCP registries, plugin marketplaces, Bioconda, containers, Galaxy, Nextflow) | Being listed does not make an analysis scientifically trustworthy | Wider distribution |
| A custom chat interface; a read-only receipt viewer | Existing front ends already chat | Users cannot read receipts in chat |
| Other agent harnesses | Not needed for the current evaluation | A harness is chosen for evaluation or use |
| Forcing agents at system level to use only the engine | Analysis outside the engine is a legitimate use | Real errors in daily use caused by bypassing the engine |
