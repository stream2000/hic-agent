# Contributing to HiCAgent

Set up the Conda environment using the [README](README.md). Tell readers what
user-visible behavior changed, how to reproduce it, and what you verified.
Keep field and interface documentation beside the code that defines it.

Use synthetic fixtures for public tests and put workspaces and output files
in temporary directories. When you find a recurring failure, add a check
that would have caught it if you can.

Run the core tests through `scripts/test/tier.sh core` on every change; they
are the only tests that block. Before a release, run both tiers through the
offline harness and scan the proposed commit. A test that fails while the code
is right is deleted or loosened in the same commit, with the reason
([docs/TESTING.md](docs/TESTING.md)).

```sh
scripts/test/tier.sh core
HICAGENT_CLEAN_IMAGE=/path/to/test-base.sif scripts/test/clean_env.sh
python scripts/release/check.py --rev HEAD
```

See [AGENTS.md](AGENTS.md) for the asset and evaluation conventions.
