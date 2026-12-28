import subprocess

from tests.base import BUGGY, FIXED, HIDDEN, REVIEW, FactoryCase, plan
from wf import engine, ledger
from wf.settings import SetupError


class Flow(FactoryCase):
    def test_from_request_to_accepted(self):
        self.answers({"say": "In shop/cart.py"}, {"say": plan()}, {"say": REVIEW})
        self.code(FIXED)
        run = self.start()
        self.assertIn("wf approve", self.go(run))
        self.assertEqual(run.state["status"], "waiting for approve-plan")
        self.assertIn("AssertionError", run.read("plan.md"))
        run.approve()
        self.go(run)
        self.assertEqual(run.state["status"], "waiting for accept")
        run.approve()
        self.assertEqual(run.state["status"], "accepted")
        log = subprocess.run(["git", "log", "--format=%an|%s|%b"], cwd=run.repo, text=True, capture_output=True).stdout.splitlines()
        self.assertEqual(log[0], "Owner|Never charge a negative total|")
        self.assertEqual((self.source / "shop/cart.py").read_text(), BUGGY)
        self.assertFalse((run.repo / "tests/_hidden").exists())
        models = [c["argv"][c["argv"].index("--model") + 1] for c in self.calls()]
        self.assertEqual(models, ["haiku", "opus", "opus"])
        self.assertIn("Answer in plain words.", self.calls()[1]["prompt"])
        self.assertIn("usd per accepted", ledger.report(self.rows()))
        with self.assertRaises(engine.Stop):
            run.advance()

    def test_reading_stages_get_no_tool_that_writes(self):
        self.answers({"say": "x"}, {"say": plan()}, {"say": REVIEW})
        self.code(FIXED)
        self.go(self.to_execute())
        for c in self.calls():
            self.assertEqual(c["argv"][c["argv"].index("--tools") + 1], "Read,Grep,Glob")
            self.assertIn("--safe-mode", c["argv"])

    def test_hidden_tests_that_already_pass_are_refused(self):
        useless = plan(hidden_tests=[{"task": "01", "path": "test_hidden.py", "content": HIDDEN.replace("[4], 9), 0", "[4], 1), 3")}])
        self.answers({"say": "x"}, {"say": useless}, {"say": plan()})
        run = self.start()
        self.go(run)
        self.assertIn("prove nothing", self.calls()[2]["prompt"])
        self.assertEqual(run.state["status"], "waiting for approve-plan")

    def test_a_hidden_test_that_cannot_run_is_refused(self):
        typo = plan(hidden_tests=[{"task": "01", "path": "test_hidden.py", "content": HIDDEN.replace("import total", "import totl")}])
        self.answers({"say": "x"}, {"say": typo}, {"say": plan()})
        self.go(self.start())
        self.assertIn("not because of the bug", self.calls()[2]["prompt"])

    def test_two_bad_plans_stop_the_run(self):
        bad = plan(task={"files": ["../../etc/passwd"]})
        self.answers({"say": "x"}, {"say": bad}, {"say": bad})
        with self.assertRaisesRegex(SetupError, "outside the files"):
            self.start().advance(lambda _: None)

    def test_the_planner_can_say_no(self):
        self.answers({"say": "x"}, {"say": plan(fit="direct", tasks=[], hidden_tests=[], summary="Too tangled.")})
        run = self.start()
        self.assertIn("Too tangled.", self.go(run))
        with self.assertRaises(SetupError):
            run.approve()
        run.finish(False, "direct")

    def test_a_blocking_finding_goes_back_to_the_planner(self):
        no = {"verdict": "FIX", "not_checked": "", "findings": [{"where": "shop/cart.py:2", "problem": "None breaks it", "proof": "read", "blocks": True}]}
        self.answers({"say": "x"}, {"say": plan()}, {"say": no}, {"say": plan()}, {"say": REVIEW})
        self.code(FIXED, FIXED)
        run = self.to_execute()
        self.assertIn("wf replan", self.go(run))
        run.replan()
        self.go(run)
        self.assertIn("None breaks it", self.calls()[3]["prompt"])
        run.approve()
        self.go(run)
        self.assertEqual(run.state["status"], "waiting for accept")

    def test_the_budget_stops_the_run(self):
        self.answers({"say": "x", "usd": 1.5})
        with self.assertRaisesRegex(Exception, "budget"):
            self.start().advance(lambda _: None)

    def test_solo_is_judged_by_the_same_checks(self):
        self.answers({"say": "x"}, {"say": plan()}, {"say": "done"})
        run = self.start()
        self.go(run)
        self.assertFalse(run.solo(self.said.append))
        self.assertEqual(self.rows(kind="outcome", way="solo")[0]["failed_gates"], ["hidden 01"])

    def test_solo_that_passes_waits_for_a_person(self):
        self.answers({"say": "x"}, {"say": plan()}, {"write": {"shop/cart.py": FIXED}})
        run = self.start()
        self.go(run)
        self.assertTrue(run.solo(self.said.append))
        self.assertIsNone(self.rows(kind="outcome", way="solo")[0]["accepted"])
        run.judge_solo(True)
        self.assertIn("solo", ledger.report(self.rows()))

    def test_a_check_that_already_fails_stops_before_calling_a_model(self):
        (self.source / "tests/test_cart.py").write_text("import nothing_like_this\n")
        subprocess.run(["git", "commit", "-qam", "break"], cwd=self.source, check=True)
        self.answers()
        with self.assertRaisesRegex(SetupError, "python/unit already fails on a clean main"):
            self.start().advance(lambda _: None)
        self.assertFalse((self.top / "calls.jsonl").exists())
