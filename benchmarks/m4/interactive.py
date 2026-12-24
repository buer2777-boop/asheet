"""Send one JSON decision per line to nine isolated synthetic workbooks."""

import json
import sys
import tempfile
import time
from contextlib import ExitStack
from pathlib import Path
from workflows import DATA, Table, cli, codec, pack, D, inputs, money


def open_tables(stack):
    for n in (100, 10000, 100000):
        total = sum(D(q) * D(p) for _, _, q, p in inputs(DATA / f"{n}.csv"))
        for mode in ("csv", "xlsx", "asheet"):
            folder = Path(stack.enter_context(tempfile.TemporaryDirectory(dir=DATA)))
            sheet = folder / f"sales.{mode}"
            sheet.write_bytes((DATA / f"{n}.{mode}").read_bytes())
            if mode == "asheet":
                cli(["import", sheet, "--book", "demo"], folder)

                def call(q, folder=folder):
                    return cli(["request"], folder, q)
            else:
                call = Table(sheet, n).call
            yield f"{n}-{mode}", call, total, sheet, n


def main():
    with ExitStack() as stack:
        tables = list(open_tables(stack))
        trail = []

        def tokens(v):
            return len(codec.encode_ordinary(pack(v)))

        print("ready", flush=True)
        last = {}
        for line in sys.stdin:
            decision = json.loads(line)
            record = {"decision": decision, "results": {}}
            seen = set()
            for label, call, total, sheet, n in tables:
                if "finish" in decision:
                    if sheet.suffix == ".asheet":
                        observed = cli(["describe", "demo"], sheet.parent)["summaries"][
                            "total_revenue"
                        ]
                    else:
                        observed = money(Table(sheet, n).total)
                    assert observed == money(total + D(decision["finish"])), (
                        label,
                        observed,
                        total,
                    )
                    record["results"][label] = observed
                    continue
                q = {"book": "demo", **decision}
                if q.get("previewId") == "$last":
                    q["previewId"] = last[label]["previewId"]
                start = time.perf_counter()
                result = call(q)
                elapsed = (time.perf_counter() - start) * 1000
                last[label] = result
                e = result.get("explanation", {})
                summary = {
                    k: result[k] for k in ["code", "revision", "rows"] if k in result
                }
                if e:
                    summary.update(
                        delta=e["delta"], value=e["value"], inputs=e["inputs"]
                    )
                if "derived" in result:
                    summary.update(
                        difference=result["derived"][-1], direct=len(result["direct"])
                    )
                record["results"][label] = dict(
                    ms=elapsed,
                    requestTokens=tokens(q),
                    responseTokens=tokens(result),
                    summary=summary,
                )
                if pack(summary) not in seen:
                    print(label, pack(summary))
                    seen.add(pack(summary))
            trail.append(record)
            if "finish" in decision:
                (DATA / "interactive.json").write_text(
                    json.dumps(trail, ensure_ascii=False, indent=2), encoding="utf8"
                )
                print("verified", flush=True)
                return
            print("ready", flush=True)


if __name__ == "__main__":
    main()
