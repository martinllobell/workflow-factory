import contextlib
import io
import json
import os
import tempfile
import tomllib
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

from tests.base import RUNNER, plan
from wf import cli, engine, executor, spend
from wf.settings import ROOT, Project, load_flow


def project(**changes):
    base = dict(name="p", repo="r", base="main", allow=["src/"], deny=["src/keys/"], gates={"python": {"t": "true"}}, check={},
                context=[], setup="", gate_timeout=5, hidden_copy_to="h", hidden_command="true", hidden_show="", hidden_fails_with="", deliver="branch", rules="")
    return Project(**{**base, **changes})


class Plans(unittest.TestCase):
    def problems(self, **task):
        return " ".join(engine.check_plan(project(), plan(task={"files": ["src/a.py"], **task})))

    def test_a_good_plan(self):
        self.assertEqual(self.problems(), "")

    def test_what_is_refused(self):
        for changes, word in (({"files": ["src/keys/a"]}, "outside"), ({"files": ["/etc/passwd"]}, "outside"), ({"files": ["src/../x"]}, "outside"),
                              ({"gates": "rust"}, "gates"), ({"id": "1"}, "two digits"), ({"files": []}, "between 1"), ({"acceptance": []}, "acceptance")):
            with self.subTest(changes):
                self.assertIn(word, self.problems(**changes))

    def test_every_task_needs_a_hidden_test(self):
        self.assertIn("no hidden test", " ".join(engine.check_plan(project(), plan(hidden_tests=[]))))


class Spend(unittest.TestCase):
    def line(self, mid, out, session="s", read=0, write=0, model="claude-opus-5-6"):
        return json.dumps({"type": "assistant", "timestamp": "2026-12-20T10:00:00Z", "sessionId": session, "cwd": "/x/demo", "message": {
            "id": mid, "model": model, "usage": {"input_tokens": 0, "output_tokens": out, "cache_read_input_tokens": read,
                                                 "cache_creation_input_tokens": write, "cache_creation": {"ephemeral_1h_input_tokens": write}}}})

    def measure(self, *lines):
        with tempfile.TemporaryDirectory() as tmp:
            Path(tmp, "a.jsonl").write_text("\n".join(lines) + "\nnot json with \"usage\" and \"assistant\"\n")
            return spend.measure(spend.messages([Path(tmp)], datetime(2026, 12, 1, tzinfo=timezone.utc)))

    def test_a_repeated_message_counts_once_with_its_last_numbers(self):
        self.assertAlmostEqual(self.measure(self.line("a", 1), self.line("a", 1_000_000))["usd"], 20)

    def test_prices_and_rebuilds(self):
        m = self.measure(self.line("a", 0, write=1_000_000), self.line("b", 0, read=1_000_000), self.line("c", 0, write=100_000))
        self.assertAlmostEqual(m["parts"]["cache writes"], 8.8)
        self.assertAlmostEqual(m["parts"]["cache reads"], 0.2)
        self.assertEqual(m["rebuilt"][0], 1)
        self.assertEqual(m["start"], 1_000_000)

    def test_an_unknown_model_is_named_not_priced(self):
        m = self.measure(self.line("a", 5, model="other"))
        self.assertEqual((m["usd"], m["unpriced"]), (0, {"other": 5}))


class Files(unittest.TestCase):
    def test_toml_survives_the_trip(self):
        value = {"a": 'quote " \\ \n ñ', "b": [1, True, "x"], "c": {"d e": {"f": "g"}}}
        self.assertEqual(tomllib.loads("".join(f"{k} = {executor.toml(v)}\n" for k, v in value.items())), value)

    def test_the_flow_and_the_radar_are_readable(self):
        self.assertEqual([s["kind"] for s in load_flow("bug-to-pr")], ["explore", "plan", "gate", "execute", "review", "deliver", "gate"])
        for card in tomllib.loads((ROOT / "radar/radar.toml").read_text())["tool"]:
            self.assertIn(card["status"], ("adopt", "try", "watch", "drop"), card["name"])
            self.assertIsInstance(card["review"], date)
            self.assertTrue(card["source"].startswith("https://") and card["why"] and card["measured"])

    @unittest.skipUnless((RUNNER / "run_task.py").is_file(), "needs local-agent-factory")
    def test_the_example_preferences_work(self):
        with tempfile.TemporaryDirectory() as tmp, mock.patch.dict(os.environ, WF_HOME=f"{tmp}/home"), \
                contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(cli.main(["init"]), 0)
            prefs = Path(tmp, "home/preferences.toml")
            prefs.write_text(prefs.read_text().replace("~/local-agent-factory/pipelines/repo-tasks", str(RUNNER)))
            self.assertEqual(cli.main(["check"]), 0)
            self.assertIn("local x3 -> sonnet x1", out.getvalue())
