# Named MCP help pages

find(question=...) gives the usage and the dataset facts; catalog(kind=...) gives full rows and keyword search; describe(name=...) gives a query, operator or type declaration.
For a large catalog, conditions/operators give an entry to the block of the same name; for a large query, read inputs/outputs/fixed/include and per-step details with the returned query:block name.
The blocks below are also the text of describe(name="authoring") / describe(name="script") / the help of describe(name="operators"); this file is their single source.

## authoring
Your own steps compute what the library does not: a script step in a flow (below; describe(names=["script"])) or, when it must compose with library operators, a workspace operator (register_operator). They run in the same workspace as the library's measures, so their inputs, receipts and checks sit beside the rest. They stay in this workspace: the run page names them as your steps, and they are not added to the library. In the answer say what they compute and how the method differs from a published one where you know it.
A complete query runs as its run example shows. A new analysis is compose(measures=[…]) or one YAML flow with the typed measure includes, operators and script steps the request needs. explain(flow="/workspace/flow.yaml", params={…}) or plan_only=true returns the plan and its choices without running; run(plan_id=…) runs that plan; a changed choice is a new explain. Scripts read sample names, condition names and chromosomes from the inputs or parameters and write numeric conclusions into delivered tables. A script that combines tables across resolutions can declare combine_checks: [] in its spec. Run waits by default and sends progress during long computations.
Use name and question for the analysis and questions for additional phrasings. Declare caller-adjustable choices and sample or condition identities as parameters. Keep fixed scientific choices as literals with their basis. Bind selections through parameters, for instance conditions: [$reference_condition, $conditions] or samples: $samples. A caller value wins over defaults. A literal default in an authored flow takes precedence over the dataset default unless dataset_default is explicitly true.
Numeric and table deliveries come from script steps in the query, written to ctx.staging / 'result/<segment>/file name', with StepOutput.files returning the main file Path. Explanatory text the caller writes (README, plan, answer notes, .md/.txt) goes directly under result/ in the working directory; run registers it as a delivery attachment in basis, with no need to wrap it in a script step. The engine does not rewrite files a script delivers, and does not impose structure on them by file name. Each delivery folder also has engine records: index.json, engine-notes.md, README.md (this step's tables, columns, main rows and full actual parameters) and parameters.tsv (step, param, value, source: actual parameters, computed settings such as each sample's threshold, the balancing used; source is request, template_default, dataset, computed). The top of result/<template name>/ has one run-level README.md, provenance.json and receipt.json (the engine does not write a record when a script delivered a file of the same name). The run-level README.md is the page for the person who asked: their question, the answer (the verdict cards' numbers, else the tables' main rows), what was not answered and what to give, how far to trust it (checks, depth, the template's limits), a methods paragraph from the registered sentences (measures' says, operators' does), what to cite (the measures' source.paper keys, one file each under references/papers/) with one citable version, the files and how to redo or change it; the run reply points to it. A table with 0 rows is not delivered; index.json records it under not_produced with its reason: its step got no input file the caller declares (e.g. no peaks: peak_sets empty), or 'not produced this time (mode does not apply)'. A step whose every declared input is empty is not run (skipped, with what to give). The main rows and main columns are declared by the operator output's headline (see "an operator output can declare headline" below). The table card writes them after "N rows" and before the first ". ", and the README lists the main rows the same way ("N rows; main rows …"). After run, result/ is delivered to result/<template name>/ in the caller's working directory (different requests do not overwrite each other; -2, -3 are added in turn; the receipt's delivery_folder names it). Tables are delivered as TSV only (Parquet stays in the engine; index.json points to it). Tables of the same name in subfolders are combined into one long table in the step folder, with subset (subfolder path) and sample columns added; filtering by these two columns gives back the original table.
External annotations, peak sets and loop files come in through input declarations, not working-directory path parameters: describe(name="external_sets") lists the registered sets; in inputs write {type: peak_set, select: {external_sets: [set name]}} (loop_set for loops), or pass an imported object through provide. A script reads the imported coordinate parquet from inputs[slot][0].path (chrom/start/end or chrom1/start1/end1/chrom2/start2/end2); the other original columns are in annotations.parquet in the same folder; condition, source and assembly are in obj.facts. Input identity is computed from content and declaration, so reuse works across working directories; an absolute path in an operator step's parameters under the caller's working directory is only noted (it breaks reuse); an absolute path in a script step's parameters is refused.
Declare an unregistered file in the same run as external_sets={set name: {path: file path, type: type, adapter: adapter, declare: {assembly: assembly, coordinate_system: coordinate convention, condition: condition, cell: cell, source: source, role: role}, options: {header: false}}}, then select that name with select.external_sets. The full format and adapters are in describe(names=["external_sets"]). Registration writes only the current dataset workspace and takes its identity from the file content SHA256.

Use `gene_gtf` for GTF or GFF3, including gzip. It imports into a `gene_set` and converts 1-based closed intervals to BED coordinates. Set `options.feature` and `options.id_attribute` to override `gene` and `gene_id`. GFF3 usually uses `options.id_attribute: ID`. The GFF3 directive selects the format automatically, or set `options.format: gff3`. Select value attributes in `options.attributes`.

For a separate tab-delimited table of precomputed values, import it with `processed_table` and set `options.key` to its gene ID column to preserve the IDs as text. Use the `precomputed_values` method of `count_table_to_gene_table` in a flow with this table in `counts` and the imported gene set in `annotation`. Set the operator's `key` and `value_column` to the table columns. Its `genes` output can be used as an earlier object in a subsequent expression call. Matching uses exact IDs unless you set `strip_version: true`.
Parameter types: int/float/bool/string/list/mapping/condition/sample/list[condition]/list[sample]; a list of types means a union type. default_from can be assembly.autosomes, assembly.view, samples.conditions. select can use samples or conditions, plus bin_size. A $parameter can expand inside a list. The engine resolves condition aliases; no need to read the registry.
Operator step: {id: score, operator: operator name, in: {input slot: matrices}, for_each: matrices, params: {parameter name: value or $parameter}}. describe(name=...) gives the full input counts, output types/files, and parameter types/default/basis; operator parameters without a default are required. in can also be a list in the order of the registered slots.
Count count: {min: N, max: N}; min defaults to 0 and an omitted max means no upper limit. Each operator job produces one object per output slot.
Several upstreams can join with in: {tables: [a,b]}; pair by sample with {from: expected, match: sample}. for_each is one reference name in in: that list runs object by object, and the other inputs get the full list; without it, the step receives all inputs at once. A step id refers to all output objects of that step; a single-input operator that processes several samples needs for_each.
include step: {include: small query name, as: part, bind: {child input slot: parent input name or earlier step id}, params: {child parameter: value or $parent parameter}}. An omitted child parameter takes the parent query's value when the parent has a parameter of the same name (source marked inherited), else the module default. Without a literal default it can take the dataset default, or be evaluated by default_from. A parameter that included steps use and that has no default must be bound; a parameter used only in the child query's select need not be (include inputs come from bind). A child input with a count lower bound of 0 can be left unbound; it is then empty. The parent query declares the parameters it references.
describe(name=...) returns the child query's inputs, parameters, include, outputs and fixed scientific choices. After include, steps get the part. prefix; refer to an output as part.<declared output slot>. The number of outputs follows the referenced step (for_each gives one group per input).
Measure include example: {include: {measure: reference_pc1}, as: axis}. Its typed track is axis.reference_track. Use catalog(kind="measures") and describe(names=[…]) to get registered names, input slots and output ports. A comparison can consume earlier measure aliases, for example {include: {comparison: treatment_factor_comparison}, as: effects, bind: {measures: [counts, slope]}, params: {reference_condition: $control, condition_order: $factors}}. Compose can select the same recipe through comparison="treatment_factor_comparison".
Delivered quantities are listed in the top-level delivers: list, each item {quantity: quantity, table: step folder/table.tsv, columns: [column], where: {column: value}, note: note, when: switch name} (the last three are optional). Items of an included template come along automatically (switch name gets the as. prefix); an item of the same name overrides, and {quantity: quantity, drop: true} removes one.
Small runnable example: save the following as a flow and call run(flow=file path, params={samples:[one registered sample],bin_size:its resolution,k:0}); it calls boundaries in one run and matches them with themselves, so retained should hold all boundaries. The example selects one sample at a time.
```yaml
format: 1
kind: query
name: boundary-self-match
question: Call boundaries and check that they match themselves at zero tolerance.
parameters: {samples: {type: 'list[sample]'}, bin_size: {type: int}, k: {type: int}}
inputs: {matrices: {type: matrix, select: {samples: $samples, bin_size: $bin_size}}}
steps:
- {include: reference-boundaries, as: called, bind: {matrices: matrices}, params: {bin_size: $bin_size}}
- {id: match, operator: match_boundaries, in: {reference: called.boundaries, query: called.boundaries}, params: {match_tolerance_bins: $k}}
outputs: {retained: {type: boundary_set, from: match.retained}, matches: {type: overlap_table, from: match.matches}}
```
How to declare a script step and read and write in it: describe(name="script"); fields and summary names: describe(name=type name). A script only adds the missing computation; specific rules come from the request, and the current conditions are not hard-coded.
For a registered query the receipt’s query_used names the version used. The receipt records the run and its per-output definition evidence. For a flow, receipt.call.flow identifies the frozen source for redo with the original arguments. To keep one new calculation for later data, add defines: <measure name> and a method to its top-level script step. Bind its typed slots to ports of named measures or directly to caller inputs. After the named script completes, its revision is available in the workspace under that measure name. Use it through a measure include or compose(measures=[…]). A successful run leaves the candidate unreviewed. asset_coverage.untracked_files lists manually written result files outside delivery and text attachments. Put the calculation that produces a numeric file in a step and run again.


## script
For a step with several outputs, outputs.<name>.from of the query and downstream in (including for_each) can use <step id>.<output slot> to refer only to that slot's objects, e.g. from: final.result; the step id alone still refers to all outputs.
A script is one step inside a query, declared as below; type must be in find's type catalog, parameters declares types, and params binds actual values.
```yaml
- id: final
  script: scripts/final.py  # relative to the flow file folder
  defines: example_boundary_summary  # Include this field to publish a workspace candidate
  in: {source: previous_measure.port}
  reads_facts: {source: [condition]}
  inputs: {source: {type: boundary_delta, count: {min: 1, max: 1}}}
  outputs: {result: {type: boundary_delta, identity: {reference: inherit, binning: inherit}}}
  parameters: {cutoff: {type: float}}
  params: {cutoff: $cutoff} # the parent query also declares cutoff
  method: {does: "definition", reference: {source: "source"}, limits: "limits"}
```
```python
from hicagent.schema import StepOutput
from assets.operators._common import read_table, write_table, write_json
def run(ctx, inputs, params):
    obj = inputs['source'][0]
    frame, meta = read_table(obj.path)
    # Write the missing computation here; fields/labels: describe(name=output type name).
    path = write_table(ctx, 'result.parquet', frame, meta, tsv=True)
    return StepOutput(files={'result': path}, facts={'result': meta}, stats={})
```
Template: a new analysis on an existing measure's output (the shape a missing method usually takes). The measure include reads the caller's inputs through its own slots, so it has no bind; the script step runs once (no for_each: it loops over its inputs itself, one per sample); an output whose rows are intervals spanning several bins (domains, segments) inherits reference only, one whose rows are bins inherits binning too; helpers the script imports sit beside it (from core import fit).
```yaml
format: 1
kind: query
name: my-domain-caller
question: Call domains with <method> on each sample's <measure> track.
parameters: {samples: {type: 'list[sample]'}, bin_size: {type: int}, chroms: {type: list}, seed: {type: int, default: 0}}
inputs: {matrices: {type: matrix, select: {samples: $samples, bin_size: $bin_size}}}
steps:
- {include: {measure: directionality_index}, as: di, params: {bin_size: $bin_size, chroms: $chroms}}
- id: call
  script: scripts/call.py
  defines: my_domains            # keeps it in this workspace as an unreviewed measure, usable by name here
  in: {tracks: di.tracks}
  reads_facts: {tracks: [sample, condition]}
  inputs: {tracks: {type: di_track, count: {min: 1}}}
  outputs:
    domains: {type: domain_set, identity: {reference: inherit}}
    states: {type: metric_table, identity: {reference: inherit, binning: inherit}}
  parameters: {seed: {type: int}}
  params: {seed: $seed}
  method: {does: "what it computes, as the authors define it", reference: {source: "paper; tool and file", differs: ["what is not the same as the original"]}, limits: "limits"}
outputs: {domains: {type: domain_set, from: call.domains}, states: {type: metric_table, from: call.states}}
```
```python
import pandas as pd
from hicagent.schema import StepOutput
from core import fit                       # scripts/core.py: the method itself, numpy only
def run(ctx, inputs, params):
    domains, states = [], []
    for obj in inputs['tracks']:           # one object per sample
        track = pd.read_parquet(obj.path)
        d, s = fit(track, seed=params['seed'])
        domains.append(d.assign(sample=obj.facts['sample'])); states.append(s.assign(sample=obj.facts['sample']))
    out = {}
    for name, frames in (('domains', domains), ('states', states)):
        path = ctx.staging / f'result/my_domains/{name}.parquet'
        path.parent.mkdir(parents=True, exist_ok=True)
        pd.concat(frames).to_parquet(path, index=False)
        out[name] = path
    return StepOutput(files=out, facts={k: {} for k in out}, stats={})
```
The script runs in the worker image (Python 3.12, numpy, pandas, scipy, scikit-learn, cooler, cooltools); write the method there from the paper or the tool's source, and say what differs. If it truly needs another tool, add an image with register_operator (its tool text) and set environment: on the step.
inputs[slot] is always a list of StepInput; obj.object_id/type/path/internal/facts/uri. path is the main data file Path; for an attachment in the same folder use obj.path.parent / 'attachment name'. path.parent is already the main file's folder; do not append result/<segment> again (e.g. .../data/result/sample-qc/result/sample-qc is a doubled join). Fact values have no value/source wrapper. A named script receives and keys reuse on its declared reads_facts. A one-off script without that declaration receives all input facts. read_table also returns embedded table metadata. For a matrix use obj.uri (includes the path inside the mcool).
ctx.staging/tmp are Paths, for persistent files / local temporary files; there are also nproc, references, run_id. read_table(path) returns (DataFrame, metadata dict); parquet reads embedded metadata; TSV metadata is empty.
write_table(ctx,name,frame,meta=None,tsv=False) writes parquet, optionally with a TSV of the same name, and returns the parquet Path; write_json(ctx,name,value) returns a Path, and JSON numbers must be finite or None. name may hold folders (result/classes/sample.parquet): they are made. NumPy scalars in meta or value are written as plain numbers.
StepOutput.files: output slot name → main data file Path; facts: output slot name → facts dict; stats: statistics dict. A single output object keeps all files under ctx.staging. With several outputs, a slot whose main file is under ctx.staging/result/ keeps the full staging; the other slots take the folder of their own main file as data root. The engine keeps the folder levels and does not add or remove result/<segment>. Keep the upstream meta (including measured samples, conditions, reference sets, etc.); inherit reference/binning with outputs.identity. facts are written into the engine provenance at registration; identity's reference/binning are inherited from upstream and their coordinates checked.
Last step outputs: {result: {type: boundary_delta, from: final}}; every file of the output object is delivered. Missing values stay NaN/empty category; use None in JSON. An operator output can declare headline: {columns: [column name…], rows: {column: value or first}, note: what the other rows are}: rows says which rows are the main result (first takes the first value of the parameter list, e.g. branch: main, window_bp: first), columns says which columns to read. The outputs of one step deliver into the same folder tree, so rows applies to every table that operator delivers that has these columns, and columns applies to tables that have all these columns. The table card writes "; main rows column=value… (note); main columns …" after "N rows"; these columns of the main rows, row by row (dropping rows where all these numeric columns are empty), go into "Key points" of the run-level README (kept whole, at most 4000 characters). headline is not part of the operator version hash. A template parameter can be marked depth_match: true, meaning it is a switch for same-depth comparison; when the largest/smallest sample contact counts differ by 2-fold or more and none of these switches is on, "Key points" names the switches and their values this time.
A script step can declare method: {does: "definition", reference: {source: "source"}, limits: "limits"}; method and reference are both mappings, and reference can add script, lines, same, differs, basis. run returns them with the actual parameters; listing only the upstream atomic operators must not pass for the complete method.
If a provenance JSON has files.<file>.sources/method, at delivery the engine shares the source objects by ID, and files keeps only source_ids and method_id. The sources index maps IDs to separate JSON files beside it, and methods points to a separate method table; the full original products stay in the output object. run gives only the method, check conclusions and source entries; look up full sources by ID. Upstream objects are verified by the engine (by hash); check the numbers you build on, record missing facts as unknown.

Where a script is found and what it sees. A relative `script:` path is read from the folder of the flow file (a flow given inline as a mapping: the caller's working directory; a registered query: its own folder) and stays inside that folder. The step runs one frozen copy, the same whether it is run once or kept as a candidate: the script, the modules it imports from beside it and the asset modules it imports (assets.operators._common …) are embedded and hashed into its version, so editing any of them gives a new version. A file the step reads must come in as a declared input (an earlier run's object: provide={input: [object id]}; a user's file: select.external_sets): only declared inputs enter the step's version and are bound into its image, so other paths, such as delivery folders and the working directory, are not there. An absolute path given as a script parameter is refused at plan time. Dynamic loading (importlib, exec) is refused.

A script step may set `environment` to one registered image. It defaults to the asset set’s `execution_environment`. Its version and reuse follow the operator contract, source and image. A published candidate stores the resolved image name and identity.


## operators
Every operator the library registers, one line each: inputs → outputs; describe(names=[name]) gives one in full. Your own operator (register_operator; its tool text has a manifest example) is local to this workspace and unreviewed, like a script step: it is not added to the library. Python in the worker image is the usual way: impl is a .py file with run(ctx, inputs, params) returning StepOutput. An operator that runs another tool sets environment: <image> (a registered image, or one its manifest adds under images:, pinned by digest) and interpreter: [<argv>], e.g. [Rscript]; its impl is then the tool's script, run as <interpreter> <impl> <job.json>. job.json holds {format: 1, run_id, output_dir, tmp, nproc, inputs: {slot: [{object_id, type, path, internal, facts}]}, params, references, result}; the script writes its files under output_dir and the file named by result as {"files": {slot: path relative to output_dir}, "facts": {slot: {}}, "stats": {}}, or {"unavailable": "reason"} when the data cannot give the result.
