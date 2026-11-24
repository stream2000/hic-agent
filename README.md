# HiCAgent

HiCAgent runs reproducible Hi-C analyses on registered datasets for AI agents. An agent asks a question in the
user's words; the engine matches it to a registered question template or composes one from registered
measures, shows the plan with every parameter's value and source, and runs it with the checks its steps need. Each
measure's parameters have one source, which the engine enforces, so the same quantity is computed the same way in
every question.

The shipped library has two asset sets. `core` holds the measures and operators and is all the engine loads by
default. `lab` builds on it and adds six question templates (boundary enrichment, compartment-stratified domains,
reference DRF segments, time-course endpoints, structure change and recovery, treatment-factor comparison); enable it
as shown under "Run a query". Input maps can be cooler/mcool or Juicer `.hic`.

Version 0.1.0. What changed: [CHANGELOG.md](CHANGELOG.md).

## Install

Clone with the asset library, which is a git submodule at `assets/`
(`git clone --recurse-submodules …`, or `git submodule update --init` in an existing clone).
On Linux, create and activate the Python 3.12 environment from the repository root.
Use an editable install so the engine can load the asset library from the checkout.
The tier runner uses Bash, rsync, and the standard Linux command-line utilities.

```sh
conda env create -f environment.yml
conda activate hicagent
python -m pip install -e .
```

`environment.yml` solves the latest packages. For the exact package set the tests ran on, create the environment from
the lock file instead: `conda create -n hicagent --file environment.lock.txt`.

By default every Python step runs in the registered worker image (`runner: image`), so results do not depend on the
packages of the machine; it needs Apptainer, and `explain` refuses with the missing path when the image is not installed.
Build it from the activated environment with `scripts/runtime/build-assets-image.sh <images>/hicagent-assets.sif`
(Apptainer and conda-pack; it writes a `.json` sidecar beside the image that the engine reads), or run the steps in the
Python environment you just created with `runner: host` (`HICAGENT_RUNNER=host`). See [CONFIG.md](CONFIG.md).

If the hicreppy 0.1.0 wheel installs a top-level `tests` package in
site-packages, move that directory out of site-packages before running the
suite so Python imports the repository's tests.

## Configure

Register your input maps and choose where to store workspace objects and receipts.
The configuration guide describes YAML settings, dataset registration, and
environment overrides, including `HICAGENT_CONFIG`, `HICAGENT_REGISTRY`,
and `HICAGENT_WORKSPACES`. [CONFIG.md](CONFIG.md)

## Run a query

The six question templates are in the `lab` set, so name it: `asset_sets=["lab"]` in Python, `--asset-sets lab` on the
MCP server, `HICAGENT_ASSET_SETS=lab` in the environment, or `asset_sets: [lab]` in the configuration file (the sets it
requires come along). With none named, only `core` is loaded and a question template is refused as "not a template of
this asset set". Steps run in the registered worker image unless you set `HICAGENT_RUNNER=host` (Install above).

Over MCP (`python -m hicagent.mcp_server --dataset my_dataset --asset-sets lab`), an agent calls `ask` with the
request, `explain` to get the plan, `run(plan_id=...)` to run it, and `detail` to read the results. The tools and the
client configuration are in [docs/reference/operations.md](docs/reference/operations.md).

The same from Python, with `my_dataset` replaced by a dataset in your registry
([data/registry/FIELDS.md](data/registry/FIELDS.md) says how to register one):

```python
import hicagent

ws = hicagent.open_workspace("my_dataset", asset_sets=["lab"])
request = ws.ask("Which boundaries depend on which factors, and are they enriched for factor peaks?",
                 "which boundaries need which factor?", query="boundary-multifactor-enrichment")
plan = ws.explain(request_id=request["request_id"], query="boundary-multifactor-enrichment")
print(plan["status"], plan["decisions"])  # "needs_input": choices still open; explain again with params=... to settle them
if plan["status"] == "ready":
    result = ws.run_plan(plan["plan_id"])    # waits until the computation is done
    print(result["run_id"])                  # then ws.detail(run_id=...) reads steps, checks and cards
```

This question needs `factor_groups` (factor names, each mapped to conditions of your dataset), which the engine
never infers; until it is given in `params`, the plan stays `needs_input` and names what is missing.

## Test

```sh
scripts/test/tier.sh core   # behaviour tests; blocks every commit
scripts/test/tier.sh e2e    # one question end to end on synthetic data
```

The core tier takes a few minutes (2–5 on the machines it was measured on). See [docs/TESTING.md](docs/TESTING.md).

The offline harness requires Apptainer with permission to use the isolated
`none` network and a local Linux SIF image. Use an image compatible with the
activated Conda environment with Bash, rsync, and standard command-line tools.
For example, build an Ubuntu 24.04 image from this Apptainer definition.

```text
Bootstrap: docker
From: ubuntu:24.04

%post
    apt-get update
    apt-get install -y --no-install-recommends rsync git
    rm -rf /var/lib/apt/lists/*
```

```sh
apptainer build --fakeroot test-base.sif test-base.def
HICAGENT_CLEAN_IMAGE="$PWD/test-base.sif" scripts/test/clean_env.sh
```

The harness mounts the checkout and Conda environment read-only. It prints the
local directory for test logs and JUnit results. Set `HICAGENT_CLEAN_OUTPUT`
to store results outside the checkout at a location of your choice.

## Documentation

- [Design](docs/design/problem.md)
- [Engine overview](docs/method/engine-overview.md)
- [Writing assets](docs/guides/assets/checklist.md)
- [Library catalogue](docs/queries/index.md)
- [Evaluation](docs/evaluation/index.md), starting with [how we score](docs/evaluation/scoring.md)
- [Field-level reference](docs/reference/index.md)

The HiCAgent code is licensed under Apache-2.0. See [LICENSE](LICENSE) and
[NOTICE](NOTICE) for third-party credits and terms.
