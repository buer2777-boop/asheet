"""Trusted M3 broker. No caller-selected executable, actor, storage path or grant."""

from concurrent.futures import ThreadPoolExecutor
import os
import subprocess
import time

from sandbox import ROOT
from evidence import packed
from transport import strict_json

EXE = ROOT / "target/release/asheet.exe"
MAX = 1 << 20
OPS = {
    "head",
    "describe",
    "find",
    "read",
    "explain",
    "preview",
    "cancel",
    "revert",
    "history",
    "receipt",
    "commit",
}
REASONS = {"script", "pagination", "cleanup", "recovery", "expect", "get_many"}


class Denied(Exception):
    pass


def require(ok, code="FORBIDDEN"):
    if not ok:
        raise Denied(code)


def error(code):
    return {"ok": False, "error": {"code": code}}


def exchange(p, raw):
    p.stdin.write(raw)
    p.stdin.flush()
    return p.stdout.readline(MAX + 2)


class Engine:
    def __init__(self, host):
        self.host = host
        self.log = host.log
        self.proc = None
        self.pool = None
        self.tokens = {}
        self.n = 0
        self.starts = 0
        self.ops = 0

    def start(self):
        if self.proc:
            return
        begin = time.monotonic_ns()
        self.proc = subprocess.Popen(
            [EXE, "session"],
            env={**os.environ, "ASHEET_HOME": str(self.host.home)},
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=self.host.diagnostics,
        )
        self.starts += 1
        self.pool = ThreadPoolExecutor(max_workers=1)
        self.log.emit(
            "engine",
            "start",
            pid=self.proc.pid,
            start_ns=begin,
            end_ns=time.monotonic_ns(),
            actor="host",
        )

    def stop(self, force=False):
        if not self.proc:
            return
        p, self.proc = self.proc, None
        if force:
            p.kill()
        try:
            p.stdin.close()
        except OSError:
            pass
        try:
            p.wait(timeout=2)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
        p.stdout.close()
        self.pool.shutdown()
        self.log.emit("engine", "exit", pid=p.pid, exit_code=p.returncode)

    def native(self, q, reason="validation", actor="host"):
        self.host.remaining()
        require(self.n < 100000, "LIMIT_EXCEEDED")
        raw = packed(q) + b"\n"
        require(len(raw) <= MAX + 1, "LIMIT_EXCEEDED")
        self.start()
        self.n += 1
        seq = self.n
        parent = self.log.emit(
            "engine",
            "request",
            number=seq,
            actor=actor,
            reason=reason,
            op=q["op"],
            request_id=q.get("requestId"),
            request=self.log.blob(raw),
            tx=len(raw),
            before=self.host.rev,
            visibility="internal",
        )
        start = time.monotonic_ns()
        data = b""
        try:
            data = self.pool.submit(exchange, self.proc, raw).result(
                timeout=self.host.remaining()
            )
            end = time.monotonic_ns()
            if not data.endswith(b"\n") or len(data) > MAX + 1:
                raise OSError("invalid M3 frame")
            reply = strict_json(data.decode("utf8"))
            if not isinstance(reply, dict) or type(reply.get("ok")) is not bool:
                raise ValueError("invalid M3 envelope")
            if reply["ok"]:
                v = reply["result"]
                if v.get("book") != "orders" or type(v.get("revision")) is not int:
                    raise ValueError("invalid M3 identity")
            else:
                v = {}
        except (OSError, ValueError, KeyError, AttributeError, TypeError) as exc:
            self.stop(force=True)
            self.log.emit(
                "engine",
                "failure",
                parent=parent,
                raw=self.log.blob(data),
                error=type(exc).__name__,
                start_ns=start,
                end_ns=time.monotonic_ns(),
            )
            raise
        self.log.emit(
            "engine",
            "response",
            parent=parent,
            number=seq,
            start_ns=start,
            end_ns=end,
            raw=self.log.blob(data),
            rx=len(data),
            error=reply.get("error", {}).get("code"),
            receipt=v.get("requestId"),
            revision=v.get("revision"),
            after=v["revision"] if q["op"] == "commit" and v else self.host.rev,
            visibility="internal",
            scan_rows=None,
        )
        return reply

    def head(self):
        return self.native(dict(op="head", book="orders"))["result"]["revision"]

    def changes(self, token):
        require(isinstance(token, str) and token in self.tokens)
        q, page = self.tokens[token]
        rows = []
        seen = set()
        while True:
            require(
                page["previewId"] == token and page["baseRevision"] == self.host.rev,
                "VERSION_CONFLICT",
            )
            rows.extend(page["direct"])
            if len(rows) == page["counts"]["direct"]:
                return [
                    [x[k] for k in ("key", "field", "before", "after")] for x in rows
                ]
            cursor = page["nextCursor"]
            require(
                cursor and cursor not in seen and len(seen) < 1000, "INVALID_CURSOR"
            )
            seen.add(cursor)
            answer = self.native(dict(q, cursor=cursor, limit=1000, maxBytes=MAX - 64))
            require(answer["ok"], "PREVIEW_EXPIRED")
            page = answer["result"]

    def commit(self, q, actor, reason):
        h = self.host
        require(set(q) == {"op", "book", "baseRevision", "requestId", "previewId"})
        token = q["previewId"]
        rid = q["requestId"]
        require(
            isinstance(rid, str) and rid.strip() and len(rid.encode()) <= 256,
            "INVALID_REQUEST",
        )
        base = h.rev
        require(self.head() == base, "VERSION_CONFLICT")
        changes = self.changes(token)
        h.authorize(base, changes)

        def reliable(reply):
            v = reply.get("result", {})
            return (
                reply.get("ok") is True
                and v.get("committed") is True
                and v.get("requestId") == rid
                and v.get("previewId") == token
                and v.get("baseRevision") == base
                and v.get("book") == "orders"
                and v.get("revision") == v.get("auditId") == base + 1
            )

        try:
            try:
                reply = self.native(q, reason, actor)
                if not reply["ok"]:
                    return reply
            except (OSError, ValueError):
                reply = {}
            if not reliable(reply):
                reply = self.native(
                    dict(op="receipt", book="orders", requestId=rid), "recovery"
                )
            if not reliable(reply) or self.head() != base + 1:
                raise ValueError("receipt mismatch")
            history = self.native(
                dict(
                    op="history",
                    book="orders",
                    revision=base + 1,
                    limit=1,
                    maxBytes=MAX - 64,
                )
            )
            entry = history["result"]["entries"][0]
            if (
                entry["revision"] != base + 1
                or entry["parent"] != base
                or packed(changes)
                != packed(
                    [
                        [x[k] for k in ("key", "field", "before", "after")]
                        for x in entry["direct"]
                    ]
                )
            ):
                raise ValueError("history mismatch")
        except (OSError, ValueError, KeyError, IndexError, Denied):
            h.locked = True
            self.log.emit("engine", "uncertain", request_id=rid, revision=base)
            return error("COMMIT_UNKNOWN")
        h.published(changes, rid)
        self.tokens.clear()
        return reply

    def request(self, q, actor, reason):
        h = self.host
        self.ops += 1
        require(self.ops <= 100000, "LIMIT_EXCEEDED")
        h.remaining()
        require(h.group == "G6" and isinstance(q, dict) and q.get("book") == "orders")
        op = q.get("op")
        require(isinstance(op, str) and op in OPS)
        require(
            not (
                {
                    "actor",
                    "path",
                    "command",
                    "permission",
                    "grant",
                    "authorization",
                    "home",
                }
                & q.keys()
            )
        )
        require(len(packed(q)) <= MAX, "LIMIT_EXCEEDED")
        if "revision" in q:
            require(
                type(q["revision"]) is int and 1 <= q["revision"] <= h.rev,
                "VERSION_CONFLICT",
            )
        if op in ("preview", "revert", "commit"):
            require(
                type(q.get("baseRevision")) is int and q["baseRevision"] == h.rev,
                "VERSION_CONFLICT",
            )
        if op == "commit":
            return self.commit(q, actor, reason)
        if op == "cancel":
            require(
                isinstance(q.get("previewId"), str) and q["previewId"] in self.tokens,
                "PREVIEW_EXPIRED",
            )
        if op in ("preview", "revert") and "cursor" in q:
            require(isinstance(q["cursor"], str), "INVALID_CURSOR")
        reply = self.native(q, reason, actor)
        if reply["ok"]:
            if op in ("preview", "revert") and "cursor" not in q:
                v = reply["result"]
                self.tokens[v["previewId"]] = (q, v)
            if op == "cancel":
                self.tokens.pop(q["previewId"], None)
        elif "reason" in reply.get("error", {}):
            return error(reply["error"]["code"])
        return reply

    def dispatch(self, q, actor, reason):
        before = self.host.rev
        begin = time.monotonic_ns()
        try:
            answer = self.request(q, actor, reason)
        except Denied as exc:
            answer = error(str(exc))
        self.log.emit(
            "engine",
            "dispatch",
            actor=actor,
            reason=reason,
            op=q.get("op") if isinstance(q, dict) else None,
            request_id=q.get("requestId") if isinstance(q, dict) else None,
            request=self.log.blob(packed(q)),
            start_ns=begin,
            end_ns=time.monotonic_ns(),
            before=before,
            after=self.host.rev,
            error=answer.get("error", {}).get("code"),
            visibility="internal",
        )
        return answer

    def serve(self, requests, reply):
        while True:
            line = requests.readline(MAX + 66)
            if not line:
                return
            self.host.remaining()
            self.log.emit(
                "engine",
                "channel",
                actor="script",
                raw=self.log.blob(line),
                tx=len(line),
                visibility="internal",
            )
            try:
                label, body = line.rstrip(b"\n").split(b"\t", 1)
                reason = label.decode("ascii")
                if not line.endswith(b"\n") or len(body) > MAX or reason not in REASONS:
                    raise ValueError()
                q = strict_json(body.decode("utf8"))
                packed(q)
            except (ValueError, RecursionError):
                answer = error("INVALID_REQUEST")
                self.log.emit(
                    "engine", "rejected", actor="script", error="INVALID_REQUEST"
                )
            else:
                answer = self.dispatch(q, "script", reason)
            wire = packed(answer) + b"\n"
            self.log.emit(
                "engine",
                "channel_reply",
                raw=self.log.blob(wire),
                rx=len(wire),
                visibility="internal",
            )
            try:
                reply.write(wire)
                reply.flush()
            except BrokenPipeError:
                return
            if not line.endswith(b"\n"):
                raise ValueError("oversized channel frame")
