# Runtime configuration

hicrun (`src/hicrun/config.py`) takes its settings from environment variables, then from one optional YAML file
(`HICRUN_CONFIG`; start with [config.example.yaml](config.example.yaml)), then from defaults. An environment
variable wins over the file.

| YAML key | Environment variable | Default or purpose |
| --- | --- | --- |
| assets | HICRUN_ASSETS | The asset set: `measures/`, `queries/`, `recipes/`, `images.yaml`. Default `assets/` of this checkout (the assets submodule). |
| references | HICRUN_REFERENCES | The references root: `<assembly>/gc.<bin>.parquet`, `<assembly>/arms.tsv`. Default `~/.local/share/hicagent/references`. |
| images | HICRUN_IMAGES | The folder with the SIF files `images.yaml` names. Default `~/.local/share/hicagent/images`. |
| registry | HICRUN_REGISTRY | A folder of dataset registrations (`<name>.yaml`), or several folders or files separated by `:` (a list in YAML). How to write one: [data/registry/FIELDS.md](data/registry/FIELDS.md). |
| work | HICRUN_WORK | Where job folders, cards, reports and the ledger go. Default `./hic` under the current folder. |
| cores | HICRUN_CORES | Cores this session may use. Default: the CPU count. |
| gpu | HICRUN_GPU | A CUDA device (an index such as `0`, or a GPU UUID) for measures whose `cost` asks for one. Default: none. Read on each call. |

`bin/hic` runs `python3 -m hicrun` with `src/` on `PYTHONPATH`. It uses `/usr/bin/python3` unless `HICRUN_PYTHON`
names another interpreter; that interpreter needs PyYAML. Each job runs in its image with Apptainer, which must be on
`PATH`.

## The test runner's settings

`src/hicagent_config.py` is a separate settings module. hicrun does not read it. `scripts/test/tier.sh` reads its
`runs` setting (`HICAGENT_RUNS`, default `~/.local/share/hicagent/runs`) for the test record directory, and the
hicagent-bench repository reads it for its own settings. It takes `HICAGENT_CONFIG` or
`$XDG_CONFIG_HOME/hicagent/config.yaml`.
