"""A made-up project with a bug, a fake `claude` that answers from a script, and the real runner of local-agent-factory."""
import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from wf import engine, ledger
from wf.settings import load_settings

RUNNER = Path(os.environ.get("WF_TEST_RUNNER", "~/local-agent-factory/pipelines/repo-tasks")).expanduser()

FAKE_CLAUDE = '''#!{python}
import json, os, pathlib, sys
box = pathlib.Path(os.environ["FAKE_BOX"])
prompt = sys.stdin.read()
(box / "calls.jsonl").open("a").write(json.dumps({{"argv": sys.argv[1:], "prompt": prompt}}) + "\\n")
queue = json.loads((box / "answers.json").read_text())
answer = queue.pop(0)
(box / "answers.json").write_text(json.dumps(queue))
for name, content in (answer.get("write") or {{}}).items():
    pathlib.Path(name).write_text(content)
out = {{"is_error": False, "total_cost_usd": answer.get("usd", 0.01), "result": "done",
       "usage": {{"input_tokens": 1, "cache_creation_input_tokens": 2, "cache_read_input_tokens": 3, "output_tokens": 4}}}}
if "refused" in answer:
    out["permission_denials"] = [{{"tool_name": "Edit", "tool_input": {{"file_path": answer["refused"]}}}}]
if isinstance(answer.get("say"), dict):
    out["structured_output"] = answer["say"]
else:
    out["result"] = answer.get("say", "done")
print(json.dumps(out))
'''
# Each call to the coder takes the next version of the file.
CODER = '''#!{python}
import json, os, pathlib, sys
box = pathlib.Path(os.environ["FAKE_BOX"])
(box / "hints.txt").open("a").write(sys.argv[1] + "\\n=====\\n")
queue = json.loads((box / "code.json").read_text())
new = queue.pop(0)
(box / "code.json").write_text(json.dumps(queue))
if new is not None:
    pathlib.Path("shop/cart.py").write_text(new)
'''
BUGGY = "def total(prices, discount=0):\n    return sum(prices) - discount\n"
FIXED = "def total(prices, discount=0):\n    return max(sum(prices) - discount, 0)\n"
BROKEN = "def total(prices, discount=0)\n"
OLD_TEST = ("import unittest\n\nfrom shop.cart import total\n\n\nclass T(unittest.TestCase):\n"
            "    def test_total(self):\n        self.assertEqual(total([2, 3]), 5)\n")
HIDDEN = ("import unittest\n\nfrom shop.cart import total\n\n\nclass H(unittest.TestCase):\n"
          "    def test_never_negative(self):\n        self.assertEqual(total([4], 9), 0)\n")


def plan(**changes) -> dict:
    task = {"id": "01", "title": "Never charge a negative total", "gates": "python", "files": ["shop/cart.py"],
            "goal": "A discount larger than the total charges 0.", "interface": "def total(prices, discount=0)",
            "acceptance": ["total([1], 5) is 0"], "notes": ""}
    base = {"fit": "factory", "summary": "Clamp the total.", "cause": "Nothing stops it at zero.", "tasks": [task],
            "hidden_tests": [{"task": "01", "path": "test_hidden.py", "content": HIDDEN}]}
    base["tasks"][0].update(changes.pop("task", {}))
    return {**base, **changes}


REVIEW = {"verdict": "MERGE", "findings": [], "not_checked": "Nothing."}


@unittest.skipUnless((RUNNER / "run_task.py").is_file(), "needs local-agent-factory (WF_TEST_RUNNER)")
class FactoryCase(unittest.TestCase):
    ladder = [("first", 2), ("sonnet", 1)]

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.top = Path(tmp.name).resolve()
        self.home, self.source = self.top / "home", self.top / "source"
        for key, value in {"WF_HOME": self.home, "WF_DATA": self.top / "data", "FAKE_BOX": self.top,
                           "GIT_CONFIG_GLOBAL": self.top / "gitconfig", "PYTHONDONTWRITEBYTECODE": 1}.items():
            old = os.environ.get(key)
            os.environ[key] = str(value)
            self.addCleanup(lambda k=key, o=old: os.environ.pop(k) if o is None else os.environ.__setitem__(k, o))
        (self.top / "gitconfig").write_text("[user]\nname = Owner\nemail = owner@example.com\n[init]\ndefaultBranch = main\n")
        for name, content in (("claude", FAKE_CLAUDE), ("coder", CODER)):
            path = self.top / name
            path.write_text(content.format(python=sys.executable))
            path.chmod(path.stat().st_mode | stat.S_IXUSR)
        (self.source / "shop").mkdir(parents=True)
        (self.source / "tests").mkdir()
        for name, content in {"shop/__init__.py": "", "shop/cart.py": BUGGY, "tests/__init__.py": "", "tests/test_cart.py": OLD_TEST,
                              ".gitignore": "__pycache__/\n"}.items():
            (self.source / name).write_text(content)
        for args in (["init", "-q"], ["add", "-A"], ["commit", "-qm", "start"]):
            subprocess.run(["git", *args], cwd=self.source, check=True)
        (self.home / "projects").mkdir(parents=True)
        steps = "".join(f'[[ladder]]\nagent = "{a}"\nattempts = {n}\n' for a, n in self.ladder)
        (self.home / "preferences.toml").write_text(
            f'claude = "{self.top / "claude"}"\nrunner = "{RUNNER}"\nmax_usd_per_run = 1.0\n'
            '[roles.explore]\nmodel = "haiku"\n[roles.plan]\nmodel = "opus"\n[roles.review]\nmodel = "opus"\n' + steps
            + f'[agents.first]\ncommand = ["{self.top / "coder"}", "{{prompt}}"]\n')
        (self.home / "rules.md").write_text("Answer in plain words.\n")
        (self.home / "projects" / "shop.toml").write_text(
            f'repo = "{self.source}"\n[files]\nallow = ["shop/", "tests/"]\ndeny = ["shop/secret.py"]\n'
            '[gates.python]\ncompile = "python3 -m compileall -q shop"\nunit = "python3 -m unittest discover -s tests -t ."\n'
            '[hidden_tests]\ncopy_to = "tests/_hidden"\ncommand = "python3 -m unittest discover -s tests/_hidden"\nfails_with = "^FAIL:"\n')

    def answers(self, *items):
        (self.top / "answers.json").write_text(json.dumps(items))

    def code(self, *versions):
        (self.top / "code.json").write_text(json.dumps(versions))

    def start(self):
        run = engine.Run.new(load_settings(), "shop", "bug-to-pr", "# Total goes negative\n\nWith a big discount.")
        self.said = []
        return run

    def go(self, run):
        with self.assertRaises(engine.Stop) as stop:
            run.advance(self.said.append)
        return str(stop.exception)

    def calls(self):
        return [json.loads(x) for x in (self.top / "calls.jsonl").read_text().splitlines()]

    def rows(self, **match):
        return [r for r in ledger.read(self.top / "data" / "ledger.jsonl") if all(r.get(k) == v for k, v in match.items())]

    def to_execute(self):
        run = self.start()
        self.go(run)
        run.approve()
        return run
