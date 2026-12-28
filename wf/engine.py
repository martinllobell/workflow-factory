"""Runs a flow stage by stage. Code decides what comes next; a run stops at each gate until a person answers.

Everything about a run is a file in WF_DATA/runs/<id>/, so a run can be stopped and resumed, and each stage starts a
fresh session that reads the short output of the one before instead of a long conversation.
"""
from __future__ import annotations

import json
import re
import shutil
import subprocess
from datetime import datetime
from pathlib import Path, PurePosixPath

from wf import claude, executor, ledger
from wf.executor import git
from wf.settings import ROOT, Project, Settings, SetupError, load_flow, load_project

MAX_REPLANS = 2
TEXT = {"type": "string"}
PLAN_SCHEMA = {
    "type": "object", "additionalProperties": False,
    "required": ["fit", "summary", "cause", "tasks", "hidden_tests"],
    "properties": {
        "fit": {"type": "string", "enum": ["factory", "direct"]}, "summary": TEXT, "cause": TEXT,
        "tasks": {"type": "array", "items": {
            "type": "object", "additionalProperties": False,
            "required": ["id", "title", "gates", "files", "goal", "interface", "acceptance", "notes"],
            "properties": {"id": TEXT, "title": TEXT, "gates": TEXT, "files": {"type": "array", "items": TEXT}, "goal": TEXT,
                           "interface": TEXT, "acceptance": {"type": "array", "items": TEXT}, "notes": TEXT}}},
        "hidden_tests": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["task", "path", "content"],
            "properties": {"task": TEXT, "path": TEXT, "content": TEXT}}},
    },
}
REVIEW_SCHEMA = {
    "type": "object", "additionalProperties": False, "required": ["verdict", "findings", "not_checked"],
    "properties": {
        "verdict": {"type": "string", "enum": ["MERGE", "FIX"]}, "not_checked": TEXT,
        "findings": {"type": "array", "items": {
            "type": "object", "additionalProperties": False, "required": ["where", "problem", "proof", "blocks"],
            "properties": {"where": TEXT, "problem": TEXT, "proof": TEXT, "blocks": {"type": "boolean"}}}},
    },
}


class Stop(Exception):
    """The run waits for a person. The message says for what."""


def safe(path: str) -> bool:
    return bool(path) and not path.startswith(("/", "~")) and "\\" not in path and ".." not in PurePosixPath(path).parts


def inside(path: str, entry: str) -> bool:
    return path == entry or (entry.endswith("/") and path.startswith(entry))


def check_plan(p: Project, plan: dict) -> list[str]:
    """What code can tell is wrong with a plan, in words the planner can act on."""
    bad, ids = [], [t["id"] for t in plan["tasks"]]
    if not ids:
        bad.append("the plan has no tasks")
    if len(set(ids)) != len(ids):
        bad.append("two tasks share an id")
    for t in plan["tasks"]:
        name = f"task {t['id']}"
        if not re.fullmatch(r"\d\d", t["id"]):
            bad.append(f"{name}: the id must be two digits, such as 01")
        if t["gates"] not in p.gates:
            bad.append(f"{name}: gates must be one of {', '.join(p.gates)}")
        if not t["files"] or len(t["files"]) > p.max_files:
            bad.append(f"{name}: list between 1 and {p.max_files} files")
        if not t["acceptance"]:
            bad.append(f"{name}: no acceptance values")
        for f in t["files"]:
            if not safe(f) or "`" in f or not any(inside(f, a) for a in p.allow) or any(inside(f, d) for d in p.deny):
                bad.append(f"{name}: {f} is outside the files this project allows ({', '.join(p.allow)})")
    for h in plan["hidden_tests"]:
        if h["task"] not in ids or not safe(h["path"]):
            bad.append(f"hidden test {h['path']!r}: it needs an existing task and a relative path")
    if p.hidden_copy_to:
        for i in ids:
            if not any(h["task"] == i for h in plan["hidden_tests"]):
                bad.append(f"task {i}: no hidden test. At least one must reproduce the bug: it fails now and passes when fixed")
    elif plan["hidden_tests"]:
        bad.append("this project has no hidden tests configured: return an empty list")
    return bad


