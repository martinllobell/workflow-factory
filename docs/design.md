# Design

## Pieces

| File | Job |
|---|---|
| `flows/*.toml` | the stages, in order. A flow is data |
| `prompts/*.md` | one instruction per stage |
| `wf/engine.py` | runs the flow, checks plans, stops at gates |
| `wf/claude.py` | one Claude Code session per stage: `claude -p --safe-mode`, a list of tools, a budget and, when needed, a schema |
| `wf/executor.py` | gives each task to local-agent-factory and climbs the ladder |
| `wf/ledger.py` | one line per call and per result, and the report |
| `wf/spend.py` | reads the logs of normal Claude Code sessions |
| `wf/settings.py` | reads and checks the preferences |

A run is a folder in `WF_DATA/runs/<id>`: the request, the research, the plan, the hidden tests, its own clone of the
project, the review and `state.json`. It can stop at any point and go on later. A finished task is not done again.

## What keeps it honest

- The project's checks run on the clean base first. If one already fails the run stops, before any model is called.
- Hidden tests must fail on today's code. With `fails_with` they must also fail the way a real assertion does, so a test
  with a typo doesn't count as a reproduced bug.
- The coder only learns whether the hidden tests pass, never what they say.
- An attempt that changes nothing fails, whatever the checks say. local-agent-factory does this.
- Each step of the ladder starts from the best attempt so far, not from the last one.
- If Claude Code is not allowed to edit the clone, the run stops and says so. It doesn't count as a failure of the model.
- The reviewer is a new session that never saw the plan being made.
- A run has a budget. After two replans the factory gives up and says so.

## The comparison

Take ten real requests. For each one: a run of the factory and `wf solo`, twice. Then `wf report`.

The factory earns its place if it costs less per accepted change **and** is accepted about as often. Local attempts count
as 0 USD, so their minutes have to be read too. With ten tasks only a large difference means something.
