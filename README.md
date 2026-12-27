# Gemma 4 coding agent

An agent that fixes real GitHub issues in Python repositories, built for the
Kaggle [Gemma 4 Developer Agent Competition](https://www.kaggle.com/competitions/gemma-4-developer-agent)
(2026). It reads an issue, finds the code, edits it, tests the change and submits
a patch. Hidden tests decide whether the issue is solved.

The agent runs on Gemma 4 31B with a 32k-token context, at most 30 tool calls and
8 minutes per issue.

## Results

| Measure | Result |
|---|---|
| My 40-issue development set | **18 of 40 solved (45%)** |
| Kaggle public score | 0.15 |
| Kaggle private score | **0.17**, the highest of my scored submissions |

The hidden issues were much harder for the agent than my development set. The
scores are also noisy: submitting identical files twice gave 0.20 and 0.15.

## What I learned

1. **Check the benchmark first.** I ran the official solution for all 129 practice
   issues. Only 71 were valid: in the others, the official fix failed in the test
   environment, or the tests passed with no fix at all. I built my development set
   from the valid ones.
2. **Extra process rarely changed what the model did.** Prompt rules, custom
   tools, a reviewer agent and fine-tuning all failed to beat this simple agent.
3. **A reviewer using the same model approved everything**, including a wrong fix.
4. **Fine-tuning on a larger model's traces made the small model worse.** It copied
   the long exploration but not the skill: 3 of 31 solved, down from 5.

[EXPERIMENTS.md](EXPERIMENTS.md) has the numbers behind each point.

## What's here

| Folder | Contents |
|---|---|
| `agent/` | The submitted agent: prompt, tools, limits and model settings |
| `skills/swe/` | Three tools I wrote for the agent: find code, edit safely, check changes |
| `notebooks/` | Kaggle notebooks that run the evaluation and check the benchmark |
| `scripts/` | Submission rule checker and run comparison |
| `tests/` | Tests for the three tools |

The tools in `skills/swe/` were a separate experiment. The agent in `agent/` does
not use them, because they did not improve the score.

## Try it

The tests and the rule checker run on any computer with Python 3.10 or later and
git:

```bash
pip install -r requirements-dev.txt
python scripts/check_submission.py
python -m pytest
```

You can also use the code finder on any git repository:

```bash
SWE_WORKSPACE=/path/to/repo python skills/swe/scripts/locate.py --query "issue text"
```

Running the full agent needs Kaggle: accept the competition rules, upload `agent/`
as a private dataset named `gemma4-agent-submission`, and attach it to
`notebooks/eval.ipynb` with the competition data, the model and the competition's
wheelhouse dataset. The evaluation used four L4 GPUs.

Competition data can't be redistributed, so this repository has no issue texts,
task names, patches or run logs.

## Credits

`notebooks/eval.ipynb` is based on the competition's official Getting Started
notebook. I compared my agent with two public Kaggle agents, which are credited in
[EXPERIMENTS.md](EXPERIMENTS.md) and not copied here. I developed this project with
help from Claude Code.

Licensed under [Apache 2.0](LICENSE).
