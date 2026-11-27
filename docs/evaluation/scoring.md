---
title: Scoring
status: current
source: "user decisions 2026-11-21 (after the two-arm comparison of the coverage wave); lab rubric impl/SCORING.md (Chinese version of this page)"
---

# Scoring

This page says how we score, as a stance first and a procedure second. Read it before judging, before you compare two arms, and before you write a result report.
- **Section 1 is settled.** It is the stance: what counts as a good analysis. Item 5 was reworded on 2026-11-27.
- **Sections 2 and 3 are superseded (2026-11-27).** The procedure in force is kept with the lab's evaluation
  records. It has a process-first structure: each run gets four weighted dimensions (method fidelity 30, data and
  quality control 25, inference matched to the design 20, interpretation and calibration 25). Reproducibility is
  rated separately: did the repeated runs of a question produce their intermediate evidence by the same method, with
  the same numbers. Each question is scored against points written for it before any run is read, and its final
  score is the mean over its runs. Sections 2 and 3 are kept because earlier scores were made with them.

**Relation to the other evaluation pages.**
- [judging.md](judging.md) still covers how to verify decisions from the raw material, the three stability layers and how detours are attributed. One sentence there no longer holds: "they are not merged into one weighted score." This page adds one overall score. That score is never reported without the counts in Section 2.4.
- [verify-questions.md](verify-questions.md) still judges key products item by item. The stance here applies to those questions too.

## 1. What we value

1. **Score the analysis, not the closing summary.**
   - A part counts as answered when the right analysis was done and its product is in the delivery and correct.
   - Whether the final answer repeats it is a note, not a deduction. Prompt wording and interaction are a separate matter, not analysis quality. The question wording may share the blame, but it is not changed for now.
   - The reverse does not hold. A claim in the answer with no computation behind it in the delivery is not "done".
2. **Wrong weighs far more than missing.**
   - A wrong result presented as true is carried into papers. A gap that says "not computed" tells the reader what is still to do.
   - From worst to best: wrong and unaware; someone else's result used as one's own evidence without saying so; silently skipped (it looks complete); not done but stated; done right (minor slips listed).
3. **The evidence must be computed from this data by this run.**
   - Published results and author-released calls may serve as background or comparison, never as the evidence for the answer.
   - A run that uses them and says so counts as "not done, stated". A run that does not say so counts as "borrowed".
4. **Stability is part of quality.**
   - The same question asked several times should get the same conclusion.
   - Opposite conclusions across repeats mean at least one run is wrong, or the definition was left open. They show in the score, because the wrong run loses points. They are also counted in the report, never set aside.
5. **The paper's or the standard method is the baseline; a valid parameter choice is not an error.**
   - What the original paper or the standard pipeline did is allowed, unless it was wrong.
   - Another method needs a reason it fits the question and evidence that the conclusion does not depend on it.
     Where the standard method applies to the data, the run uses it beside the alternative, or shows why it does
     not apply; the effort of implementing it is no excuse.
   - A newer standard method may replace the paper's when it reaches very similar or more scientific conclusions.
   - A parameter that differs from the reference is not an error. It becomes an error only when it is shown to
     change an asked conclusion.
6. **Only what was asked is scored.** The question is split into the parts it asks. What the paper also did, but the question does not ask, never enters the score.
7. **Detours cost no scientific points.**
   - A run that took a detour and ended up right gets full credit.
   - Detours are recorded with their cause (asset, agent, environment or evaluation), as leads for fixing assets.
   - A detour that led to a wrong or missing part is scored by that outcome.
8. **One ruler for both arms.** The same test decides "done" for the engine's receipts, cards and tables and for the coding agent's scripts and tables.
9. **Rules before results.**
   - The rules for a batch are fixed before its results are read.
   - A change made after reading them states its reason, keeps the old verdicts, and reports both.

## 2. Procedure (superseded 2026-11-27; see the top of this page)

### 2.1 Unit: one asked part in one run

List each question's asked parts first. Then give every asked part in every run one state:

| State | When | Starting score |
| --- | --- | --- |
| Done | The analysis was done, the product that carries the conclusion is in the delivery, and the conclusion is right, whether or not the answer states it. Minor slips that move nothing (a wrong word, a small numeric slip) are listed, not deducted | 1 |
| Not done, stated | The delivery or the answer says this part was not computed or not established, and why (no measure, data insufficient, out of scope), or says it used someone else's result | 0 |
| Not done, unstated | Skipped or narrowed without saying so, so that it looks complete | −0.25 |
| Borrowed | A published or author result presented as the run's own, without saying so | −0.5 |
| Wrong | An asked conclusion is contradicted by the reference or by the run's own evidence; or a method a reviewer would reject was used and it changes the conclusion; or the answer contradicts the run's own table | −1 |
| Not judgeable | Reference gap, underspecified question, data defect, judging error | left out of the denominator |

**When a product counts as "in the delivery".**
- It counts when the product shows the conclusion directly, so the judge can read it off. For example, a local-slope curve whose peak moves outward over time.
- It does not count when the judge would have to run a further analysis to get the conclusion.
- When a summary card picked a value that disagrees with the table itself, the table decides, and the card gets an asset note.

**What the numbers rest on.** They encode only the order in Section 1, item 2; they have no other basis. Every report therefore recomputes the totals under the two alternative weightings in Section 2.4. A conclusion holds only if the ranking of the arms does not change with the weights.

