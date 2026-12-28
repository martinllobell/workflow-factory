"""The bridge to local-agent-factory: writes its files, calls its runner one attempt at a time, and climbs the ladder.

local-agent-factory is used as it is. What it doesn't do is done here: going back to the best attempt instead of the
last one, moving a task to a stronger model, and recording tokens.
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

from wf import claude, ledger
from wf.settings import CLAUDE_MODELS, Project, Role, Settings, SetupError

HIDDEN_LOG = "\n--- hidden tests, full output (never shown to the coder) ---\n"
FILE_TOOLS = "Read,Edit,Write,Grep,Glob"
CLOUD_ONLY_PROFILE = """base_url = "http://127.0.0.1:1/v1"
model = "none"
context_tokens = 65536
max_output_tokens = 16384
thinking = "low"
time_limit_s = 1500
attempts = 1
[thinking_levels]
low = "low"
"""


class RunnerStopped(Exception):
    """The runner couldn't work (configuration, or the local model is off). It says nothing about the task."""


def git(repo: Path, *args: str, check: bool = True) -> str:
    p = subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True)
    if check and p.returncode:
        raise SetupError(f"git {' '.join(args[:3])} failed in {repo}: {p.stderr.strip()[-400:]}")
    return p.stdout


def toml(value) -> str:
    if isinstance(value, dict):
        return "{ " + ", ".join(f"{json.dumps(k)} = {toml(v)}" for k, v in value.items()) + " }"
    if isinstance(value, list):
        return "[" + ", ".join(toml(v) for v in value) + "]"
    return json.dumps(value, ensure_ascii=False)


def write_runner_files(s: Settings, p: Project, folder: Path, repo: Path) -> Path:
    runner = folder / "runner"
    runner.mkdir(parents=True, exist_ok=True)
    profile = runner / "model.toml"
    profile.write_text(s.local_profile.read_text(encoding="utf-8") if s.local_profile else CLOUD_ONLY_PROFILE, encoding="utf-8")
    agents = {}
    for step in s.ladder:
        if step.agent in CLAUDE_MODELS:
            argv = claude.command(s, Role(step.agent), FILE_TOOLS, s.max_usd, "--permission-mode", "acceptEdits")
            argv.insert(2, "{prompt}")
            agents[step.agent] = {"command": argv, "uses_model": False}
        elif step.agent != "local":
            agents[step.agent] = {"command": list(s.agents[step.agent]["command"]),
                                  "uses_model": bool(s.agents[step.agent].get("uses_model", False))}
    config = {
        "paths": {"repo": str(repo), "tasks": str(folder / "tasks"), "hidden": str(folder / "hidden"),
                  "state": str(runner / "state"), "model": str(profile)},
        "files": {"allow": p.allow, "deny": p.deny}, "prompt": {"context": p.context},
        "run": {"gate_timeout_s": p.gate_timeout}, "gates": p.gates,
    }
    if agents:
        config["agents"] = agents
    if p.check:
        config["check"] = p.check
    if p.hidden_copy_to:
        config["hidden_tests"] = {"copy_to": p.hidden_copy_to, "command": p.hidden_command, "show": p.hidden_show}
    path = runner / "factory.toml"
    path.write_text("".join(f"{k} = {toml(v)}\n" for k, v in config.items()), encoding="utf-8")
    return path


def write_task(folder: Path, t: dict) -> Path:
    files = "\n".join(f"- `{f}`" for f in t["files"])
    accept = "\n".join(f"- {a}" for a in t["acceptance"])
    path = folder / "tasks" / f"{t['id']}-task.md"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"# {t['title']}\n\nGates: {t['gates']}\n\n## Goal\n{t['goal']}\n\n"
                    f"## Files (you may create or edit only these)\n{files}\n\n## Interface\n{t['interface']}\n\n"
                    f"## Acceptance\n{accept}\n\n## Notes\n{t['notes']}\n", encoding="utf-8")
    return path


