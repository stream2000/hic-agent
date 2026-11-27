# Changelog

## Unreleased

- The repository is the light runtime, `hicrun` (`src/hicrun`, `bin/hic`). It reads a flat asset set (`sets/light` of
  the assets repository: measures, verified queries, recipes, `images.yaml`) and runs each recipe in its registered
  image, with a ledger per work folder. How an agent uses it: `src/hicrun/USAGE.md`.
- The old engine is removed: the MCP server, the compiler, plans and bindings, the compiled pages, the old library
  and catalogue code (`src/hicagent`), their tests (`tests/`), scripts and docs. It is in git history at tag
  `legacy-engine-final-20261127`, with its changelog up to release 0.1.0.
- One test tier, `scripts/test/tier.sh core`, over `tests_light/`.
