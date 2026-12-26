"""Validate the raw captures again and emit phase-separated B2-5 tables."""

from collections import Counter
import csv
import json
import math
from pathlib import Path
import platform
import sqlite3
from statistics import median
import subprocess
import sys
from zipfile import ZipFile, ZIP_DEFLATED
from suite import (
    EXE,
    HERE,
    ROOT,
    RUST,
    SEED,
    WRITES,
    digest,
    expected,
    load,
    logical,
    packed,
    workloads,
)

PATHS = ["csv", "sql", "cli", "session", "rust"]
LABELS = [
    "CSV + Python",
    "SQLite + Python",
    "逐次 CLI",
    "常驻 CLI + Python",
    "Rust Store",
]
SIZES = dict(S="100", M="10,000", L="100,000")


def capture(root, out):
    source = json.loads((root / "manifest.json").read_bytes())
    ref = json.loads((HERE.parent / "b2-4-validation.json").read_bytes())
    assert (
        digest(root / "manifest.json") == ref["manifest"]
        and digest(EXE) == ref["engine"]
    )
    tables = {k: load(root / "sources" / k / "logical.jsonl") for k in SIZES}
    plans = list(workloads(tables))
    assert packed(plans).encode() == (out / "plans.json").read_bytes()
    hashes = {}
    raw = {}
    for i, (size, job, plan) in enumerate(plans):
        first, values, final, rev = expected(tables[size], job, plan)
        assert logical(tables[size]) == source["sources"][size]["logical"]
        key = (
            job,
            size,
            len(plan["items"][0])
            if job in ("batch", "commit")
            else i
            if job == "probe"
            else 0,
        )
        raw[key] = {}
        for path in PATHS:
            file = out / f"0-{i:02}-{path}.json"
            hashes[file.name] = digest(file)
            r = json.loads(file.read_bytes())
            assert (r["path"], r["job"], r["size"], r["index"], r["rep"]) == (
                path,
                job,
                size,
                i,
                0,
            )
            assert (
                r["first"] == first
                and r["revision"] == rev
                and r["logical"] == logical(final)
            )
            assert 0 < r["open_read_ns"] <= r["cold_ns"]
            for s, v in zip(r["samples"], values, strict=True):
                assert packed([s["value"], s.get("after")]) == packed(v)
                assert s["ns"] > 0
                if job in WRITES:
                    assert s["cross_ns"] > 0 and s["same_ns"] > 0
            raw[key][path] = r
        g6 = [raw[key][p] for p in ("cli", "session", "rust")]
        for r in g6:
            assert r["requests"] == 3 + sum(s["requests"] for s in r["samples"]) + 2 * (
                rev - 1
            )
            assert [s["requests"] for s in r["samples"]] == [
                s["requests"] for s in g6[0]["samples"]
            ]
    return raw, hashes


def diagnostics(raw, out, hashes):
    """Compare the extra runs with the verified primary series, ignoring timings."""

    def repeat(primary, rep):
        file = out / f"{rep}-{primary['index']:02}-{primary['path']}.json"
        run = json.loads(file.read_bytes())
        assert run["rep"] == rep
        for key in (
            "path",
            "index",
            "job",
            "size",
            "first",
            "logical",
            "revision",
            "requests",
        ):
            assert run[key] == primary[key]
        for sample, ref in zip(run["samples"], primary["samples"], strict=True):
            for key in ("value", "after", "requests"):
                assert packed(sample.get(key)) == packed(ref.get(key))
            assert sample["ns"] > 0
        hashes[file.name] = digest(file)
        return sum(s["ns"] for s in run["samples"]) / 1e6

    ten = raw["commit", "M", 10]
    dynamic = raw["dynamic", "M", 0]["cli"]
    return dict(
        commit_10_ms={
            p: [ten[p]["samples"][0]["ns"] / 1e6]
            + [repeat(ten[p], i) for i in range(1, 5)]
            for p in PATHS
        },
        cli_dynamic_500_ms=[
            sum(s["ns"] for s in dynamic["samples"]) / 1e6,
            repeat(dynamic, 1),
        ],
    )


