"""B2-8 driver preflight with sealed offline actions only."""

from formal_b2 import (
    DATA,
    TARGET,
    setup,
    case_for,
    play,
    Trial,
    delivery,
    verify,
    packed,
    strict_json,
    check_state,
    read_csv,
)
from contextlib import nullcontext


def test(row, out):
    path = TARGET / "B2-6-round1" / row["id"]
    log = verify(path)
    turns = iter(e for e in log if e["kind"] == "turn")

    class Recorded:
        def start(self):
            return {"offline": True}

        def generate(self, data, meta):
            turn = next(turns)

            def read(ref):
                return (path / "blobs" / ref["sha256"]).read_bytes()

            history = []
            for e in log:
                if e["seq"] >= turn["seq"]:
                    break
                if e["kind"] == "turn":
                    history.append(strict_json(read(e["action"])))
                elif e["kind"] == "return" and history[-1]["tool"] != "ask":
                    history.append(dict(result=read(e["visible"]).decode()))
                elif e["kind"] == "user":
                    history.append(dict(result=e["text"]))
            assert strict_json(data)[1:] == history
            meta.update(
                input_echo_verified=True,
                meter=dict(
                    total=dict(
                        inputTokens=1,
                        outputTokens=1,
                        totalTokens=2,
                        cachedInputTokens=0,
                        reasoningOutputTokens=0,
                    )
                ),
            )
            return read(turn["reply"]).decode(), dict(
                input=1, output=1, cached=0, reasoning=0
            )

    case = case_for(row)
    meta = delivery(DATA, row)
    meta["trial_id"] = "offline-" + row["id"]
    with Trial(out / row["id"], **meta) as t:
        assert play(t, row, case, lambda deadline: nullcontext(Recorded())) == "final"
        assert next(turns, None) is None
        src = DATA / "sources" / row["source"]
        check_state(
            src, t.home, t.group, case, list(read_csv(src / "orders.csv")), t.rev
        )
    results = verify(out / row["id"])
    assert results[-1]["revision"] == log[-1]["revision"]
    print(row["id"], flush=True)


if __name__ == "__main__":
    out = TARGET / "B2-8-driver-check-v2"
    out.mkdir()
    for r in setup(DATA):
        if (r["template"], r["group"]) in [
            ("Y2", "G1"),
            ("Y4", "G4"),
            ("Y7", "G1"),
            ("Y9", "G6"),
        ]:
            test(r, out)
    (out / "passed").write_bytes(packed({"count": 4}))
