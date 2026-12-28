# Decisions

**Python, not Blood (2026-12-28).** The core talks to local-agent-factory, which is Python, and has to run for years on
other people's machines. Blood is pre-alpha. It was tried apart from this repository: [blood.md](blood.md).

**local-agent-factory stays as it is (2026-12-28).** It is called with the files it already reads. Climbing from the local
model to Sonnet, starting from the best attempt and hidden tests that hide their output are done from outside.

**Whole tasks, not pieces.** Others measured that handing small pieces of a session to a local model spends more tokens in
briefing and checking than it saves. Here a model gets a whole closed task, or nothing.

**The planner can say no.** Work that needs exploring, judgement or decisions along the way goes to one normal session.

**No model router and no global configuration.** Nothing is installed in Claude Code and no settings file is changed. Each
stage names its model.

**Preferences outside the repository.** What someone prefers, and on what, is theirs. Only an example is here.

## Not done yet

- The comparison itself. Until it is run, "it saves tokens" is a hypothesis.
- A run with a local model through `wf`. Tests use the real runner with scripted coders.
- `sonnet` as coder and `solo` have only been tested with a stand-in for Claude Code.
- Two measures of the design: lines a person had to correct, and changes reverted within two weeks.
- Other flows, such as features. First the bug flow has to prove itself.
