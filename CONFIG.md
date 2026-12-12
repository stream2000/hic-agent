# Runtime configuration

hicrun (`src/hicrun/config.py`, `src/hicrun/settings.py`) resolves settings in order: **environment variable > settings
database (`settings.db`) > YAML config file > default** for runtime settings managed by `hic settings`. Path, `engine`,
`conversion_cache`, and `plan_only` keys follow **environment variable > YAML config file > default**. The config file
is the first that exists of `HICRUN_CONFIG`, `~/.hicagent/config.yaml`, and `/etc/hicrun/config.yaml`
([config.example.yaml](config.example.yaml)).

The installer writes `~/.hicagent/config.yaml` via `hic setup config` (preserved on upgrade), setting `images`,
`references`, `registry`, `assets`, and `prefer_light_images: true`. It leaves `work` unset so results, the run log,
and `hic ask` sessions default to `./hic` in the current project folder. Use `hic setup config --set images=/data/sif`
to update one key (`--force` rewrites the file), and `hic doctor` to inspect active paths and settings.

## Config file keys

| YAML key | Environment variable | Default and purpose |
| --- | --- | --- |
| `assets` | `HICRUN_ASSETS` | Asset set (`measures/`, `queries/`, `recipes/`, `images.yaml`). Default: `assets/` of this checkout. |
| `references` | `HICRUN_REFERENCES` | Reference root (`<assembly>/gc.<bin>.parquet`, `<assembly>/arms.tsv`). Default: `~/.hicagent/references`. `hg38`, `hg19`, `mm10`, and `mm39` are built from UCSC on first use (`hic setup references <assembly>` ahead of time). |
| `images` | `HICRUN_IMAGES` | Apptainer SIF directory for `images.yaml`. Default: `~/.hicagent/images`. Images are fetched on first use (`hic setup images [names\|--all]` ahead of time); Docker/Podman pull registry images into their own store and load project-built archives from here. |
| `data` | `HICRUN_DATA` | Download directory for public-URL maps passed to `hic register` (`<data>/<dataset>/<file>`). Default: `~/.hicagent/data`. |
| `engine` | `HICRUN_ENGINE` | Container engine: `apptainer`, `docker`, or `podman`. Default: first working engine in that order. |
| `registry` | `HICRUN_REGISTRY` | Dataset registration folder (`<name>.yaml`), or `:`-separated folders/files (YAML list). `hic register` writes to the first folder. Format: [data/registry/FIELDS.md](data/registry/FIELDS.md). |
| `work` | `HICRUN_WORK` | Job folders, cards, reports, run log, ledger, and `hic ask` sessions. Default: `./hic` in the current folder (installers before 12-10 set `~/.hicagent/work`). |
| `cores` | `HICRUN_CORES` | Cores shared across jobs in a session. Default: process CPU affinity (`taskset`/scheduler), else CPU count. Override per call with `cores=<n>`. |
| `gpu` | `HICRUN_GPU` | CUDA device index or UUID for measures requiring a GPU. Default: none. Read on each call. |
| `cache` | *(file / `settings.db`)* | Read-only folder of finished heavy jobs (`<measure>/<label>-<key>/`). On a miss in `work`, matching folders are copied in and reused. Default: none. |
| `heavy_store` | `HICRUN_HEAVY_STORE` | Read-only folder of finished heavy jobs (`<measure>/<label>-<key>/`, e.g. `.hic` conversion, loop calls, pile-ups) shared across work folders. On a miss in `work` and `cache`, matching keys (same inputs, parameters, references, image content, and heavy-step version, under any label) are served in place without copying; hits are logged in the ledger (`heavy_store: {folder, key}`) and `jobs.tsv`. Default: none. |
| `conversion_cache` | `HICRUN_CONVERSION_CACHE` | Writable cache of completed `.hic` conversions (`hic_to_cool`), keyed by content and shared across work folders. Default: `$XDG_CACHE_HOME/hicagent/conversions` (or `~/.cache/hicagent/conversions`). Set to `off` to disable. |
| `prefer_light_images` | `HICRUN_PREFER_LIGHT_IMAGES` | When `true`, measures listed under another image's `same_results_as` in `images.yaml` run in that lighter image (71 measures and `compare` use `custardpy-slim-3.6.1`, 1.4 GB, instead of `custardpy-3.6.1`, 27.6 GB). Jobs are keyed by the image actually run (toggling recomputes once); `job.json`, ledger (`substitute_for`), result cards, and `hic methods` record it. Env var wins either way (`1`/`0`). Default: `false` (`hic setup config` writes `true` to a new file). |
| `agent` | *(file / `settings.db`)* | Coding agent `hic ask` starts: `claude` or `codex`. Default: first logged in (`claude` before `codex`). |
| `plan_only` | `HICRUN_PLAN_ONLY` | When `true` (`1`), checks and reuses finished jobs as usual, but records uncomputed calls to `<work>/PLAN-CALLS.jsonl` and exits 0 without running new jobs. Enabled if set in any source (env, active config file, or `/etc/hicrun/config.yaml`). Default: `false`. |

