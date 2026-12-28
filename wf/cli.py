from __future__ import annotations

import argparse
import json
import shutil
import sys
from datetime import date
from pathlib import Path

from wf import engine, ledger, spend
from wf.claude import CallFailed
from wf.executor import RunnerStopped
from wf.settings import ROOT, SetupError, data_dir, home_dir, load_project, load_settings, read_toml


def init() -> None:
    home = home_dir()
    if (home / "preferences.toml").exists():
        raise SetupError(f"{home} already has preferences")
    shutil.copytree(ROOT / "prefs.example", home, dirs_exist_ok=True)
    print(f"Preferences created in {home}. Edit preferences.toml, rules.md and projects/, then run: wf check")


def check(project: str | None) -> None:
    s = load_settings()
    print(f"preferences  {s.home}\nrunner       {s.runner}\nladder       "
          + " -> ".join(f"{x.agent} x{x.attempts}" for x in s.ladder)
          + "\nroles        " + ", ".join(f"{k}: {v.model}" for k, v in s.roles.items()))
    print(f"claude       {shutil.which(s.claude) or 'NOT FOUND: ' + s.claude}")
    for name in [project] if project else sorted(p.stem for p in (s.home / "projects").glob("*.toml")):
        p = load_project(s, name)
        print(f"project      {name}: {p.repo} ({p.base}), checks: {', '.join(p.gates)}, deliver: {p.deliver}")


def radar(due: bool) -> None:
    cards = read_toml(ROOT / "radar" / "radar.toml")["tool"]
    today = date.today()
    if due:
        cards = [c for c in cards if c["review"] <= today]
    order = {"adopt": 0, "try": 1, "watch": 2, "drop": 3}
    for c in sorted(cards, key=lambda c: (order[c["status"]], c["name"].lower())):
        late = "  <- look again" if c["review"] <= today else ""
        print(f"{c['status']:<6} {c['name']}{late}\n       {c['why']}\n       measured: {c['measured']}\n       {c['source']}")
    if not cards:
        print("Nothing is due.")


def runs() -> None:
    folder = data_dir() / "runs"
    states = [json.loads(p.read_text(encoding="utf-8")) for p in sorted(folder.glob("*/state.json"))] if folder.is_dir() else []
    print(ledger.table(["run", "project", "status"], [[x["id"], x["project"], x["status"]] for x in states]) if states else "No runs yet.")


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="wf", description="A strong model plans and reviews, a cheap one writes the code, checks decide.")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("init", help="create your preferences from the example")
    c = sub.add_parser("check", help="read the preferences and say what is wrong; calls no model")
    c.add_argument("project", nargs="?")
    c = sub.add_parser("new", help="start a run from a file with the request")
    c.add_argument("project")
    c.add_argument("request", type=Path)
    c.add_argument("--flow", default="bug-to-pr")
    for name, text in (("run", "go on until the next gate"), ("approve", "answer yes at a gate"),
                       ("replan", "back to the planner with what went wrong"), ("solo", "do the same request with Claude Code alone")):
        sub.add_parser(name, help=text).add_argument("run")
    c = sub.add_parser("reject", help="close a run without accepting it")
    c.add_argument("run")
    c.add_argument("--why", default="")
    c = sub.add_parser("judge-solo", help="would you merge what Claude Code alone did?")
    c.add_argument("run")
    c.add_argument("answer", choices=["yes", "no"])
    sub.add_parser("runs", help="every run and where it is")
    sub.add_parser("report", help="cost and quality from the ledger, factory against Claude Code alone")
    c = sub.add_parser("spend", help="where the tokens of your Claude Code sessions go")
    c.add_argument("--days", type=int, default=30)
    c.add_argument("--json", action="store_true")
    c = sub.add_parser("radar", help="tools other developers use, and what was decided about each one")
    c.add_argument("--due", action="store_true")
    a = ap.parse_args(argv)
    try:
        if a.cmd == "init":
            init()
        elif a.cmd == "check":
            check(a.project)
        elif a.cmd == "runs":
            runs()
        elif a.cmd == "report":
            print(ledger.report(ledger.read(data_dir() / "ledger.jsonl")))
        elif a.cmd == "spend":
            m = spend.run(a.days)
            print(json.dumps(m, indent=1) if a.json else spend.show(m, a.days))
        elif a.cmd == "radar":
            radar(a.due)
        elif a.cmd == "new":
            if not a.request.is_file():
                raise SetupError(f"{a.request} doesn't exist")
            run = engine.Run.new(load_settings(), a.project, a.flow, a.request.read_text(encoding="utf-8"))
            print(f"{run.id}\n  go on: wf run {run.id}")
        else:
            run = engine.Run(load_settings(), a.run)
            if a.cmd == "run":
                run.advance()
            elif a.cmd == "approve":
                run.approve()
                print(run.state["status"] + ("" if run.state["status"] == "accepted" else f"\n  go on: wf run {run.id}"))
            elif a.cmd == "reject":
                run.finish(False, a.why)
                print("rejected")
            elif a.cmd == "replan":
                run.replan()
                print(f"ready to plan again\n  go on: wf run {run.id}")
            elif a.cmd == "solo":
                return 0 if run.solo() else 1
            elif a.cmd == "judge-solo":
                run.judge_solo(a.answer == "yes")
    except engine.Stop as e:
        print(e)
        return 0
    except (SetupError, CallFailed, RunnerStopped) as e:
        print(f"stopped: {e}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())
