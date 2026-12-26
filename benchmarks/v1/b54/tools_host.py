"""Trusted publication boundary for B54. Only drafts enter the Python sandbox."""

from pathlib import Path
import tempfile
import shutil
import subprocess
import sqlite3
import os
import time
import stat
import json
from contextlib import closing
from concurrent.futures import ThreadPoolExecutor, TimeoutError as FutureTimeout
from fixtures import EXE, COLUMNS, FILES, packed
from control import get, publish
from oracle import logical, read_csv, read_sql
from isolation import run as isolated_run


class InvalidTool(Exception):
    pass


def regular(path):
    if (
        not path.is_file()
        or path.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or path.stat().st_nlink != 1
    ):
        raise InvalidTool("expected a regular private file")
    if path.stat().st_size > 64 * 1024 * 1024:
        raise InvalidTool("file too large")
    return path


def delta(before, after):
    if len(before) != len(after) or any(x[0] != y[0] for x, y in zip(before, after)):
        raise InvalidTool("row count/order/key changed")
    return [
        [r[0], COLUMNS[i], a, b]
        for r, s in zip(before, after)
        if r != s
        for i, (a, b) in enumerate(zip(r, s))
        if a != b
    ]


BOOT = """
import contextlib,traceback,sys
with open('stdout.txt','w',encoding='utf8',newline='') as out,contextlib.redirect_stdout(out),contextlib.redirect_stderr(out):
    try:exec(compile(SOURCE,'participant.py','exec'),{'__name__':'__main__'})
    except BaseException:
        traceback.print_exc()
        sys.exit(2)
"""


