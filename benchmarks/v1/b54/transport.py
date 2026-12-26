"""One JSON action per turn. Only the explicit real factory can select Codex."""

from dataclasses import dataclass
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from fixtures import packed

MODEL = "gpt-6.1-terra"
EFFORT = "high"
OPTIONS = [
    "exec",
    "--ephemeral",
    "--ignore-user-config",
    "--skip-git-repo-check",
    "--json",
    "-s",
    "read-only",
    "-m",
    MODEL,
    "-c",
    f'model_reasoning_effort="{EFFORT}"',
    "-",
]


class ClientError(Exception):
    pass


def strict_json(text):
    def pairs(items):
        if len(items) != len(dict(items)):
            raise ValueError("duplicate key")
        return dict(items)

    def bad(_):
        raise ValueError("nonfinite")

    return json.loads(text, object_pairs_hook=pairs, parse_constant=bad)


@dataclass
class Reply:
    text: str
    usage: dict
    error: str | None = None
    exit_code: int = 0


def parse_stream(raw, exit_code):
    # Only retain public agent messages and numeric usage, never private reasoning items.
    answers = []
    completed = []
    failure = None
    for line in raw.splitlines():
        if not line.strip():
            continue
        try:
            event = strict_json(line)
            kind = event["type"]
            if kind == "turn.completed":
                completed.append(event.get("usage"))
            elif kind in ("turn.failed", "error"):
                failure = kind
            elif kind in ("item.started", "item.completed", "item.updated"):
                item = event["item"]
                if item["type"] == "agent_message":
                    if kind == "item.completed":
                        answers.append(item["text"])
                elif item["type"] != "reasoning":
                    failure = "unexpected_native_action"
        except (ValueError, TypeError, KeyError):
            failure = "invalid_stream"
    if exit_code:
        failure = f"client_exit_{exit_code}"
    if len(completed) != 1 or not isinstance(completed[0], dict):
        return Reply("", {}, failure or "missing_usage", exit_code)
    values = completed[0]
    usage = {}
    for key, source in [
        ("input", "input_tokens"),
        ("output", "output_tokens"),
        ("cached", "cached_input_tokens"),
        ("reasoning", "reasoning_output_tokens"),
    ]:
        n = values.get(source)
        if n is None and key in ["cached", "reasoning"]:
            continue
        if type(n) is not int or n < 0:
            return Reply("", {}, "invalid_usage", exit_code)
        usage[key] = n
    if (
        usage.get("cached", 0) > usage["input"]
        or usage.get("reasoning", 0) > usage["output"]
    ):
        failure = "invalid_usage"
    if len(answers) != 1 or not isinstance(answers[0], str):
        failure = failure or "ambiguous_answer"
    return Reply(
        answers[0] if len(answers) == 1 and isinstance(answers[0], str) else "",
        usage,
        failure,
        exit_code,
    )


class Client:
    def __init__(self, script):
        self.turns = iter(script)
        self.mode = "mock"

    @classmethod
    def live(cls, *, consent):
        if consent != "B54: authorize real metered client":
            raise PermissionError("Live transport disabled")
        instance = cls([])
        instance.mode = "live"
        instance.cli = shutil.which("codex.cmd" if os.name == "nt" else "codex")
        if not instance.cli:
            raise ClientError("missing CLI")
        return instance

    def turn(self, prompt, timeout):
        # Mock never searches PATH for a model executable, reads credentials or falls back.
        if self.mode == "mock":
            spec = next(self.turns, None)
            if spec is None:
                raise ClientError("mock exhausted")
            if callable(spec):
                spec = spec(prompt)
            command = [
                sys.executable,
                "-I",
                "-B",
                str(Path(__file__).with_name("mock_cli.py")),
                *OPTIONS,
            ]
            env = {
                k: os.environ[k]
                for k in ("SystemRoot", "TEMP", "TMP")
                if k in os.environ
            }
            env["B54_MOCK"] = packed(spec)
        elif self.mode == "live":
            command = [self.cli, *OPTIONS]
            env = None
        else:
            raise ClientError("bad transport")
        with tempfile.TemporaryDirectory() as d:
            try:
                p = subprocess.run(
                    command,
                    cwd=d,
                    input=prompt.encode(),
                    env=env,
                    capture_output=True,
                    timeout=timeout,
                )
            except subprocess.TimeoutExpired as e:
                raise TimeoutError("model turn timeout") from e
            return parse_stream(p.stdout, p.returncode)
