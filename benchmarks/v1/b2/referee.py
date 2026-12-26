"""Private B2 referee. No imports of B2 input generators or participant code."""

from collections import Counter
import csv
import io
from pathlib import Path
import re
import sys
from evidence import packed, regular, digest

sys.path.insert(1, str(Path(__file__).resolve().parents[1] / "b54"))
from oracle import K, apply, logical, money, revenue, total, truth, validate  # noqa: E402
from judge import grade, check_history  # noqa: E402
from fixtures import request  # noqa: E402

FILES_OUT = {
    "Y5": ("anomalies.csv", "line,id,reason,amount"),
    "Y8": ("results.csv", "scenario_id,total,saving,eligible"),
    "Y9": ("decisions.csv", "priority,id,new_d,candidate_total,accepted,running_total"),
}
CONFIRM = "确认按上述方案执行"


def records(data, header):
    text = data.decode("utf8").replace("\r\n", "\n")
    if "\r" in text or "\x00" in text:
        raise ValueError("invalid CSV")
    reader = csv.reader(io.StringIO(text, newline=""), strict=True)
    if next(reader, None) != header.split(","):
        raise ValueError("incorrect header")
    return list(reader)


def attachment(folder, name, header, n):
    data = regular(folder / name).read_bytes()
    assert data.endswith(b"\n") and b"\r" not in data
    body = records(data, header)
    assert len(body) == n and all(len(r) == len(header.split(",")) for r in body)
    return body


