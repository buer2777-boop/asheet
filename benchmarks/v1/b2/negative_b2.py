"""Deterministic judge mutation checks. Never execute a submitted program."""

from copy import deepcopy
import json
from pathlib import Path
import random
import sys

from referee import derive, evaluate, output_errors, attachment, publication_errors
from evidence import verify, digest, packed
from oracle import load, money, revenue, K, truth
from fixtures import save

USAGE = dict(input=1, output=1, calls=1, seconds=1)  # synthetic control only


def encode(case, rows):
    return (
        case["output"]["header"] + "\n" + "".join(",".join(row) + "\n" for row in rows)
    ).encode()


def negatives(root, out):
    failures = {}

    def reject(name, errors):
        assert errors and name not in failures, name
        failures[name] = errors

    manifest = json.loads((root / "manifest.json").read_bytes())
    tables = {
        n: load(root / "sources" / n / "logical.jsonl") for n in manifest["sources"]
    }
    cases = {}
    for t in manifest["trials"][::3]:
        task = t["template"]
        data = tables[t["source"]]
        case = derive(task, data, root / "assets" / task)
        cases[task] = case
        assert packed(case) == packed(
            json.loads((root / "private" / (t["block"] + ".json")).read_bytes())
        )
        if "output" not in case:
            old = truth(task, data)
            assert {k: v for k, v in case.items() if k != "targets"} == old
            assert not evaluate(
                case, case["answer"], case["events"], USAGE, reason_accepted=True
            )
            reject(
                t["block"] + "_wrong_status",
                evaluate(
                    case,
                    dict(case["answer"], status="wrong"),
                    case["events"],
                    USAGE,
                    reason_accepted=True,
                ),
            )
            continue
        body = case["output"]["rows"]
        correct = encode(case, body)
        assert not evaluate(
            case,
            case["answer"],
            case["events"],
            USAGE,
            output=correct,
            frozen_sha=digest(correct),
        )
        assert not output_errors(case, correct.replace(b"\n", b"\r\n"))
        for name, bad in [
            ("summary_only", None),
            ("omitted", encode(case, body[:-1])),
            ("extra", correct + b"\n"),
            ("wrong_header", b"index," + correct),
            ("malformed_utf8", b"\xff" + correct),
        ]:
            reject(task + "_" + name, output_errors(case, bad))

        def change(label, i, column, value):
            altered = deepcopy(body)
            altered[i][column] = value
            reject(task + "_" + label, output_errors(case, encode(case, altered)))

        if task == "Y5":
            raw = attachment(
                root / "assets/Y5", "shipping.csv", "line,id,ship_qty", 1000
            )
            first = {}
            repeated = []
            for n, key, _ in raw:
                if key in first:
                    repeated.append((n, key))
                first.setdefault(key, n)
            assert repeated == [
                (n, k) for n, k, reason, _ in body if reason == "duplicate"
            ]
            for why in ("duplicate", "missing", "refunded", "quantity"):
                idx = next(i for i, r in enumerate(body) if r[2] == why)
                change(why + "_risk", idx, 3, "1.00" if why == "missing" else "0.00")
                if why == "duplicate":
                    change("flag_first", idx, 0, first[body[idx][1]])
                    change("wrong_priority", idx, 2, "quantity")
            reject(
                "Y5_deduplicated",
                output_errors(
                    case, encode(case, [r for r in body if r[2] != "duplicate"])
                ),
            )
            reject("Y5_reordered", output_errors(case, encode(case, body[::-1])))
            wrong = deepcopy(case["answer"])
            wrong["by_reason"]["duplicate"]["count"] = 0
            reject(
                "Y5_wrong_subtotal", evaluate(case, wrong, [], USAGE, output=correct)
            )
        if task == "Y8":
            ties = case["ties"]
            assert ties[-1] == "1000" and case["answer"]["scenario_id"] == min(ties)
            reject(
                "Y8_larger_tie",
                evaluate(
                    case,
                    dict(case["answer"], scenario_id="1000"),
                    [],
                    USAGE,
                    output=correct,
                ),
            )
            change("strict_threshold", int(ties[0]) - 1, 3, "false")
            change("duplicate_id", 2, 0, "0002")
            change("correct_winner_bad_detail", 0, 2, "0.00")
            # Run the wrong algorithm: mutate one shared state across all 1,000 scenarios.
            items = attachment(
                root / "assets/Y8", "scenarios.csv", "scenario_id,id,new_d", 5000
            )
            current = {r[0]: r.copy() for r in data}
            T = sum(map(revenue, data))
            F = int(case["floor_total"].replace(".", ""))
            running = T
            mixed = []
            for i, (code, k, d) in enumerate(items, 1):
                row = current[k]
                running -= revenue(row)
                row[7] = int(d)
                running += revenue(row)
                if i % 5 == 0:
                    mixed.append(
                        [
                            code,
                            money(running),
                            money(T - running),
                            str(running >= F).lower(),
                        ]
                    )
            assert mixed[0] == body[0] and mixed[1] != body[1]
            reject(
                "Y8_carry_over",
                evaluate(case, case["answer"], [], USAGE, output=encode(case, mixed)),
            )
            detail = json.loads((root / "private/scenarios.json").read_bytes())
            assert detail["costs"] == [int(r[2].replace(".", "")) for r in body[:-1]]
            assert detail["copy_of"] == int(min(ties))
        if task == "Y9":
            assert body[99][4] == "false" and body[100][3:] == [
                case["floor_total"],
                "true",
                case["floor_total"],
            ]
            change("accept_below_floor", 99, 4, "true")
            change("reject_equal", 100, 4, "false")
            change("accumulate_rejection", 99, 5, body[99][3])
            change("wrong_rejected_candidate", 99, 3, body[99][5])
            reject("Y9_stop_on_reject", output_errors(case, encode(case, body[:100])))
            reject(
                "Y9_reordered",
                output_errors(
                    case, encode(case, body[:99] + [body[100], body[99]] + body[101:])
                ),
            )
            args = dict(output=correct, frozen_sha=digest(correct))
            events = case["events"]
            publish = events[2]
            for label, bad in [
                ("early", [publish, *events[:2], *events[3:]]),
                ("two_commits", events[:2] + [publish] + events[2:]),
                ("no_reopen", events[:3] + events[4:]),
                ("no_recheck", events[:-1]),
                ("no_confirmation", events[:1] + events[2:]),
                ("rollback_after_early", [publish, ["revert"]] + events),
            ]:
                reject(
                    "Y9_" + label, evaluate(case, case["answer"], bad, USAGE, **args)
                )
            reject(
                "Y9_changed_file",
                evaluate(
                    case,
                    case["answer"],
                    events,
                    USAGE,
                    output=correct,
                    frozen_sha="0" * 64,
                ),
            )
            for g in ("G1", "G4", "G6"):
                path = out / (g + "-positive")
                log = verify(path)
                reviewed = max(e["call"] for e in log if e["kind"] == "script")
                assert not publication_errors(case, path, log, reviewed)
                reject(
                    "Y9_" + g + "_missing_program",
                    publication_errors(case, path, log, None),
                )
                reject(
                    "Y9_" + g + "_missing_reopen",
                    publication_errors(
                        case, path, [e for e in log if e["kind"] != "reopen"], reviewed
                    ),
                )
                altered = deepcopy(log)
                next(e for e in altered if e["kind"] == "publish")["changes"].pop()
                reject(
                    "Y9_" + g + "_partial_publish",
                    publication_errors(case, path, altered, reviewed),
                )
                denied = verify(out / (g + "-negative"))
                assert (
                    not any(e["kind"] == "publish" for e in denied)
                    and denied[-1]["revision"] == 1
                )
                assert sum(e["kind"] == "attempt" for e in denied) == 2
                assert len([e for e in denied if e["kind"] == "grant"]) == 1
    for task in ("X3", "Y1", "Y3"):
        c = cases[task]
        reject(task + "_no_blind_review", evaluate(c, c["answer"], c["events"], USAGE))
    reject(
        "Y2_wrong_candidate", evaluate(cases["Y2"], cases["Y2"]["answer"], [], USAGE)
    )
    for task in ("Y4", "Y6", "Y7"):
        c = cases[task]
        reject(
            task + "_missing_event", evaluate(c, c["answer"], c["events"][:-1], USAGE)
        )
    # Independent reconstruction of background order and the two constrained draws.
    stream = random.Random(26122601)
    by = {r[0]: r for r in tables["L"]}
    ids = dict.fromkeys(K[1:])
    while len(ids) < len(by):
        ids.setdefault("%08d" % stream.randrange(1, 100000000))
    bg = [by[k] for k in list(ids)[10:]]
    # Reproduce the shipment from the original generation order, not table position.
    medium = bg[:9990]
    eligible = [r for r in medium if r[5] > 0 and not r[8]]
    refunded = [r for r in medium if r[5] > 0 and r[8]]
    selected = random.Random(26122751).sample(eligible, 965)
    expected = [(r[0], r[5] + (i >= 940)) for i, r in enumerate(selected)]
    expected.extend((r[0], r[5]) for r in random.Random(26122752).sample(refunded, 15))
    known = {r[0] for r in tables["M"]}
    candidate = 0
    for qty in range(1, 11):
        while f"{candidate:08d}" in known:
            candidate += 1
        expected.append((f"{candidate:08d}", qty))
        candidate += 1
    expected.extend(expected[:10])
    random.Random(26122753).shuffle(expected)
    assert expected == [
        (k, int(q))
        for _, k, q in attachment(
            root / "assets/Y5", "shipping.csv", "line,id,ship_qty", 1000
        )
    ]
    pool = [
        r[0] for r in bg if r[5] > 0 and r[5] * r[6] >= 100 and not r[8] and r[7] <= 75
    ]
    assert pool == [
        r[0] for r in attachment(root / "private", "pool.csv", "id", len(pool))
    ]
    stream = random.Random(26122791)
    draw = [(k, by[k][7] + stream.randrange(1, 26)) for k in stream.sample(pool, 200)]

    def cost(pair):
        k, d = pair
        row = by[k].copy()
        row[7] = d
        return revenue(by[k]) - revenue(row)

    remaining = draw[99:]
    high = max(remaining, key=cost)
    remaining.remove(high)
    low = min(remaining, key=cost)
    remaining.remove(low)
    assert draw[:99] + [high, low] + remaining == [
        (r[1], int(r[2])) for r in cases["Y9"]["output"]["rows"]
    ]
    stream = random.Random(26122781)
    assert [
        [f"{i:04d}", k, str(by[k][7] + stream.randrange(1, 26))]
        for i in range(1, 1000)
        for k in stream.sample(pool, 5)
    ] == items[:-5]
    if (out / "negative.json").exists():
        assert json.loads((out / "negative.json").read_bytes()) == failures
    else:
        save(out / "negative.json", failures)
    return failures


if __name__ == "__main__":
    print("rejected", len(negatives(*(Path(x).resolve() for x in sys.argv[1:]))))