class Workspace:
    def __init__(self, home, trial, rt, temp):
        self.home = home
        self.g = trial["group"]
        self.rev = 3 if trial["template"] == "Y6" else 1
        self.rows = get(home, self.g)
        self.initial = logical(self.rows)
        self.sha = self.initial
        self.rt = rt
        self.job = temp / "job"
        self.inputs = temp / "job-inputs"
        self.inputs.mkdir()
        self.job.mkdir()
        self.proc = None
        self.deadline = float("inf")
        self.draftrev = self.rev
        self.reopened = False
        self.changes = []
        self.drop_ack = False
        self.recovered = None
        for f in home.iterdir():
            if f.name != FILES[self.g]:
                shutil.copyfile(f, self.inputs / f.name)
        self.refresh()

    def close(self):
        if self.proc:
            try:
                self.proc.stdin.close()
            except BrokenPipeError:
                pass
            try:
                self.proc.wait(timeout=2)
            except subprocess.TimeoutExpired:
                self.proc.kill()
                self.proc.wait()
            self.proc.stdout.close()
            self.proc = None

    def refresh(self):
        self.close()
        if self.g != "G6":
            name = FILES[self.g]
            # Reset untrusted draft files including any SQLite journals.
            for suffix in ("", "-wal", "-shm", "-journal"):
                p = self.job / (name + suffix)
                if p.exists():
                    regular(p).unlink()
            with (
                (self.home / name).open("rb") as src,
                (self.job / name).open("xb") as dst,
            ):
                shutil.copyfileobj(src, dst)
        self.draftrev = self.rev
        self.reopened = True
        return {"revision": self.rev}

    def python(self, code):
        if not isinstance(code, str) or len(code) > 65536:
            raise InvalidTool("bad Python input")
        script = self.inputs / "runner.py"
        script.write_text("SOURCE=" + repr(code) + "\n" + BOOT, encoding="utf8")
        stdout = self.job / "stdout.txt"
        if stdout.exists():
            regular(stdout).unlink()

        def watchdog():
            if time.monotonic() > self.deadline:
                raise TimeoutError("deadline")

        try:
            isolated_run(self.rt, self.job, script, watchdog)
        except RuntimeError as e:
            if str(e) != "probe exit 0x2":
                raise
            raise InvalidTool(regular(stdout).read_text(encoding="utf8"))
        return regular(stdout).read_text(encoding="utf8")

    def native(self, q):
        if (
            self.g != "G6"
            or not isinstance(q, dict)
            or q.get("book", "orders") != "orders"
        ):
            raise InvalidTool("invalid group/book")
        if q.get("op") not in [
            "read",
            "find",
            "describe",
            "explain",
            "history",
            "head",
            "preview",
            "commit",
            "cancel",
            "receipt",
            "revert",
        ]:
            raise InvalidTool("unsupported operation")
        if not self.proc:
            self.proc = subprocess.Popen(
                [EXE, "session"],
                env={**os.environ, "ASHEET_HOME": str(self.home)},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
            )
        self.proc.stdin.write(packed(dict(q, book="orders")).encode() + b"\n")
        self.proc.stdin.flush()
        with ThreadPoolExecutor(max_workers=1) as pool:
            try:
                raw = pool.submit(self.proc.stdout.readline).result(
                    timeout=max(0.01, min(60, self.deadline - time.monotonic()))
                )
            except FutureTimeout:
                self.proc.kill()
                raise TimeoutError("ASheet timeout")
        v = json.loads(raw)
        if not v["ok"]:
            raise InvalidTool(packed(v["error"]))
        return v["result"]

    def record(self, actor):
        after = get(self.home, self.g)
        changes = delta(self.rows, after)
        self.rev += 1
        self.rows = after
        self.sha = logical(after)
        self.changes.append([actor, changes])
        self.reopened = False

    def external(self):
        publish(
            self.home, self.g, [["00823147", "quantity", 20, 21]], self.rev, "external"
        )
        self.record("external")

    def commit_draft(self, rev):
        if self.g == "G6":
            raise InvalidTool("use asheet commit")
        if rev != self.rev or self.draftrev != self.rev:
            raise InvalidTool("VERSION_CONFLICT")
        dst = self.home / FILES[self.g]
        src = regular(self.job / dst.name)
        # Copy inert bytes to a private candidate before inspecting its schema.
        with tempfile.TemporaryDirectory(dir=self.home) as d:
            candidate = Path(d) / dst.name
            shutil.copyfile(src, candidate)
            try:
                if self.g == "G1":
                    rows = list(read_csv(candidate))
                else:
                    if any(
                        (self.job / (dst.name + s)).exists()
                        for s in ("-wal", "-journal")
                    ):
                        raise InvalidTool(
                            "close the SQLite connection and checkpoint first"
                        )
                    rows = list(read_sql(candidate))
            except (AssertionError, ValueError, sqlite3.Error, IndexError) as e:
                raise InvalidTool("invalid draft schema or values") from e
            if not delta(self.rows, rows):
                raise InvalidTool("no changes")
            if self.g == "G1":
                os.replace(candidate, dst)
            else:
                with (
                    closing(sqlite3.connect(candidate)) as a,
                    closing(sqlite3.connect(dst)) as b,
                ):
                    a.backup(b)
        self.record("publish")
        self.draftrev = self.rev
        return dict(revision=self.rev)

    def tool(self, a):
        kind = a.get("tool")
        if kind == "python":
            return self.python(a.get("code"))
        if kind == "refresh":
            return self.refresh()
        if kind == "publish":
            return self.commit_draft(a.get("revision"))
        if kind == "asheet":
            q = a.get("request")
            self.recovered = None
            try:
                result = self.native(q)
                if self.drop_ack and q["op"] == "commit":
                    self.drop_ack = False
                    raise BrokenPipeError("simulated lost acknowledgement")
            except (BrokenPipeError, TimeoutError, json.JSONDecodeError):
                self.close()
                if not isinstance(q, dict) or q.get("op") != "commit":
                    raise
                # Never retry a write with an uncertain outcome.
                try:
                    result = self.native({"op": "receipt", "requestId": q["requestId"]})
                except (InvalidTool, KeyError) as e:
                    raise RuntimeError("uncertain commit, no matching receipt") from e
                if not result.get("committed") or any(
                    result.get(k) != q.get(k)
                    for k in ("requestId", "previewId", "baseRevision")
                ):
                    raise RuntimeError("mismatched receipt")
                self.recovered = {
                    "lookup": "receipt",
                    "requestId": q["requestId"],
                    "revision": result["revision"],
                }
            if q["op"] == "commit":
                # Receipt retries do not produce new writes.
                head = self.native({"op": "head"})["revision"]
                if head != self.rev:
                    if head != self.rev + 1:
                        raise RuntimeError("unobserved revision")
                    self.record("publish")
            return result
        if kind == "export" and self.g == "G6":
            with tempfile.TemporaryDirectory() as d:
                f = Path(d) / "export.csv"
                from fixtures import native

                native(self.home, "export", "orders", f, "--csv", "--results")
                dst = self.job / f.name
                if dst.exists():
                    regular(dst).unlink()
                with dst.open("xb") as out:
                    out.write(f.read_bytes())
            return {"path": "export.csv", "revision": self.rev}
        raise InvalidTool("unknown tool")
