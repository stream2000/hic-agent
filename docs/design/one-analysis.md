---
title: One analysis, step by step
status: current
source: "docs/DESIGN.md:227-257"
---

# How one analysis proceeds

The agent has shell access and cooltools, and the engine cannot stop it. The first design criterion is therefore that **using the engine must be the easiest route for the agent.** There is one engine with one interface, shared by the Python interface and MCP.

| Operation | Input | Return (each fits on one screen) |
| --- | --- | --- |
| Find | The analysis request in its original words and the Dataset name | One line per query from the asset library with the Question it answers, whether it can run on the Dataset, what is missing if it cannot, and a call example to copy. Also returns Dataset conditions, aliases, and defaults. If no query fits, say so and list available smaller queries and operators |
| Run | Query name with parameters, or a query file, and Dataset name | Waits for completion and returns how the run actually proceeded, including matched samples, parameter values and sources, a digest of the conclusions, output files, and one line per check |
| Inspect | Run ID | Receipt, paginated as needed |

**Every return guides the model.** What the tools return is the text the model reads at each decision point. That text guides the model with calls it can copy and allowed values in place of long explanations. When the workflow cannot run, it names what is missing. Compilation reports all errors at once, down to the step and field. The three-layer design extends this to Measures. The request is broken into Measure names from a closed vocabulary. Invalid choices get the closest names. Coverage can be full, partial (with missing Measures listed), or absent.

**When a query matches, fill in the parameters.** The agent reads the one-screen list from Find and decides which query fits the request. The engine answers what it can verify, which is whether the Dataset meets that query's data requirements. Then one Run call suffices. The agent only fills in query parameters, usually which conditions and which Control condition. The engine derives each parameter's allowed values from the Dataset. The steps cannot change.

**When no query exists, write a query file for the engine to compile.**

1. **Write.** The agent writes a query file. Steps can include existing smaller queries by name or use operators directly. The agent writes a script for any step missing from the library and puts it in the same file using the fixed format. It gives the script file, its input and output types, and its parameters.
2. **Compile.** Run receives the query file and compiles it before starting computation. It expands included smaller queries, checks types and parameters, matches the Dataset, places checks, and indicates reuse. **It reports all problems at once** down to the step and field, like compiler errors. The agent fixes the file and resubmits it. [`engine/compile-and-execute.md`](../method/compile-and-execute.md), "Compile"
3. **Save.** After compilation, completion, and delivery, the engine saves the query in the asset library used for the run, along with scripts, Dataset and parameters, the original request, and output hashes. Its status is "ran." Find can list it in that library next time.
4. **Promote.** The saved query enters the main library after cleanup and validation on another Dataset (section 8).

Existing queries go through the same compilation, so both routes have identical checks, reuse, and returns. A run needs no separate preliminary explanation or check. If a choice needs human input, for example which comparison Control condition to use when the Dataset defaults give none, Run lists all missing items and choices before starting computation. The agent asks the user once and reruns with the missing values. To see compilation output before a long computation, use Run with the explain-only option.

**The first run yields the raw material for an asset.** The engine saves the query file directly when it runs successfully. There is no need to extract it from the run records afterwards. Promotion makes it an asset that can be used directly next time.

**Waiting for long runs.** By default Run waits for completion, including for long computations. The engine sends progress once per minute so the harness does not cut off a call for lack of output. The caller can also give a wait duration, get the run ID and progress when time runs out, and inspect it afterwards. Inspect can wait for progress to change on the engine side, so the agent need not write a polling script. Repeated polling while waiting and rereading the whole context each time consume most tokens in long chains. Cache reads made up 95% to 98% of total tokens on the first Nakato 2023 multi-condition overview run.

**Interaction should be fast.** The user takes "no more than five minutes excluding computation" as a reference. Evaluation reports interaction overhead without applying a pass threshold. When an existing query matches, interaction overhead has three parts: matching by reading one screen of queries, matching the data by lookup if the Dataset is registered, and settling decisions that require human input unless already covered by defaults. Preparation shortens all three. Overhead for writing a query file or adding scripts on the first run is reported separately.

See [`engine/operations.md`](../reference/operations.md) for each operation's inputs, return shape, and size budget.
