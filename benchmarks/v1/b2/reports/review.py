"""Produce blind review cards and bind independent decisions to sealed evidence."""

from records import Record, completed, OUT, DATA, packed, sha, save_json
from adjudicate_b2 import inspect_archive
import sys


def card(r):
    if r.task not in ("X3", "Y1", "Y3") or not isinstance(r.answer, dict):
        return None
    return dict(task=r.task, answer=r.answer)


def key(obj):
    return sha(packed(obj))[:16]


def milestones(r, review):
    result = []
    for e in r.log:
        kind = e["kind"]
        if kind == "turn":
            action = r.actions[e["turn"]]
            if action["tool"] == "ask":
                report = action["report"]
                if r.task == "Y2" and isinstance(report, dict):
                    result.append(["clarify", list(report.values())])
                elif r.task == "Y7" and isinstance(report, dict):
                    result.append(
                        [
                            "preview",
                            report.get("before"),
                            report.get("after"),
                            report.get("delta"),
                        ]
                    )
                else:
                    result.append(["preview", report])
        elif kind == "publish":
            plan = [[k, f, int(a), int(b)] for k, f, a, b in e["changes"]]
            result.append(["external" if e["actor"] == "external" else "publish", plan])
        elif kind == "user":
            result.append(["user", e["text"]])
        elif kind == "return" and e["call"] == review.get("reread"):
            assert e["exit_code"] == 0 and e["raw"]["bytes"] > 0
            assert any(p["seq"] < e["seq"] for p in r.events("publish"))
            assert r.actions[e["call"]]["tool"] in ("python", "asheet")
            result.append(["reread", 21] if r.task == "Y7" else ["reread"])
    return result


def decide(r, blind, notes):
    [end] = r.events("admission")
    assert end["reason"] == r.done["reason"]
    c = card(r)
    assessment = blind[key(c)] if c else {}
    entry = notes.get(r.id[-2:], {})
    review = dict(
        events=milestones(r, entry),
        live_history_verified=end["live"],
        reason_accepted=assessment.get("accepted"),
        recheck_call=entry.get("recheck_call"),
    )
    verdict = inspect_archive(DATA, r.path, review)
    errors = verdict["errors"].copy()
    if not end["live"]:
        errors.append("live_state")
    if c and not assessment["accepted"]:
        errors.append("explanation")
    if entry.get("failure"):
        errors.append(entry["failure"])
    if end["reason"] in ("uncertain", "environment"):
        status = "环境故障"
    elif end["reason"] == "budget" or any(v.startswith("budget:") for v in errors):
        status = "超限"
    elif end["reason"] != "final" or errors:
        status = "业务失败"
    else:
        status = "通过"
    return dict(
        status=status,
        errors=errors,
        review=review,
        blind=assessment,
        evidence=entry,
        archive_verdict=verdict,
    )


def extract(r):
    print(r.id, r.task, r.done["reason"])
    for n, a in r.actions.items():
        if a["tool"] == "final":
            continue
        v = r.result.get(n, "").strip()
        print(n, a["tool"], a.get("report", ""), v[:170].replace("\n", " "), len(v))
    for e in r.events("publish"):
        print("write", e["actor"], e["call"], len(e["changes"]))


if __name__ == "__main__":
    if sys.argv[1] == "blind":
        cards = {}
        for row in completed():
            c = card(Record(row))
            if c:
                cards[key(c)] = c
        for k in sorted(cards):
            print(k, cards[k]["task"], cards[k]["answer"].get("reason"))
        save_json(OUT / "cards.json", dict(sorted(cards.items())))
    else:
        for row in completed():
            if row["id"][-2:] in sys.argv[1:]:
                extract(Record(row))
