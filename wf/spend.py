"""Where the tokens of your own Claude Code sessions go, from the logs it keeps on this machine. Nothing leaves it."""
from __future__ import annotations

import json
import os
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from pathlib import Path

from wf.ledger import table

PRICES_CHECKED = "2026-12-28"  # https://platform.claude.com/docs/en/about-claude/pricing
# USD per million tokens: input, 5-minute cache write, 1-hour cache write, cache read, output. The first match wins.
PRICES = [
    ("fable-5-2", (8, 10, 16, 0.20, 40)), ("fable-5-1", (10, 12.5, 20, 0.25, 50)), ("fable-5", (10, 12.5, 20, 1, 50)),
    ("opus-5-6", (4, 5, 8, 0.20, 20)), ("opus-5-5", (4, 5, 8, 0.20, 20)), ("opus-5", (5, 6.25, 10, 0.5, 25)),
    ("opus-4", (5, 6.25, 10, 0.5, 25)), ("sonnet-5-6", (2, 2.5, 4, 0.10, 10)), ("sonnet-5-5", (2, 2.5, 4, 0.10, 10)),
    ("sonnet-5", (2, 2.5, 4, 0.20, 10)), ("sonnet-4", (3, 3.75, 6, 0.30, 15)),
    ("haiku-5-5", (0.10, 0.125, 0.20, 0.01, 0.50)), ("haiku-4-5", (1, 1.25, 2, 0.10, 5)),
]
HAIKU_LONG = (0.50, 0.625, 1, 0.05, 2.50)  # Haiku 5.5 with a prompt over 100,000 tokens
SIZES = [(100_000, "under 100k"), (200_000, "100k to 200k"), (400_000, "200k to 400k"), (float("inf"), "over 400k")]
REBUILD = 50_000


def price(model: str, prompt: int) -> tuple | None:
    if "haiku-5-5" in model and prompt > 100_000:
        return HAIKU_LONG
    return next((p for key, p in PRICES if key in model), None)


def roots() -> list[Path]:
    """This user's logs and, inside WSL, those of the Windows users it can read."""
    found = [Path(os.environ.get("CLAUDE_CONFIG_DIR", "~/.claude")).expanduser() / "projects"]
    users = Path("/mnt/c/Users")
    if users.is_dir():
        for user in users.iterdir():
            try:
                if (user / ".claude" / "projects").is_dir():
                    found.append(user / ".claude" / "projects")
            except OSError:
                continue
    return [r for r in found if r.is_dir()]


def messages(folders: list[Path], since: datetime):
    """One entry per message. Resumed sessions repeat messages and streamed ones are logged several times: the last wins."""
    seen: dict[str, dict] = {}
    for root in folders:
        for path in root.rglob("*.jsonl"):
            try:
                if path.stat().st_mtime < since.timestamp():
                    continue
                handle = open(path, encoding="utf-8", errors="replace")
            except OSError:
                continue
            with handle:
                for line in handle:
                    if '"usage"' not in line or '"assistant"' not in line:
                        continue
                    try:
                        d = json.loads(line)
                        m, at = d["message"], datetime.fromisoformat(d["timestamp"].replace("Z", "+00:00"))
                        if d["type"] != "assistant" or at < since or m["model"] == "<synthetic>":
                            continue
                        seen[m["id"]] = {"usage": m["usage"], "model": m["model"], "at": at, "session": d.get("sessionId", path.stem),
                                         "side": bool(d.get("isSidechain")), "agent": d.get("agentId", ""),
                                         "project": Path(str(d.get("cwd", "?")).replace("\\", "/")).name or "?"}
                    except (ValueError, KeyError, TypeError):
                        continue
    return sorted(seen.values(), key=lambda x: x["at"])


def measure(rows: list[dict]) -> dict:
    parts, by = [0.0] * 4, {k: defaultdict(lambda: [0, 0.0]) for k in ("model", "project", "size", "session")}
    rebuilt, unpriced, started, first = [0, 0.0], defaultdict(int), set(), []
    for r in rows:
        u = r["usage"]
        write, read, fresh = (u.get(k) or 0 for k in ("cache_creation_input_tokens", "cache_read_input_tokens", "input_tokens"))
        hour = (u.get("cache_creation") or {}).get("ephemeral_1h_input_tokens") or 0
        prompt = write + read + fresh
        p = price(r["model"], prompt)
        if not p:
            unpriced[r["model"]] += prompt + (u.get("output_tokens") or 0)
            continue
        cost = [fresh * p[0], (write - hour) * p[1] + hour * p[2], read * p[3], (u.get("output_tokens") or 0) * p[4]]
        cost = [c / 1e6 for c in cost]
        parts = [a + b for a, b in zip(parts, cost)]
        who = f"{r['model'].removeprefix('claude-')}{' (subagents)' if r['side'] else ''}"
        size = next(name for limit, name in SIZES if prompt < limit)
        for key, value in (("model", who), ("project", r["project"]), ("size", size), ("session", r["session"])):
            by[key][value][0] += 1
            by[key][value][1] += sum(cost)
        thread = (r["session"], r["agent"])
        if thread not in started:
            started.add(thread)
            if not r["side"]:
                first.append(prompt)
        elif write > REBUILD:
            rebuilt[0] += 1
            rebuilt[1] += cost[1]
    first.sort()
    return {"usd": sum(parts), "parts": dict(zip(("new input", "cache writes", "cache reads", "output"), parts)),
            "by": {k: {n: tuple(v) for n, v in d.items()} for k, d in by.items()}, "rebuilt": tuple(rebuilt),
            "start": first[len(first) // 2] if first else 0, "unpriced": dict(unpriced)}


def show(m: dict, days: int, top: int = 8) -> str:
    if not m["usd"]:
        return "No priced messages in those days."
    share = lambda usd: f"{usd / m['usd']:.0%}"
    out = [f"Last {days} days: {m['usd']:.0f} usd at API list price (prices of {PRICES_CHECKED}). On a subscription this is a "
           "measure of quota, not a bill.",
           table(["what", "usd", "share"], [[k, f"{v:.1f}", share(v)] for k, v in m["parts"].items()])]
    order = [name for _, name in SIZES]
    for key, title in (("size", "context in each message"), ("model", "model"), ("project", "folder"), ("session", "session")):
        items = sorted(m["by"][key].items(), key=lambda x: order.index(x[0]) if key == "size" else -x[1][1])[:top]
        out.append(table([title, "messages", "usd", "share"], [[n, v[0], f"{v[1]:.1f}", share(v[1])] for n, v in items]))
    out.append(f"Loading a big context again in the middle of a session: {m['rebuilt'][0]} times, {m['rebuilt'][1]:.1f} usd "
               f"({share(m['rebuilt'][1])}).\nA session starts with about {m['start']:,} tokens before you say anything.")
    if m["unpriced"]:
        out.append("Without a price here, left out: " + ", ".join(m["unpriced"]))
    return "\n\n".join(out)


def run(days: int, folders: list[Path] | None = None) -> dict:
    return measure(messages(folders or roots(), datetime.now(timezone.utc) - timedelta(days=days)))
