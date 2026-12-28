"""One JSON line per model call or attempt, and one per outcome. Every number in `wf report` comes from here."""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import datetime
from pathlib import Path

COUNTS = ("input", "cache_write", "cache_read", "output")


def add(path: Path, **row) -> dict:
    row = {"at": datetime.now().isoformat(timespec="seconds"), **row}
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "a", encoding="utf-8") as f:
        f.write(json.dumps(row, ensure_ascii=False) + "\n")
    return row


def read(path: Path) -> list[dict]:
    if not path.is_file():
        return []
    return [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]


def usage_of(answer: dict) -> dict:
    """Tokens and list price from the JSON that `claude -p --output-format json` prints."""
    u = answer.get("usage") or {}
    return {"input": u.get("input_tokens", 0), "cache_write": u.get("cache_creation_input_tokens", 0),
            "cache_read": u.get("cache_read_input_tokens", 0), "output": u.get("output_tokens", 0),
            "usd": round(answer.get("total_cost_usd") or 0, 6)}


def spent(rows: list[dict], run: str, way: str = "factory") -> float:
    return sum(r.get("usd", 0) for r in rows if r["run"] == run and r.get("way") == way)


def table(head: list[str], rows: list[list]) -> str:
    cells = [[str(c) for c in r] for r in [head, *rows]]
    width = [max(len(r[i]) for r in cells) for i in range(len(head))]
    lines = ["  ".join(c.ljust(w) for c, w in zip(r, width)).rstrip() for r in cells]
    return "\n".join([lines[0], "  ".join("-" * w for w in width), *lines[1:]])


def report(rows: list[dict]) -> str:
    calls = [r for r in rows if r["kind"] == "call"]
    if not calls:
        return "The ledger is empty."
    stages: dict[tuple, list] = defaultdict(lambda: [0, 0, 0, 0.0, 0.0])
    for r in calls:
        t = stages[(r["way"], r["stage"], r["model"])]
        t[0] += 1
        t[1] += not r["ok"]
        t[2] += sum(r.get(c) or 0 for c in COUNTS)
        t[3] += r.get("usd", 0)
        t[4] += r.get("secs", 0)
    out = [table(["way", "stage", "model", "calls", "failed", "tokens", "usd", "minutes"],
                 [[*k, v[0], v[1], v[2], f"{v[3]:.3f}", f"{v[4] / 60:.1f}"] for k, v in sorted(stages.items())])]
    outcome: dict[tuple, dict] = {}
    for r in rows:
        if r["kind"] == "outcome":
            outcome[(r["way"], r["run"])] = r
    lines = []
    for way in ("factory", "solo"):
        mine = [r for r in calls if r["way"] == way]
        if not mine:
            continue
        runs = {r["run"] for r in mine}
        tasks: dict[tuple, list[dict]] = defaultdict(list)
        for r in mine:
            if r["stage"] == "execute":
                tasks[(r["run"], r.get("plan", 0), r["task"])].append(r)
        accepted = sum(outcome.get((way, run), {}).get("accepted") is True for run in runs)
        usd = sum(r.get("usd", 0) for r in mine)
        lines.append([way, len(runs), accepted, f"{usd:.3f}", f"{usd / accepted:.3f}" if accepted else "-",
                      f"{sum(r.get('secs', 0) for r in mine) / 60 / len(runs):.1f}",
                      f"{sum(t[0]['ok'] for t in tasks.values())}/{len(tasks)}" if way == "factory" else "-",
                      f"{sum(len({a['model'] for a in t}) > 1 for t in tasks.values())}/{len(tasks)}" if way == "factory" else "-"])
    out.append(table(["way", "runs", "accepted", "usd", "usd per accepted", "min per run", "pass@1", "escalated"], lines))
    out.append("usd is the API list price that Claude Code reports. On a subscription it stands for quota, not for a bill.\n"
               "Attempts by a local model count as 0 usd: look at their minutes.")
    return "\n\n".join(out)
