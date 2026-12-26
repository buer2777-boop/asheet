from ._protocol import check
from ._session import MAX_BYTES


def pages(call, op, query, groups, reason="script"):
    """M3 history has one entry per revision and no total field."""
    query = dict(query, limit=100, maxBytes=MAX_BYTES - 64)
    seen = set()
    received = 0
    total = query["revision"] if op == "history" else None
    while True:
        page = call(op, reason=reason if not seen else "pagination", **query)
        if op != "history":
            if total is None:
                total = page.get("total")
            check(type(total) is int and total >= 0 and page.get("total") == total)
        for group in groups:
            check(
                isinstance(page.get(group), list)
                and all(isinstance(x, dict) for x in page[group])
            )
        size = sum(len(page[group]) for group in groups)
        if op == "history":
            for i, item in enumerate(page["entries"]):
                check(
                    item.get("revision") == total - received - i
                    and item.get("parent") == total - received - i - 1
                )
        received += size
        check(size <= query["limit"] and received <= total)
        more = received < total
        check(page.get("truncated") is more and "nextCursor" in page)
        cursor = page["nextCursor"]
        if more:
            check(size and isinstance(cursor, str) and cursor and cursor not in seen)
            seen.add(cursor)
            query["cursor"] = cursor
        else:
            check(cursor is None)
        yield page
        if not more:
            return
