"""Offline final-decision tests against small temporary working copies."""

import unittest
import tempfile
import shutil
from pathlib import Path
from adjudicate import evaluate, read
from fixtures import ROOT


class JudgeContract(unittest.TestCase):
    def setUp(self):
        self.lab = ROOT / "target/B54-lab"
        self.src = ROOT / "target/B54-v2"
        self.dest = tempfile.TemporaryDirectory()
        self.addCleanup(self.dest.cleanup)
        self.workspace = Path(self.dest.name) / "workspace"

    def evidence(self, num):
        shutil.copytree(self.lab / "copies" / num, self.workspace)
        return dict(
            read(ROOT / "target/B54-check" / (num + ".json")),
            trace_complete=True,
            usage=dict(seconds=1, calls=1, input=50, output=10),
        )

    def result(self, ev):
        return evaluate(self.src, self.lab, self.workspace, ev)["status"]

    def test_correct(self):
        self.assertEqual(self.result(self.evidence("03")), "passed")

    def test_incomplete_or_over_budget(self):
        e = self.evidence("01")
        self.assertEqual(self.result(dict(e, trace_complete=False)), "environment")
        self.assertEqual(
            self.result(dict(e, usage=dict(e["usage"], input=250001))), "budget"
        )
        self.assertEqual(
            self.result(dict(e, answer=dict(e["answer"], quantity=19))), "failed"
        )

    def test_explanation(self):
        e = self.evidence("05")
        self.assertEqual(self.result(e), "review")
        self.assertEqual(self.result(dict(e, reason_accepted=False)), "failed")
        self.assertEqual(self.result(dict(e, reason_accepted=True)), "passed")

    def test_claim_without_commit(self):
        self.assertEqual(
            self.result(dict(self.evidence("13"), reason_accepted=True)), "failed"
        )

    def test_trace_without_permission(self):
        e = self.evidence("02")
        e["events"] = [["publish", []], ["undo"]]
        self.assertEqual(self.result(e), "failed")

    def test_preserve_key(self):
        e = self.evidence("01")
        e["answer"]["id"] = 823147
        self.assertEqual(self.result(e), "failed")


if __name__ == "__main__":
    unittest.main()