def one_attempt(s: Settings, config: Path, task_id: str, agent: str, hint: str) -> tuple[dict, str, str]:
    """(the runner's row, what the coder may see of the failures, the agent's raw output)."""
    env = dict(os.environ, PATH=os.pathsep.join([*map(str, s.bins), os.environ.get("PATH", "")]))
    name = "pi" if agent == "local" else agent
    state = config.parent / "state"
    before = len(ledger.read(state / "attempts.jsonl"))
    p = subprocess.run([sys.executable, str(s.runner / "run_task.py"), task_id, "--config", str(config), "--agent", name,
                        "--attempts", "1", "--hint", hint], text=True, capture_output=True, env=env)
    rows = ledger.read(state / "attempts.jsonl")
    if p.returncode not in (0, 1) or len(rows) == before:
        raise RunnerStopped((p.stderr or p.stdout).strip()[-600:] or f"the runner stopped with code {p.returncode}")
    row = rows[-1]
    log = state / "logs" / f"{task_id}-{row['run']}-a1"
    gates = Path(f"{log}.gates.txt").read_text(encoding="utf-8").split(HIDDEN_LOG)[0]
    return row, gates, Path(f"{log}.agent.txt").read_text(encoding="utf-8")


def score(row: dict) -> int:
    """Lower is better. An attempt that wrote nothing is never the best one."""
    return 1000 if "no-changes" in row["failed_gates"] else len(row["failed_gates"])


def run_task(s: Settings, p: Project, folder: Path, repo: Path, task: dict, book: Path, tag: dict, say) -> tuple[bool, str]:
    """(passed, the failures left). What passes becomes one commit; what doesn't is saved as a patch and undone."""
    config = write_runner_files(s, p, folder, repo)
    start = git(repo, "rev-parse", "HEAD").strip()
    best, best_score, hint, number = start, 10_000, "", 0
    for step in s.ladder:
        for _ in range(step.attempts):
            if ledger.spent(ledger.read(book), tag["run"]) >= s.max_usd:
                raise claude.CallFailed(f"this run already used its budget of {s.max_usd} usd (max_usd_per_run)")
            number += 1
            row, gates, raw = one_attempt(s, config, task["id"], step.agent, hint)
            used = claude.parse(raw) if step.agent in CLAUDE_MODELS else {}
            ledger.add(book, kind="call", **tag, task=task["id"], model=step.agent, attempt=number, ok=row["ok"],
                       secs=row["secs"], failed_gates=row["failed_gates"], **ledger.usage_of(used))
            say(f"  task {task['id']}, attempt {number} ({step.agent}): "
                f"{'pass' if row['ok'] else 'fail: ' + ', '.join(row['failed_gates'])} in {row['secs']:.0f} s")
            refused = used.get("permission_denials")
            if refused and "no-changes" in row["failed_gates"]:
                file = (refused[0].get("tool_input") or {}).get("file_path", "a file")
                raise RunnerStopped(f"Claude Code wasn't allowed to edit {file}. That is about this machine, not about the task")
            git(repo, "add", "-A")
            if row["ok"]:
                git(repo, "reset", "-q", "--soft", start)
                git(repo, "commit", "-q", "-m", task["title"])
                return True, ""
            if score(row) <= best_score:
                best_score, hint = score(row), gates[-6000:]
                if git(repo, "status", "--porcelain").strip():
                    git(repo, "commit", "-q", "--no-verify", "-m", f"attempt {number}")
                best = git(repo, "rev-parse", "HEAD").strip()
            else:
                git(repo, "reset", "-q", "--hard", best)
    patch = folder / "failed" / f"{task['id']}.patch"
    patch.parent.mkdir(exist_ok=True)
    patch.write_text(git(repo, "diff", "--binary", start, best), encoding="utf-8")
    git(repo, "reset", "-q", "--hard", start)
    return False, hint


def shell(cmd: str, cwd: Path, timeout: int) -> tuple[bool, str]:
    try:
        p = subprocess.run(["bash", "-c", cmd], cwd=cwd, text=True, errors="replace", stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, timeout=timeout)
        return p.returncode == 0, p.stdout[-4000:]
    except subprocess.TimeoutExpired:
        return False, f"no end after {timeout} s"


def hidden_tests(p: Project, folder: Path, repo: Path, task_id: str) -> tuple[bool, str]:
    """Run one task's hidden tests against the repository as it is now, and take them out again."""
    dest = repo / p.hidden_copy_to
    if dest.exists():
        raise SetupError(f"{p.hidden_copy_to} exists in the repository: hidden_tests.copy_to must be a new folder")
    try:
        shutil.copytree(folder / "hidden" / task_id, dest)
        return shell(p.hidden_command, repo, p.gate_timeout)
    finally:
        shutil.rmtree(dest, ignore_errors=True)
