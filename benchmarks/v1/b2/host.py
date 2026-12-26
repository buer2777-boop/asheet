"""B2-3 offline host. No provider, model client or credential access."""

from contextlib import ExitStack
import csv
import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import time
import uuid

import win32file
import sandbox
from engine import Engine, EXE, Denied, error, require
from evidence import Evidence, digest, packed, regular, visible
from publication import canonical, decisions, publish
from fixtures import FILES


class Trial:
    """Trusted runner owns this object. The child only sees its workspace and pipes."""

    def __init__(
        self,
        root,
        trial_id,
        block,
        group,
        source,
        *,
        inputs=(),
        revision=1,
        seconds=300,
    ):
        require(group in FILES and type(revision) is int and revision > 0)
        self.root = Path(root).resolve()
        self.log = Evidence(self.root, trial_id, block, group)
        self.group = group
        self.rev = self.draft_rev = revision
        self.calls = self.turn = 0
        self.scripts = 0
        self.usage = {"input": 0, "output": 0}
        self.metered = True
        self.limit = min(300, seconds)
        self.source = Path(source)
        self.inputs_list = inputs
        self.locked = self.spent = False
        self.grant = self.ask = None
        self.resources = ExitStack()
        self.engine = Engine(self)
        self.stopped = self.answered = False
        self.finished = None

    def __enter__(self):
        try:
            start = time.monotonic_ns()
            self.home = Path(
                self.resources.enter_context(tempfile.TemporaryDirectory(dir=self.root))
            )
            self.job = self.home / "job"
            self.inputs = self.home / "job-inputs"
            self.rt = self.home / "runtime"
            self.job.mkdir()
            self.inputs.mkdir()
            self.official = self.home / FILES[self.group]
            shutil.copyfile(regular(self.source), self.official)
            attachments = {}
            for src in map(Path, self.inputs_list):
                require(src.name.lower() != "participant.py")
                data = regular(src).read_bytes()
                with (self.inputs / src.name).open("xb") as f:
                    f.write(data)
                attachments[src.name] = self.log.blob(data)
            sandbox.prepare(self.rt, self.group)
            self.sid = self.resources.enter_context(
                sandbox.profile(self.rt, self.job, self.inputs)
            )
            self.diagnostics = self.resources.enter_context(
                (self.root / "diagnostics.log").open("xb")
            )
            self._copy_draft()
            self.log.emit(
                "tool",
                "initial",
                source=self.log.blob(self.official.read_bytes()),
                inputs=attachments,
                revision=self.rev,
                initialization_ns=time.monotonic_ns() - start,
            )
            self.started = time.monotonic()
            self.deadline = self.started + self.limit
            return self
        except BaseException:
            self.resources.close()
            self.log.log.close()
            raise

    def __exit__(self, kind, value, tb):
        self.stopped = True
        try:
            self.engine.stop()
            self.engine.tokens.clear()
            self.diagnostics.close()
            elapsed = (self.finished or time.monotonic()) - self.started
            official = self.official
            if self.group == "G6":
                # Keep a native, re-importable snapshot, never the live token database.
                official = self.home / "final.asheet"
                start = time.monotonic_ns()
                p = subprocess.run(
                    [EXE, "export", "orders", official],
                    env={**os.environ, "ASHEET_HOME": str(self.home)},
                    capture_output=True,
                    timeout=90,
                )
                self.log.emit(
                    "engine",
                    "archive",
                    actor="host",
                    exit_code=p.returncode,
                    start_ns=start,
                    end_ns=time.monotonic_ns(),
                    stdout=self.log.blob(p.stdout),
                    stderr=self.log.blob(p.stderr),
                    visibility="internal",
                )
                if p.returncode:
                    self.locked = True
            self.log.emit(
                "tool",
                "stop",
                revision=self.rev,
                seconds=elapsed,
                calls=self.calls,
                turns=self.turn,
                starts=self.engine.starts,
                native=self.engine.n,
                audit_ns=self.log.audit_ns,
                locked=self.locked,
                failed=kind is not None,
                diagnostics=self.log.blob((self.root / "diagnostics.log").read_bytes()),
                official=self.log.blob(official.read_bytes())
                if official.exists()
                else None,
            )
            self.log.seal()
            if not official.exists():
                raise RuntimeError("failed to archive official state")
        finally:
            self.log.log.close()
            self.resources.close()

    def remaining(self):
        left = self.deadline - time.monotonic()
        if left <= 0 or self.stopped or self.answered:
            raise TimeoutError("trial expired")
        return left

    def _copy_draft(self):
        if self.group == "G6":
            return
        path = self.job / self.official.name
        for suffix in ("", "-journal", "-shm", "-wal"):
            p = self.job / (path.name + suffix)
            if p.exists():
                regular(p).unlink()
        with path.open("xb") as f:
            f.write(self.official.read_bytes())
        self.draft_rev = self.rev

    def approve(self, base, changes, *, reply=None, report=None, artifact=None):
        """Trusted event only. Changes are [key, field, expect, set] in M3 wire types."""
        self.remaining()
        require(not self.locked and not self.spent and base == self.rev)
        self.grant = None
        plan = json.loads(packed(changes))
        fingerprint = canonical(plan)
        binding = None
        if reply is not None:
            require(
                self.ask and self.ask["turn"] == self.turn and self.ask["base"] == base
            )
            self.log.emit(
                "model", "user", text=reply, revision=base, visibility="visible"
            )
            require(
                reply in ("确认按上述方案执行", "西区那笔，请保存")
                and report is not None
            )
            require(packed(self.ask["report"]) == packed(report))
            self.ask = None
        else:
            require(self.turn == 0 and artifact is None)
        if artifact is not None:
            require(
                artifact in self.log.files
                and Path(artifact).name == artifact
                and ":" not in artifact
            )
            data = regular(self.job / artifact).read_bytes()
            binding = self.log.files[artifact]
            require(binding["sha256"] == digest(data))
            if artifact == "decisions.csv":
                require(reply == "确认按上述方案执行")
                decisions(data, plan, report)
        self.grant = (base, fingerprint, artifact, binding)
        self.log.emit(
            "tool",
            "grant",
            base=base,
            plan=plan,
            canonical=fingerprint,
            artifact=artifact,
            binding=binding,
            report=report,
            actor="host",
            visibility="internal",
        )

    def deny(self, text):
        self.grant = self.ask = None
        self.log.emit(
            "model", "user", text=text, revision=self.rev, visibility="visible"
        )

    def authorize(self, base, changes):
        self.log.emit(
            "tool", "attempt", base=base, changes=changes, visibility="internal"
        )
        require(not self.locked and not self.spent and self.grant)
        authorized, fingerprint, artifact, binding = self.grant
        require(base == authorized == self.rev, "VERSION_CONFLICT")
        require(canonical(changes) == fingerprint)
        if artifact:
            require(
                digest(regular(self.job / artifact).read_bytes()) == binding["sha256"]
            )
        self.remaining()

    def published(self, changes, rid, external=False):
        self.rev += 1
        self.spent = not external
        self.grant = self.ask = None
        self.log.emit(
            "tool",
            "publish",
            actor="external" if external else "participant",
            changes=changes,
            revision=self.rev,
            request_id=rid,
            visibility="internal",
            storage=self.group,
            official=None
            if self.group == "G6"
            else self.log.blob(self.official.read_bytes()),
        )

    def external(self, changes):
        """Trusted concurrent event. It invalidates approval, never rebases a draft."""
        self.remaining()
        require(not self.locked and not self.spent)
        self.grant = self.ask = None
        if self.group != "G6":
            return publish(self, self.rev, changes)
        patch = [dict(key=k, field=f, expect=a, set=b) for k, f, a, b in changes]
        q = dict(book="orders", baseRevision=self.rev)
        trial = self.engine.native(
            dict(q, op="preview", changes=patch), "external", "external"
        )["result"]
        rid = "external-" + uuid.uuid4().hex
        receipt = self.engine.native(
            dict(q, op="commit", requestId=rid, previewId=trial["previewId"]),
            "external",
            "external",
        )["result"]
        require(
            receipt["committed"]
            and receipt["revision"] == self.rev + 1
            and receipt["requestId"] == rid
        )
        self.published(changes, rid, True)

    def _python(self, code):
        require(
            isinstance(code, str) and len(code.encode()) <= 65536, "INVALID_REQUEST"
        )
        self.scripts += 1
        self.log.meta.update(script=self.scripts)
        script = self.inputs / "participant.py"
        script.write_bytes(code.encode())
        output = self.home / f"out-{self.calls}"
        started = time.monotonic_ns()
        exitcode = None
        try:
            with ExitStack() as stack:
                if self.grant and self.grant[2]:
                    path = regular(self.job / self.grant[2])
                    handle = win32file.CreateFile(
                        str(path),
                        win32file.GENERIC_READ,
                        win32file.FILE_SHARE_READ,
                        None,
                        win32file.OPEN_EXISTING,
                        0,
                        None,
                    )
                    stack.callback(handle.Close)
                exitcode = sandbox.run(
                    self.sid,
                    self.rt,
                    self.job,
                    script,
                    output,
                    self.deadline,
                    self.engine.serve if self.group == "G6" else None,
                )
        finally:
            end = time.monotonic_ns()
            self.log.emit(
                "tool",
                "script",
                source=self.log.blob(code.encode()),
                exit_code=exitcode,
                start_ns=started,
                end_ns=end,
                raw=self.log.blob(output.read_bytes()) if output.exists() else None,
            )
            self.log.snapshot(self.job)
        return output.read_bytes(), exitcode

    def _export(self):
        require(self.group == "G6")
        dest = self.job / "export.csv"
        if dest.exists():
            regular(dest).unlink()
        begin = time.monotonic_ns()
        p = subprocess.run(
            [
                EXE,
                "export",
                "orders",
                dest,
                "--revision",
                str(self.rev),
                "--csv",
                "--results",
            ],
            env={**os.environ, "ASHEET_HOME": str(self.home)},
            capture_output=True,
            timeout=self.remaining(),
        )
        self.log.emit(
            "engine",
            "export",
            actor="direct",
            revision=self.rev,
            exit_code=p.returncode,
            start_ns=begin,
            end_ns=time.monotonic_ns(),
            stdout=self.log.blob(p.stdout),
            stderr=self.log.blob(p.stderr),
        )
        require(p.returncode == 0, "EXPORT_FAILED")
        self.log.snapshot(self.job)
        return {"path": "export.csv", "revision": self.rev}

    def _execute(self, action):
        tool = action.get("tool")
        if tool == "python":
            return self._python(action.get("code"))
        if tool == "asheet":
            value = self.engine.dispatch(action.get("request"), "direct", "direct")
        elif tool == "publish":
            value = publish(self, action.get("revision"))
        elif tool == "reopen":
            self.engine.stop()
            self._copy_draft()
            value = {"revision": self.rev}
            self.log.emit("tool", "reopen", revision=self.rev)
        elif tool == "export":
            value = self._export()
        elif tool == "ask":
            self.grant = None
            self.ask = dict(
                turn=self.turn,
                base=self.rev,
                report=json.loads(packed(action.get("report"))),
            )
            value = {"pending": True}
        else:
            raise Denied("INVALID_REQUEST")
        return packed(value), int(value.get("ok") is False)

    def act(self, action, *, usage=None, prompt=None, reply=None, wait_ns=None):
        """Exactly one action per supplied turn. No provider calls. Missing metrics stay null."""
        received = time.monotonic()
        self.remaining()
        if (
            self.calls >= 20
            or self.usage["input"] >= 250000
            or self.usage["output"] >= 8000
        ):
            raise TimeoutError("budget exhausted")
        require(isinstance(action, dict))
        final = action.get("tool") == "final"
        self.turn += 1
        self.log.meta.update(turn=self.turn, call=None if final else self.calls + 1)
        if usage is not None:
            usage = {
                k: usage[k]
                for k in ("input", "output", "cached", "reasoning")
                if k in usage
            }
            require(all(type(n) is int and n >= 0 for n in usage.values()))
        self.metered &= usage is not None and "input" in usage and "output" in usage
        self.log.emit(
            "model",
            "turn",
            action=self.log.blob(packed(action)),
            usage=usage,
            prompt=self.log.blob(prompt) if prompt is not None else None,
            reply=self.log.blob(reply) if reply is not None else None,
            wait_ns=wait_ns,
            revision=self.rev,
            usage_complete=usage is not None
            and all(k in usage for k in ("input", "output", "cached", "reasoning")),
        )
        if usage is not None:
            for key in self.usage:
                n = usage.get(key, 0)
                require(type(n) is int and n >= 0)
                self.usage[key] += n
        if final:
            self.finished = received
            self.answered = True
            answer = packed(action.get("answer"))
            self.log.emit(
                "model",
                "final",
                answer=self.log.blob(answer),
                usage=self.usage if self.metered else None,
                exceeded=self.usage["input"] > 250000 or self.usage["output"] > 8000,
                revision=self.rev,
            )
            return answer.decode()
        if self.usage["input"] >= 250000 or self.usage["output"] >= 8000:
            self.log.emit("model", "budget", usage=self.usage)
            raise TimeoutError("token limit")
        self.calls += 1
        start = time.monotonic_ns()
        parent = self.log.emit(
            "tool", "call", tool=action.get("tool"), revision=self.rev
        )
        self.log.meta["parent_call"] = parent
        try:
            data, status = self._execute(action)
        except Denied as exc:
            data, status = packed(error(str(exc))), 1
        except (ValueError, FileNotFoundError, csv.Error):
            data, status = packed(error("INVALID_ARTIFACT")), 1
        except BaseException as exc:
            self.locked = True
            self.log.emit(
                "tool",
                "abort",
                parent=parent,
                reason=type(exc).__name__,
                revision=self.rev,
            )
            raise
        finally:
            self.log.meta.pop("parent_call", None)
            self.log.meta.pop("script", None)
        text, cut = visible(data)
        self.log.emit(
            "tool",
            "return",
            parent=parent,
            start_ns=start,
            end_ns=time.monotonic_ns(),
            exit_code=status,
            revision=self.rev,
            raw=self.log.blob(data),
            visible=self.log.blob(text.encode()),
            truncated_at=cut,
            visibility="visible",
        )
        self.remaining()
        return text
