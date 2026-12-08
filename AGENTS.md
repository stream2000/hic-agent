# Working on HiCAgent

This repository is the runtime, `hicrun` (`src/hicrun`, `bin/hic`). Read [CONTRIBUTING.md](CONTRIBUTING.md) before
editing. Run the tests with `scripts/test/tier.sh core` after changes ([docs/TESTING.md](docs/TESTING.md)).

In the lab, read `DOCS-MAP.local.md` at the root of the main checkout first (the first path in `git worktree list`).
It is not tracked. It lists the repositories, the documents in force, the work in progress and what is archived, and
points to the lab's document map for each need. The public docs start at [docs/index.md](docs/index.md).

- Keep user input data read-only. Use temporary work folders and synthetic fixtures for tests.
- The evaluation questions, their judging sheets and scoring points, and the local runner live in `eval/`
  (`eval/README.md`). `eval/` is lab only: the public commits leave it out. Keep them independent of the runtime and the asset set: nothing under `src/`,
  `bin/` or the assets reads `eval/`, and the runner never mounts `eval/` into an agent's sandbox. Do not add an
  asset written for one question. `src/hicagent_config.py` is a settings module that the test runner reads; it
  imports nothing of the runtime.
- Measures, queries and recipes live in the asset set (the assets repository, the `assets/` submodule), not here. Its
  `AUTHORING.md` says how to write one. Check the catalog (`hic list`, `hic describe`, `hic describe --detail`) for an existing measure before
  adding one, and prefer extending a measure that already performs the same analysis.
- Support cooler and mcool along with Juicer `.hic` maps when a measure takes contact matrices.
- Use an existing reference implementation where possible: a recipe calls the standard tool or the lab's script in one
  registered image (`images.yaml`). Scripts live in the asset set, never in the image.
- A measure owns its parameters: each has a `level` and a `source`, and a new or changed measure is compared with a
  reference computed by the standard tool. A decision point is a choice in an analysis (a method, a parameter, which
  column to read, the unit a test counts) where another option can change the conclusion asked for. Settle it from
  three kinds of evidence: what published analyses actually did, the lab's pipeline, and two to four verified tools
  (their defaults and code, with line numbers). Then handle it in one of four ways: the library settles it (the three
  agree: a default with that evidence in its `source`, not reported on the call); the library settles it and says why
  (a `decision:` sentence on the definition page: why this value, what the other does, when to change it) where a
  wrong choice changes the conclusion; the data settle it (the library computes a criterion with a source and prints
  the state, and says so where it cannot tell); or both readings are given (two established practices that answer
  different questions, side by side, each named by its question). Where the evidence conflicts and both cannot be
  given, bring the evidence and the computed numbers to the maintainers instead of fixing a default. Where several
  methods answer one question, the catalog shows the other one beside it.
