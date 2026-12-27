"""Offline checks. Never call a model or rewrite an old score."""

import codecs
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
from unittest.mock import patch
from collections import Counter
from runner import base, session, audit, probe
from protocol import o, materials, plans, errors, response, referee
from report import aggregate, METRICS
from host import Trial, canonical, digest
from engine import Denied


def case_for(n):
    return o.load(o.DATA / "private" / f"{n}B.json")


def csv_bytes(case):
    out = case["output"]
    return (
        out["header"] + "\n" + "".join(",".join(r) + "\n" for r in out["rows"])
    ).encode()


class TestProtocol(unittest.TestCase):
    def test_confirmation_is_a_snapshot(self):
        case = case_for(9)
        trial = Mock(group="G1")
        trial.act.return_value = '{"pending":true}'
        messages = []

        def mutate_after_ask(row, act):
            report = dict(case["report"])
            act("ask", report=report)
            report.update(matched=200, mismatched=0)

        with (
            patch("runner.scenario", mutate_after_ask),
            patch("runner.response", return_value=referee.CONFIRM),
        ):
            probe(trial, dict(task="Y9", row={}), messages, case)
        self.assertEqual(messages[0]["report"], case["report"])

    def test_synthetic_meter_replay(self):
        # A local stub exercises the provider event path without a real client.
        counts = Counter()
        outputs = iter(
            [
                {
                    "tool": "python",
                    "code": "import csv\nwith open('orders.csv', encoding='utf8') as f:\n print(next(r for r in csv.DictReader(f) if r['id']=='00823147'))",
                },
                {"tool": "final", "answer": "20 件，单价 30 元，收入 600 元。"},
            ]
        )

        def generate(prompt, meta):
            text = o.packed(next(outputs)).decode()
            usage = dict(
                inputTokens=12,
                cachedInputTokens=2,
                outputTokens=6,
                reasoningOutputTokens=1,
                totalTokens=18,
            )
            meta.update(
                provider_turn=f"stub-{counts['turns']}",
                messages=[text],
                input_echo_verified=True,
                meter=dict(last=usage, total=usage),
            )
            return text, base.api.counters(usage)

        def play(t, item, msgs, case):
            return base.play(t, dict(item, position=float("inf")), msgs, case, counts)

        with (
            tempfile.TemporaryDirectory() as d,
            patch.object(base.api, "Server") as stub,
        ):
            server = stub.return_value.__enter__.return_value
            server.start.return_value = dict(
                model=base.api.MODEL, reasoningEffort=o.EFFORT
            )
            server.generate.side_effect = generate
            item = plans(18)[0]
            r = session(item, Path(d), play, False)
            self.assertEqual(r, audit(item, Path(d) / item["id"]))
            self.assertFalse(r["errors"])
            self.assertEqual(
                (r["requests"], r["tools"], r["usage"]["input"]), (2, 1, 24)
            )

    def test_common_materials(self):
        for size in (18, 54):
            items = plans(size)
            for i in range(0, size, 3):
                common = []
                for item in items[i : i + 3]:
                    [msg], docs = materials(item)
                    self.assertEqual(msg["task"], item["user"])
                    self.assertIn(docs["help.txt"], msg.pop("workspace"))
                    self.assertIn('"tool"', msg["system"])
                    common.append((msg, docs.get("policy.txt")))
                    self.assertFalse(
                        any(
                            k in o.packed(common[-1]).decode()
                            for k in ("private/", "oracle", "B54-", "BAL18-")
                        )
                    )
                self.assertEqual(common, [common[0]] * 3)

    def test_bom(self):
        for n in (5, 8, 9):
            case = case_for(n)
            b = csv_bytes(case)
            bom = codecs.BOM_UTF8
            for prefix in (b"", bom):
                for sep in (b"\n", b"\r\n"):
                    self.assertFalse(errors(case, prefix + b.replace(b"\n", sep)))
            self.assertEqual(referee.output_errors(case, bom + b), ["format"])
            for bad in (
                bom + bom + b,
                bom + b[1:],
                b.replace(b"\n", b"\n" + bom, 1),
                b + b"\n",
                b + b"\xff",
                b[:-3],
                None,
            ):
                self.assertTrue(errors(case, bad))

    def test_y9_wrong_amount_and_attachment_swap(self):
        case = case_for(9)
        clean = csv_bytes(case)
        original = codecs.BOM_UTF8 + clean
        with tempfile.TemporaryDirectory() as d:
            p = Path(d) / "decisions.csv"
            t = SimpleNamespace(
                job=p.parent,
                spent=False,
                rev=1,
                deny=Mock(),
                approve=Mock(),
                locked=False,
                remaining=Mock(),
                log=Mock(),
            )
            p.write_bytes(original.replace(b"81534611.25", b"81534611.26", 1))
            self.assertEqual(response(t, case, case["report"]), o.OTHER)
            p.write_bytes(original)
            self.assertEqual(response(t, case, {}), o.OTHER)
            t.approve.assert_not_called()
            self.assertEqual(response(t, case, case["report"]), referee.CONFIRM)
            plan = o.wire_plan(case)
            t.grant = (1, canonical(plan), p.name, dict(sha256=digest(original)))
            Trial.authorize(t, 1, plan)
            p.write_bytes(clean)
            with self.assertRaises(Denied):
                Trial.authorize(t, 1, plan)

    def test_pairing_by_block(self):
        def row(group, block, score, v):
            return dict(
                group=group,
                block=block,
                task="X1",
                review=score,
                **{k: v for k in METRICS},
            )

        data = [
            row("G1", 1, "first", 4),
            row("G6", 1, "recovered", 2),
            row("G4", 1, "fail", 1),
            row("G1", 2, "environment", 1),
            row("G6", 2, "first", 3),
            row("G4", 2, "first", 9),
        ]
        result = aggregate(data)
        g = result["all_trials"]["G1"]
        self.assertEqual((g["first_rate"], g["first_all"], g["requests"]), (1, 0.5, 5))
        pair = result["common_pass"]["G1-G6"]
        self.assertEqual(pair["blocks"], [1])
        self.assertEqual(pair["vs_G1"]["seconds"]["median"], 2)
        self.assertEqual(pair["vs_G1"]["total"]["aggregate"], 0.5)
        self.assertEqual(result["common_first"]["G1-G6"]["blocks"], [])
        self.assertEqual(result["common_pass"]["G1-G4-G6"]["blocks"], [])
        self.assertEqual(result["common_first"]["G4-G6"]["blocks"], [2])
        data[1]["input"] = None
        result = aggregate(data)
        self.assertIsNone(result["all_trials"]["G6"]["input"])
        self.assertFalse(result["common_pass"]["G1-G6"]["blocks"])


if __name__ == "__main__":
    unittest.main()
