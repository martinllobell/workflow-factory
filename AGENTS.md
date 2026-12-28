# For agents working on this repository

- Python 3.11, standard library only. Tests: `python3 -m unittest discover -s tests -t .`; set `WF_TEST_RUNNER` to
  `pipelines/repo-tasks` of a local-agent-factory clone, or the flow tests are skipped.
- local-agent-factory is used from outside, through its files and its command. Never change it for this repository.
- The code decides what comes next, never a model. A model's answer is data with a schema that is checked.
- Reading stages only get tools that read. No stage merges or pushes to a base branch.
- What a coder sees never includes a hidden test or its output.
- No personal preferences, real project names, amounts or logs here: those live in `WF_HOME` and `WF_DATA`.
- A tool enters `radar/radar.toml` with its source and who measured what. "Nothing found" is an answer.
- `docs/decisions.md` says why things are as they are. Update it when one changes.
