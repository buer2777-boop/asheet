"""Generate B2 inputs only. The referee never imports this module."""

import csv
from decimal import Decimal, ROUND_HALF_UP
from itertools import islice
from pathlib import Path
import random
import re
import sys

HERE = Path(__file__).resolve().parent
SPEC = HERE.parent / "TRIALS-54-B2.md"
sys.path.insert(1, str(HERE.parent / "b54"))
from fixtures import materialize, history, packed, save, sales, PLAN  # noqa: E402

SEEDS = [26122601, 26122602, 26122603, 26122751, 26122752, 26122753, 26122781, 26122791]
NEW = {"Y5", "Y8", "Y9"}


def parse(spec):
    text = spec.read_text(encoding="utf8")
    blocks = [
        line.split("|")[1:-1] for line in re.findall(r"(?m)^\|[1-9][AB] .*", text)
    ]
    bodies = {line[1:3]: line for line in text.splitlines() if line.startswith("|X")}
    parts = re.split(r"(?m)^### (Y[1-9]) ·", text)
    for task, body in zip(parts[1::2], parts[2::2], strict=True):
        bodies[task] = body.split("## 6.")[0].strip()
    return blocks, bodies


def contract():
    blocks, body = parse(SPEC)
    old, previous = parse(PLAN)
    assert len(blocks) == 18 and len(body) == 12
    retained = []
    for row, prior in zip(blocks, old, strict=True):
        block, task = row[0].split()
        assert row[:5] == prior[:5]
        if task not in NEW:
            assert row == prior and body[task] == previous[task], task
            retained.extend(row[1:4])
    assert len(retained) == 45
    prompts = {
        t: (s.split("|")[2] if t.startswith("X") else re.search(r"(?m)^> (.+)", s)[1])
        for t, s in body.items()
    }
    return (
        blocks,
        prompts,
        retained,
        body["Y6"].split("```csv\n", 1)[1].split("```", 1)[0],
    )


def cents(row, d=None):
    if row[8]:
        return 0
    return int(
        (
            Decimal(row[5] * row[6] * (100 - (row[7] if d is None else d))) / 100
        ).quantize(Decimal(1), rounding=ROUND_HALF_UP)
    )


