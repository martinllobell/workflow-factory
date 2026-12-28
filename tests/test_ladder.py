import subprocess

from tests.base import BROKEN, BUGGY, FIXED, REVIEW, FactoryCase, plan
from wf.executor import RunnerStopped

WORSE = BROKEN
CLOSE = "def total(prices, discount=0):\n    return abs(sum(prices) - discount)\n"


class Ladder(FactoryCase):
    def test_a_task_that_fails_moves_to_the_next_model(self):
        self.answers({"say": "x"}, {"say": plan()}, {"write": {"shop/cart.py": FIXED}, "usd": 0.2}, {"say": REVIEW})
        self.code(CLOSE, CLOSE + "\n")
        run = self.to_execute()
        self.go(run)
        rows = self.rows(stage="execute")
        self.assertEqual([(r["model"], r["ok"]) for r in rows], [("first", False), ("first", False), ("sonnet", True)])
        self.assertEqual((rows[0]["usd"], rows[2]["usd"]), (0, 0.2))
        count = subprocess.run(["git", "rev-list", "--count", "HEAD"], cwd=run.repo, text=True, capture_output=True).stdout.strip()
        self.assertEqual(count, "2")
        argv = self.calls()[2]["argv"]
        self.assertEqual(argv[argv.index("--tools") + 1], "Read,Edit,Write,Grep,Glob")

    def test_the_next_step_starts_from_the_best_attempt(self):
        self.answers({"say": "x"}, {"say": plan()}, {"write": {}})
        self.code(CLOSE, WORSE)
        run = self.to_execute()
        self.go(run)
        patch = (run.dir / "failed" / "01.patch").read_text()
        self.assertIn("abs(", patch)
        self.assertEqual((run.repo / "shop/cart.py").read_text(), BUGGY)

    def test_the_coder_never_sees_the_hidden_tests(self):
        self.answers({"say": "x"}, {"say": plan()}, {"write": {"shop/cart.py": FIXED}}, {"say": REVIEW})
        self.code(CLOSE, CLOSE + "\n")
        self.go(self.to_execute())
        seen = (self.top / "hints.txt").read_text()
        self.assertIn("FAIL hidden-tests", seen)
        for secret in ("test_never_negative", "total([4], 9)"):
            self.assertNotIn(secret, seen)
            self.assertNotIn(secret, " ".join(self.calls()[2]["argv"]))

    def test_an_attempt_that_writes_nothing_fails(self):
        self.answers({"say": "x"}, {"say": plan()}, {"write": {}})
        self.code(None, None)
        run = self.to_execute()
        self.assertIn("failed at every step", self.go(run))
        self.assertTrue(all("no-changes" in r["failed_gates"] for r in self.rows(stage="execute")))
        self.assertEqual(run.state["status"], "task failed")

    def test_a_finished_task_is_not_done_again(self):
        second = {**plan()["tasks"][0], "id": "02", "title": "Second"}
        two = plan()
        two["tasks"].append(second)
        two["hidden_tests"].append({**two["hidden_tests"][0], "task": "02", "path": "test_other.py"})
        self.answers({"say": "x"}, {"say": two})
        self.code(FIXED)
        run = self.to_execute()
        with self.assertRaises(Exception):
            run.advance(self.said.append)
        self.assertEqual(run.state["done"]["tasks"], ["01"])
        self.assertEqual((run.repo / "shop/cart.py").read_text(), FIXED)
        self.code(FIXED + "\n")
        self.answers({"say": REVIEW})
        self.go(run)
        self.assertEqual(run.state["status"], "waiting for accept")
        self.assertEqual(len(self.rows(stage="execute", task="01")), 1)

    def test_a_refused_edit_is_not_the_models_failure(self):
        self.answers({"say": "x"}, {"say": plan()}, {"refused": "shop/cart.py"})
        self.code(None, None)
        run = self.to_execute()
        with self.assertRaisesRegex(RunnerStopped, "wasn't allowed to edit shop/cart.py"):
            run.advance(self.said.append)
