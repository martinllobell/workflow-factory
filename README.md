# workflow-factory

A strong model plans and reviews. A cheap or local model writes the code. Automatic checks and a person decide.
The core is one command, `wf`, in Python with no dependencies.

It exists to spend fewer tokens on routine work without accepting worse results, and to know whether that is true: every
call is written down with its cost, and the same request can be done by Claude Code alone to compare.

**State: skeleton.** The flow works from start to end in tests, and with real Claude models on a made-up project. The
comparison that decides whether it saves anything has not been run. See [docs/decisions.md](docs/decisions.md).

## How a bug becomes a branch

| Stage | Who | What it leaves |
|---|---|---|
| explore | Haiku, read only | `research.md`: where it is, the likely cause |
| plan | Opus, read only | closed tasks, and hidden tests that must fail today because of the bug |
| *approve* | you | |
| execute | the ladder: local model ×3, then Sonnet ×1 | one commit per task, only if every check passes |
| review | Opus in a new session, read only | findings with proof |
| deliver | code | a branch, or a draft pull request. It never merges |
| *accept* | you | the result counts as accepted in the ledger |

Each stage is a new session that reads a short file, so none of them drags a long conversation. The coder is
[local-agent-factory](https://github.com/martinllobell/local-agent-factory), used as it is.

## A real run

A small calendar project, made up for this, offered free time in the middle of a long meeting. Haiku found the line, Opus
planned the fix and wrote five hidden tests, four of which failed because of the bug. The first review stopped the change:

> **FIX.** The visible regression test required by the plan is missing. Reverting line 8 to the old buggy `end` would leave
> the repo's own tests passing.

After a new plan the second review said MERGE. `wf report`, shortened:

```
stage    model   calls  usd    minutes
explore  haiku   1      0.003  0.3
plan     opus    2      0.219  0.8
review   opus    2      0.157  0.4
execute  sonnet  2      0.062  0.3
```

The two calls to Sonnet were refused permission to edit on that machine, so a fixed script stood in for the coder. The run
shows that the planning, the gates and the review work, not how well a model codes.

## Start

You need Python 3.11, git, Claude Code with a login, and a clone of local-agent-factory. A local model is optional.

```bash
pipx install -e .             # or run it from here as: python3 -m wf
wf init                       # creates ~/.config/workflow-factory
wf check                      # says what is missing; calls no model
wf new my-project bug.md
wf run <run>                  # stops at each gate and says what to look at
wf approve <run>              # or: wf replan <run>, wf reject <run> --why "..."
```

## Know what it costs

- `wf report`: cost and quality per stage and model, and the factory against Claude Code alone.
- `wf solo <run>` does the same request with Claude Code alone, on its own clone, judged by the same checks.
  Then `wf judge-solo <run> yes|no` records whether you would merge it.
- `wf spend --days 30` reads the logs Claude Code keeps on this machine and shows where the tokens of your normal
  sessions go. Nothing leaves the machine.
- `wf radar` lists tools other developers use, with who measured what and the decision. `--due` shows what to look at again.

## Your preferences

They live in `~/.config/workflow-factory`, never in this repository: which model does each stage, the order of the ladder,
your rules in plain text, and one file per project with its checks. [prefs.example](prefs.example) explains each line.

More: [design](docs/design.md) · [decisions](docs/decisions.md) · [the Blood trial](docs/blood.md)

## License

[MIT](LICENSE)
