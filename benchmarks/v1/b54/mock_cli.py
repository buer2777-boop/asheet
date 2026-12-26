"""Local CLI protocol double. No model packages, network or shell."""

import sys
import os
import json
import time

assert sys.argv[1:] == [
    "exec",
    "--ephemeral",
    "--ignore-user-config",
    "--skip-git-repo-check",
    "--json",
    "-s",
    "read-only",
    "-m",
    "gpt-6.1-terra",
    "-c",
    'model_reasoning_effort="high"',
    "-",
]
req = json.loads(sys.stdin.buffer.read())
assert req["task"] and req["tools"] and isinstance(req["history"], list)
spec = json.loads(os.environ["B54_MOCK"])


def emit(v):
    print(json.dumps(v))


emit({"type": "turn.started"})
if "delay" in spec:
    time.sleep(spec["delay"])
if "failure" in spec:
    emit({"type": "turn.failed", "error": {"message": "mock interruption"}})
    sys.exit(1)
if "native" in spec:
    emit({"type": "item.started", "item": {"type": "command_execution"}})
emit(
    {
        "type": "item.completed",
        "item": {"type": "reasoning", "text": "discarded-internal-test-marker"},
    }
)
emit(
    {
        "type": "item.completed",
        "item": {
            "type": "agent_message",
            "text": spec.get("raw", json.dumps(spec.get("action"), ensure_ascii=False)),
        },
    }
)
if not spec.get("no_usage"):
    emit(
        {
            "type": "turn.completed",
            "usage": spec.get(
                "usage",
                {
                    "input_tokens": 100,
                    "output_tokens": 20,
                    "cached_input_tokens": 30,
                    "reasoning_output_tokens": 5,
                },
            ),
        }
    )
