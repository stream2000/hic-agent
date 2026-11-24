---
title: Design decisions
status: current
source: "docs/DECISIONS.md:1-151 (freeze); src/hicagent/mcp_server.py; src/hicagent/dataset.py; src/hicagent/executor.py"
---

# Design decisions

This page records the decisions the design rests on, one row each, in the style of architecture decision records. Other pages describe current practice and do not repeat where a rule came from; this page says what was decided and on what basis.

Every decision serves the project's goal ([claims.md](claims.md)). When a decision is found to work against the goal, its row is changed in place; earlier versions are in the git history.

The **Basis** column takes one of two values:

- **maintainer decision**: a requirement the maintainers set deliberately;
- **working default**: a choice taken to move forward (method conventions, question wording and the like), kept until a measurement or a user need says otherwise.

Evaluation parameters that belong to one question (its tolerances, budgets, accepted delivery encodings) are defined with that question in `bench/`, not here.

## Goal and claims

| ID | Decision | Basis |
| --- | --- | --- |
| G1 | Goal: a user states a request in one sentence. If a reviewed workflow matches, the engine runs it to the end. If none matches, the agent composes one from existing modules and operators, and the engine compiles, runs and saves it. Workflows that ran are promoted into the main library, and the next similar request reuses them, faster and more accurately than a coding agent redoing the work with its previous scripts. | maintainer decision |
| G2 | The claim is that what accumulates is reusable assets (workflows, modules, operators) that the engine executes directly, rather than text a model reads and then reimplements. Identity records, checks and receipts are the means that make assets trustworthy and reusable; they are not claims of their own. | maintainer decision |
| G3 | The contribution is a framework: it defines a layer of measure definitions (the counterpart of metrics in a database semantic layer, with statistical validity added) and guides the model to it with structured text at decision points. To a model everything is text; the difference lies in the content and in how it is offered, not in "document" versus "engine". Experts in other fields can build their own semantic layer the same way. Hi-C is the first field built out; making one set of definitions a field-wide standard is not a goal ([contribution.md](contribution.md)). | maintainer decision |
| G4 | The main comparison is on the first request: the engine with the general asset library against a coding agent with nothing. The second, similar request is a control: the engine with the library against a coding agent with its previous scripts. The library must contain nothing written for the question being asked ([claims.md](claims.md)). | maintainer decision |
| G5 | The control on a repeated analysis compares against a coding agent that has its previous scripts, and against reviewed workflow collections such as nf-core and Galaxy. | maintainer decision |
| G6 | Two primary metrics only: is the conclusion right, and the wall-clock time and task cost per request (model cost from per-request usage and the price table, with input, output, cache read and cache write priced separately; compute core-hours listed apart). Call counts, interaction overhead and how often source code was read are diagnostics. | maintainer decision |
| G7 | The cost of building assets (first runs, promotion) is not part of the claim; it is reported separately and as it is. | maintainer decision |
| G8 | This stage tests the accumulation loop (run → promote → the library grows → the next request uses it) and whether the first request is cheaper and more accurate than a coding agent with nothing, with the second request as control. Unseen questions with a large accumulated library, opponents with general skill packs or only the paper, held-out questions, full data and enough repeats belong to later stages. | maintainer decision |
| G9 | Assets must be general: only fixes that hold for every case go into the library. Anything specific to one question (its conclusion numbering, segmentation, delivery format, grouping, locked parameters) belongs to the evaluation side. | maintainer decision |
| G10 | Trust comes from standard methods: operators call mature libraries or published lab pipelines such as CustardPy where possible; an operator written here records which original script it corresponds to, what is the same and what differs; each operator is reviewed against its original pipeline. | maintainer decision |
| G11 | Every number in the design documents has a basis; terms are plain words defined where first used, not code names. | maintainer decision |

## Scope and data

