---
title: Write your own asset set
status: current
source: "src/hicagent/library/sets.py; tests/core/runtime/test_asset_sets.py; assets/sets/lab/assetset.yaml"
---

# Write your own asset set

You can add analyses to the library by writing a set of your own. The engine does not change.

A set is a directory that holds an `assetset.yaml` and the assets it adds. Each asset lives in its own file, so a set
never edits another set's files. It only adds files next to them.

## The manifest

```yaml
name: chromatin-loops-plus      # any name; the directory's name when the set lives in a repository's sets/
version: clp-1                  # your release label
format: 1
requires: [core]                # the sets whose assets this set uses (their own requirements come along)
overrides: []                   # paths of other sets' files this set replaces (see below)
```

- **`requires`.** List every set whose assets you use. A name you use must be defined in your set or in a set you
  require, directly or through another set. Registration refuses any other name, naming the file that uses it.
- **Tool roles.** The roles are `environment`, `execution_environment`, `build`, `composition`, `cards`, `response` and
  `listing`. Exactly one enabled set declares each of them; in the standard repository that is `core`. Leave them out
  of your manifest unless your set is meant to replace core's tools.

## The files

Use the same layout as any set, one entity per file:

- `operators/<name>.yaml` with its `.py`;
- `fragments/<name>/fragment.yaml`;
- `queries/<name>/query.yaml`;
- `measures/<name>.yaml`. A new measure is strict: a `parameters:` map (each entry with its `level`, default and
  source), a `family` and at least one `golden` reference; the library does not load otherwise. Only measures named
  in the set's `assetset.yaml` `legacy_measures` may go without. Whole bins (`multiple_of`), id parts, `applies_with`,
  `switches` and optional control outputs are in [measure parameters](../../reference/measure-parameters.md);
- `checks/<name>/check.yaml` with its `check.py`;
- `types/<name>.yaml`;
- `vocabulary/<section>/<name>.yaml`, where the sections are concepts, scales, inputs, labels, group_classes
  and applies_to;
- `variants/<name>.yaml` (`kind: variant`): a registered set of values for the measures it extends, chosen with
  `preset=`; each block names its `group:`, and a variant may not change a locked parameter
  ([variants](../../reference/measure-parameters.md#variants));
- `glossary/<key>.yaml`;
- `references/<kind>/<name>.yaml`.

A new kind of definition needs nothing more than its own directory. For example, a `palettes/warm.yaml` read by a
tool of yours is placed in the library like any other file.

An operator of your set may import core's helpers as core's own operators do (`from ._common import ...`). In the
library, every set's `operators/` is one directory.

## Enabling it

Give the set by name, when it is under the repository's `sets/`, or by directory:

- `open_workspace(..., asset_sets=['lab', '/path/to/chromatin-loops-plus'])`;
- the config key `asset_sets: [...]`;
- `HICAGENT_ASSET_SETS=lab:/path/to/chromatin-loops-plus`.

The sets you require come along automatically. When nothing is configured, the repository's sets that require nothing
are loaded (`core`).

## Collisions and overrides

Two sets that define the same thing have a file at the same path, and that is refused. To replace another set's file
on purpose, list its path under `overrides:`. The entry can be:
- the full path (`vocabulary/concepts/window.yaml`);
- the path without its extension (`operators/insulation`, which covers `insulation.yaml` and `insulation.py`);
- a directory (`fragments/loop-calls`).

Your file then replaces the earlier one. A name defined at two different paths is refused outright, because an
override can only replace a file at the same path.

## Identity

Each set is registered as its own revision. Its version is the hash of its files' paths and contents. Hidden files
and Python-generated files are not part of a set. The library version hashes the ordered list of set names and
versions, plus the overrides. Every receipt lists the sets it ran with (`asset_sets`). An operator, check or
template version depends only on content, so moving an asset between sets does not change it.

## Checking it

`tests/core/runtime/test_asset_sets.py::test_a_new_set_with_a_new_kind_of_definition_loads_without_an_engine_change`
writes such a set from scratch and loads it. To check yours, register a workspace with it enabled
(`ws.register_assets()`). Registration runs the scope check and the build tool's `--check` over the whole library.
