# Experiments

Work ran from 11 October to 5 November 2026. The development set is 40 valid
practice issues, 20 from FastAPI and 20 from Rich. Scores separated by a slash
come from submitting identical files twice.

## Gemma 4 31B

| Version | Dev set | Min per issue | Public score | Private score |
|---|---|---|---|---|
| First short-budget agent | not run | – | 0.17 | 0.10 |
| + syntax check and related tests | not run | – | 0.15 | 0.12 |
| **Temperature 0, no syntax check (this repo)** | **18/40** | 4.7 | 0.15 | **0.17** |
| + batched search and call planning | 17/40 | 4.6 | 0.17 | 0.13 |
| + short thinking style, 40 calls | 17/40 | 5.0 | – | – |
| Public agent A, unchanged | 17/40 | 4.0 | 0.20 / 0.15 | 0.13 / 0.15 |
| Public agent A + my three tools | 15/40 | 5.0 | 0.12 / 0.15 | 0.15 / 0.13 |
| Public agent B, unchanged | 11/40 | 5.2 | timed out | – |

With this much noise, none of the 31B versions is clearly better on Kaggle.

- **Public agent A:** averywright,
  [Gemma 4: Caveman Thinking](https://www.kaggle.com/code/averywright/gemma-4-caveman-thinking-0-20)
- **Public agent B:** honghanhhh,
  [Gemma 4 Baseline](https://www.kaggle.com/code/honghanhhh/gemma-4-baseline-lb-0-24)

## Gemma 4 E4B (small model)

All of these start from public agent A.

| Version | Dev set | Min per issue | Public score | Private score |
|---|---|---|---|---|
| Model change only | 7/40 | 1.4 | 0.01 | 0.03 |
| + check-and-repair instructions | 8/40 | 1.5 | 0.06 / 0.06 | 0.03 / 0.03 |
| + my three tools | 3/40 | 1.5 | – | – |

## Is the benchmark valid?

A practice issue is only useful if the official fix passes its tests and an empty
patch does not. I checked all 129 through the same evaluation code:

| Result | Issues |
|---|---|
| Valid | 71 |
| The official fix fails (mostly missing test packages) | 55 |
| The tests pass with no fix | 3 |

My earlier 24-issue set had only 14 valid issues, so I replaced it with 40 valid ones.
See `notebooks/goldcheck.ipynb`.

## What didn't work

**Custom tools.** Given the issue text, `locate.py` ranked a correct file first in
48% of the valid issues and in the top three in 61%. The agent still solved fewer
issues. The small model often called the tools incorrectly, and the large one mostly
kept using its own commands.

**Reviewer agent.** One agent wrote down the requirements, a second fixed the issue
and a third reviewed the fix. In an 8-issue trial the reviewer ran 5 times and
approved every change, including a wrong one. In the other 3, the fixer used up the
budget first. I stopped there.

**Fine-tuning.** I trained a LoRA adapter for the small model on 58 examples from
issues the 31B model had solved. On 31 held-out issues it solved 3, against 5
without training, and took four times as long. The examples were long and
exploratory, and the small model learned to keep searching until its budget ran out.

**More tool calls.** Raising the limit from 30 to 40 led to more searching, not more
solved issues.
