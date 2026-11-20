---
title: Checklist for writing questions and judging
status: current
source: "docs/guides/assets/pitfalls.md; development notes (not public)"
---

# Writing questions and judging

1. Write only what real users would say in the prompt. Leave method details and delivery format unspecified. Keep format mapping on the evaluation side. [assets 2.4] (the other side)
2. Check every reference to "last time" in the second request against the exact wording of the first prompt. If the first request did not specify something, say "it was not specified last time." Keep reference answer Baseline values out of the prompt background.
3. Register the allowed metrics for each conclusion before reading either arm's submission. Correct code with a different choice of parameters goes in a separate column and is not an error. [checks 4.3]
4. Source the reference answer's method from the paper and lab practice. If it happens to match our operator default, do not claim that as an advantage. [checks 4.4]
5. Use ideal-path checks only for workflows already in the library with general parameter names. Copy parameters verbatim from the prompt into the mapping without translating them on the agent's behalf. [checks 4.1] [checks 4.6]
6. Record judging and treatment of pending judgments in the protocol. Count pending judgments on receipt of each batch. If the count fails to fall for two consecutive batches, the judging process has broken down.
7. Match every noun in the original prompt to a column or table in the submission. Test judging once with a hand-crafted submission with made-up group names and once with a hand-crafted free-format submission.
8. If reference values include downsampling, pooling, or a chromosome subset, rebalance all samples in the same comparison with the same code. Avoid mixing these weights with weights supplied by the files. During judging, consult the table for the weights stated by the agent. [checks 4.12] (check pending)
