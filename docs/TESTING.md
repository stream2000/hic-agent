# Testing

The tests prove that the engine and the shipped library still keep their promises to
a caller. They are small on purpose: a test that fails while the code is right costs more than it saves.

## Two tiers

| tier | where | what it guards | when it runs | blocks |
|---|---|---|---|---|
| **core** | `tests/core/` | behaviors a caller relies on: find, compose and plan; compile; execute and reuse; checks; delivery; workspace and registry; promotion; the MCP surface; the numbers of the shipped queries' measures against an independent computation; the library self-check; the config layer; the release check | every commit, every hand-back | **yes** |
| **e2e** | `tests/e2e/` | smoke: one shipped query (reference-drf-segments) asked through the MCP stdio server with the default image runner (ask, explain, run, detail): delivered bytes are the receipt's, every step ran in the registered image, a rerun reuses every step with identical tables; and the refusals. The same tier exercises composed deliveries and workspace candidates, including their numerical results, reuse and output contents. The pieces fit together (MCP, lifecycle, compile, image runner, delivery, reuse), which core does not cover. Behaviour tests that need a real run of several measures or a server subprocess (30 s or more each) sit here too, beside their light core counterparts. `--full` adds the other five shipped queries and the fresh-workspace identity cases | smoke: on demand and when MCP, lifecycle, runner or delivery code changes; weekly in a stable phase. Full: before a release, and when the image, the asset set or the executor/runner changes | no |

The image cases need `HICAGENT_E2E_CONFIG` (a config whose `images:` directory holds the registered images); without
it they are skipped and the refusals still run, and `tier.sh e2e` / `all` then exits 5 with a message naming the
variable, so a run that checked no image case never looks green (`tier.sh core` is unaffected). The runner-plugin case runs only when `HICAGENT_E2E_PLUGIN_CONFIG` is
set. Only core blocks.

Tests that need real lab data (the lab registries, real gold, real images on real `.hic` files) are not in this
repository. They live in a separate private integration repository, run on demand, and block nothing.

## Running

```bash
scripts/test/tier.sh core                 # every commit; the whole tier takes about 2-5 min (see below)
scripts/test/tier.sh e2e                  # smoke (a few minutes)
scripts/test/tier.sh e2e --full           # all six shipped queries (about 15 minutes at 32 processes)
scripts/test/tier.sh all                  # both
scripts/test/tier.sh core tests/core/engine/test_reuse.py -k delivered   # only the given paths; pytest options pass through
scripts/test/clean_env.sh                 # `tier.sh all` in an offline container with no lab paths (HICAGENT_CLEAN_IMAGE)
```

`tier.sh` uses the active Conda environment (`environment.yml`). In order it:

