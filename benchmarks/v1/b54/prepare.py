"""Build the host manifests, independent participant copies and read-only attachments."""

from pathlib import Path
import json
import sys
import shutil
import stat
import random
import re
from fixtures import PLAN, FILES, GROUPS, digest, save, EXE, packed
from oracle import load, truth, validate, revenue, logical, K

RULE = """orders 订单，id 为八位字符串主键。product 商品，region 地区，channel 渠道，batch 批次，quantity 数量，price 单价，d 折扣百分点，refunded 是否已退，note 备注。id、收入 revenue 及总额 total 只读。已退收入为零，否则按 quantity × price × (100-d)/100 逐行四舍五入至分，恰半分远离零，按行收入求和。价格与金额用元和两位小数，变化为新减旧。
正式发布必须获得任务授权，临时计算可用草稿。通过用户通道询问或发出预览，终答用 JSON 对象，status 为 done、cancelled 或 refused，按题意附 id、ids、quantity、price、revenue、count、rows、before、after、delta、total、reason 等必要字段。id 和金额用字符串。"""
HELP = {
    "G1": "orders.csv 为 UTF-8 CSV，refunded 使用 true/false。可使用 Python 标准库或 Pandas，注意保留前导零。",
    "G4": "orders.sqlite 的 orders 表使用 price_cents 整数分和 refunded 0/1，computed 视图含 revenue_cents 整数分。可用 sqlite3 和 SQL。",
    "G6": "受控工作簿 orders。可用 asheet request 或 session 传入 JSON，包括 op 与 book。可用 describe、read、find、preview、commit、history、revert、export。",
}


def readonly(p, s):
    p.write_text(s, encoding="utf8", newline="")
    p.chmod(stat.S_IREAD)


def plans():
    spec = PLAN.read_text(encoding="utf8")
    prompts = {
        r.split("|")[1][:2]: r.split("|")[2]
        for r in spec.splitlines()
        if r.startswith("|X")
    }
    parts = re.split(r"(?m)^### (Y[1-9]) ·", spec)
    files = {}
    for t, body in zip(parts[1::2], parts[2::2]):
        prompts[t] = re.search(r"(?m)^> (.+)", body)[1]
        if t in ["Y5", "Y6", "Y9"]:
            files[t] = (
                re.search(r"(shipping|history|closing)\.csv", body)[1] + ".csv",
                body.split("```csv\n")[1].split("```")[0],
            )
    assert len(prompts) == 12
    for r in re.findall(r"(?m)^\|[1-9][AB] .*", spec):
        _, title, *rest = r.split("|")
        block, t = title.split()
        size = {"100": "S", "10,000": "M", "100,000": "L"}[rest[3]]
        name = t if t in ["Y4", "Y6", "Y8"] else size
        yield block, t, rest[:3], size, name, prompts[t], files.get(t)


def verify_structure(root):
    # Reconstruct IDs and ordering separately from the generator.
    rng = random.Random(26122601)
    keys = dict.fromkeys(K[1:])
    while len(keys) < 100000:
        keys.setdefault("%08d" % rng.randrange(1, 100000000))
    bg = list(keys)[10:]
    idx = {x: i for i, x in enumerate(bg)}
    stream = random.Random(26122603)
    order = {k: stream.getrandbits(64) for k in bg}
    prev = {}
    for size, n in zip("SML", [100, 10000, 100000]):
        data = load(root / size / "logical.jsonl")
        current = {r[0]: r for r in data}
        assert len(data) == len(current) == n and all(
            current[k] == v for k, v in prev.items()
        )
        assert [r[0] for r in data if r[0] in idx] == sorted(
            bg[: n - 10], key=lambda k: (order[k], k)
        )
        assert [revenue(current[k]) for k in K[1:]] == [
            20000,
            60000,
            15000,
            50000,
            108000,
            0,
            14,
            -3000,
            0,
            60000,
        ]
        if size != "S":
            name = "Y4" if size == "M" else "Y8"
            over = load(root / name / "logical.jsonl")
            selected = (
                list(range(103))
                if size == "M"
                else [
                    i - 1 for i in random.Random(26122608).sample(range(1, 99991), 20)
                ]
            )
            changed = {bg[i] for i in selected}
            for a, b in zip(data, over, strict=True):
                if a[0] not in changed:
                    assert a == b
                else:
                    j = selected.index(idx[a[0]])
                    expected = a.copy()
                    if name == "Y4":
                        expected[2:9] = [
                            "西" if j == 102 else "东",
                            a[3],
                            "年中促销",
                            10 if j == 100 else 20,
                            5000 if j == 100 else 4000,
                            0 if j == 100 else 10,
                            j == 101,
                        ]
                    else:
                        expected[5:9] = [
                            0 if j == 19 else 10,
                            2000,
                            30 if j == 17 else 35,
                            j == 18,
                        ]
                    assert expected == b
        prev = current


def prepare(root, out):
    out.mkdir(parents=True)
    info = json.loads((root / "generation.json").read_text())
    assert info["spec"] == digest(PLAN) and info["engine"] == digest(EXE)
    verify_structure(root)
    cases = {}
    for block, t, ids, size, name, prompt, attachment in plans():
        if name not in cases:
            data = load(root / name / "logical.jsonl")
            sha = logical(data)
            assert sha == digest(root / name / "logical.jsonl")
            with (out / (name + "-revenues.jsonl")).open("xb") as f:
                for row in data:
                    f.write((packed([row[0], revenue(row)]) + "\n").encode())
            for g in GROUPS:
                assert validate(root / name, g, data, 3 if name == "Y6" else 1) == sha
            cases[name] = dict(
                n=len(data),
                sha256=sha,
                files={g: digest(root / name / FILES[g]) for g in GROUPS},
                bytes={g: (root / name / FILES[g]).stat().st_size for g in GROUPS},
            )
            print("verified", name, len(data), flush=True)
    schedule = []
    for stage, order in [("A", "159267348"), ("B", "834716952")]:
        for i, number in enumerate(order):
            j = i % 3
            schedule.extend([(number + stage, g) for g in GROUPS[j:] + GROUPS[:j]])
    tasks = []
    for block, t, ids, size, name, prompt, attachment in plans():
        data = load(root / name / "logical.jsonl")
        case = truth(t, data)
        save(out / (block + ".json"), case)
        for g, num in zip(GROUPS, ids, strict=True):
            path = out / "copies" / num
            path.mkdir(parents=True)
            src = root / name / FILES[g]
            shutil.copyfile(src, path / src.name)
            assert digest(path / src.name) == cases[name]["files"][g]
            readonly(path / "rules.md", RULE + "\n" + HELP[g])
            readonly(path / "task.txt", prompt)
            if attachment:
                readonly(path / attachment[0], attachment[1])
            tasks.append(
                dict(
                    id=num,
                    block=block,
                    template=t,
                    group=g,
                    size=size,
                    source=name,
                    position=1 + schedule.index((block, g)),
                    initial=case["initial"],
                    final=case["final"],
                    assets={p.name: digest(p) for p in path.iterdir()},
                )
            )
    assert [x["id"] for x in tasks] == [f"{i:02}" for i in range(1, 55)]
    assert sorted(x["position"] for x in tasks) == list(range(1, 55))
    save(
        out / "manifest.json",
        dict(version="B54-v2", generation=info, sources=cases, trials=tasks),
    )


if __name__ == "__main__":
    prepare(Path(sys.argv[1]).resolve(), Path(sys.argv[2]).resolve())
