# Working on HiCAgent

This repository is the light runtime, `hicrun` (`src/hicrun`, `bin/hic`). Read [CONTRIBUTING.md](CONTRIBUTING.md)
before editing. Run the tests with `scripts/test/tier.sh core` after changes ([docs/TESTING.md](docs/TESTING.md)).
The old engine (MCP server, compiler, plans) is in git history at tag `legacy-engine-final-20261127`; nothing here
imports it.

In the lab, the map of the documents you will re-read (trunk branches, scoring, questions, launching runs, hosts,
decisions) is `$HICAGENT_RUNS/impl/DOCS-MAP.md`. The public docs start at [docs/index.md](docs/index.md).

- Keep user input data read-only. Use temporary work folders and synthetic fixtures for tests.
- Keep benchmark constructions, gold answers, judges and adapters independent of the runtime and asset imports. They
  live in the hicagent-bench repository (frozen with the old engine; its AGENTS.md states the rule and its test
  enforces it); nothing in this repository imports `bench`. `src/hicagent_config.py` is a settings module that bench and the test runner read; it
  imports nothing of the runtime.
- Measures, queries and recipes live in the asset set (`sets/light` of the assets repository), not here. Its
  `AUTHORING.md` says how to write one. Check the catalog (`hic find`, `hic describe`) for an existing measure before
  adding one, and prefer extending a measure that already performs the same analysis.
- Support cooler and mcool along with Juicer `.hic` maps when a measure takes contact matrices.
- Use an existing reference implementation where possible: a recipe calls the standard tool or the lab's script in one
  registered image (`images.yaml`). Scripts live in the asset set, never in the image.
- A measure owns its parameters: each has a `level`, a `source` and a default, and a new or changed measure is
  compared with a reference computed by the standard tool.