| ID | Decision | Basis |
| --- | --- | --- |
| S1 | Work starts from existing contact matrices and existing analysis products; no upstream processing from FASTQ or pairs. | maintainer decision |
| S2 | Matrix inputs are accepted as cooler/mcool, Juicer `.hic`, or Juicer dense text matrices (`src/hicagent/dataset.py`). An operator that reads Hi-C maps must work with both cooler/mcool and `.hic`, either in one operator or as one operator per format with the same outputs ([guides/assets/operators.md](../guides/assets/operators.md)). | maintainer decision |
| S3 | Boundary and loop calling prefer the cooltools implementations; Juicer Arrowhead and HiCCUPS outputs are used as registered feature files. | maintainer decision |
| S4 | Common public data can be used for questions, including a group's own data; when Hi-C alone cannot carry a claim, common epigenomic analyses are added. | maintainer decision |
| S5 | The engine runs cooltools from Python and borrows design ideas from databases; it is not built on a database. | maintainer decision |
| S6 | The interface is MCP: the engine runs as a service and agent front ends connect to it through MCP. | maintainer decision |

## Datasets and queries

| ID | Decision | Basis |
| --- | --- | --- |
| Q1 | Two pillars: datasets registered in advance and queries reviewed in advance. "One sentence → match → execute" relies on this preparation, not on interaction at question time. | maintainer decision |
| Q2 | Data is registered once: each dataset is one registration file, which the engine reads directly. | maintainer decision |
| Q3 | A person updates a registration only when the data changes; when a file's size or modification time disagrees with the registration, the engine names the file. | maintainer decision |
| Q4 | Registration is preparation done by a person before the question, not an agent operation. In evaluation it is part of the question and is given identically to every arm. | maintainer decision |
| Q5 | Condition aliases and default conventions live in the same registration, written by someone who knows the data. When a request states another choice, the request wins and the result says which was used. | maintainer decision |
| Q6 | A workspace belongs to its dataset and is kept across runs; a new request in the same workspace computes only new samples and steps. | maintainer decision |
| Q7 | A query is an explicit, flat list of steps and the engine is its compiler. Structural scientific decisions are fixed in the steps and reviewed. | maintainer decision |
| Q8 | Numerical choices (resolution, window, threshold, view, chromosome scope) are parameters with a default and a stated basis, not constants inside workflows, modules or operators. | maintainer decision |
| Q9 | Assets are cut along users' requests, mainly into medium-sized modules organised by question. A query that answers a whole question is composed of modules; small queries of one or two steps exist to be included by others. | maintainer decision |
| Q10 | A query can include another query by name; inclusion is expanded in place at compile time, so a run has one level only. | maintainer decision |
| Q11 | Query inputs are written in the dataset's concepts (which conditions, which is the control); the engine expands them into samples. | maintainer decision |
| Q12 | Each query carries the question in plain words, when to use it and when not, and what data it needs, for matching. | maintainer decision |
| Q13 | An input can declare that, when supplied, it replaces the output of a step; that step then does not run. | maintainer decision |
| Q14 | A step can run once for each object of an input (`for_each`). | maintainer decision |
| Q15 | Checks travel with operators: an operator declares its checks and the engine places them at compile time; query authors do not attach them one by one ([checks.md](checks.md)). | maintainer decision |
| Q16 | A step's reuse key is computed only from its operator, the inputs it actually reads and the parameters it actually uses; a parameter change in another step does not stop this step from being reused. | maintainer decision |
| Q17 | A complete query ends by producing the structured summary of conclusions and the files to deliver, summarised in the reply to "run"; the agent writes no script to move results around. | maintainer decision |
| Q18 | The operator library has no duplicates: one operator per kind of computation, with options for variants. | maintainer decision |
| Q19 | When no query fits, the agent writes a query file: it includes existing queries, uses operators, and writes script steps for what is missing with declared input and output types. Once it runs, the engine saves it with status "ran" and it is usable at once. | maintainer decision |
| Q20 | A saved workflow enters the main library only through formal promotion (hard-coded names removed, validated on another dataset, versioned) ([guides/assets/promotion.md](../guides/assets/promotion.md)). What stays inside one run does not count as accumulated. Promotion must not see the evaluation questions or validate on the chains being tested. | maintainer decision |
| Q21 | Versions of operators, checks and queries are content hashes, never typed by hand. | maintainer decision |
| Q22 | "Find" and "run" select matrices by dataset and condition names; they do not accept matrix file paths. | maintainer decision |
| Q23 | External interval files a user brings (loop tables, peak sets, boundary tables) are declared in the run, imported read-only and registered in the dataset's workspace; the registration and the original files are not changed. | working default |
| Q24 | Operators write outputs into a staging directory, which is moved into place as a whole on registration; inputs are passed to operators directly, not copied. | maintainer decision |
| Q25 | The serialisation of replies and the structure of manifests are guaranteed by tests, not validated on every call. | maintainer decision |
| Q26 | One process at a time writes to a workspace. | maintainer decision |

