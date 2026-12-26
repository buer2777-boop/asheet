"""Offline transport and replay checks. Never resolve the live CLI."""

import hashlib
import unittest
from unittest.mock import patch
from fixtures import packed
from session_audit import shown
from trace import replay
from transport import Client, ClientError, parse_stream, strict_json


class TransportTests(unittest.TestCase):
    @patch("transport.shutil.which", side_effect=AssertionError("live lookup"))
    def test_no_fallback(self, lookup):
        with self.assertRaises(PermissionError):
            Client.live(consent="")
        with self.assertRaises(ClientError):
            Client([]).turn("", 1)
        client = Client([dict(raw="公开答复")])
        reply = client.turn(packed(dict(task="测试", tools="test", history=[])), 5)
        self.assertEqual(reply.text, "公开答复")
        self.assertEqual(reply.exit_code, 0)
        self.assertNotIn("discarded-internal", repr(reply))
        lookup.assert_not_called()

    def test_strict_json(self):
        for s in ['{"a":{"x":1,"x":2}}', "NaN", "Infinity"]:
            with self.assertRaises(ValueError):
                strict_json(s)

    def test_usage(self):
        for extra in [
            dict(input_tokens=True),
            dict(output_tokens=-1),
            dict(cached_input_tokens=21),
            dict(reasoning_output_tokens=4),
        ]:
            usage = {"input_tokens": 20, "output_tokens": 3, **extra}
            data = packed(dict(type="turn.completed", usage=usage))
            self.assertEqual(parse_stream(data, 0).error, "invalid_usage")
        self.assertEqual(parse_stream("", 0).error, "missing_usage")

    def test_multibyte(self):
        self.assertEqual(shown("订单", 4), "订\n[truncated]")
        self.assertEqual(shown("订单", 6), "订单")

    def test_substituted_action(self):
        sha = hashlib.sha256(packed(dict(history=[])).encode()).hexdigest()
        rows = [
            dict(kind="start", request={}, initial="a", revision=1, id="01"),
            dict(kind="prompt", turn=1, sha=sha),
            dict(kind="reply", turn=1, text='{"tool":"refresh"}', usage={}, error=None),
            dict(kind="call", rev=1, before="a", action=dict(tool="publish")),
            dict(kind="stop", seconds=1, final="a", revision=1, stop="environment"),
        ]
        with self.assertRaisesRegex(ValueError, "unexpected call"):
            replay(rows)


if __name__ == "__main__":
    unittest.main()
