# Contributing to HiCAgent

Set up the environment using the [README](README.md). Tell readers what user-visible behavior changed, how to
reproduce it, and what you verified. Keep field and interface documentation beside the code that defines it
(`src/hicrun/USAGE.md` is what an agent reads).

Do not edit the documents in a feature change. Say in the change's description what each affected document must now
say: a change to what an agent sees (a command, a parameter, an output, a section of a call result, report or card)
for `src/hicrun/USAGE.md`; a change to the definition fields for the asset set's `AUTHORING.md`; a change
to configuration for `CONFIG.md`; a change to the tier for `docs/TESTING.md`. The maintainers update the documents
and their Chinese mirrors (`docs/zh/MIRRORS.tsv`) together in one reviewed change, before the usage guide is next
given to an agent and before a release; `python3 scripts/docs/zh_status.py` lists the mirrors whose source changed.
Docstrings, command help, error messages and tests change with the code.

What the runtime shows an agent follows one rule: a choice the library settles is not shown; a choice that depends
on the data is shown with the facts to judge it, as a gate or a settled line of the call result; two readings the
data cannot settle between stand side by side, with the rows where they differ in sign as a fact. The runtime judges
no direction: a fork is opened only where a query declares readings as ways to read one thing and their declared
conclusions differ ([AGENTS.md](AGENTS.md)). The job cache is keyed on
content (the recipe and its helpers, the image digest, the inputs, the parameters, the reference tables); put nothing
in the key that does not change a result.

Use synthetic fixtures for tests and put work folders and output files in temporary directories. When you find a
recurring failure, add a check that would have caught it if you can.

Run `scripts/test/tier.sh core` on every change; it is the only tier, and it blocks. The asset set's tests
(`scripts/test/integration.sh` in the assets repository) are the integration test: the maintainers run them against
this checkout before the usage guide is next given to an agent and, with `--references` (the reference scripts run
again), before a release. When a change touches how jobs run or what a page is made of (`src/hicrun/run.py`,
`api.py`, `maps.py`, `design.py`, `data.py`, `page.py`, `result.py`), run by name the asset tests it can break
(`integration.sh <images> <checkout> -k '<group or script>'`). Before a release, run the tier through the offline harness and scan the
proposed commit. A test that fails while the code is right is deleted or loosened in the same commit, with the reason
([docs/TESTING.md](docs/TESTING.md)).

```sh
scripts/test/tier.sh core
HICAGENT_CLEAN_IMAGE=/path/to/test-base.sif scripts/test/clean_env.sh
python scripts/release/check.py --rev HEAD
```

Where the runtime's main jobs live: `api.py` binds a call (measure, compare, query) and writes its records;
`maps.py` makes the registered maps a measure reads ready (layer, normalization, `.hic` conversion, equal-depth
draws, the weight check, the depth jobs); `design.py` reads a call's design from the registry (who is compared, the
units, strata and pairs, and the unit gates); `run.py` keys, runs and reuses jobs; `data.py` reads the registry;
`result.py` holds the result objects and the records; `page.py` renders the page. The numbers of a comparison
(tests, the strata yardstick, the paired change) are computed by the asset set's `compare.py`, not here.

Pages under `docs/` start with front matter (`title`, `status: current`, `source`), describe the current practice
only, and keep private material out (host names, absolute paths, personal names, credentials).
`scripts/release/docs_lint.py` checks the front matter, relative links and the repository paths a page names.

See [AGENTS.md](AGENTS.md) for the asset and evaluation conventions.