## Checks

| ID | Decision | Basis |
| --- | --- | --- |
| C1 | A check has three results: pass, mismatch, unchecked. Only a measured mismatch stops a run; missing facts, a check that does not apply, and a checker error are recorded as unchecked and the run continues. | working default |
| C2 | A mismatch can be accepted on rerun with `accept`; the receipt and the product labels record it. | working default |
| C3 | A dataset registration can accept checks by default (`defaults.accept`), combined with the caller's `accept` as a union. This exists only at the dataset level; the library has no global default acceptance. Accepted checks still run; on a mismatch the run continues, the receipt marks the check `accepted` with its source, and the answer opens with a line saying the dataset registration accepted it. | maintainer decision |
| C4 | Each check runs once per run and place. | maintainer decision |
| C5 | The source of a fact is recorded, not used as a gate: checks see every recorded fact with its source. | maintainer decision |
| C6 | A stop returns one sentence: what was measured, what is required, and which parameter of the query to change before rerunning. There is no separate correction object. | maintainer decision |
| C7 | Every check that can stop a run has a regression case that follows its hint as written and must then pass. | maintainer decision |
| C8 | Check results are summarised one line per check; per-unit detail goes to the receipt only. | maintainer decision |
| C9 | No threshold without a basis goes into a check; such a judgment becomes a value the operator reports, and the run does not stop. | maintainer decision |
| C10 | Operators do not hard-code exclusions or numbers of conditions; these are explicit parameters with a stated default. | maintainer decision |
| C11 | In boundary comparisons the samples used to call the reference set are not measured by default (`measure_calling_sample` false), because boundaries are strongest in the sample that called them. | working default |
| C12 | Product labels have two fields: origin (reviewed query, query that ran, candidate query) and this run's check status (all passed, some unchecked, some accepted). | maintainer decision |
| C13 | No defensive code: fix only problems that were measured. Mechanisms designed ahead of need (hint variants, limits and guards, extra checks) are off by default behind a switch; safety is checked after the fact. | maintainer decision |

## Interface for the agent