class Run:
    def __init__(self, s: Settings, run_id: str):
        self.s, self.id, self.dir = s, run_id, s.data / "runs" / run_id
        if not re.fullmatch(r"[\w.-]+", run_id) or not (self.dir / "state.json").is_file():
            raise SetupError(f"no run called {run_id!r}")
        self.state = json.loads((self.dir / "state.json").read_text(encoding="utf-8"))
        self.project = load_project(s, self.state["project"])
        self.stages = load_flow(self.state["flow"])
        self.repo, self.book = self.dir / "repo", s.data / "ledger.jsonl"

    @classmethod
    def new(cls, s: Settings, project: str, flow: str, request: str) -> "Run":
        p = load_project(s, project)
        load_flow(flow)
        if not request.strip():
            raise SetupError("the request is empty")
        title = re.sub(r"[^a-z0-9]+", "-", request.strip().splitlines()[0].lower()).strip("-")[:40].strip("-") or "run"
        run_id, n = f"{datetime.now():%Y%m%d-%H%M}-{title}", 2
        while (s.data / "runs" / run_id).exists():
            run_id, n = re.sub(r"(\.\d+)?$", f".{n}", run_id, count=1), n + 1
        folder = s.data / "runs" / run_id
        folder.mkdir(parents=True)
        (folder / "request.md").write_text(request.strip() + "\n", encoding="utf-8")
        state = {"id": run_id, "project": p.name, "flow": flow, "next": 0, "status": "new", "plan": 0, "feedback": "",
                 "created": f"{datetime.now():%Y-%m-%dT%H:%M:%S}"}
        (folder / "state.json").write_text(json.dumps(state, indent=1), encoding="utf-8")
        return cls(s, run_id)

    def save(self, **changes) -> None:
        self.state.update(changes)
        tmp = self.dir / "state.json.tmp"
        tmp.write_text(json.dumps(self.state, indent=1, ensure_ascii=False), encoding="utf-8")
        tmp.replace(self.dir / "state.json")

    def read(self, name: str) -> str:
        path = self.dir / name
        return path.read_text(encoding="utf-8") if path.is_file() else ""

    def write(self, name: str, content: str) -> None:
        (self.dir / name).write_text(content.rstrip() + "\n", encoding="utf-8")

    def tag(self, stage: str, way: str = "factory") -> dict:
        return {"run": self.id, "project": self.project.name, "way": way, "stage": stage, "plan": self.state["plan"]}

    def prompt(self, name: str, **values: str) -> str:
        rules = "\n\n".join(x for x in (self.s.rules, self.project.rules) if x) or "None."
        values = {"request": self.read("request.md"), "rules": rules, "files": ", ".join(self.project.allow),
                  "denied": ", ".join(self.project.deny) or "none", "max_files": str(self.project.max_files), **values}
        template = (ROOT / "prompts" / f"{name}.md").read_text(encoding="utf-8")
        return re.sub(r"\{\{(\w+)\}\}", lambda m: values[m.group(1)], template)

    def clone(self, folder: Path) -> None:
        p = self.project
        source = subprocess.run(["git", "clone", "-q", "--branch", p.base, p.repo, str(folder)], text=True, capture_output=True)
        if source.returncode:
            raise SetupError(f"could not clone {p.repo}: {source.stderr.strip()[-400:]}")
        for key, value in p.git.items():
            git(folder, "config", f"user.{key}", value)
        if "commit" in self.state:
            git(folder, "reset", "-q", "--hard", self.state["commit"])
        if p.setup:
            ok, out = executor.shell(p.setup, folder, 1800)
            if not ok:
                raise SetupError(f"the project's setup failed:\n{out[-1500:]}")
        dirty = git(folder, "status", "--porcelain").strip()
        if dirty:
            raise SetupError(f"after cloning and setup the repository isn't clean:\n{dirty[:500]}")

    def prepare(self) -> None:
        if self.state.get("ready"):
            return
        if self.repo.exists():
            shutil.rmtree(self.repo)
        self.clone(self.repo)
        self.checks_pass_before_starting()
        commit = git(self.repo, "rev-parse", "HEAD").strip()
        git(self.repo, "switch", "-q", "-c", f"wf/{self.id}")
        self.save(commit=commit, ready=True)

    def checks_pass_before_starting(self) -> None:
        """A check that already fails would be blamed on every attempt, so it stops the run before a model is called."""
        p = self.project
        for scope, commands in p.gates.items():
            for name, command in commands.items():
                ok, out = executor.shell(command, self.repo, p.gate_timeout)
                if not ok:
                    raise SetupError(f"the check {scope}/{name} already fails on a clean {p.base}. Fix that first, or the coder "
                                     f"gets the blame:\n{out.strip()[-1200:]}")
        dirty = git(self.repo, "status", "--porcelain").strip()
        if dirty:
            raise SetupError(f"the checks leave files behind; add them to .gitignore:\n{dirty[:500]}")

    def advance(self, say=print) -> None:
        """Run stages until one stops. A stage that breaks can be repeated: `next` only moves when it ends."""
        if self.state["status"] in ("accepted", "rejected"):
            raise Stop(f"this run is already {self.state['status']}")
        self.prepare()
        while self.state["next"] < len(self.stages):
            stage = self.stages[self.state["next"]]
            say(f"[{stage['id']}]")
            self.save(status=f"in {stage['id']}")
            getattr(self, f"do_{stage['kind']}")(stage, say)
            self.save(next=self.state["next"] + 1, status=f"done {stage['id']}")

    def pause(self, status: str, message: str) -> None:
        self.save(status=status)
        raise Stop(message)

    def approve(self) -> None:
        stage = self.stages[self.state["next"]] if self.state["next"] < len(self.stages) else {}
        if not self.state["status"].startswith("waiting"):
            raise SetupError(f"nothing to approve: this run is {self.state['status']!r}")
        if self.state["next"] == len(self.stages) - 1:
            self.finish(True)
            return
        self.save(next=self.state["next"] + 1, status=f"approved {stage['id']}")

    def finish(self, accepted: bool, why: str = "") -> None:
        if self.state["status"] in ("accepted", "rejected"):
            raise SetupError(f"this run is already {self.state['status']}")
        ledger.add(self.book, kind="outcome", way="factory", run=self.id, project=self.project.name, accepted=accepted, why=why)
        self.save(status="accepted" if accepted else "rejected")

    def replan(self) -> None:
        """Back to the planner with what went wrong: when a task fails at every step, the plan is the usual suspect."""
        if self.state["status"] in ("accepted", "rejected"):
            raise SetupError(f"this run is already {self.state['status']}")
        if self.state["plan"] > MAX_REPLANS:
            raise SetupError(f"already replanned {MAX_REPLANS} times: do this one by hand or with `wf solo`")
        where = next((i for i, st in enumerate(self.stages) if st["kind"] == "plan"), None)
        if where is None or not self.state.get("ready") or self.state["next"] < where:
            raise SetupError("this run has no plan to redo yet")
        git(self.repo, "reset", "-q", "--hard", self.state["commit"])
        self.save(next=where, status="replanning")

    # ------------------------------------------------------------ stages

    def do_explore(self, stage: dict, say) -> None:
        found = claude.ask(self.s, self.s.roles["explore"], self.prompt("explore"), self.repo, self.book, self.tag(stage["id"]))
        self.write("research.md", found)

    def do_plan(self, stage: dict, say) -> None:
        problem = self.state["feedback"]
        self.save(plan=self.state["plan"] + 1)
        for _ in range(2):
            plan = claude.ask(
                self.s, self.s.roles["plan"],
                self.prompt("plan", research=self.read("research.md") or "Not done.", gates=self.describe_gates(),
                            hidden=self.describe_hidden(), problem=problem or "Nothing: this is the first plan."),
                self.repo, self.book, self.tag(stage["id"]), schema=PLAN_SCHEMA)
            if plan["fit"] == "direct" and not plan["tasks"]:
                self.write("plan.json", json.dumps(plan, indent=1, ensure_ascii=False))
                self.pause("not for the factory", f"The planner says this doesn't suit the factory: {plan['summary']}\n"
                           f"Do it with Claude Code directly, and close this with: wf reject {self.id}")
            bad = check_plan(self.project, plan)
            evidence = ""
            if not bad:
                self.lay_out(plan)
                bad, evidence = self.reproduces(plan)
            if not bad:
                self.write("plan.json", json.dumps(plan, indent=1, ensure_ascii=False))
                self.write("plan.md", self.show_plan(plan, evidence))
                self.save(feedback="")
                return
            problem = "Your last plan was refused by the checks:\n- " + "\n- ".join(bad)
            say("  plan refused: " + "; ".join(b.splitlines()[0] for b in bad))
        raise SetupError("two plans in a row were refused by the checks:\n" + problem)

    def describe_gates(self) -> str:
        return "\n".join(f"- {scope}: {', '.join(cmds.values())}" for scope, cmds in self.project.gates.items())

    def describe_hidden(self) -> str:
        p = self.project
        if not p.hidden_copy_to:
            return "This project has no hidden tests. Return an empty list."
        return (f"They are copied to `{p.hidden_copy_to}/` only while they run, with: {p.hidden_command}\n"
                "`path` is relative to that folder.")

    def lay_out(self, plan: dict) -> None:
        for name in ("tasks", "hidden", "runner"):
            shutil.rmtree(self.dir / name, ignore_errors=True)
        for t in plan["tasks"]:
            executor.write_task(self.dir, t)
        for h in plan["hidden_tests"]:
            path = self.dir / "hidden" / h["task"] / h["path"]
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(h["content"], encoding="utf-8")

    def reproduces(self, plan: dict) -> tuple[list[str], str]:
        """A hidden test that already passes doesn't reproduce anything."""
        bad, seen = [], []
        if self.project.hidden_copy_to:
            for t in plan["tasks"]:
                passed, out = executor.hidden_tests(self.project, self.dir, self.repo, t["id"])
                seen.append(f"Task {t['id']}, before the fix:\n\n```\n{out.strip()[-1200:]}\n```")
                if passed:
                    bad.append(f"task {t['id']}: its hidden tests already pass on the current code, so they prove nothing")
                elif self.project.hidden_fails_with and not re.search(self.project.hidden_fails_with, out, re.M):
                    bad.append(f"task {t['id']}: its hidden tests fail, but not because of the bug: they don't run properly.\n{out.strip()[-800:]}")
        return bad, "\n\n".join(seen)

    def show_plan(self, plan: dict, evidence: str) -> str:
        parts = [f"# Plan for {self.id}", f"**Suits the factory:** {plan['fit']}", plan["summary"], f"**Cause:** {plan['cause']}"]
        for t in plan["tasks"]:
            parts.append(f"## {t['id']}. {t['title']}\n\n{t['goal']}\n\nFiles: {', '.join(t['files'])}\n\n"
                         + "\n".join(f"- {a}" for a in t["acceptance"]))
        if evidence:
            parts.append("## Hidden tests\n\nThey must fail for the reason in the request, not because of a typo.\n\n" + evidence)
        return "\n\n".join(parts)

    def do_gate(self, stage: dict, say) -> None:
        self.pause(f"waiting for {stage['id']}", stage.get("ask", "Waiting for you.")
                   + f"\n  see:     {self.dir}\n  yes:     wf approve {self.id}\n  no:      wf reject {self.id}\n  redo:    wf replan {self.id}")

    def do_execute(self, stage: dict, say) -> None:
        plan = json.loads(self.read("plan.json"))
        done = self.state.get("done", {})
        if done.get("plan") != self.state["plan"]:
            done = {"plan": self.state["plan"], "tasks": [], "commit": self.state["commit"]}
        git(self.repo, "reset", "-q", "--hard", done["commit"])
        for t in plan["tasks"]:
            if t["id"] in done["tasks"]:
                continue
            passed, failures = executor.run_task(self.s, self.project, self.dir, self.repo, t, self.book, self.tag(stage["id"]), say)
            if not passed:
                self.save(feedback=f"Task {t['id']} of this plan failed at every step of the ladder:\n"
                                   f"{self.read('plan.md')[:4000]}\nLast failures:\n{failures[-3000:]}")
                self.pause("task failed", f"Task {t['id']} failed at every step. Its best attempt is in {self.dir / 'failed'}\n"
                           f"  plan it again:  wf replan {self.id} && wf run {self.id}\n  give up:        wf reject {self.id}")
            done = {**done, "tasks": [*done["tasks"], t["id"]], "commit": git(self.repo, "rev-parse", "HEAD").strip()}
            self.save(done=done)

    def do_review(self, stage: dict, say) -> None:
        diff = git(self.repo, "diff", self.state["commit"], "HEAD")
        found = claude.ask(self.s, self.s.roles["review"],
                           self.prompt("review", plan=self.read("plan.md"), diff=diff[:120_000]
                                       + ("\n[cut: read the files for the rest]" if len(diff) > 120_000 else "")),
                           self.repo, self.book, self.tag(stage["id"]), schema=REVIEW_SCHEMA)
        blocking = [f for f in found["findings"] if f["blocks"]]
        lines = [f"# Review: {found['verdict']}"]
        lines += [f"- {'**Blocks.** ' if f['blocks'] else ''}{f['where']}: {f['problem']} ({f['proof']})" for f in found["findings"]]
        lines.append(f"\nNot checked: {found['not_checked']}")
        self.write("review.md", "\n".join(lines))
        say(f"  {found['verdict']}, {len(blocking)} blocking of {len(found['findings'])} findings")
        if found["verdict"] == "FIX" or blocking:
            self.save(feedback=f"The previous plan was carried out and the reviewer refused the result:\n{self.read('review.md')}")
            self.pause("waiting after a review with problems",
                       f"The reviewer found problems: {self.dir / 'review.md'}\n  fix them:   wf replan {self.id} && wf run {self.id}\n"
                       f"  go on:      wf approve {self.id} && wf run {self.id}")

    def body(self) -> str:
        plan = json.loads(self.read("plan.json"))
        tries = [r for r in ledger.read(self.book) if r["run"] == self.id and r["way"] == "factory" and r["stage"] == "execute"
                 and r.get("task") and r["plan"] == self.state["plan"]]
        done = "\n".join(f"- {t['id']}. {t['title']}: passed at attempt {len([r for r in tries if r['task'] == t['id']])}"
                         for t in plan["tasks"])
        gates = ", ".join(sorted({g for t in plan["tasks"] for g in self.project.gates[t["gates"]]}))
        hidden = " and hidden tests that failed before the change" if self.project.hidden_copy_to else ""
        return f"{plan['summary']}\n\n**Cause:** {plan['cause']}\n\n## Tasks\n{done}\n\n## Checks\nPassed: {gates}{hidden}.\n\n{self.read('review.md')}"

    def do_deliver(self, stage: dict, say) -> None:
        branch = f"wf/{self.id}"
        self.write("pr.md", self.body())
        if self.project.deliver == "branch":
            say(f"  branch {branch} is ready in {self.repo}; nothing was pushed")
            return
        title = self.read("request.md").strip().splitlines()[0].lstrip("# ")[:100]
        git(self.repo, "push", "-q", "-u", "origin", branch)
        p = subprocess.run(["gh", "pr", "create", "--draft", "--base", self.project.base, "--head", branch, "--title", title,
                            "--body-file", str(self.dir / "pr.md")], cwd=self.repo, text=True, capture_output=True)
        if p.returncode:
            raise SetupError(f"the branch was pushed but the pull request wasn't created: {p.stderr.strip()}")
        self.save(pr=p.stdout.strip())
        say(f"  draft pull request: {p.stdout.strip()}")

    # ------------------------------------------------------------ the comparison

    def solo(self, say=print) -> bool:
        """The same request, from the same commit, with Claude Code alone in one session; judged by the same checks."""
        if not self.read("plan.json"):
            raise SetupError("this run has no plan yet, and the comparison needs its hidden tests")
        folder = self.dir / "solo"
        if folder.exists():
            raise SetupError(f"{folder} already exists: this run was already compared")
        self.clone(folder)
        plan, p = json.loads(self.read("plan.json")), self.project
        commands = {c for t in plan["tasks"] for c in p.gates[t["gates"]].values()}
        role = self.s.roles.get("solo", self.s.roles["plan"])
        claude.ask(self.s, role, self.prompt("solo", gates="\n".join(f"- {c}" for c in sorted(commands))), folder, self.book,
                   self.tag("solo", "solo"), tools="Read,Edit,Write,Grep,Glob,Bash",
                   extra=("--permission-mode", "acceptEdits", "--allowedTools", *(f"Bash({c})" for c in sorted(commands))))
        failed = [name for scope in sorted({t["gates"] for t in plan["tasks"]}) for name, c in p.gates[scope].items()
                  if not executor.shell(c, folder, p.gate_timeout)[0]]
        if p.hidden_copy_to:
            failed += [f"hidden {t['id']}" for t in plan["tasks"] if not executor.hidden_tests(p, self.dir, folder, t["id"])[0]]
        ledger.add(self.book, kind="outcome", way="solo", run=self.id, project=p.name, accepted=False if failed else None,
                   failed_gates=failed)
        say(f"  Claude Code alone: {'failed ' + ', '.join(failed) if failed else 'passed the checks'}; its work is in {folder}")
        return not failed

    def judge_solo(self, accepted: bool) -> None:
        if not (self.dir / "solo").exists():
            raise SetupError("this run has no solo version")
        ledger.add(self.book, kind="outcome", way="solo", run=self.id, project=self.project.name, accepted=accepted, why="")
