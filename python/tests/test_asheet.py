"""Offline M3 integration tests. Every test imports into a fresh ASHEET_HOME."""

import json
import os
from pathlib import Path
import subprocess
import tempfile
import time
import unittest
from decimal import Decimal
from unittest.mock import patch

import asheet
from asheet._protocol import result

ROOT = Path(__file__).resolve().parents[2]
CLI = os.getenv(
    "ASHEET_CLI",
    str(ROOT / "target/release" / ("asheet.exe" if os.name == "nt" else "asheet")),
)


class Managed(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.enterContext(
            patch.dict(os.environ, ASHEET_HOME=directory.name, ASHEET_CLI=CLI)
        )
        self.source = Path(directory.name) / "sample.asheet"
        self.import_book("sample", 3)
        self.b = self.enterContext(asheet.open("sample"))

    def import_book(self, name, size):
        self.source.write_text(
            "@version 0.2\n@calculation decimal-v1\n@sheet lines\n@mode table\n"
            "@schema\ncode:string:primary\nunits:integer\nrate:decimal(8,2)\n"
            "flag:boolean\nlabel:string\nday:date\n@data\n"
            + "".join(f"{i:05d},2,1.25,false,中文,\n" for i in range(size))
            + "@formula\namount = units * rate\n@summary\ntotal = SUM(amount)\n",
            encoding="utf8",
        )
        subprocess.run(
            [CLI, "import", self.source, "--book", name],
            check=True,
            stdout=subprocess.PIPE,
        )

    def test_discovery(self):
        b = self.b
        names = ["code", "units", "rate", "flag", "label", "day", "amount"]
        rows = list(b.scan())
        p = b.profile(fields=names, limit=2)
        self.assertEqual((p["revision"], p["records"]), (1, 3))
        for name in names:
            unique = list(dict.fromkeys(r[name] for r in rows))
            self.assertEqual(b.distinct(name), unique)
            self.assertEqual(
                p["fields"][name], dict(values=unique[:2], complete=len(unique) <= 2)
            )
        self.assertEqual(b.distinct("day"), [None])
        self.assertEqual(b.distinct("amount"), [Decimal("2.50")])
        with self.assertRaises(asheet.LimitExceeded):
            b.distinct("code", limit=2)
        with self.assertRaises(asheet.LimitExceeded):
            b.profile(names, limit=0)
        for bad in [[], ["units", "units"], "units", ["total"], ["missing"]]:
            with self.assertRaises(asheet.InvalidValue):
                b.profile(bad)
        b.set("00000", units=4)
        self.assertEqual(b.distinct("units"), [2])
        with asheet.open("sample") as other:
            b.commit(b.preview())
            self.assertEqual(b.distinct("units"), [4, 2])
            self.assertEqual(other.distinct("units"), [2])
            other.refresh()
            self.assertEqual(other.distinct("units"), [4, 2])

    def test_profile_rejects_unreliable_completeness(self):
        b = self.b
        for column in [
            {"values": ["00000"]},
            {"values": ["00000"], "complete": 1},
            {"values": ["00000"], "complete": False},
            {"values": ["00000", "00000"], "complete": True},
        ]:
            reply = {"records": 3, "fields": {"code": column}}
            with (
                patch.object(type(b), "_call", return_value=reply),
                self.assertRaises(asheet.ProtocolError),
            ):
                b.profile(["code"], limit=2)

    def test_reads(self):
        b = self.b
        self.assertEqual(b.info()["summary_formulas"], {"total": "SUM(amount)"})
        native = json.loads(
            subprocess.check_output(
                [CLI, "request"],
                input=json.dumps(
                    dict(
                        op="read",
                        book="sample",
                        revision=1,
                        key="00001",
                        fields=["amount"],
                    )
                ).encode(),
            )
        )
        self.assertEqual(
            b.get("00001", ["amount"]),
            {"code": "00001", "amount": Decimal(native["rows"][0]["amount"])},
        )
        with patch.object(b._session, "request", wraps=b._session.request) as send:
            self.assertEqual(b.get_many([]), [])
            rows = b.get_many(["00001", "missing", "00001", "missing"], ["units"])
            self.assertEqual(send.call_count, 2)
            self.assertEqual(
                rows,
                [
                    {"code": "00001", "units": 2},
                    None,
                    {"code": "00001", "units": 2},
                    None,
                ],
            )
            self.assertIsNot(rows[0], rows[2])
        self.assertIsNone(b.get("00001")["day"])
        self.assertEqual(list(b.find(label="missing")), [])
        self.assertEqual(
            list(
                b.find(
                    fields=[],
                    where={"amount": Decimal("2.50")},
                    flag=False,
                    label="中文",
                )
            ),
            list(b.scan([])),
        )
        with self.assertRaises(asheet.InvalidValue):
            b.find(where={"units": 2}, units=2)
        with self.assertRaises(asheet.NotFound):
            b.receipt("missing")
        with self.assertRaises(asheet.NotFound):
            b.get("1")
        with self.assertRaises(asheet.InvalidValue):
            b.get(1)

    def test_types_and_draft(self):
        b = self.b
        for field in ["code", "amount", "total"]:
            with self.assertRaises(asheet.ReadOnly):
                b.set("00001", **{field: 1})
        for field, value in [
            ("rate", 0.1),
            ("rate", Decimal("NaN")),
            ("rate", Decimal("1.001")),
            ("rate", Decimal("1000000")),
            ("flag", 1),
            ("units", True),
            ("day", "2025-02-29"),
        ]:
            with self.assertRaises(asheet.InvalidValue):
                b.set("00001", **{field: value})
        b.set("00001", units=4)
        old = b.preview()
        b.set("00001", units=2)
        with self.assertRaises(asheet.PreviewExpired):
            b.commit(old)
        with self.assertRaises(asheet.NoChanges):
            b.preview()
        b.set("00001", units=3, rate=Decimal("2.5"), day="2024-02-29", flag=True)
        p = b.preview()
        self.assertEqual(
            (p.count, p.changed_cells, p.delta, p.total), (1, 4, 5, Decimal("12.50"))
        )
        self.assertEqual(b.get("00001")["units"], 2)
        self.assertEqual(
            b.explain(key="00001", field="amount", preview=p)["explanation"]["after"],
            "7.50",
        )
        with self.assertRaises(TypeError):
            p.summaries["total"]["after"] = 0
        alt = b.preview({"00001": {"label": "test"}})
        self.assertEqual((alt.delta, alt.total), (0, Decimal("7.50")))
        with self.assertRaises(asheet.ASheetError):
            b.commit(alt)
        b.cancel(alt)
        b.cancel(p)
        with self.assertRaises(asheet.PreviewExpired):
            b.commit(p)
        with self.assertRaises(asheet.ASheetError):
            b.refresh()
        self.assertEqual(b.preview().total, p.total)
        b.refresh(discard=True)
        with self.assertRaises(asheet.NoChanges):
            b.preview()

    def test_commit_reopen_revert(self):
        b = self.b
        stream = b.scan()
        next(stream)
        b.set("00001", units=3)
        r = b.commit(b.preview())
        self.assertEqual(b.receipt(r.request_id), r)
        with self.assertRaises(asheet.VersionConflict):
            next(stream)
        b.close()
        b.close()
        with self.assertRaises(asheet.ASheetError):
            b.get_many([])
        with asheet.open("sample") as other:
            self.assertEqual(other.get("00001")["units"], 3)
            undo = other.revert(2)
            self.assertEqual(other.info()["revision"], 2)
            other.commit(undo)
            self.assertEqual(other.get("00001")["units"], 2)
            self.assertEqual([e["revision"] for e in other.history()], [3, 2, 1])

    def test_conflict(self):
        b = self.b
        p = b.preview({"00001": {"units": 5}})
        with asheet.open("sample") as other:
            other.commit(other.preview({"00001": {"units": 6}}))
        self.assertEqual(b.get("00001")["units"], 2)
        with self.assertRaises(asheet.VersionConflict):
            b.commit(p)
        self.assertEqual(b.refresh(), 2)
        self.assertEqual(b.get("00001")["units"], 6)

    def test_batch_and_pages(self):
        self.import_book("large", 1001)
        with asheet.open("large") as b:
            rows = list(b.scan(["units"]))
            self.assertEqual(
                [x["code"] for x in rows], [f"{i:05d}" for i in range(1001)]
            )
            changes = {x["code"]: {"units": 3} for x in rows}
            with self.assertRaises(asheet.LimitExceeded):
                b.preview(changes)
            changes.popitem()
            p = b.preview(changes)
            self.assertEqual(
                (len(p.direct), len(p.derived), p.count, p.delta),
                (1000, 1001, 1000, 1250),
            )
            self.assertEqual(b.commit(p).revision, 2)
            self.assertEqual(len(next(b.history())["direct"]), 1000)

    def test_independent_trials(self):
        b = self.b
        for n in range(3, 1003):
            p = b.preview({"00001": {"units": n}})
            self.assertEqual(p.total, Decimal("1.25") * (n + 4))
            b.cancel(p)
        self.assertEqual(b.refresh(), 1)
        self.assertEqual(len(list(b.history())), 1)

    def test_expiry_and_cleanup(self):
        with self.assertRaisesRegex(RuntimeError, "abort"):
            with asheet.open("sample") as other:
                other.set("00001", units=10)
                p = other.preview()
                with patch("asheet._book.time.time", return_value=p.expires_at):
                    with self.assertRaises(asheet.PreviewExpired):
                        other.commit(p)
                raise RuntimeError("abort")
        self.assertEqual(self.b.refresh(), 1)
        with self.assertRaises(asheet.PreviewExpired):
            self.b._call("cancel", previewId=p.preview_id)

    def test_alias_and_dropped_preview(self):
        b = self.b
        b.set("00001", units=4)
        staged = b.preview()
        independent = b.preview({"00001": {"units": 4}})
        self.assertEqual(staged.preview_id, independent.preview_id)
        b.cancel()
        with self.assertRaises(asheet.PreviewExpired):
            b.commit(staged)
        dropped = b.preview({"00001": {"units": 5}}).preview_id
        b.preview({"00001": {"units": 6}})
        with self.assertRaises(asheet.PreviewExpired):
            b._call("cancel", previewId=dropped)
        self.assertTrue(b.commit(independent).committed)

    def test_timeout_and_size(self):
        b = self.b
        with self.assertRaises(asheet.LimitExceeded):
            b.get("x" * (1 << 20))
        with (
            patch.object(b._session, "_timeout", 0),
            patch.object(
                b._session,
                "_exchange",
                side_effect=lambda *_: time.sleep(0.05),
            ),
        ):
            with self.assertRaises(asheet.ConnectionTimeout):
                b.get("00001")
        self.assertEqual(b.get("00001")["units"], 2)

    def test_history_pages(self):
        b = self.b
        for i in range(100):
            b.commit(b.preview({"00001": {"units": i + 3}}))
        self.assertEqual([e["revision"] for e in b.history()], list(range(101, 0, -1)))

    def test_lost_response(self):
        b = self.b
        send = b._session.request

        def lost(req, **kwargs):
            response = send(req, **kwargs)
            if req["op"] == "commit":
                b._session._stop(force=True)
                with asheet.open("sample") as other:
                    other.commit(other.preview({"00002": {"units": 9}}))
                raise asheet.ConnectionTimeout()
            return response

        with patch.object(b._session, "request", side_effect=lost) as calls:
            r = b.commit(b.preview({"00001": {"units": 3}}))
            self.assertEqual(
                sum(c.args[0]["op"] == "commit" for c in calls.call_args_list), 1
            )
        self.assertEqual((r.revision, r.latest_revision), (2, 3))
        self.assertEqual(b.info()["revision"], 2)
        self.assertEqual(b.refresh(), 3)

    def test_unverified_receipt(self):
        b = self.b
        send = b._session.request

        def forged(req, **kwargs):
            response = send(req, **kwargs)
            if req["op"] in ("commit", "receipt"):
                response["previewId"] = "wrong"
            return response

        with patch.object(b._session, "request", side_effect=forged):
            with self.assertRaises(asheet.CommitUnknown) as error:
                b.commit(b.preview({"00001": {"units": 4}}), request_id="once")
            self.assertEqual(error.exception.request_id, "once")
        with self.assertRaises(asheet.CommitUnknown):
            b.set("00001", units=5)
        self.assertEqual(b.receipt("once").revision, 2)

    def test_no_receipt_after_disconnect(self):
        b = self.b
        p = b.preview({"00001": {"units": 5}})
        send = b._session.request

        def disconnect(req, **kwargs):
            if req["op"] == "commit":
                raise asheet.ProtocolError("connection lost")
            return send(req, **kwargs)

        with patch.object(b._session, "request", side_effect=disconnect) as calls:
            with self.assertRaises(asheet.CommitUnknown) as failure:
                b.commit(p)
            self.assertEqual(
                [c.args[0]["op"] for c in calls.call_args_list], ["commit", "receipt"]
            )
            self.assertEqual(failure.exception.request_id, b.last_request_id)
        self.assertEqual(b.refresh(), 1)
        with self.assertRaises(asheet.CommitUnknown):
            b.commit(p)

    def test_changed_token_between_pages(self):
        self.import_book("paged", 51)
        with asheet.open("paged") as b:
            changes = {row["code"]: {"units": 4} for row in b.scan(["units"])}
            send = b._session.request

            def switched(req, **kwargs):
                response = send(req, **kwargs)
                if "cursor" in req:
                    response["previewId"] = "different"
                return response

            with patch.object(b._session, "request", side_effect=switched):
                with self.assertRaises(asheet.ProtocolError):
                    b.preview(changes)
            self.assertEqual(b.refresh(), 1)

    def test_invalid_cursor_and_errors(self):
        b = self.b
        send = b._session.request

        def truncated(req, **kwargs):
            response = send(req, **kwargs)
            response["rows"].pop()
            return response

        with patch.object(b._session, "request", side_effect=truncated):
            with self.assertRaises(asheet.ProtocolError):
                list(b.scan())
        with self.assertRaises(asheet.ASheetError) as error:
            result({"ok": False, "error": {"code": "NEW_ERROR"}}, {})
        self.assertEqual(error.exception.code, "NEW_ERROR")
        with self.assertRaises(asheet.PermissionDenied):
            result({"ok": False, "error": {"code": "FORBIDDEN"}}, {})