def environment(root, out, hashes):
    def command(*args):
        return subprocess.check_output(args, cwd=ROOT, encoding="utf8").strip()

    files = [
        EXE,
        RUST,
        ROOT / "Cargo.toml",
        ROOT / "Cargo.lock",
        *HERE.glob("*.py"),
        HERE / "direct.rs",
        *(ROOT / "src").rglob("*.rs"),
        *(ROOT / "python/asheet").glob("*.py"),
    ]
    return dict(
        seed=SEED,
        python=platform.python_version(),
        os=platform.platform(),
        sqlite=sqlite3.sqlite_version,
        cpu=platform.processor(),
        rustc=command("rustc", "-V"),
        git_base=command("git", "rev-parse", "HEAD"),
        engine=json.loads(command(EXE, "version", "--json")),
        sha256={f.relative_to(ROOT).as_posix(): digest(f) for f in files},
        source_manifest=digest(root / "manifest.json"),
        plan=digest(out / "plans.json"),
        captures=hashes,
    )


def tables(raw, extra):
    entries = []

    def add(phase, label, n, times, unit="ms", requests=None):
        entries.append(
            dict(
                phase=phase,
                workload=label,
                n=n,
                unit=unit,
                requests=requests,
                **{
                    path: times(path) / (1e3 if unit == "µs" else 1e6) for path in PATHS
                },
            )
        )

    def samples(job, path, size="M", n=0):
        return raw[job, size, n][path]["samples"]

    for size in SIZES:
        probes = [d for (j, s, _), d in raw.items() if j == "probe" and s == size]
        assert len(probes) == 3
        for key, label in (
            ("cold_ns", "进程启动至首次读取"),
            ("open_read_ns", "进程内打开及首次读取"),
        ):
            add("cold", label, SIZES[size], lambda p: median(d[p][key] for d in probes))
        add(
            "repeat",
            "同一主键再读",
            SIZES[size],
            lambda p: median(v["ns"] for d in probes for v in d[p]["samples"]),
            "µs",
            1,
        )
        add(
            "filter",
            "条件筛选",
            SIZES[size],
            lambda p: median(v["ns"] for v in samples("filter", p, size)),
            requests=samples("filter", "rust", size)[0]["requests"],
        )
    for job, label, sizes in (
        ("read", "随机逐条读取", [1, 10, 100, 1000]),
        ("preview", "独立试算并取消", [1, 10, 100, 1000]),
        ("dynamic", "动态连续试算", [10, 100, 500]),
        ("serial", "连续单笔提交", [1, 10, 100]),
    ):
        for n in sizes:
            add(
                "publish" if job == "serial" else "reuse",
                label,
                n,
                lambda p: sum(s["ns"] for s in samples(job, p)[:n]),
                requests=sum(s["requests"] for s in samples(job, "rust")[:n]),
            )
    for job, label, sizes in (
        ("batch", "批量读取", [10, 100, 1000]),
        ("commit", "一次批量提交", [1, 10, 100, 1000]),
    ):
        for n in sizes:
            add(
                "publish" if job == "commit" else "reuse",
                label,
                n,
                lambda p: samples(job, p, n=n)[0]["ns"],
                requests=samples(job, "rust", n=n)[0]["requests"],
            )
    for label, key in (
        ("试算与发布", "ns"),
        ("新版本首次读", "cross_ns"),
        ("同版再次读", "same_ns"),
    ):
        for stat, f in (
            ("中位数", median),
            ("P95", lambda a: sorted(a)[math.ceil(len(a) * 0.95) - 1]),
        ):
            add(
                "cross",
                label + " " + stat,
                100,
                lambda p: f([s[key] for s in samples("serial", p)]),
            )
    for label, fields in (
        ("每日读、试算及发布", ["ns"]),
        ("新版本首次读", ["cross_ns"]),
        ("含首次复查的合计", ["ns", "cross_ns"]),
    ):
        add(
            "days",
            label,
            30,
            lambda p: sum(s[k] for s in samples("days", p) for k in fields),
            requests=sum(
                (s["requests"] if "ns" in fields else 0) + int("cross_ns" in fields)
                for s in samples("days", "rust")
            ),
        )
    for label, stat in (
        ("每日读、试算及发布 中位数", median),
        ("每日读、试算及发布 最大值", max),
    ):
        add("daily", label, 30, lambda p: stat(s["ns"] for s in samples("days", p)))
    for i in range(5):
        add(
            "diagnostic",
            "主测" if i == 0 else f"补测 {i}",
            10,
            lambda p: extra["commit_10_ms"][p][i] * 1e6,
        )
    add(
        "diagnostic", "五次中位数", 10, lambda p: median(extra["commit_10_ms"][p]) * 1e6
    )
    return entries


