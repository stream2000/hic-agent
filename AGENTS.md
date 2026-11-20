# Working on HiCAgent

Read [CONTRIBUTING.md](CONTRIBUTING.md) before editing. Run the core tests
with `scripts/test/tier.sh core` after changes ([docs/TESTING.md](docs/TESTING.md)).

- Keep user input data read-only. Use temporary workspaces and synthetic fixtures for tests.
- Keep benchmark constructions, gold answers, judges, and adapters independent of engine and asset imports. They live in the hicagent-bench repository (its AGENTS.md states the rule and its test enforces it); nothing in this repository imports `bench`.
- Check the asset catalog for an existing operator before adding one. Prefer extending an operator when it already performs the same analysis.
- Support cooler and mcool along with Juicer hic maps when an operator takes contact matrices. Paired format-specific operators must expose equivalent outputs.
- Use an existing reference implementation where possible. An operator is a contract (its YAML), one registered image (`environment:`) and an entry: a Python function, or a script run directly in that image (`interpreter:`). Scripts live in the asset set, never in the image. Record in `reference:` how the operator corresponds to the original.
- A measure owns its parameters: each has a `level`, a `source` and a default, and a new measure has a golden reference (`docs/reference/measure-parameters.md`).
