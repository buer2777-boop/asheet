"""Narrow Codex stdio transport. Persist only public messages and counters."""

import os
from pathlib import Path
import queue
import subprocess
import tempfile
import threading
import time
from evidence import packed
from transport import strict_json

MODEL = "gpt-6.1-terra"
EFFORT = "high"
CONFIG = [
    "web_search='disabled'",
    "mcp_servers={}",
    "features.apps=false",
    "features.plugins=false",
    "features.shell_tool=false",
    "features.unified_exec=false",
    "features.multi_agent=false",
    "features.memories=false",
    "features.code_mode=false",
    "features.skill_search=false",
    "features.tool_search=false",
    "features.sleep_tool=false",
    "features.skip_host_skill_discovery=true",
    "model_reasoning_effort='high'",
    "model_auto_compact_token_limit=250000",
]
BASE = "只按用户输入的 JSON 协议生成一个动作。不要使用内置工具或访问本机。只返回一个 JSON 对象，无 Markdown。"


def executable():
    folder = Path(os.environ["APPDATA"]) / "npm/node_modules/@openai/codex"
    [exe] = folder.glob("node_modules/@openai/codex-win32-x64/vendor/*/bin/codex.exe")
    return exe


def counters(values):
    result = {}
    for k, source in dict(
        input="inputTokens",
        cached="cachedInputTokens",
        output="outputTokens",
        reasoning="reasoningOutputTokens",
    ).items():
        v = values[source]
        if type(v) is not int or v < 0:
            raise ValueError("invalid counter")
        result[k] = v
    if (
        result["cached"] > result["input"]
        or result["reasoning"] > result["output"]
        or values["totalTokens"] != result["input"] + result["output"]
    ):
        raise ValueError("inconsistent counters")
    return result


class Server:
    def __init__(self, deadline):
        self.deadline = deadline
        self.tmp = tempfile.TemporaryDirectory()
        self.pipe = subprocess.Popen(
            [executable(), "app-server", *[a for opt in CONFIG for a in ("-c", opt)]],
            cwd=self.tmp.name,
            stdin=-1,
            stdout=-1,
            stderr=-3,
        )
        self.stream = queue.Queue()
        self.reader = threading.Thread(target=self._read, daemon=True)
        self.reader.start()
        self.seq = 0

    def _read(self):
        for line in self.pipe.stdout:
            self.stream.put(line)
        self.stream.put(None)

    def __enter__(self):
        return self

    def __exit__(self, *args):
        self.pipe.stdin.close()
        try:
            self.pipe.wait(timeout=2)
        except subprocess.TimeoutExpired:
            self.pipe.kill()
            self.pipe.wait()
        self.reader.join(timeout=2)
        self.pipe.stdout.close()
        self.tmp.cleanup()

    def receive(self):
        try:
            line = self.stream.get(timeout=max(0, self.deadline - time.monotonic()))
        except queue.Empty:
            raise TimeoutError("provider deadline") from None
        if not line:
            raise RuntimeError("server closed")
        msg = strict_json(line)
        if "id" in msg and "method" in msg:
            raise RuntimeError("unexpected server request")
        if "error" in msg:
            raise RuntimeError(
                "RPC failed: "
                + str(msg["error"]["code"])
                + " "
                + msg["error"]["message"][:180]
            )
        return msg

    def rpc(self, method, **params):
        self.seq += 1
        self.pipe.stdin.write(
            packed(dict(method=method, params=params, id=self.seq)) + b"\n"
        )
        self.pipe.stdin.flush()
        while True:
            m = self.receive()
            if m.get("id") == self.seq:
                return m["result"]
            if m.get("method") in (
                "item/completed",
                "thread/tokenUsage/updated",
                "turn/completed",
            ):
                raise RuntimeError("out of order")

    def start(self):
        self.rpc("initialize", clientInfo=dict(name="asheet_b2", version="1"))
        self.pipe.stdin.write(b'{"method":"initialized"}\n')
        self.pipe.stdin.flush()
        models = self.rpc("model/list", includeHidden=True)["data"]
        assert any(
            m["id"] == MODEL
            and EFFORT in [v["reasoningEffort"] for v in m["supportedReasoningEfforts"]]
            for m in models
        )
        r = self.rpc(
            "thread/start",
            ephemeral=True,
            cwd=self.tmp.name,
            model=MODEL,
            approvalPolicy="never",
            sandbox="read-only",
            baseInstructions=BASE,
        )
        self.settings = {
            k: r[k]
            for k in ("model", "modelProvider", "reasoningEffort", "approvalPolicy")
        }
        assert self.settings == dict(
            model=MODEL,
            modelProvider="openai",
            reasoningEffort=EFFORT,
            approvalPolicy="never",
        ), self.settings
        self.thread = r["thread"]["id"]
        return self.settings

    def generate(self, prompt, record):
        turn = self.rpc(
            "turn/start",
            threadId=self.thread,
            model=MODEL,
            effort=EFFORT,
            input=[dict(type="text", text=prompt.decode(), text_elements=[])],
        )["turn"]["id"]
        record.update(thread=self.thread, provider_turn=turn)
        answers = []
        unexpected = []
        while True:
            msg = self.receive()
            method = msg.get("method")
            p = msg.get("params", {})
            if method not in (
                "thread/tokenUsage/updated",
                "item/completed",
                "turn/completed",
                "model/rerouted",
                "error",
            ):
                continue
            if method in ("model/rerouted", "error"):
                raise RuntimeError(method)
            assert p["threadId"] == self.thread
            if method == "turn/completed":
                assert p["turn"]["id"] == turn
                record["status"] = p["turn"]["status"]
                break
            assert p["turnId"] == turn
            if method == "thread/tokenUsage/updated":
                record["meter"] = p["tokenUsage"]
            elif p["item"]["type"] == "userMessage":
                [echo] = p["item"]["content"]
                assert echo["type"] == "text" and echo["text"].encode() == prompt
                record["input_echo_verified"] = True
            elif p["item"]["type"] == "agentMessage":
                answers.append(p["item"]["text"])
            elif p["item"]["type"] != "reasoning":
                unexpected.append(p["item"]["type"])
        record.update(unexpected=unexpected, messages=answers)
        assert (
            record["status"] == "completed" and not unexpected and len(answers) == 1
        ), (record["status"], unexpected, len(answers))
        meter = record["meter"]
        assert counters(meter["last"]) == counters(meter["total"])
        return answers[0], counters(meter["total"])
