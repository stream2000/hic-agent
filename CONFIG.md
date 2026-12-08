# Runtime configuration

hicrun (`src/hicrun/config.py`) takes its settings from environment variables, then from one optional YAML file
(`HICRUN_CONFIG`, else `/etc/hicrun/config.yaml` when it exists; start with
[config.example.yaml](config.example.yaml)), then from defaults. An environment variable wins over the file.

| YAML key | Environment variable | Default or purpose |
| --- | --- | --- |
| assets | HICRUN_ASSETS | The asset set: `measures/`, `queries/`, `recipes/`, `images.yaml`. Default `assets/` of this checkout (the assets submodule). |
| references | HICRUN_REFERENCES | The references root: `<assembly>/gc.<bin>.parquet`, `<assembly>/arms.tsv`. Default `~/.local/share/hicagent/references`. |
| images | HICRUN_IMAGES | The folder with the SIF files `images.yaml` names. Default `~/.local/share/hicagent/images`. |
| registry | HICRUN_REGISTRY | A folder of dataset registrations (`<name>.yaml`), or several folders or files separated by `:` (a list in YAML). How to write one: [data/registry/FIELDS.md](data/registry/FIELDS.md). |
| work | HICRUN_WORK | Where job folders, cards, reports and the ledger go. Default `./hic` under the current folder. |
| cores | HICRUN_CORES | Cores this session may use. Default: the CPU count. |
| gpu | HICRUN_GPU | A CUDA device (an index such as `0`, or a GPU UUID) for measures whose `cost` asks for one. Default: none. Read on each call. |
| cache | (file only) | A read-only folder of finished heavy job folders (`<measure>/<label>-<key>/`, for example kept from earlier runs). A heavy job that misses in the work folder is copied in from it when its folder is there, then reused as usual. Default: none. |
| heavy_store | HICRUN_HEAVY_STORE | A read-only folder of finished heavy job folders shared across work folders (`<measure>/<label>-<key>/`). A heavy job (`.hic` conversion, loop calls, site-pair pile-ups) that misses in the work folder and the cache is answered in place from the store folder of its key, under any label: only the same input files, parameters, references, image digest and heavy-step version hit. Nothing is written there; a miss computes in the work folder as usual. A hit is recorded in the ledger (`heavy_store: {folder, key}`) and in the measure's `jobs.tsv`. Default: none. |
| plan_only | HICRUN_PLAN_ONLY | `true` (or `1`) runs no new job: a call is checked and keyed as usual, a finished job is reused, and a call that would have to run a job is recorded instead (`<work>/PLAN-CALLS.jsonl` and its run log line), prints a short page saying so and ends the process (exit 0). On when any source sets it (the environment, the config file in use, `/etc/hicrun/config.yaml`). Default: off. |

`bin/hic` runs `python3 -m hicrun` with `src/` on `PYTHONPATH`. It uses `/usr/bin/python3` unless `HICRUN_PYTHON`
names another interpreter; that interpreter needs PyYAML. Each job runs in its image with Apptainer, which must be on
`PATH`.

## The test runner's settings

`src/hicagent_config.py` is a separate settings module. hicrun does not read it. `scripts/test/tier.sh` reads its
`runs` setting (`HICAGENT_RUNS`, default `~/.local/share/hicagent/runs`) for the test record directory, and the
hicagent-bench repository reads it for its own settings. It takes `HICAGENT_CONFIG` or
`$XDG_CONFIG_HOME/hicagent/config.yaml`.