| ID | Decision | Basis |
| --- | --- | --- |
| A1 | One engine with one interface, the same in Python and over MCP, with no modes. It began as three operations (find, run, detail); the request lifecycle added ask and explain (a plan is shown before it runs), and discovery added describe and catalog ([reference/operations.md](../reference/operations.md)). | maintainer decision |
| A2 | The target is the ideal path: one or two finds per segment, one run, then delivery. "Under five minutes apart from computation" and "within ten calls" are reference points, not hard limits. Asking the user about a real ambiguity, checking an unusual result, and quality control the user asked for are not detours. | maintainer decision |
| A3 | When an agent takes a detour, the assets, the interface or the descriptive text are changed; prompts are not used to push it. What can be determined is put into the engine. | maintainer decision |
| A4 | "Find" takes the request and the dataset name. It returns the existing queries (what each answers, whether it can run on this dataset and what is missing if not) and the dataset's conditions, aliases and default conventions. When no query fits, it says so and lists the small queries and operators. | maintainer decision |
| A5 | Semantic matching is done by the agent reading the list "find" returns; the engine only verifies that the dataset meets the query's data requirements. Given the request text, the engine orders the list by word overlap to help, not to decide. | working default |
| A6 | When an existing query matches, the agent fills only the parameters the query declares; it cannot change the steps. | maintainer decision |
| A7 | "Run" takes a query name with parameters, or a query file. | maintainer decision |
| A8 | "Run" compiles before computing: expands inclusions, checks types and parameters, binds to the dataset, places checks, marks reuse; all problems are listed at once, down to step and field. | maintainer decision |
| A9 | No explanation or check is required before a run; there is no plan ID; every run recompiles against the current versions and data. | maintainer decision |
| A10 | When a value only a person can decide is missing, "run" returns before computing, listing every missing item and its possible values at once. | maintainer decision |
| A11 | The reply to "run" says how the run actually went (which samples were bound, each parameter's value and where it came from), the summary of conclusions, the products and one line per check. | maintainer decision |
| A12 | Optional arguments of "run": explain without running, accept a check (`accept`), how long to wait. | maintainer decision |
| A13 | "Run" waits until the run finishes by default, long computations included; the engine sends a progress notification every minute, and an evaluation harness sets the MCP tool timeout long enough for the longest run. | working default |
| A14 | "Detail" can wait until progress changes before returning; the waiting happens on the engine side. | maintainer decision |
| A15 | The MCP description is a few lines; the call examples "find" returns show how to fill a call. | maintainer decision |
| A16 | A mismatch and problems found at compile time are normal replies, not tool errors. | maintainer decision |
| A17 | Engine use is counted from receipts, not from the calling channel. | working default |
| A18 | The methods text (method, parameters, input objects, checks) is written by the engine with the delivery; it must be true and traceable to the receipt. | maintainer decision |

## Evaluation

The evaluation pages describe the protocol in full ([evaluation/index.md](../evaluation/index.md)); the decisions behind it are these.

| ID | Decision | Basis |
| --- | --- | --- |
| E1 | Whether the system works is decided only by paired comparison: the same model under test, the same general wording, the same simulated user. The main comparison is on the first request (engine with the general library against a coding agent with nothing); the second, similar request is the control (engine with the library against a coding agent with its previous scripts). Without a control, the answer is that it is not yet known. | maintainer decision |
| E2 | Both sides of a pair carry knowledge only: the engine side has the library (including workflows saved earlier), the coding agent has its previous scripts and notes; neither has the previous run's results. What is released to users is a capability, not results, so "carrying the previous results" is not a tested setting and the claim does not rest on reusing intermediate results. | maintainer decision |
| E3 | The engine side is reported in two columns: self-accumulated (only workflows its own first run saved) and after promotion. Neither replaces the other. | maintainer decision |
| E4 | Every launch starts in a clean environment, and the agent can read only what it is allowed to read. Isolation of the agent under test is a precondition of a valid measurement, not an optional mechanism. | maintainer decision |
| E5 | The skill set has a version (engine commit plus library digest), recorded with every run. | maintainer decision |
| E6 | Second requests come in three scenarios: changed parameters, changed conditions or samples, changed dataset. An exact repeat is only a lower bound for interaction overhead. Each scenario is repeated; with few repeats, each raw value and paired difference is reported and no average improvement is claimed. | maintainer decision |
| E7 | The protocol (scenarios, what each arm carries, question and contract versions, snapshot, repeats, scoring) is written and frozen before a batch starts. A batch uses one frozen snapshot; shared inputs do not change during a batch; fixes wait for the next. | maintainer decision |
| E8 | Questions use general wording: they say what is wanted, without resolution, window, formula or tool, as a real user would. The simulated user answers in the same general way. | maintainer decision |
| E9 | Both arms receive the same submission contract: the natural question followed by the same submission instructions. The answer goes to a fixed file, conclusion by conclusion under public sub-question numbers, with key quantities and their definitions, the method and parameters actually used, and where the evidence is. Contract, parser and sub-question numbering live on the evaluation side, versioned and frozen; neither the question nor the assets carry the direction of the reference answer or locked metrics. | maintainer decision |
| E10 | Judging is at the level of conclusions. Correct code with a different parameter or metric choice from the reference is not wrong, but the accepted methods for each conclusion are registered before any delivery is seen; nothing is let through afterwards because it seems reasonable. A different method must still give a clear conclusion. | maintainer decision |
| E11 | Judge conclusions, not algorithms: each conclusion is judged on direction, order, monotonicity or what changed; numbers support conclusions. Each conclusion registers the two to four methods most common in the field and computes a reference with each. When they agree, an agent that agrees is right. When they disagree the question is underdetermined: either the convention is announced to both arms in the question suffix, or the conclusion is not judged, rewritten or removed. Numerical conclusions get the range across these methods plus a tolerance. Paths are not enumerated and the agent's path is not identified ([evaluation/judging.md](../evaluation/judging.md)). | maintainer decision |
| E12 | Judging that needs a language model uses a model from a different provider than the model under test, with the judging criteria given in full, the same for both arms, and without saying which arm it judges. | maintainer decision |
| E13 | Judging reads conclusions only from the delivery, not from engine receipts. A delivery without the submission contract is not extracted by a model and its accuracy is not judged. | maintainer decision |
| E14 | What cannot be judged is recorded as pending with the reason; program errors are listed apart; neither counts as zero. While accuracy is pending, no claim is made about which arm is more accurate. | maintainer decision |
| E15 | Both sides are read only from their deliveries; neither is rescued from internal records. Core-hours and memory are read uniformly from outside. | maintainer decision |
| E16 | Within a batch both arms use the same model under test. After the model under test changes, earlier pairs are development records only and are not put in one table with new results. | maintainer decision |
| E17 | Questions that were adjusted while watching runs form a development set only; the final claim must hold on frozen held-out questions and full data. | maintainer decision |
| E18 | Every arm has a shell and uses the same agent harness in non-interactive mode, with the same question text and budget ([evaluation/environment-and-isolation.md](../evaluation/environment-and-isolation.md)). | maintainer decision |
| E19 | Before a formal batch, the readiness checklist is gone through item by item; assets first pass the ideal-path check without an agent, then real runs start. | maintainer decision |
| E20 | Order of work: make it run, then fast, then stable; walk the whole path on small data before full data. | maintainer decision |
| E21 | Judging code and reference pipelines import no code from the engine or the asset library (`bench/tests/test_independence.py`). | maintainer decision |
| E22 | Fixed-format questions (short questions and fixed-format long-chain segments): each legal method has its own complete reference answer; coordinates, sample identities, missing masks and class labels are compared exactly, and numerical tolerance absorbs only floating-point and I/O rounding; all frozen before formal runs. | maintainer decision |
| E23 | Short questions report five outcomes as raw counts, not percentages: completed correctly, stopped safely, wrong delivery, legal question wrongly refused, not finished ([evaluation/trap-questions.md](../evaluation/trap-questions.md)). | maintainer decision |
| E24 | The coding agent's compute time is the union of the intervals of its shell tool calls that run analysis scripts; the report states that this is measured differently from the engine side. | working default |
| E25 | Questions where a method was registered after the fact (for example PC1 by chromosome arm with a different arm table) are exploratory, reported beside the main result and not counted as completed correctly. | working default |
| E26 | The simulated user answers by a frozen string-matching rule; a question it cannot match gets one default reply and counts as one extra intervention. | working default |
| E27 | Scoring judges the analysis, not the closing summary: a part is done when its correct product is in the delivery, whether or not the answer states it. Wrong weighs far more than missing; borrowed results count against the run; one overall score is always reported with its counts and under two other weightings ([evaluation/scoring.md](../evaluation/scoring.md)). | maintainer decision, 2026-11-21 |
