# Changelog

## Unreleased

### Measures

- decay_slope, decay_ratio, decay_range_share (and the lab decay_slope_recovery): the default resolution moves from
  the finest shared cooler layer to the shared cooler layer nearest 1 kb, the resolution of the cooltools
  contacts_vs_distance tutorial. Numbers move only on data with a cooler layer finer than 1 kb (GSE162617: 500 bp
  becomes 1 kb); pass `decay_bin_size` for the old value.

- Decay now defaults to the coarsest shared cooler layer with enough diagonal spacing for the lowest requested range (cooltools 0.7.0 logbin_expected). Results can move wherever this selects a different layer (GSE162617 moves from 1 kb to 20 kb). Pass the previous layer as `decay_bin_size` to reproduce it.

## 0.1.0

The first release. Grouped by what a user of the engine or an author of assets notices.

### Asking and running

- The MCP server's tools are `ask`, `explain`, `run`, `detail`, `find`, `describe`, `catalog`, `compose`,
  `register_assets` and `register_operator`. The usual flow is ask → explain → `run(plan_id=...)` → detail: a plan is
  shown with every parameter's value and source before anything runs, and runs exactly once as explained. A plan whose
  inputs or library changed in between is refused as stale.
- `find` lists the dataset's facts and every question and measure, unranked; `describe` looks names up and `catalog`
  gives the full rows with filters.
- A tool refuses an argument it does not take, naming the closest ones, instead of ignoring it.
- The run reply states the absolute directory the delivered files are in, and the absolute path of the report for the
  user, however many files were delivered.

### Measures

- Every shipped measure declares its parameters: a level (`locked`, `profile_overridable`, `runtime_slot`), a default
  or a rule that derives it from the data, and a source (a paper or a tool version). The engine refuses a call or a
  template that sets a parameter above its level, with a page that says why and what to do instead.
- Each measure is checked against a golden reference: a direct run of the standard tool on fixed inputs.
- Results carry a canonical id: the measure, a variant if one changed the recipe, the swept values and which
  positions were used (for example registered or called boundaries). Results with different ids are not presented as
  comparable.
- Lab or pipeline conventions are variants (`variants/<name>.yaml`), selected with `preset=`; they cannot change a
  locked parameter. The CustardPy defaults ship as the variant `custardpy_defaults`.
- A length that must be whole bins (an insulation window, a pileup flank) is refused, never rounded, when it does not
  fit the bin size; the refusal gives the nearest valid values.
- A measure with an output that needs the control condition can run without the control; that output is left out and
  named.
- New measures in the core set include trans contacts and chromosome-pair enrichment, matrix correlation, insulation
  profiles and track correlation, contacts between interval classes, site-pair contacts between two site sets,
  rescaled domain pileups, the directionality index, domain retention by reciprocal overlap, Pearson correlation maps,
  E1 against 1D signal and expression by compartment.

### Input formats

- Juicer `.hic` is read natively where a standard tool exists: Juicer/CustardPy PC1 for compartments, CustardPy
  InsulationScore for insulation, HiCCUPS for loops, Arrowhead for domains, `juicer_tools dump` for contact maps.
- For other analyses a `.hic` sample is converted to a cooler once per bin size and balanced with ICE; the receipt
  lists each conversion. `conversion_store` shares finished conversions between workspaces.
- Which compartment recipe runs follows the samples' format; a selection mixing cooler-only and `.hic`-only samples is
  refused with the fix named.

### Operators

- An operator is a contract (its YAML), one registered image and an entry: a Python function or a script run directly
  in the operator's image with a `job.json` / `result.json` contract.
- An operator may register several `methods` (for example `insulation`: `cooltools` or `custardpy_image`), each with
  its own implementation, formats, outputs and reference; a measure locks the method it reads.
- `execution: {cores: N}` caps the cores per job of a serial operator, and the rest go to other ready steps.

### Running

- Python steps run in the registered worker image by default (`runner: image`); `runner: host` runs them in the
  current environment. Without the image, `explain` refuses and names the path.
- The workspace keeps its metadata in one SQLite database; one engine process owns a workspace at a time. A workspace
  the engine did not create is refused rather than upgraded.

### Setup and docs

- `environment.lock.txt` gives the exact tested package set; `data/registry/FIELDS.md` shows how to register a dataset,
  with a minimal example.
- New reference pages: MCP tools and the Python interface, measure parameters, Juicer `.hic` input.
