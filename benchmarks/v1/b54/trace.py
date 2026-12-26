"""Append-only, hash-linked host events and deterministic replay."""

import hashlib
import json
import os
import time
from fixtures import packed, save
from transport import strict_json


class Trace:
    def __init__(self, path):
        self.path = path
        self.n = 0
        self.prev = "0" * 64
        self.start = time.monotonic_ns()

    def log(self, kind, **data):
        self.n += 1
        event = dict(
            seq=self.n,
            ns=time.monotonic_ns() - self.start,
            kind=kind,
            prev=self.prev,
            **data,
        )
        buf = (packed(event) + "\n").encode()
        with self.path.open("ab") as f:
            f.write(buf)
            f.flush()
            os.fsync(f.fileno())
        self.prev = hashlib.sha256(buf).hexdigest()

    def seal(self):
        save(self.path.with_suffix(".seal"), dict(count=self.n, last=self.prev))


def verify(path):
    seal = json.loads(path.with_suffix(".seal").read_bytes())
    prev = "0" * 64
    result = []
    with path.open("rb") as f:
        for i, line in enumerate(f, 1):
            r = json.loads(line)
            if (
                r["seq"] != i
                or r["prev"] != prev
                or (result and r["ns"] < result[-1]["ns"])
            ):
                raise ValueError("event sequence damaged")
            result.append(r)
            prev = hashlib.sha256(line).hexdigest()
    if seal != {"count": len(result), "last": prev}:
        raise ValueError("incomplete log")
    return result


def replay(rows):
    if not rows or rows[0]["kind"] != "start" or rows[-1]["kind"] != "stop":
        raise ValueError("missing start/stop")
    usage = dict(input=0, output=0, calls=0, seconds=rows[-1]["seconds"])
    history = []
    turns = 0
    pending = None
    action = None
    usage_complete = True
    answer = None
    milestones = []
    snapshot = rows[0]["initial"]
    rev = rows[0]["revision"]
    for r in rows[1:-1]:
        kind = r["kind"]
        if kind == "prompt":
            if pending or action is not None or r["turn"] != turns + 1:
                raise ValueError("unpaired model request")
            turns += 1
            text = packed(dict(rows[0]["request"], history=history))
            if hashlib.sha256(text.encode()).hexdigest() != r["sha"]:
                raise ValueError("context mismatch")
            pending = "model"
        elif kind == "reply":
            if pending != "model" or r["turn"] != turns:
                raise ValueError("unexpected model reply")
            for key in ("input", "output", "cached", "reasoning"):
                if key in r["usage"]:
                    usage[key] = usage.get(key, 0) + r["usage"][key]
            history.append(dict(assistant=r["text"]))
            if not r["usage"]:
                usage_complete = False
            if not r["error"]:
                try:
                    action = strict_json(r["text"])
                except ValueError:
                    action = None
            pending = None
        elif kind == "call":
            if (
                pending
                or action != r["action"]
                or r["rev"] != rev
                or r["before"] != snapshot
            ):
                raise ValueError("unexpected call")
            action = None
            usage["calls"] += 1
            pending = "tool"
        elif kind == "write":
            if pending != "tool" or r["rev"] != rev + 1 or snapshot != r["before"]:
                raise ValueError("write out of sequence")
            rev = r["rev"]
            snapshot = r["after"]
            milestones.append([r["actor"], r["patch"]])
        elif kind == "milestone":
            if pending != "tool":
                raise ValueError("milestone outside tool")
            milestones.append(r["value"])
        elif kind == "result":
            if pending != "tool" or r["rev"] != rev or r["after"] != snapshot:
                raise ValueError("unpaired result")
            shown = r["raw"]
            if r["cut_bytes"] is not None:
                shown = (
                    shown.encode()[: r["cut_bytes"]].decode(errors="ignore")
                    + "\n[truncated]"
                )
            if shown != r["visible"]:
                raise ValueError("output mismatch")
            history.append({"tool": shown})
            pending = None
        elif kind == "answer":
            if (
                pending
                or answer is not None
                or not isinstance(action, dict)
                or action.get("tool") != "finish"
                or action.get("answer") != r["value"]
            ):
                raise ValueError("unexpected final answer")
            action = None
            answer = r["value"]
        elif kind == "abort":
            if pending == "model":
                usage_complete = False
            pending = None
        else:
            raise ValueError(kind)
    if pending or snapshot != rows[-1]["final"] or rev != rows[-1]["revision"]:
        raise ValueError("incomplete trail")
    return dict(
        id=rows[0]["id"],
        answer=answer,
        events=milestones,
        usage=usage,
        usage_complete=usage_complete,
        trace_complete=rows[-1]["stop"] == "final",
    )
