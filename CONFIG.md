# Runtime configuration

HiCAgent takes settings from explicit arguments, environment variables, an optional YAML file, and defaults, in that order. Set HICAGENT_CONFIG to select a file, or place config.yaml in $XDG_CONFIG_HOME/hicagent (typically ~/.config/hicagent). Start with [config.example.yaml](config.example.yaml). Relative YAML paths are relative to the configuration file. Relative environment paths are relative to the current directory. Both accept a leading tilde.

| YAML key | Environment variable | Default or purpose |
| --- | --- | --- |
| home | HICAGENT_HOME | $XDG_DATA_HOME/hicagent or ~/.local/share/hicagent |
| workspaces | HICAGENT_WORKSPACES | home/workspaces. The engine creates a workspace per dataset. |
| scratch | HICAGENT_SCRATCH | home/scratch for transient engine job files |
| | HICAGENT_TEST_SCRATCH | Root for private test copies, defaulting to hicagent/hicagent-tests under the XDG cache directory |
| registry | HICAGENT_REGISTRY | home/registry. Use a directory of dataset YAML files or a single YAML file whose stem matches the dataset. |
| dataset | HICAGENT_DATASET | Name used by the MCP server when --dataset is omitted |
| assets | HICAGENT_ASSETS | The checkout's assets directory |
| asset_sets | HICAGENT_ASSET_SETS (separated by `:` or `,`) | The asset sets to load, by name (under `assets/sets/`) or directory; the sets they require come along. Default: only `core`, which has no question templates. The six shipped questions are in `lab`, so a quick start that names one needs `lab`. |
| references | HICAGENT_REFERENCES | home/references for external reference records |
| images | HICAGENT_IMAGES | home/images for relative SIF paths. Setting this explicitly selects the registered local image filename where provided. |
| container_images | | Optional mapping from image ID to a local SIF path or Apptainer URI. Relative SIF paths resolve under images. |
| presentation | HICAGENT_PRESENTATION | `classic` (default): the run's reply and result folder as before. `layered`: the result folder also holds `ANSWER.md` (every reading per asked part), `cards/`, `tables/INDEX.tsv`, `data-notes.tsv`, `LIMITS.md`, `METHODS.md`, `CITE.md` and `TRUST.md`, the README's trust section is shortened to counts, and `compose` and `run` reply short with the plan's steps and parameters in `plan/<plan_id>/` files. `detail` reads the same things in both. |
| runner | HICAGENT_RUNNER | `image` (default): Python steps run in the registered worker image. `host`: they run in this Python environment. |
| execution_images | | Optional mapping from image ID to the digest record (`sha256`, `size`, `python`) of the SIF installed at its local path. Replaces the registered record; the sidecar written by `build-assets-image.sh` does the same when this key is absent. |
| conversion_store | HICAGENT_CONVERSION_STORE | Unset by default: a converted `.hic` map is kept in the workspace only. A directory (on lab machines, one on the shared disk) keeps each finished `.hic` to cooler conversion by content (converter version, `.hic` hash, bin size, normalization), so a second workspace copies it instead of balancing again. |
| step_store | HICAGENT_STEP_STORE | Unset by default: finished steps are kept in the workspace only. A directory (on lab machines, one on the shared disk) keeps each finished operator job by content (its reuse key plus the sample labels of its inputs), so a fresh workspace running the same plan copies unchanged steps instead of computing them again; any change to code, image, inputs, parameters or reference content is another key. `.hic` conversions go to its `conversions/` folder unless `conversion_store` is set. Keep it unset for tests, for evaluation runs and for the second run of a reproducibility pair: those must compute what they deliver. Old entries can be deleted by age at any time. |
| cache | HICAGENT_CACHE | $XDG_CACHE_HOME/hicagent or ~/.cache/hicagent. Derived GC tracks are cached under `gc-tracks/`. |
| runs | HICAGENT_RUNS | home/runs for benchmark suites and run artifacts |
| input_roots | | Additional directories allowed as targets of benchmark input symlinks |
| scrub_roots | HICAGENT_SCRUB_ROOTS (path-separator list) | Additional directory prefixes flagged by promotion and masked in model judging. The configured runtime roots are included automatically. |
| research | HICAGENT_RESEARCH | runs/research for reference construction evidence |
| anthropic_base_url | ANTHROPIC_BASE_URL | Optional endpoint for Claude and Anthropic-compatible requests |
| openai_base_url | OPENAI_BASE_URL | Optional endpoint for OpenAI-compatible bench judging |

For registered references marked external, place the files under references at the relative paths in the manifest. The asset library keeps the registered content hashes and sizes. Bundled reference files resolve relative to their manifest. For example, a manifest record with path hg38/genome.fa and external set uses references/hg38/genome.fa.

The image runner needs Apptainer and the worker image at `<images>/<image ID>.sif` (the registered path, or the one `container_images` gives). Build it from the activated Conda environment with `scripts/runtime/build-assets-image.sh <path>` (Apptainer and conda-pack). The `<path>.json` sidecar it writes, or `execution_images`, gives the installed image's digest, which then enters operator versions and plan identities; the runner checks size and digest again before each step. Without the image, `explain` refuses and names the path. The workspace, `scratch` and input files cannot be under `/dev/shm` with this runner; `explain` refuses once and names the path.

To run steps in the current Python environment instead, set `runner: host` (`HICAGENT_RUNNER=host`). The host runner is a supported option; its results are reproducible within one environment.

Apptainer must be on PATH to execute container steps. The CustardPy 3.6.1 registration selects the published Docker image pinned by manifest digest. An explicit image root can select existing registered SIFs. Use a local SIF with the registered size and content for its image ID. Only CustardPy is pinned by manifest digest; the HiCExplorer image (`hicexplorer-3.7.2`) is registered by the sha256 and size of one local SIF, so register your own build through `execution_images` (or the sidecar) rather than expecting a pulled tag to match. Container execution through a restricted benchmark runner may require local images for nested Apptainer.

Set ANTHROPIC_API_KEY and OPENAI_API_KEY through the environment for authenticated endpoints. The benchmark arm YAML specifies the model and protocol. HICAGENT_CLAUDE_BINARY and HICAGENT_BWRAP override the executable locations. The active CONDA_PREFIX or Python installation supplies the runtime environment. HICAGENT_MAX_PROCS sets the engine's process budget, which defaults to the reported CPU count minus four, with a minimum of one.

The benchmark tools also recognize SCORING_ROOT and SCORING_HANDOFF for scoring and handoff directories under runs, SCORING_CACHE for judging cache files, and SCORING_GATEWAY for a shared judging endpoint. Set SCORING_REF_HOST or the SCORING_REF_HOSTS JSON mapping for remote reference computation. SCORING_REF_PYTHON selects the Python executable on that host. HICAGENT_OVERLAP_THRESHOLD selects the benchmark's query-only threshold JSON.

Set `scoring_judge` for model-based judging and `scoring_extractor` for model-based extraction. Use model IDs accepted by the configured endpoint. `SCORING_JUDGE` and `SCORING_EXTRACTOR` override their YAML settings. Each setting is required only for calls that use its model.
