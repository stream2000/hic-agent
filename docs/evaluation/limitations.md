---
title: Known limitations
status: current
source: "docs/BENCH.md:302-309"
---

# Known limitations

- **The existing questions are all development questions.** Prompts, assets, and judging were revised after examining results. The final claims require held-out questions and full data after the freeze.
- **The same people produce the reference answers and our assets.** Their definitions naturally align, so registration of valid approaches must guard against that Bias. The reference answers and evaluated approaches also share cooltools, so an error in the underlying algorithm affects both.
- **There are few repetitions.** We report only each run's raw values and paired differences. These cannot support a statistically meaningful advantage.
- **We use a single evaluated model.** We have not measured whether the conclusions hold with a different model.
- **Both approaches have a shell.** The engine-equipped agent can bypass the engine. The resulting errors count against that approach and are visible in the receipt statistics.
- **The short-question traps come from situations seen in public discussions, papers, and lab directories.** These examples establish that such situations occur. Their frequency is unknown.