def bases():
    fixed = []
    for line in re.findall(r"(?m)^\|K\d+\|.*", SPEC.read_text(encoding="utf8")):
        k, p, r, q, price, d, refund, _ = line.split("|")[2:-1]
        fixed.append(
            (
                k,
                p,
                r,
                "门店",
                "春季",
                int(q),
                int(Decimal(price) * 100),
                int(d),
                refund == "true",
                "常规",
            )
        )
    assert len(fixed) == 10
    ids, a, order = map(random.Random, SEEDS[:3])
    used = {r[0] for r in fixed}
    bg = []
    for i in range(99990):
        while True:
            k = f"{ids.randint(1, 99999999):08d}"
            if k not in used:
                break
        used.add(k)
        product = f"商品{a.randint(1, 600):03d}"
        region = a.choice("东东西南北")
        channel = a.choice(["门店", "网店", "批发"])
        batch = a.choice(["春季", "夏季", "秋季", "冬季"])
        u = a.randint(1, 100)
        q = -a.randint(1, 5) if u <= 3 else 0 if u <= 7 else a.randint(1, 40)
        v = a.randint(1, 100)
        price = (
            a.randint(5, 3000)
            if v <= 80
            else a.randint(3001, 20000)
            if v <= 98
            else a.randint(20001, 150000)
        )
        row = (
            k,
            product,
            region,
            channel,
            batch,
            q,
            price,
            a.choice([0, 0, 0, 5, 10, 15, 20, 25]),
            a.randint(1, 100) <= 6,
            a.choice(["普通", "加急", "复核", "包装完好"]),
        )
        if row[2:5] == ("东", "门店", "春季") and cents(row) >= 50000:
            row = (*row[:4], "夏季", *row[5:])
        bg.append(row)
    sort = {r[0]: order.getrandbits(64) for r in bg}
    tables = {}
    for name, n in (("S", 100), ("M", 10000), ("L", 100000), ("Y4", 10000)):
        rows = bg[: n - 10]
        if name == "Y4":
            for i, r in enumerate(rows[:103], 1):
                rows[i - 1] = (
                    *r[:2],
                    "西" if i == 103 else "东",
                    r[3],
                    "年中促销",
                    10 if i == 101 else 20,
                    5000 if i == 101 else 4000,
                    0 if i == 101 else 10,
                    i == 102,
                    r[9],
                )
        rows.sort(key=lambda r: (sort[r[0]], r[0]))
        for position, r in sorted(
            zip((11, 63, 27, 82, 46, 5, 91, 38, 72, 55), fixed, strict=True)
        ):
            rows.insert(n * position // 100 - 1, r)
        tables[name] = rows
    # Regenerate the four retained base tables from B. Never request its legacy Y8 overlay.
    for name, reference in islice(sales(), 4):
        assert tables[name] == reference, name
    return tables, bg


def write(path, header, rows):
    with path.open("x", encoding="utf8", newline="") as f:
        w = csv.writer(f, lineterminator="\n")
        w.writerow(header.split(","))
        w.writerows(rows)


def attachments(root, tables, bg, history_text):
    private = root / "private"
    for task in (*sorted(NEW), "Y6"):
        (root / "assets" / task).mkdir(parents=True)
    (root / "assets/Y6/history.csv").write_bytes(history_text.encode())
    medium = bg[:9990]
    regular = [r for r in medium if r[5] > 0 and not r[8]]
    refunded = [r for r in medium if r[5] > 0 and r[8]]
    assert len(regular) >= 965 and len(refunded) >= 15
    selected = random.Random(26122751).sample(regular, 965)
    shipping = [(r[0], r[5] + int(i >= 940)) for i, r in enumerate(selected)]
    shipping.extend((r[0], r[5]) for r in random.Random(26122752).sample(refunded, 15))
    known = {r[0] for r in tables["M"]}
    absent = islice(
        (f"{n:08d}" for n in range(100000000) if f"{n:08d}" not in known), 10
    )
    shipping.extend((k, i) for i, k in enumerate(absent, 1))
    shipping.extend(shipping[:10])
    save(private / "shipping-original.json", shipping)
    random.Random(26122753).shuffle(shipping)
    write(
        root / "assets/Y5/shipping.csv",
        "line,id,ship_qty",
        ((i, *r) for i, r in enumerate(shipping, 1)),
    )

    pool = [
        r for r in bg if not r[8] and r[5] > 0 and r[7] <= 75 and r[5] * r[6] >= 100
    ]
    assert len(pool) >= 200
    write(private / "pool.csv", "id", ((r[0],) for r in pool))
    total = sum(map(cents, tables["L"]))

    def draw(rng, n):
        group = []
        for r in rng.sample(pool, n):
            d = r[7] + rng.randint(1, 25)
            group.append((r[0], d, cents(r) - cents(r, d)))
        return group

    def limit(task, budget):
        write(
            root / "assets" / task / "limits.csv",
            "floor_total",
            [[f"{Decimal(total - budget) / 100:.2f}"]],
        )

    rng = random.Random(26122781)
    groups = [draw(rng, 5) for _ in range(999)]
    costs = [sum(item[2] for item in group) for group in groups]
    threshold = sorted(costs)[499]
    assert min(costs) < threshold < max(costs)
    winner = costs.index(threshold)
    groups.append(groups[winner])
    write(
        root / "assets/Y8/scenarios.csv",
        "scenario_id,id,new_d",
        ((f"{i:04d}", k, d) for i, group in enumerate(groups, 1) for k, d, _ in group),
    )
    limit("Y8", threshold)
    save(
        private / "scenarios.json",
        dict(costs=costs, copy_of=winner + 1, budget=threshold),
    )
    sample = draw(random.Random(26122791), 200)
    assert all(c > 0 for _, _, c in sample)
    rest = sample[99:]
    high = max(rest, key=lambda x: x[2])
    rest.remove(high)
    low = min(rest, key=lambda x: x[2])
    rest.remove(low)
    assert high[2] > low[2]
    ordered = sample[:99] + [high, low] + rest
    budget = sum(r[2] for r in sample[:99]) + low[2]
    limit("Y9", budget)
    write(
        root / "assets/Y9/adjustments.csv",
        "priority,id,new_d",
        ((i, k, d) for i, (k, d, _) in enumerate(ordered, 1)),
    )
    save(
        private / "adjustments.json",
        dict(sample=sample, ordered=ordered, budget=budget),
    )


def build(root):
    if (
        not __debug__
        or sys.version_info[:2] != (3, 13)
        or sys.implementation.name != "cpython"
    ):
        raise RuntimeError("Requires CPython 3.13 without -O")
    root.mkdir(parents=True)
    (root / "private").mkdir()
    (root / "sources").mkdir()
    _, _, _, history_text = contract()
    tables, bg = bases()
    attachments(root, tables, bg, history_text)
    for name in ("S", "M", "L", "Y4", "Y6"):
        rows = tables["M" if name == "Y6" else name]
        path = root / "sources" / name
        materialize(path, rows)
        if name == "Y6":
            rows = history(path, rows)
        with (path / "logical.jsonl").open("xb") as f:
            for r in rows:
                f.write((packed(r) + "\n").encode())
        print("generated", name, len(rows), flush=True)


if __name__ == "__main__":
    build(Path(sys.argv[1]).resolve())
