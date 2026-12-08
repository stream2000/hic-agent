# HiCAgent

HiCAgent gives AI agents Hi-C analyses whose steps are already verified. The runtime, `hicrun`, is plain Python with
a command line, `hic`. It reads a flat asset set and runs each registered recipe in its registered image:

- a **verified query** answers one type of question end to end; its call result (`RESULT.md`) gives the reading of
  each part it runs, with the gates and the forks the query declares, and its `REPORT.md` holds every line in full and
  every table;
- a **measure** is one defined quantity, computed by a recipe that calls the standard tool (cooltools, cooler,
  CustardPy and others) in a registered image; every parameter has a default and a source, and its `CARD.md` is the
  full record of the call;
- a **compare** tests one value between conditions with the dataset's registered design (biological units, strata,
  pairs).

Every call the agent makes writes its result (`RESULT.md` in the call's folder) and prints it whole when it ends: its
status, the problems to handle, the key choices, where the answer is and which file holds what; the run log
(`<work>/RUNLOG.md`) lists the calls, one line each ([interaction design](docs/interaction-design.md)). Every job is recorded in a ledger (`<work>/ledger.jsonl`): recipe and image digests, inputs, parameters (default or
changed) and output digests. The same job asked again in one work folder is answered from its folder; a heavy job
(a `.hic` conversion, loop calls) can also be read from a shared read-only store ([CONFIG.md](CONFIG.md)). Input maps
can be cooler/mcool or Juicer `.hic`.

How an agent uses it: [src/hicrun/USAGE.md](src/hicrun/USAGE.md). What changed: [CHANGELOG.md](CHANGELOG.md).

## Install

The `hic` command needs Python 3.12 with PyYAML on the host, and Apptainer for the images; the analysis packages run
inside the registered images, not on the host.

```sh
bin/hic --help                                  # uses /usr/bin/python3, or HICRUN_PYTHON
```

For development (tests and release checks), create the Conda environment from the repository root:

```sh
conda env create -f environment.yml             # or, for the exact tested set: conda create -n hicagent --file environment.lock.txt
conda activate hicagent
```

The asset library is a git submodule at `assets/` (`git clone --recurse-submodules …`, or `git submodule update
--init`); the set is that repository's root. Its images are listed in its `images.yaml`;
`scripts/runtime/build-assets-image.sh <images>/hicagent-assets.sif` builds the `hicagent-assets` image from an
activated environment satisfying `assets/images/hicagent-assets.environment.yml` (Apptainer and conda-pack).

## Configure

hicrun reads where things are from environment variables or one YAML file (`HICRUN_CONFIG`); see
[CONFIG.md](CONFIG.md):

```sh
export HICRUN_ASSETS=/path/to/hicagent-assets
export HICRUN_REGISTRY=/path/to/registry          # dataset registrations, one <name>.yaml each
export HICRUN_REFERENCES=/path/to/references      # <assembly>/gc.<bin>.parquet, <assembly>/arms.tsv
export HICRUN_IMAGES=/path/to/images              # the SIF files images.yaml names
export HICRUN_WORK=$PWD/hic                       # results and the ledger
```

How to register a dataset: [data/registry/FIELDS.md](data/registry/FIELDS.md).

## Run

```sh
hic list compartments                            # every query and measure of one analysis keyword, one line each
hic describe compartment_comparison e1_concordance   # choosing: what each answers and does not
hic describe compartment_comparison --detail     # before the call: parameters (default, source), decisions, limits
hic describe --api                               # the call contract of import hicrun, generated from the code
hic query compartment_comparison my_dataset reference='Normal colon' condition='Primary colorectal tumour'
hic measure compartment_eigenvector my_dataset --samples a,b
```

The same from Python:

```python
import hicrun as hic

ds = hic.dataset('my_dataset')
out = hic.query('compartment_comparison', ds, reference='Normal colon', condition='Primary colorectal tumour')
print(out.report())
```

## Test

```sh
scripts/test/tier.sh core          # tests/: the runtime, synthetic data only; blocks every commit
```

The asset set's own tests run in their images from the assets repository:
`scripts/test/integration.sh <images> <this checkout>` (with `--references` before a release). See [docs/TESTING.md](docs/TESTING.md).

## Documentation

- [How an agent uses hicrun](src/hicrun/USAGE.md)
- [Configuration](CONFIG.md) and [dataset registration](data/registry/FIELDS.md)
- [Testing](docs/TESTING.md)
- [Evaluation](docs/evaluation.md)
- Evaluation questions and the local runner: questions from published analyses, with their data, judging sheets
  and scoring points, and `eval/run.py`, which puts one to your own agent in a sandbox. They are kept in the lab's
  copy of this repository (`eval/`) and are not published here, so that the answers stay out of public trees.

The HiCAgent code is licensed under Apache-2.0. See [LICENSE](LICENSE) and [NOTICE](NOTICE) for third-party credits
and terms.
