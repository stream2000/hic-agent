# Runtime configuration

hicrun (`src/hicrun/config.py`) takes its settings from environment variables, then from one YAML file, then from
defaults. An environment variable wins over the file. The file is the first that exists of `HICRUN_CONFIG`,
`~/.hicagent/config.yaml` and `/etc/hicrun/config.yaml` ([config.example.yaml](config.example.yaml) shows the keys).

The installer writes `~/.hicagent/config.yaml` with `hic setup config`, and keeps it on a rerun. It names three
folders under `~/.hicagent/`: `images`, `references`, `registry` (what `hic register` and `hic demo` write), and the
asset set of the installed checkout. It writes no `work`: results, the run log and the sessions of `hic ask` (what
`hic ui` shows) go to `./hic` in the folder a command runs in, so each project keeps its own.
`hic setup config --set images=/data/sif` changes one key and keeps the rest; `--force` writes the file again.
`hic doctor` prints the file in use and every folder.

| YAML key | Environment variable | Default or purpose |
| --- | --- | --- |
| assets | HICRUN_ASSETS | The asset set: `measures/`, `queries/`, `recipes/`, `images.yaml`. Default `assets/` of this checkout (the assets submodule). |
| references | HICRUN_REFERENCES | The references root: `<assembly>/gc.<bin>.parquet`, `<assembly>/arms.tsv`. Default `~/.hicagent/references`. hg38, hg19, mm10 and mm39 are prepared there from UCSC when a job first needs them and the assembly has no folder yet (`hic setup references <assembly>` does it ahead); a folder hic did not make is used as it is and never changed. |
| images | HICRUN_IMAGES | The folder with the SIF files `images.yaml` names (Apptainer). Default `~/.hicagent/images`. An image a job needs is fetched there the first time from the source `images.yaml` registers (`hic setup images [names\|--all]` does it ahead); Docker and Podman pull a registry image into their own store, and an image the project builds is downloaded there as an archive and loaded. |
| engine | HICRUN_ENGINE | The container engine: `apptainer`, `docker` or `podman`. Default: the first of them that works, in that order. |
| registry | HICRUN_REGISTRY | A folder of dataset registrations (`<name>.yaml`), or several folders or files separated by `:` (a list in YAML). `hic register` writes to the first folder. How to write one by hand: [data/registry/FIELDS.md](data/registry/FIELDS.md). |
| work | HICRUN_WORK | Where job folders, cards, reports, the run log, the ledger and the `hic ask` sessions go. Default `./hic` under the current folder, so each project keeps its own results and history (the installer writes no `work`; a config file from an installer before 12-10 sets `~/.hicagent/work`, one folder for every project). |
| cores | HICRUN_CORES | Cores this session may use; the jobs of a call, and of a replay, share them. Default: the cores this process may run on (its CPU affinity, as set by `taskset` or a batch scheduler), else the CPU count. |
| gpu | HICRUN_GPU | A CUDA device (an index such as `0`, or a GPU UUID) for measures whose `cost` asks for one. Default: none. Read on each call. |
| cache | (file only) | A read-only folder of finished heavy job folders (`<measure>/<label>-<key>/`, for example kept from earlier runs). A heavy job that misses in the work folder is copied in from it when its folder is there, then reused as usual. Default: none. |
| heavy_store | HICRUN_HEAVY_STORE | A read-only folder of finished heavy job folders shared across work folders (`<measure>/<label>-<key>/`). A heavy job (`.hic` conversion, loop calls, site-pair pile-ups) that misses in the work folder and the cache is answered in place from the store folder of its key, under any label: only the same input files, parameters, references, image (its registered content) and heavy-step version hit. Nothing is written there; a miss computes in the work folder as usual. A hit is recorded in the ledger (`heavy_store: {folder, key}`) and in the measure's `jobs.tsv`. Default: none. |
| prefer_light_images | HICRUN_PREFER_LIGHT_IMAGES | `true` runs a job of a measure that an image's `same_results_as` in `images.yaml` lists in that image, instead of the one the measure names: 71 measures and the compare step run in `custardpy-slim-3.6.1` (1.4 GB) instead of `custardpy-3.6.1` (a 27.6 GB download), the configuration the evaluation ran; the two are registered as giving the same outputs. Such a job is keyed by the image it runs in, so a change of the setting computes those jobs again once. job.json and the ledger record `substitute_for`, and the result card and `hic methods` say where the job ran. The environment variable wins over the file either way (`1` or `0`). Default: off; `hic setup config` writes `true` into a new file (the installer's), and an existing file keeps its value. `hic doctor` shows the setting. |
| agent | (file only) | The coding agent `hic ask` starts: `claude` or `codex`. Default: the first one logged in, Claude Code before Codex. |
| ask_full_access | (file only) | `true` lets `hic ask` run Codex with full access on an Apptainer host (Codex's sandbox cannot start Apptainer); the same as `hic ask --full-access` once. Default: off, and `hic ask` refuses with the reason. |
| plan_only | HICRUN_PLAN_ONLY | `true` (or `1`) runs no new job: a call is checked and keyed as usual, a finished job is reused, and a call that would have to run a job is recorded instead (`<work>/PLAN-CALLS.jsonl` and its run log line), prints a short page saying so and ends the process (exit 0). On when any source sets it (the environment, the config file in use, `/etc/hicrun/config.yaml`). Default: off. |

`bin/hic` runs `python3 -m hicrun` with `src/` on `PYTHONPATH`. It uses `/usr/bin/python3` unless `HICRUN_PYTHON`
names another interpreter (the installer sets it to the Python it found or made); that interpreter needs PyYAML.
Each job runs in its image with the configured engine, which must be on `PATH`. A job's key holds the image's registered content (its `sha256` in `images.yaml`) whichever engine runs it, so a job finished under Apptainer is reused under Docker; only a Docker or Podman build from the image's Dockerfile is keyed apart. job.json and the ledger record the digest that ran (`image_digest`).

Settings changed from `hic settings` or the Settings page of `hic ui` (kept in `settings.db` beside the config file) include
`ui_port`, the port of `hic ui` (8765; `HICRUN_UI_PORT`). When it is in use, `hic ui` takes the next free one of
the 19 ports after it and says so.

`HICRUN_DEBUG=1`, or `--debug` anywhere on a `hic` command line, shows the whole traceback of a known failure (a
download, the container engine, a refused call), which otherwise prints as one line with what to do.

## Disk

Before a large download (an image, an assembly's genome) hic prints its size and the free space where it goes, and
stops with the setting to change when there is not enough: an Apptainer conversion of a registry image needs about
five times the download, a Docker or Podman load about four times, in the engine's store. An interrupted download
keeps what it has and goes on at the next use. `hic doctor` shows the free space; `hic doctor --disk` adds the disk
used by the images, the references, the work folder and the engine's store. `hic clean --dry-run` lists what
`hic clean` would remove, only among what hic fetched: partial downloads, images it fetched that are no longer
registered, and a genome FASTA it downloaded once its tables are made. Files it did not fetch are listed as not
ours and kept, as are registered data, the work folder's results and the images in use; a folder whose download is
running is skipped.

## The test runner's settings

`src/hicagent_config.py` is a separate settings module. hicrun does not read it. `scripts/test/tier.sh` reads its
`runs` setting (`HICAGENT_RUNS`, default `~/.local/share/hicagent/runs`) for the test record directory, and the
hicagent-bench repository reads it for its own settings. It takes `HICAGENT_CONFIG` or
`$XDG_CONFIG_HOME/hicagent/config.yaml`.
