"""One call to Claude Code per stage, in a fresh session, with only the tools that stage needs.

It runs the `claude` command with whatever login that machine has. This program never reads, stores or passes a key.
"""
from __future__ import annotations

import json
import subprocess
import time
from pathlib import Path

from wf import ledger
from wf.settings import Role, Settings

READ_ONLY = "Read,Grep,Glob"


class CallFailed(Exception):
    pass


def command(s: Settings, role: Role, tools: str, budget: float, *extra: str) -> list[str]:
    argv = [s.claude, "-p", "--model", role.model, "--output-format", "json", "--safe-mode", "--tools", tools,
            "--max-budget-usd", f"{max(budget, 0.01):.2f}"]
    return argv + (["--effort", role.effort] if role.effort else []) + list(extra)


def parse(out: str) -> dict:
    """The last JSON object in the output: a warning may come before it."""
    for line in reversed(out.strip().splitlines()):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict) and "usage" in value:
            return value
    return {}


def ask(s: Settings, role: Role, prompt: str, cwd: Path, book: Path, tag: dict, *, tools: str = READ_ONLY,
        schema: dict | None = None, extra: tuple[str, ...] = ()) -> dict | str:
    left = s.max_usd - ledger.spent(ledger.read(book), tag["run"], tag["way"])
    if left <= 0:
        raise CallFailed(f"this run already used its budget of {s.max_usd} usd (max_usd_per_run)")
    argv = command(s, role, tools, left, *(("--json-schema", json.dumps(schema)) if schema else ()), *extra)
    t0 = time.monotonic()
    try:
        p = subprocess.run(argv, cwd=cwd, input=prompt, text=True, encoding="utf-8", errors="replace",
                           capture_output=True, timeout=s.timeout_s)
        answer, error = parse(p.stdout), (p.stderr or p.stdout).strip()[-500:]
    except subprocess.TimeoutExpired:
        answer, error = {}, f"no answer in {s.timeout_s} s"
    except OSError as e:
        raise CallFailed(f"could not run {s.claude}: {e}") from e
    result = answer.get("structured_output") if schema else answer.get("result")
    ok = bool(answer) and not answer.get("is_error") and bool(result)
    ledger.add(book, kind="call", **tag, model=role.model, ok=ok, secs=round(time.monotonic() - t0, 1),
               **ledger.usage_of(answer))
    if not ok:
        raise CallFailed(f"{role.model}: {answer.get('result') or error or 'no usable answer'}")
    return result