1. compiles every `.py` file of the checkout (`scripts/test/syntax_check.py`) and stops with exit 4 naming the file
   that does not parse; checks the environment (Python 3.12, pandas, cooltools, pytest-xdist, no stray `tests`
   package from hicreppy's wheel in site-packages) and stops with exit 3 and the reason when something is missing;
2. copies the checkout to a private scratch directory (`HICAGENT_TEST_SCRATCH`, default `~/.cache/hicagent/tests`)
   and runs there, so a test never writes into the directory it was started from. Point it at a tmpfs or a local
   SSD: every engine sqlite commit fsyncs, and on a spinning disk (40-60 ms per commit, against under 1 ms) a core
   run took 10-15 min and tests hit the 300 s timeout. `tier.sh all` needs more than 20 GB free in that scratch
   (11-22: it filled accordion's 26 GB `/run/user` tmpfs with 20.5 GB free, 500 reds all "No space left on device";
   on guitar's 76 GB tmpfs it passed, peaking at most 27 GB in a directory shared with another run). Run it where the
   scratch has 32 GB or more free (guitar, cornet), not on a host whose tmpfs is 26 GB (accordion, bagpipe, bandoneon);
   check with `df -h` on the scratch before launching. All tiers use `PYTEST_WORKERS` if set (use `0` for serial
   execution), then `HICAGENT_MAX_PROCS`, then the lesser of `nproc` and 32. Labrun supplies the grant in both
   variables. A single pytest invocation runs the selected paths, including both directories for `all`.
   The `loadgroup` scheduler distributes individual tests and keeps explicitly marked `xdist_group` cases
   together when they share a completed run or MCP conversation. The six-query suite groups by query, so
   different queries can run concurrently;
3. writes `SUMMARY.md`, `junit.xml` and `pytest.log` under `<runs>/tests/<date-time-host-tier-pid>/`
   (`runs` from the config layer, `CONFIG.md`) and prints the summary. A core test over 20 s is named there.

How long core takes: on the lab hosts the whole tier took about 2-5 min on 11-19 (median of passing runs: about
2 min on the faster hosts and about 5 min on the slowest; longer on a loaded or slow-disk host). It is not "under
a minute"; the 20 s per-test limit above is what keeps single tests light, not the tier's total.

A path that does not exist stops the run with exit 2 before anything runs. Plain `pytest` also works (it collects
`tests/core` and `tests/e2e`, the `testpaths` in `pyproject.toml`), but use `tier.sh` for a result you report.

## Isolation

The root `conftest.py` runs before collection. It clears exported `HICAGENT_*` settings and model endpoint
variables, points `XDG_CONFIG_HOME`, `XDG_DATA_HOME`, `XDG_CACHE_HOME` and `XDG_STATE_HOME` into a private
temporary directory, and points `HICAGENT_REGISTRY` at a synthetic registry with one dataset, `toy`
(`tests/helpers/synthetic.py`: four samples of the bundled maps in `tests/fixtures/synth`, Control and Treatment,
chromosomes chrA and chrB, assembly synth1). So no test reads a developer's `~/.config/hicagent/config.yaml`, an
exported registry or a lab data root, and a fresh clone passes with no configuration. `tests/core/test_isolation.py`
checks this. `HICAGENT_TEST_KEEP_ENV=1` keeps the caller's settings (for the integration repository's use of these helpers).

## Writing a test

A test belongs in core when it guards a behavior a caller relies on and would notice if it broke. Write it so:

- it asserts **outcomes**: status, values within a tolerance against an independent computation (numpy, scipy,
  a hand count, cooler), files and their columns, provenance, reuse;
- it never asserts wording, hint or page text, field order, line counts or timing;
- a wait for something that must happen (an event, a future, a child process) has no timeout of its own: how long
  the work before it takes depends on the host, and pytest-timeout (`timeout` in `pyproject.toml`) is the one
  deadlock failsafe. Only cleanup in `finally`, which asserts nothing, may be bounded;
- it uses synthetic data only (`tests/helpers`, `tests/fixtures`, small tables written in `tmp_path`), nothing
  under a lab data root, no network, no model endpoint;
- it is fast: well under 10 s, sharing one small run between assertions (a module-scope fixture) rather than
  starting many;
- it names the behavior in its function name or docstring, in one sentence.

Mechanical consistency of the library (generated parts equal what render produces, every operator lists the
modules it imports in `sources`, delivered notes name only steps the plan runs) is checked by
`python scripts/assets/render.py --check`, which a core test runs, not by one test per file.

A whole shipped query run belongs in e2e, not in core.

## When a test fails

Read the first line of each failure in `SUMMARY.md`, then decide which case it is:

- **The code is wrong.** Fix the code. The test was right.
- **The code is right and the test pinned a detail or an old output.** Delete the test, or loosen it to the
  outcome it should guard, in the same commit, and say why in the commit message. Do not re-pin the expectation.
- **The behavior changed on purpose.** Change the test to the new behavior and say what changed and why.
- **It depends on the machine or on timing** (passes on one host, fails on another, passes on a rerun). Rewrite
  it to look at results or the order of events, or delete it. A known failure is never left in core.