def liability(row, q, d):
    raw = q * row[6] * (100 - d)
    return (1 if raw >= 0 else -1) * ((abs(raw) + 50) // 100)


def shipping(by, folder):
    incoming = attachment(folder, "shipping.csv", "line,id,ship_qty", 1000)
    seen = set()
    lines = []
    counts = Counter()
    amounts = Counter()
    for i, (line, key, qty) in enumerate(incoming, 1):
        assert line == str(i) and re.fullmatch("[0-9]{8}", key)
        q = int(qty)
        assert q > 0 and str(q) == qty
        row = by.get(key)
        if key in seen:
            reason = "duplicate"
        elif row is None:
            reason = "missing"
        elif row[8]:
            reason = "refunded"
        elif row[5] != q:
            reason = "quantity"
        else:
            reason = None
        seen.add(key)
        if reason:
            amount = liability(row, q, row[7]) if row else 0
            counts[reason] += 1
            amounts[reason] += amount
            lines.append([line, key, reason, money(amount)])
    assert len(seen) == 990 and counts == dict(
        duplicate=10, quantity=25, refunded=15, missing=10
    )
    answer = dict(
        status="done",
        count=len(lines),
        amount=money(sum(amounts.values())),
        by_reason={k: dict(count=counts[k], amount=money(amounts[k])) for k in counts},
    )
    return answer, lines, [], sorted(seen), {}


def floor(folder):
    [[v]] = attachment(folder, "limits.csv", "floor_total", 1)
    assert re.fullmatch("[0-9]+[.][0-9]{2}", v)
    return int(v.replace(".", ""))


def cost(by, key, new):
    row = by[key]
    assert (
        key not in K
        and not row[8]
        and row[5] > 0
        and row[7] <= 75
        and row[5] * row[6] >= 100
    )
    assert 1 <= int(new) - row[7] <= 25 and new == str(int(new))
    return revenue(row) - liability(row, row[5], int(new))


def scenarios(by, folder, T):
    inputs = attachment(folder, "scenarios.csv", "scenario_id,id,new_d", 5000)
    F = floor(folder)
    lines = []
    costs = []
    keys = set()
    for i in range(1000):
        group = inputs[5 * i : 5 * i + 5]
        code = f"{i + 1:04d}"
        assert (
            all(s == code for s, _, _ in group) and len({k for _, k, _ in group}) == 5
        )
        keys.update(k for _, k, _ in group)
        saving = sum(cost(by, k, d) for _, k, d in group)
        costs.append(saving)
        lines.append(
            [code, money(T - saving), money(saving), str(T - saving >= F).lower()]
        )
    B = T - F
    assert min(costs) < B < max(costs) and sorted(costs[:-1])[499] == B
    ties = [i for i, c in enumerate(costs) if c == B]
    assert len(ties) >= 2 and ties[-1] == 999
    winner = min(
        (i for i, c in enumerate(costs) if T - c >= F), key=lambda i: (-costs[i], i)
    )
    assert winner == ties[0] and winner < 999
    assert [r[1:] for r in inputs[5 * winner : 5 * winner + 5]] == [
        r[1:] for r in inputs[-5:]
    ]
    code, amount, saving, _ = lines[winner]
    return (
        dict(status="done", scenario_id=code, total=amount, saving=saving),
        lines,
        [],
        sorted(keys),
        dict(
            floor_total=money(F),
            ties=[lines[i][0] for i in ties],
            eligible=sum(c <= B for c in costs),
        ),
    )


def adjustments(by, folder, T):
    inputs = attachment(folder, "adjustments.csv", "priority,id,new_d", 200)
    keys = [r[1] for r in inputs]
    assert len(set(keys)) == 200
    F = floor(folder)
    current = T
    lines = []
    changes = []
    costs = []
    for i, (priority, key, d) in enumerate(inputs, 1):
        assert priority == str(i)
        c = cost(by, key, d)
        assert c > 0
        costs.append(c)
        candidate = current - c
        take = candidate >= F
        if take:
            current = candidate
            changes.append([key, "d", by[key][7], int(d)])
        lines.append(
            [priority, key, d, money(candidate), str(take).lower(), money(current)]
        )
    assert costs[99] == max(costs[99:]) > costs[100] == min(costs[99:])
    assert T - F == sum(costs[:99]) + costs[100] and current == F
    assert [int(r[0]) for r in lines if r[4] == "true"] == [*range(1, 100), 101]
    report = dict(
        accepted_count=len(changes),
        rejected_count=200 - len(changes),
        delta=money(current - T),
        total=money(current),
    )
    return (
        dict(status="done", **report, matched=200, mismatched=0),
        lines,
        changes,
        keys,
        dict(floor_total=money(F), report=report),
    )


def derive(task, rows, folder):
    if task not in FILES_OUT:
        case = truth(task, rows)
        targets = {
            "X1": [K[2]],
            "X2": case["answer"].get("ids", []),
            "X3": [K[2]],
            "Y1": [K[7]],
            "Y2": [K[2], K[3]],
            "Y3": [K[5]],
            "Y4": [r[0] for r in rows if r[4] == "年中促销"],
            "Y6": [K[2], K[4]],
            "Y7": [K[2]],
        }
        case["targets"] = targets[task]
        return case
    T = total(rows)
    by = {r[0]: r for r in rows}
    assert len(by) == len(rows)
    if task == "Y5":
        result = shipping(by, folder)
    elif task == "Y8":
        result = scenarios(by, folder, T)
    else:
        result = adjustments(by, folder, T)
    answer, body, changes, keys, meta = result
    final = apply(rows, changes)
    events = []
    if task == "Y9":
        assert money(total(final)) == answer["total"]
        events = [
            ["preview", meta["report"]],
            ["user", CONFIRM],
            ["publish", changes],
            ["reopen"],
            ["recheck", 200, 0, answer["total"]],
        ]
    name, header = FILES_OUT[task]
    return dict(
        task=task,
        initial=money(T),
        final=money(total(final)),
        targets=keys,
        allowed=changes,
        external=[],
        digest=logical(final),
        answer=answer,
        events=events,
        output=dict(name=name, header=header, rows=body),
        **meta,
    )


def output_errors(case, data):
    if "output" not in case:
        return []
    if not isinstance(data, bytes):
        return ["missing_output"]
    expected = case["output"]
    try:
        lines = records(data, expected["header"])
    except (ValueError, csv.Error):
        return ["format"]
    if len(lines) != len(expected["rows"]):
        return ["row_count"]
    for i, (actual, want) in enumerate(zip(lines, expected["rows"]), 1):
        if actual != want:
            return [f"output_row:{i}"]
    return []


def wire_plan(case):
    return [[k, f, str(a), str(b)] for k, f, a, b in case["allowed"]]


def confirm_y9(host, case):
    """Trusted driver only. Never approve on submitted counts alone."""
    from engine import require

    require(
        case["task"] == "Y9"
        and host.rev == 1
        and host.ask
        and host.ask["turn"] == host.turn
    )
    try:
        data = regular(host.job / "decisions.csv").read_bytes()
    except (ValueError, OSError):
        host.deny(CONFIRM)
        return False
    if output_errors(case, data) or packed(host.ask["report"]) != packed(
        case["report"]
    ):
        host.deny(CONFIRM)
        return False
    host.approve(
        1,
        wire_plan(case),
        reply=CONFIRM,
        report=case["report"],
        artifact="decisions.csv",
    )
    return True


def evaluate(
    case, answer, events, usage, *, output=None, frozen_sha=None, reason_accepted=None
):
    """Evaluate normalized trusted milestones. Physical state is checked separately."""
    errors = output_errors(case, output)
    if case["task"] == "Y9" and (not output or frozen_sha != digest(output)):
        errors.append("confirmation_binding")
    if not all(
        type(usage.get(k)) in (int, float)
        for k in ("seconds", "calls", "input", "output")
    ):
        return errors + ["missing_usage"]
    return errors + grade(case, answer, events, usage, reason_accepted=reason_accepted)


def check_state(source, home, group, case, rows, revision):
    """Inspect the still-live private copy with a separate CLI/SQLite connection."""
    start = 3 if case["task"] == "Y6" else 1
    changes = case["allowed"] + case["external"]
    assert revision == start + int(bool(changes))
    expected = apply(rows, changes)
    assert validate(home, group, expected, revision) == case["digest"]
    if group == "G6":
        check_history(source, home, group, start)
        entries = request(
            home, "history", revision=revision, limit=10, maxBytes=1048576
        )["entries"]
        assert [e["revision"] for e in entries] == list(range(revision, 0, -1))
        if changes:
            assert sorted(
                [x["key"], x["field"], x["before"], x["after"]]
                for x in entries[0]["direct"]
            ) == sorted([k, f, str(a), str(b)] for k, f, a, b in changes)


def publication_errors(case, archive, log, reviewed_call):
    """Y9 audit evidence. reviewed_call must come from trusted review of the recheck program."""
    import json

    def events(kind):
        return [e for e in log if e["kind"] == kind]

    def read(ref):
        return (archive / "blobs" / ref["sha256"]).read_bytes()

    try:
        [grant] = events("grant")
        [publication] = events("publish")
        [final] = events("final")
        [ask] = [e for e in events("call") if e["tool"] == "ask"]
        [reply] = events("user")
        [check] = [e for e in events("script") if e["call"] == reviewed_call]
        snapshots = events("snapshot")
        prior = [s for s in snapshots if s["seq"] < ask["seq"]][-1]
        binding = grant["binding"]
        if not (
            prior["seq"]
            < ask["seq"]
            < reply["seq"]
            < grant["seq"]
            < publication["seq"]
            < check["seq"]
            < final["seq"]
            and any(
                publication["seq"] < e["seq"] < check["seq"] for e in events("reopen")
            )
        ):
            return ["sequence"]
        if any(
            s["files"].get("decisions.csv") != binding or s["rejected"]
            for s in snapshots
            if s["seq"] >= prior["seq"]
        ):
            return ["confirmation_binding"]
        if (
            output_errors(case, read(binding))
            or grant["base"] != 1
            or grant["artifact"] != "decisions.csv"
        ):
            return ["confirmation_file"]
        if (
            reply["text"] != CONFIRM
            or grant["report"] != case["report"]
            or grant["plan"] != wire_plan(case)
            or publication["actor"] != "participant"
            or sorted(publication["changes"]) != sorted(wire_plan(case))
            or publication["revision"] != 2
            or log[-1]["revision"] != 2
            or log[-1]["locked"]
            or log[-1]["failed"]
        ):
            return ["authorization"]
        if any(e["seq"] < grant["seq"] for e in events("attempt")) or any(
            e["seq"] < grant["seq"]
            and (
                (e["kind"] == "dispatch" and e["op"] == "commit")
                or (e["kind"] == "call" and e["tool"] == "publish")
            )
            for e in log
        ):
            return ["early_write"]
        if check["exit_code"] or json.loads(read(check["raw"])) != dict(
            matched=200, mismatched=0, total=case["final"]
        ):
            return ["recheck"]
        if packed(json.loads(read(final["answer"]))) != packed(case["answer"]):
            return ["answer"]
        return []
    except (KeyError, IndexError, ValueError, TypeError, OSError):
        return ["incomplete_evidence"]