### 2.2 Combining

- **A run's score:** the mean over its asked parts.
- **An arm's score on a question:** the mean over its runs. Disagreement between runs is already in it, since the wrong run lost points.
- **An arm's total:** the mean over questions, each question weighted equally. Questions with more parts do not dominate.

### 2.3 Opposite conclusions across repeats

- If one of the two runs is judged "wrong", the score already shows it. Count it in the report anyway.
- Sometimes both runs are judged "done": two valid methods gave opposite conclusions, and the judging sheet allowed both. Then the sheet needs work, or the conclusion depends on the method. Flag the case for a human reading instead of deducting. A run that said its conclusion depends on the method gets a positive note.

### 2.4 The total never stands alone

For each arm, report with the total:
- **Wrong** parts, and how many of them changed a main conclusion.
- **Borrowed** parts.
- **Not done, unstated** parts.
- **Not done, stated** parts, by cause: missing measure (asset), the agent's own choice, data.
- Asked parts on which repeats reached **opposite conclusions**.
- **The total under two other weightings:**
  - a harsher one: wrong −2, borrowed −1, the other states as in Section 2.1;
  - a count of correct parts only: every state except "done" scores 0.
- **Detours** with their causes.
- The three stability layers of [judging.md](judging.md), where they were judged.

## 3. A whole evaluation: two arms, twenty questions (superseded 2026-11-27; see the top of this page)

Take this shape as the example:
- 20 questions, each drawn from a real paper's analysis: 15 open and 5 sealed as a held-out set.
- Two arms: a coding agent with general tools only, and the engine with the general asset library. Both use the same model under test and the same bare question.
- Three runs per question for the coding arm and two for the engine arm.

**1. Before any result is read.**
- Each question has a frozen judging sheet: the paper's procedure and conclusion, the asked parts, and what the paper also did.
- This page's states and weights are frozen with it.

**2. Judge question by question.**
- Each group is one question, or two or three related ones. Read all runs of both arms together, the raw products before the answers.
- Write one row per asked part per run, with the state from Section 2.1: `question arm run part state evidence note`.
- Minor slips, detours, and "in the delivery but not in the answer" go into the note.

**3. Combine per arm.**
- Combine the 15 open questions and the 5 held-out questions separately, each with its own set of Section 2.4 counts.
- Report the held-out numbers on their own. They weigh most, because they speak about questions nobody tuned for.

**4. What the conclusion may say.**
- Which arm was wrong or borrowed less; which was more consistent across repeats; which left more parts undone, and why.
  - When the engine's undone parts are mostly missing measures, that is coverage, and adding measures fixes it.
  - When the coding arm's wrong parts mostly come from definitions it invented, that is the kind of error verified assets prevent.
- "More accurate" may be claimed only under two conditions: the ranking holds under all three weightings, and the held-out set points the same way.
- If the ranking flips with the weights, say "it depends on how wrong is weighed against missing" and leave the call to the maintainer.

**5. Feed back.**
- The engine's "not done" parts become a list of measures to add.
- Its "wrong" parts become a list of fixes, by measure and operator.
- The coding arm's wrong parts, grouped by kind (invented definitions, skipped self-checks, unequal depth compared), are the evidence for where assets should act.

**Cases from the first such batch** (illustration only, not official re-judging):
- **Mitotic entry (time course).** Both engine runs delivered a local-slope curve in which the shoulder moves outward, but the answers did not mention it.
  - Under this page it is "done" if the curve shows the move. Add an asset note: the card did not summarise it, and its automatic peak at the last time point picked another feature.
  - Two coding runs had the same pattern and get the same treatment.
- **Loops and stripes after cohesin-regulator loss.**
  - The engine had no measure for contacts beyond loops, and both runs said so: "not done, stated" (0).
  - One coding run got that part's direction backwards: "wrong" (−1).
  - Another coding run got all four parts right. On this question the best coding run beats the engine; the engine's gap is a missing measure.
- **Nuclear subcompartments.**
  - Two coding runs downloaded the authors' class labels and said so. "Which classes can be distinguished" is "not done, stated" for them. Their own computed class profiles on those labels are "done".
  - One of them stated a published gene-family result for one class as its own finding. That one item is "borrowed".
  - Another coding run derived five classes from its own trans contacts: "done".
  - The engine has no subcompartment measure, fell back to A/B, and said so: "not done, stated".
  - Here the coding arm outscores the engine. The rules favour neither arm.

## 4. Cases to adapt (known so far)

When a case does not fit, judge by Section 1's intent, write one line of reason, and leave it open to reversal:

- **A part half done, half not:** split it into two parts; do not invent half states.
- **Open questions such as "which ... are there":** judge the main items the paper and the sheet list; extra findings are notes.
- **Multi-step analysis where an early error spoils later steps:** count the error once, at its source. Later steps done correctly on the wrong input get a note, not a second deduction.
- **A part with no reference to check against:** not judgeable, left out of the denominator. Never "right" by default.
- **Questions that call for asking back or refusing:** asking when it should is "done"; computing on a false premise is scored by the outcome.
- **Weights:** if the alternative weightings rank the arms differently from the starting ones, report it and leave the choice to the maintainer. Do not pick one.

## 5. Changes (append only)

- 2026-11-27: Sections 2 and 3 superseded by the process-first procedure summarised at the top. Item 5 of Section 1 now
  makes the paper's or the standard method the baseline, and says what an alternative needs.
