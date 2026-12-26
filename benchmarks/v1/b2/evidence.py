"""Host-private, content-addressed evidence and ordered, hash-linked event streams."""

from hashlib import sha256
import json
import os
from pathlib import Path
import stat
import time

VISIBLE = 65536
LIMIT = 64 << 20


def packed(value):
    return json.dumps(
        value,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode()


def digest(data):
    return sha256(data).hexdigest()


def visible(data):
    text = data.decode("utf8", "replace")
    if len(text.encode()) <= VISIBLE:
        return text, None
    marker = "\n[truncated]"
    prefix = text.encode()[: VISIBLE - len(marker)].decode("utf8", "ignore")
    return prefix + marker, len(prefix.encode())


def regular(path):
    s = path.lstat()
    if (
        getattr(s, "st_file_attributes", 0) & stat.FILE_ATTRIBUTE_REPARSE_POINT
        or not stat.S_ISREG(s.st_mode)
        or s.st_nlink != 1
        or s.st_size > LIMIT
    ):
        raise ValueError("unsafe file")
    return path


class Evidence:
    def __init__(self, root, trial_id, block, group):
        root.mkdir()
        self.root = root
        self.blobs = root / "blobs"
        self.blobs.mkdir()
        self.log = (root / "events.jsonl").open("xb", buffering=0)
        self.meta = dict(trial_id=trial_id, block=block, group=group, turn=0, call=0)
        self.seq = 0
        self.prev = "0" * 64
        self.files = {}
        self.audit_ns = 0

    def blob(self, data):
        start = time.monotonic_ns()
        key = digest(data)
        path = self.blobs / key
        if not path.exists():
            path.write_bytes(data)
        self.audit_ns += time.monotonic_ns() - start
        return dict(sha256=key, bytes=len(data))

    def emit(self, level, kind, **fields):
        start = time.monotonic_ns()
        self.seq += 1
        event = dict(
            self.meta,
            seq=self.seq,
            ns=start,
            level=level,
            kind=kind,
            prev=self.prev,
            **fields,
        )
        raw = packed(event) + b"\n"
        if self.log.write(raw) != len(raw):
            raise OSError("short audit write")
        self.prev = digest(raw)
        self.audit_ns += time.monotonic_ns() - start
        return self.seq

    def snapshot(self, job):
        # Called only after the process and its job have exited. Never follow a junction.
        files = {}
        rejected = []
        stack = [job]
        while stack:
            folder = stack.pop()
            if folder.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                raise ValueError("unsafe workspace")
            for p in folder.iterdir():
                name = p.relative_to(job).as_posix()
                s = p.lstat()
                if s.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
                    rejected.append(name)
                elif stat.S_ISDIR(s.st_mode):
                    stack.append(p)
                else:
                    try:
                        files[name] = self.blob(regular(p).read_bytes())
                    except ValueError:
                        rejected.append(name)
        changed = {
            k: files.get(k)
            for k in sorted(files.keys() | self.files.keys())
            if files.get(k) != self.files.get(k)
        }
        self.emit("tool", "snapshot", files=files, changed=changed, rejected=rejected)
        self.files = files
        if rejected:
            raise ValueError("invalid artifacts")

    def seal(self):
        os.fsync(self.log.fileno())
        self.log.close()
        (self.root / "seal.json").write_bytes(
            packed(dict(count=self.seq, last=self.prev))
        )


def verify(root):
    root = Path(root)
    prev = "0" * 64
    records = []
    seen = set()

    def check(obj):
        if isinstance(obj, dict):
            if set(obj) == {"sha256", "bytes"}:
                key = obj["sha256"]
                if len(key) != 64 or any(c not in "0123456789abcdef" for c in key):
                    raise ValueError("invalid blob id")
                if (key, obj["bytes"]) not in seen:
                    data = regular(root / "blobs" / key).read_bytes()
                    if digest(data) != key or len(data) != obj["bytes"]:
                        raise ValueError("corrupt artifact")
                    seen.add((key, obj["bytes"]))
            else:
                for v in obj.values():
                    check(v)
        elif isinstance(obj, list):
            for v in obj:
                check(v)

    with (root / "events.jsonl").open("rb") as f:
        for i, line in enumerate(f, 1):
            r = json.loads(line)
            if (
                r["seq"] != i
                or r["prev"] != prev
                or (records and r["ns"] < records[-1]["ns"])
            ):
                raise ValueError("broken event chain")
            check(r)
            records.append(r)
            prev = digest(line)
    if (
        not records
        or records[-1]["kind"] != "stop"
        or json.loads((root / "seal.json").read_bytes())
        != dict(count=len(records), last=prev)
    ):
        raise ValueError("incomplete audit")
    return records