`bin/hic` runs `python3 -m hicrun` with `src/` on `PYTHONPATH`, using `/usr/bin/python3` unless `HICRUN_PYTHON` names
another interpreter with PyYAML (the installer sets this automatically). Each job runs in the configured container
engine on `PATH`. Job keys record the image's registered `sha256` from `images.yaml`, so results are portable across
Apptainer and Docker (only locally built Dockerfile images are keyed separately); `job.json` and the ledger record
`image_digest`.

`HICRUN_DEBUG=1`, or `--debug` anywhere on a `hic` command line, prints full tracebacks for known failures (downloads,
container engine errors, refused calls) instead of a single-line message.

Assembly lookup tries `HICRUN_REFERENCES`, the configured root and then `~/.hicagent/references`. Keep
`genome.fa` and its index together. Setup and cleanup use the first root. A writable fallback managed by
hicrun can build missing GC tables from its own FASTA. Otherwise a missing table can trigger a full UCSC
preparation in the first root. Its assembly then takes precedence at every bin size, as the call reports.
Manually managed folders stay read-only.

The first use of a registered SIF reads the image to check SHA-256. Later calls reuse the check while
the file is unchanged. For a missing local map, `hic doctor` names the dataset and the first missing path,
including a missing resolution file.

## Runtime settings (`hic settings`)

Runtime settings can be changed without editing `config.yaml` via `hic settings set <key> <value> --reason "..."` or
the **Settings** page of `hic ui` / `hic serve`. Changes are stored in `settings.db` beside the active config file
(with who/when/why history via `hic settings history`) and take precedence over `config.yaml` but below environment
variables. `hic settings` also stores laboratory defaults (`<measure or query>.<parameter>`) for `convention`-level
parameters (`hic settings parameters`).

| Key | Environment variable | Default | Purpose |
| --- | --- | --- | --- |
| `cores` | `HICRUN_CORES` | `0` (CPU affinity / count) | Cores a session may use. |
| `gpu` | `HICRUN_GPU` | *(empty)* | CUDA device index or UUID for GPU measures. |
| `prefer_light_images` | `HICRUN_PREFER_LIGHT_IMAGES` | `false` (`true` in installer config) | Run listed measures in lighter `same_results_as` images. |
| `heavy_store` | `HICRUN_HEAVY_STORE` | *(empty)* | Read-only shared folder of finished heavy jobs. |
| `cache` | — | *(empty)* | Read-only folder of finished heavy jobs copied in on a miss. |
| `agent` | — | *(empty: auto)* | Coding agent for `hic ask` (`claude`, `codex`, or auto). |
| `ui_port` | `HICRUN_UI_PORT` | `8765` | Local port for `hic ui` / `hic serve` (`127.0.0.1`); tries the next 19 ports if busy. |
| `serve_max_jobs` | `HICRUN_SERVE_MAX_JOBS` | `0` (no limit) | Max concurrent `hic serve` questions; excess wait in the queue. |
| `serve_resume_on_wait` | `HICRUN_SERVE_RESUME_ON_WAIT` | `true` | Hand long `hic wait` calls (>1 min) to `hic serve` and resume when calls end; `false` waits inline. |
| `serve_asset_refs` | — | *(empty)* | Comma-separated `assets` git refs offered on the Submit page (e.g. `main,bench`). |
| `serve_public_url` | — | *(empty)* | Base URL for links returned by `hic serve` MCP tools (empty uses incoming request host). |
| `history_lines` | — | `20` | Default sessions/calls shown by `hic history` (`0` = all). |
| `wait_max` | `HICRUN_WAIT_MAX` | `9m` | Default timeout before `hic wait` returns (calls keep running). |
| `wait_every` | — | `1m` | Interval between `hic wait` progress lines. |
| `download_timeout` | `HICRUN_DOWNLOAD_TIMEOUT` | `120` | Seconds an image or reference download waits for the server before failing. |

## Disk

Before a large download (an image or assembly genome), hic checks free space and stops with the setting to change if
room is tight (Apptainer conversion needs ~5× download size; Docker/Podman load ~4× in the engine store). Interrupted
downloads resume on next use. `hic doctor` reports free space; `hic doctor --disk` breaks down usage across images,
references, work, and engine store. `hic clean --dry-run` previews what `hic clean` removes—only hic-fetched artifacts
(partial downloads, unregistered images, and genome FASTAs whose tables are already built), keeping user files,
registered data, work results, active downloads, and images in use.

## The test runner's settings

`src/hicagent_config.py` is separate and not read by hicrun. `scripts/test/tier.sh` reads its `runs` setting
(`HICAGENT_RUNS`, default `~/.local/share/hicagent/runs`) for test records, and `hicagent-bench` reads its own
settings from `HICAGENT_CONFIG` or `$XDG_CONFIG_HOME/hicagent/config.yaml`.