def main(root, out, dest):
    raw, hashes = capture(root, out)
    dest.mkdir(exist_ok=True)
    primary_count = len(hashes)
    extra = diagnostics(raw, out, hashes)
    results = tables(raw, extra)
    env = environment(root, out, hashes)
    counts = Counter()
    for (job, size, n), d in raw.items():
        r = d["rust"]
        counts["samples"] += len(r["samples"])
        counts["commits"] += r["revision"] - 1
        counts["requests"] += r["requests"]
        if job == "dynamic":
            counts["accepted"] = sum(v["value"][1] for v in r["samples"])
            counts["rejected"] = len(r["samples"]) - counts["accepted"]
    counts["asheet_requests_only"] = counts.pop("requests")
    summary = dict(
        model_calls=0,
        formal_trials=0,
        paired_jobs=len(raw),
        primary_captures=primary_count,
        diagnostic_captures=len(hashes) - primary_count,
        primary_per_path=counts,
        diagnostics=extra,
        environment=env,
    )
    (dest / "verified.json").write_text(
        json.dumps(summary, indent=2, ensure_ascii=False) + "\n",
        encoding="utf8",
    )
    with (dest / "times.csv").open("w", encoding="utf8", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=list(results[0]), lineterminator="\n")
        writer.writeheader()
        writer.writerows(results)
    with ZipFile(dest / "raw.zip", "w", ZIP_DEFLATED) as z:
        for name in ["plans.json", *hashes]:
            z.write(out / name, name)
    lines = [
        "# B2-5 分项计时",
        "",
        "各表按行比较。除标注微秒的重复读取，时间均为毫秒。原生请求列仅用于三条 ASheet 路径，排除独立观察者。详见[测量方法](../README.md)。",
        "",
    ]
    for phase, title in (
        ("cold", "冷启动，3 个新进程的中位数"),
        ("repeat", "同版热读，15 次读取的中位数（微秒）"),
        ("reuse", "同版本复用，累计毫秒"),
        ("filter", "筛选，3 次的中位数"),
        ("publish", "写入，累计毫秒"),
        ("cross", "连续 100 次提交的分段耗时"),
        ("days", "30 个模拟业务日，累计毫秒"),
        ("daily", "单个业务日的读、试算及发布，不含复查"),
        ("diagnostic", "补测：一次提交 10 个单元格，保留主测"),
    ):
        lines += [
            "## " + title,
            "",
            "|项目|规模|" + "|".join(LABELS) + "|原生请求|",
            "|---|" + "---:|" * 7,
        ]
        for r in results:
            if r["phase"] != phase:
                continue

            def fmt(v):
                return f"{v:,.4f}" if v < 1 else f"{v:,.3f}" if v < 100 else f"{v:,.2f}"

            lines.append(
                "|"
                + "|".join(
                    [
                        r["workload"],
                        str(r["n"]),
                        *[fmt(r[p]) for p in PATHS],
                        str(r["requests"] or "—"),
                    ]
                )
                + "|"
            )
        lines.append("")
    a, b = extra["cli_dynamic_500_ms"]
    lines.append(
        f"逐次 CLI 的 500 步动态试算主测为 {a:,.2f} 毫秒，期间 Rust 构建短暂重叠。单独补测为 {b:,.2f} 毫秒。两次逐步结果和请求数一致。\n"
    )
    (dest / "tables.md").write_text("\n".join(lines), encoding="utf8")
    print(counts, flush=True)


if __name__ == "__main__":
    if not __debug__:
        raise RuntimeError("assertions required")
    main(*(Path(arg).resolve() for arg in sys.argv[1:]))
