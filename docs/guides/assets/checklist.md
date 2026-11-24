---
title: Checklists for asset, interface and engine changes
status: current
source: "docs/guides/assets/pitfalls.md; development notes (not public)"
---

# Checklists for different tasks

The brackets indicate the corresponding pitfalls. The archive holds the full text.

## Interface changes (return shape, cards, documentation, error hints)

1. Decisions that require seeing results, such as grouping, exclusions, and reasons for judgments, have parameters that can change. Rerun with the decisions and the engine reuses completed calculations and rewrites only the delivery. [interaction 1.6]
2. Find returns every name shown in documentation and cards. Each switch has a test that proves it takes effect. Error hints give an actual fix, specifying what is missing and where it goes, when a fix can be stated. [interaction 1.8] (check pending)
3. Introductions and instructions cover only the tools and facts, omitting source paths, internal interfaces, and procedural steps. [interaction 1.5] (check pending)
4. Preserve requests for confirmation when there is real ambiguity, investigation of genuinely anomalous results, and required checks and quality control even when they cost calls. [interaction "what must stay"]
5. After the change, read a complete trace. The interface still has a gap if the agent reads engine source after an error or does its own checks and recomputation after run. [interaction 1.1] [interaction 1.8] [interaction 1.10]

## Writing or changing assets (operators, templates, Fragments, checks, registration, promotion)

1. Keep sample names, condition names, assemblies, prompt conclusion numbers, stage directories, and delivery formats out of assets. Substituting made-up group names should leave results identical. [assets 2.1] [assets 2.4] (check pending)
2. Resolution, window, threshold, view, and chromosomes are parameters. Compile each template once against a second assembly. A measure takes a qualifier only where the operator code shows it shapes the number; otherwise its ids per value name one and the same number. [assets 2.3] (check pending)
3. State the actual basis for each default, such as a library default, literature convention, or Dataset registration. Leave out defaults without a basis. Record only experimental facts in the registration and use parameters for grouping and exclusion. [assets 2.5] [assets 2.9] (check pending)
4. Deliver with the engine's internal column names. Each table uses one set of names across the library. Object IDs stored in tables indicate Provenance only and are never join keys. [assets 2.10] [assets 2.13] (check pending)
5. If an operator replaces a supplied value internally or ignores a parameter in a certain mode, report `effective_params` or `unused_params` in stats. [assets 2.14] (check pending)
6. Compare a new operator's numbers to the original script or a mature library on the same inputs, then compare against the reference answer. Also run an edge input such as an empty chromosome list, a chromosome outside the assembly, or an all-NaN column, and see whether it errors, reports the problem, or silently goes wrong. [checks 4.4] [science 3.3]
7. Place checks on steps actually used on the main path, each with a trap case. [checks 4.7]
8. For promotion, list scientific capabilities covered by the first request and separate calculation, Verdict, and presentation. If a parameter or switch is sufficient, extend an existing template. Avoid saving a whole single-request workflow as a large block or retaining only one slice of it. [assets 2.11] [assets 2.12]
9. Fix the class of user requests represented by the question. Split stages only at real handoffs between people and agents, and leave the "reviewed" status to humans. [assets 2.6]
10. A newly registered image is placed in the configured images root (the engine config's images path, `/work3/Users/qijun/hicagent-runs/impl/graduation/e2e/images`), and `coverage-wave/fix/tools/image-check.sh <assets>` is clean, before landing. The per-host `~/.local/share/hicagent/images` is not what the engine reads for evaluation runs (11-21: five measure-fill images were missing there; both Q15 runs failed in compose). The batch gate runs the check before tier all.

## Engine changes (compile, execute, reuse, deliver, save)

1. Before editing shared files such as `_common.py` or facts an operator reads (`reads_facts`), run explain-only once on the previous completed workspace and check whether fewer steps are marked for reuse. If the decrease is expected, state it in the timing comparison.
2. Measure any speed you intend to cite on local disk and state the type of disk. Wall time on NFS varies by a factor of two under load, so do not cite it as speed evidence.
3. If the definition behind a delivery table changes, put the starting commit and the new definition in the report and asset documentation. Confirm matching definitions before showing old and new results together. [science 3.12]
4. Rebalancing on a chromosome subset and using genome-wide weights from the file are distinct methods. If a delivery includes both, specify where each was used. [science 3.11]
5. Move unimplemented designs with no current plans into [`SHELVED.md`](../../design/roadmap.md). Omit manual copies of information that can be looked up in the library.
6. Time container steps at the engine's actual concurrency, with that many copies running together. Check whether sys time exceeds user time. A lone run took 2 min 38 sec, rose to nearly 4 min with three concurrent runs under memory pressure, and reached 26 min in a batch. Check `/proc/pressure/memory` before launching long container steps. Record the host memory state during measurement in `container.memory.basis`.

## Writing and running tests

1. Always use `scripts/test/tier.sh`. Run the core tier on every commit. Before handback the executor runs only related tests, and the full tier runs once per merged batch. [`docs/TESTING.md`](../../TESTING.md)
2. Test logic only. If the same test passes on one machine and fails on another, remove or rewrite it instead of leaving it as a known failure.
3. Classify failures immediately as code or expectations, machine or environment, or instability. The core tier passes when all tests are green. For now, e2e-tier failures are recorded and classified without blocking merges.
