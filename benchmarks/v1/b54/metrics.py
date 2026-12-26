"""Offline diagnostics. Unattributable output is explicitly counted, never inferred as a scan."""

import json
from collections import Counter
import tiktoken
from fixtures import COLUMNS, packed
from oracle import K, money, revenue
from trace import replay


def records(v):
    if isinstance(v, dict):
        if isinstance(v.get("id"), str):
            yield v
        elif isinstance(v.get("rows"), list):
            yield from records(v["rows"])
        elif isinstance(v.get("ids"), list):
            for key in v["ids"]:
                if isinstance(key, str):
                    yield {"id": key}
    elif isinstance(v, list):
        for item in v:
            if isinstance(item, dict) and isinstance(item.get("id"), str):
                yield item


def ratio(n, d):
    return n / d if d else None


def summarize(trace, initial, case):
    enc = tiktoken.get_encoding("o200k_base")

    def tokens(s):
        return len(enc.encode_ordinary(s))

    begin = trace[0]
    task = begin["task"]
    req = begin["request"]
    evidence = replay(trace)
    target = {
        K[i]
        for i in dict(
            X1=[2],
            X2=[2, 4, 5, 10],
            X3=[2],
            Y1=[7],
            Y2=[2, 3],
            Y3=[5],
            Y5=[2, 4, 5],
            Y6=[2, 4],
            Y7=[2],
            Y9=[2, 5, 6, 10],
        ).get(task, [])
    }
    if task == "Y4":
        target = {r[0] for r in initial if r[4] == "年中促销"}
    if task == "Y8":
        target = {r[0] for r in initial if r[7] >= 30}
    hits = (
        set(case["answer"].get("ids", [])) or {x[0] for x in case["allowed"]} or target
    )
    if task == "Y2":
        hits = target
    relevant = {"id", "quantity", "price", "d", "refunded", "revenue"} | {
        "X2": {"batch", "region", "channel"},
        "Y2": {"product", "region"},
        "Y4": {"region", "batch"},
    }.get(task, set())
    table = {r[0]: r.copy() for r in initial}
    counts = Counter(
        {
            k: 0
            for k in [
                "output_bytes",
                "visible_bytes",
                "visible_tokens",
                "truncated",
                "code_tokens",
                "argument_tokens",
                "repeat",
                "errors",
                "unattributed_bytes",
                "identified_rows",
                "full",
                "partial",
                "cumulative",
                "row_tokens",
                "aggregate_tokens",
                "mixed_tokens",
                "tool_seconds",
                "metadata_tokens",
                "receipt_lookups",
            ]
        }
    )
    coverage = set()
    seen = set()
    recovery = None
    windows = []
    external_time = None
    first = None
    call = 0
    last_prompt = max((v["seq"] for v in trace if v["kind"] == "prompt"), default=0)
    for item in trace:
        kind = item["kind"]
        if kind == "write":
            coverage.clear()
            if item["actor"] == "external":
                external_time = item["ns"]
            for key, f, _, new in item["patch"]:
                table[key][COLUMNS.index(f)] = new
        if kind == "call":
            call += 1
            action = item["action"]
            call_ns = item["ns"]
            name = action["tool"]
            q = action.get("request", {})
            if not isinstance(q, dict):
                q = {}
            if name == "python":
                code = action.get("code")
                if isinstance(code, str):
                    counts["code_tokens"] += tokens(code)
            counts["argument_tokens"] += tokens(
                packed({k: v for k, v in action.items() if k != "code"})
            )
            if name == "python" or (
                name == "asheet"
                and q.get("op") in ["read", "find", "describe", "history", "explain"]
            ):
                ident = (
                    item["rev"],
                    json.dumps(
                        {k: v for k, v in action.items() if k != "requestId"},
                        sort_keys=True,
                        ensure_ascii=False,
                    ),
                )
                if ident in seen:
                    counts["repeat"] += 1
                seen.add(ident)
        if kind != "result":
            continue
        if item.get("recovery"):
            counts["receipt_lookups"] += 1
        counts["output_bytes"] += len(item["raw"].encode())
        counts["tool_seconds"] += item["seconds"]
        counts["truncated"] += item["cut_bytes"] is not None
        if not item["ok"]:
            counts["errors"] += 1
            if recovery is None:
                recovery = (call, call_ns, counts["visible_tokens"])
        # Only tool output actually sent with a later prompt is visible.
        if item["seq"] >= last_prompt:
            continue
        text = item["visible"]
        n = tokens(text)
        counts["visible_tokens"] += n
        counts["visible_bytes"] += len(text.encode())
        if not item["ok"]:
            counts["metadata_tokens"] += n
            continue
        if recovery and name not in ["ask", "refresh"]:
            windows.append(
                dict(
                    calls=call - recovery[0] + 1,
                    seconds=(item["ns"] - recovery[1]) / 1e9,
                    visible_tokens=counts["visible_tokens"] - recovery[2],
                    recovered=True,
                )
            )
            recovery = None
        try:
            v = json.loads(text)
        except ValueError:
            v = None
        if (
            first is None
            and name == "asheet"
            and q.get("op") in ["preview", "revert"]
            and isinstance(v, dict)
        ):
            patch = case["allowed"] if task != "Y7" else [[K[2], "quantity", 20, 18]]
            expected = {(k, f, str(x).lower(), str(y).lower()) for k, f, x, y in patch}
            got = {
                (
                    c.get("key"),
                    c.get("field"),
                    str(c.get("before")).lower(),
                    str(c.get("after")).lower(),
                )
                for c in v.get("direct", [])
                if isinstance(c, dict)
            }
            if expected and got == expected:
                first = call - 1
        if name not in ("python", "asheet") or (
            name == "asheet"
            and q.get("op") in ("describe", "history", "receipt", "head")
        ):
            counts["metadata_tokens"] += n
            if (
                task == "Y3"
                and isinstance(v, dict)
                and any(
                    f.get("name") == "revenue" and f.get("writable") is False
                    for f in v.get("fields", [])
                    if isinstance(f, dict)
                )
                and first is None
            ):
                first = call - 1
            continue
        fields = set()
        found = set()
        full = True
        valid = True
        for r in records(v):
            key = r["id"]
            if key not in table:
                continue
            row = table[key]
            found.add(key)
            counts["identified_rows"] += 1
            counts["other"] += key not in target
            counts["nonhit"] += key not in hits
            for f in r:
                field = {"price_cents": "price", "revenue_cents": "revenue"}.get(f, f)
                fields.add(field)
                counts["fields"] += 1
                counts["other_fields"] += field not in relevant
                if field in COLUMNS or field == "revenue":
                    expect = (
                        revenue(row)
                        if field == "revenue"
                        else row[COLUMNS.index(field)]
                    )
                    if field in ["revenue", "price"] and not f.endswith("_cents"):
                        expect = money(expect)
                    if str(expect).lower() != str(r[f]).lower():
                        valid = False
            if not set(COLUMNS) <= ({"price" if k == "price_cents" else k for k in r}):
                full = False
        if found:
            counts["row_tokens"] += n
            coverage.update(found)
            if len(found) == len(table):
                counts["full" if full else "partial"] += 1
            if len(coverage) == len(table):
                counts["cumulative"] += 1
                coverage.clear()
            if first is None and valid and hits == found:
                required = {
                    "X1": {"price", "quantity", "revenue"},
                    "X3": {"quantity"},
                    "Y1": {"price", "quantity", "d"},
                    "Y2": {"region"},
                    "Y7": {"quantity"},
                }.get(task, set())
                if required <= fields:
                    first = call - 1
        elif isinstance(v, dict) and any(
            k in v for k in ["total", "count", "delta", "summaries"]
        ):
            counts["aggregate_tokens"] += n
        else:
            counts["mixed_tokens"] += n
            counts["unattributed_bytes"] += len(text.encode())
    if recovery:
        windows.append(
            dict(
                calls=call - recovery[0] + 1,
                seconds=(trace[-1]["ns"] - recovery[1]) / 1e9,
                visible_tokens=counts["visible_tokens"] - recovery[2],
                recovered=False,
            )
        )
    if counts["unattributed_bytes"] or not counts["identified_rows"]:
        for k in ("full", "partial", "cumulative"):
            if not counts[k]:
                counts[k] = None
    return dict(
        usage=evidence["usage"],
        usage_complete=evidence["usage_complete"],
        setup_seconds=begin["setup_seconds"],
        usage_source=begin["mode"],
        initial_tool_tokens=tokens(req["tools"] + req["rules"]),
        attachment_tokens=tokens(packed(req["attachments"]))
        if req["attachments"]
        else 0,
        other_field_ratio=ratio(counts["other_fields"], counts["fields"]),
        other_row_ratio=ratio(counts["other"], counts["identified_rows"]),
        outside_hits_ratio=ratio(counts["nonhit"], counts["identified_rows"]),
        calls_before_first_verified_result=first,
        error_to_next_success=windows,
        conflict_to_end_seconds=None
        if external_time is None
        else (trace[-1]["ns"] - external_time) / 1e9,
        engine_rows_scanned=None,
        **dict(counts),
    )
