---
title: Provenance and reproducibility
status: current
source: "docs/reference/data-and-workspace.md; docs/reference/delivery-and-save.md; src/hicagent/executor.py; src/hicagent/schema"
---

# Provenance and reproducibility

A scientific workflow must be reproducible: the same question asked again on the same data should be answered the same way, with the same result. The engine is built so that this holds by construction and can be checked from its records, without trusting anyone's description of what was done. This page explains the records that make that possible. Field-level formats are in [reference/data-and-workspace.md](../reference/data-and-workspace.md) and [reference/delivery-and-save.md](../reference/delivery-and-save.md).

## Same question, same data, same bytes

Rerunning a template with the same parameters on the same registered data gives the same products, byte for byte, with the same object IDs and content hashes. Three properties of the engine make this so:

- **Identities do not depend on when or where a run happened.** An object ID is derived from the type, the content hash, the step's reuse key and the output name; the run ID and the time are left out. A step that computes the same thing twice yields the same ID.
- **Everything that varies is a declared input.** Randomness in a computation (random baselines, downsampling draws, label shuffles) comes from seed parameters with stated defaults (`random_seed`, `depth_seed`), recorded with every product. The run ID, the time and the machine go into the receipt, not into products.
- **A computation that already exists is reused, not recomputed.** Each job's reuse key is computed from its operator and operator version, the inputs it actually reads and the parameters it actually uses. If the workspace holds a product with that key, the step is skipped and the registered product is used.

This is the engine's answer to the first of three questions an evaluation asks about stability across repeated runs ([evaluation/judging.md](../evaluation/judging.md)): whether the **product** is the same. Products of repeated engine runs can be compared by their content hashes directly. The other two questions, whether the same analytical **choices** were made and whether the same **algorithm** was used, are read from the receipt, which records both.

## The records

### Identity records

Every registered object has an identity record (`identity.json`) beside its data, written once and never changed; a change makes a new object. It holds:

- the **type** and the **content hash** (the sorted relative paths and sha256 of every data file; for a cooler or mcool file, the digest of its content in place of its bytes: every dataset and attribute, without the creation date and the HDF5 object-header times the writers stamp, so two runs that write the same matrix give the same hash. The record also keeps the byte hash of each file, which the integrity check and the delivery compare);
- **facts** about the object (assembly and chromosome lengths, binning, sample, condition, replicate, how it was derived), each with its source: read from the `data`, recorded by the `engine`, or `declared` by a person;
- **unknown** fields, listed explicitly, so that "unknown" is never read as "consistent";
- **provenance**: for a step output, the template and its version, the step, the operator and its version (or the script path for a script step), the run ID, the input objects, the parameters, the reuse key, the library version and the operator's statistics; for registered data, the registration;
- **labels**: origin and check status ([design/checks.md](../design/checks.md)).

Checks read these records, not the data files, which is why a check can be answered before anything is computed.

### Versions are content hashes

Versions of operators, checks and templates are hashes of their content, never typed by hand. A product's provenance therefore pins exactly which definition produced it: change one line of an operator and its version changes, the reuse keys that depend on it change, and the old products are no longer reused. The library as a whole has a digest too, recorded in each product's provenance (`library`), and an evaluation records the engine commit and the library digest with every run.

### Images

Every step runs in a registered image, and the image is part of the version. Each image record
(`assets/sets/core/references/images/<id>.yaml`) gives where it comes from (a `docker://…@sha256:` digest to pull, or
a local SIF for the engine's worker image), and the size and sha256 of the local SIF file. The runner checks size and
digest before each step. The image's digest, and for the worker image its Python interpreter and the hash of its
environment, enter every operator version and so every reuse key: a different image gives different versions, never a
silent reuse. Under `runner: host` the steps run in the current Python environment instead; their reuse keys record host mode, the Python version and the digest of the library's environment file, so host and image products are never reused for each other, and a changed Python or environment file reuses nothing.

### Registered data

Input matrices are hashed in full once, at registration. On every later use the engine compares only size and modification time; when they disagree with the registration, compilation names the file and a person updates the registration. A changed hash makes a new matrix object, and nothing computed from the old one is reused. External interval files a user brings (peak sets, loop tables) are imported read-only with a content hash that excludes their path, so the same file under another path is the same object.

### Receipts

Each run writes a receipt (`runs/<run id>/receipt.json`): the call as made, every parameter's value and where it came from (caller, dataset default convention, template default), the samples each step was bound to, each job's time, the machine it ran on and its peak memory, which steps were reused, every check's result with per-unit details, accepted checks with the units and values that mismatched, and the delivered files with their hashes. The methods text in the delivery is written by the engine from the receipt, so every statement in it can be traced back.

### Delivery

The delivered files are written under `result/<template name>/` together with an index (`index.json`) listing every file, the object it came from, its row filters and its sha256 ([reference/delivery-and-save.md](../reference/delivery-and-save.md)). A delivery can be checked against the workspace without reading either side's description of it.

### Regression records

When the engine saves a template that ran, it writes a regression case beside it (`tests/cases.yaml`): the dataset, the parameters with their sources, the input objects, and each output object's ID and content hash. A later run of the same case can be compared against these hashes, and "find" shows the case's parameters as a call example for the template.

## What is not covered

The engine records what goes through it. Code run outside the engine (an agent calling cooler in a shell) leaves no record and its products have no object IDs. Replaying a run from its receipt and comparing output hashes automatically, and exporting lineage to other systems, are not part of this release ([design/roadmap.md](../design/roadmap.md)).
