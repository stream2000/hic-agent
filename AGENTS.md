# Working on HiCAgent

This repository is the light runtime, `hicrun` (`src/hicrun`, `bin/hic`). Read [CONTRIBUTING.md](CONTRIBUTING.md)
before editing. Run the tests with `scripts/test/tier.sh core` after changes ([docs/TESTING.md](docs/TESTING.md)).
The old engine (MCP server, compiler, plans) is in git history at tag `legacy-engine-final-20261127`; nothing here
imports it.

In the lab, read `DOCS-MAP.local.md` at the root of the main checkout first (the first path in `git worktree list`).
It is not tracked. It lists the repositories, the documents in force, the work in progress and what is archived, and
points to the lab's document map for each need. The public docs start at [docs/index.md](docs/index.md).

- Keep user input data read-only. Use temporary work folders and synthetic fixtures for tests.
- Keep benchmark constructions, gold answers, judges and adapters independent of the runtime and asset imports. They
  live with the lab's evaluation material, outside this repository (the old hicagent-bench repository is frozen with
  the old engine); nothing in this repository imports `bench`. `src/hicagent_config.py` is a settings module that bench and the test runner read; it
  imports nothing of the runtime.
- Measures, queries and recipes live in the asset set (`sets/light` of the assets repository), not here. Its
  `AUTHORING.md` says how to write one. Check the catalog (`hic find`, `hic describe`) for an existing measure before
  adding one, and prefer extending a measure that already performs the same analysis.
- Support cooler and mcool along with Juicer `.hic` maps when a measure takes contact matrices.
- Use an existing reference implementation where possible: a recipe calls the standard tool or the lab's script in one
  registered image (`images.yaml`). Scripts live in the asset set, never in the image.
- A measure owns its parameters: each has a `level`, a `source` and a default, and a new or changed measure is
  compared with a reference computed by the standard tool.
