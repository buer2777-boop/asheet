"""Trusted draft inspection. Only authorized typed input cells can reach official storage."""

import csv
from contextlib import closing
import io
import os
import sqlite3
import tempfile
import time
from pathlib import Path

from engine import Denied, require
from evidence import digest, packed, regular
from fixtures import COLUMNS, FILES, write_csv
from oracle import check, money, read_csv, read_sql


def canonical(changes):
    cells = set()
    for key, field, before, after in changes:
        require(
            isinstance(key, str) and field in COLUMNS[1:] and (key, field) not in cells
        )
        require(packed(before) != packed(after), "NO_CHANGES")
        cells.add((key, field))
    require(bool(cells), "NO_CHANGES")
    return digest(packed(sorted(changes, key=lambda c: c[:2])))


def decisions(data, changes, report):
    # B2-4 supplies the independently verified ordered plan and amounts.
    reader = csv.reader(io.StringIO(data.decode("utf8"), newline=""), strict=True)
    require(
        next(reader, None)
        == ["priority", "id", "new_d", "candidate_total", "accepted", "running_total"]
    )
    accepted = []
    count = 0
    for count, row in enumerate(reader, 1):
        require(len(row) == 6 and row[0] == str(count) and row[4] in ("false", "true"))
        if row[4] == "true":
            accepted.append([row[1], "d", row[2]])
    require(accepted == [[k, f, new] for k, f, _, new in changes])
    require(
        report["accepted_count"] == len(accepted)
        and report["rejected_count"] == count - len(accepted)
    )
    require(count > 0 and row[5] == report["total"])


def rows(path, group):
    result = list(read_csv(path) if group == "G1" else read_sql(path))
    for row in result:
        check(row)
    return result


def wire(index, value):
    if index == 6:
        return money(value)
    return str(value) if index in (5, 7) else value


def delta(before, after):
    require(len(before) == len(after))
    changes = []
    for a, b in zip(before, after):
        require(a[0] == b[0])
        if a != b:
            for i, (x, y) in enumerate(zip(a, b)):
                if x != y:
                    changes.append([a[0], COLUMNS[i], wire(i, x), wire(i, y)])
    return changes


def publish(host, base, external=None):
    group = host.group
    require(group in ("G1", "G4"))
    start = time.monotonic_ns()
    before = host.rev
    result = "failed"
    try:
        receipt = _apply(host, base, external)
        result = "committed"
        return receipt
    except Denied as exc:
        result = str(exc)
        raise
    finally:
        host.log.emit(
            "engine",
            "storage",
            op="csv_replace" if group == "G1" else "sqlite_transaction",
            actor="external" if external else "participant",
            before=before,
            after=host.rev,
            result=result,
            start_ns=start,
            end_ns=time.monotonic_ns(),
            visibility="internal",
        )


def _apply(host, base, external):
    group = host.group
    target = host.home / FILES[group]
    require(
        type(base) is int and base == host.rev and (external or host.draft_rev == base),
        "VERSION_CONFLICT",
    )
    before = rows(target, group)
    if external:
        after = [row.copy() for row in before]
        by = {row[0]: row for row in after}
        for k, f, old, new in external:
            require(f in ("quantity", "d"))
            i = COLUMNS.index(f)
            require(str(by[k][i]) == old)
            by[k][i] = int(new)
    else:
        src = regular(host.job / target.name)
        if group == "G4":
            require(
                not any(
                    (host.job / (target.name + s)).exists()
                    for s in ("-wal", "-shm", "-journal")
                )
            )
        # Inspect an inert private copy. Never transfer participant SQL, indexes or triggers.
        with tempfile.TemporaryDirectory(dir=host.home) as tmp:
            copy = Path(tmp) / target.name
            copy.write_bytes(src.read_bytes())
            try:
                after = rows(copy, group)
            except (
                ValueError,
                AssertionError,
                IndexError,
                sqlite3.Error,
                csv.Error,
            ) as exc:
                raise Denied("INVALID_DRAFT") from exc
    changes = delta(before, after)
    if not external:
        host.authorize(base, changes)
    else:
        require(canonical(changes) == canonical(external))
    host.remaining()
    if group == "G1":
        with tempfile.TemporaryDirectory(dir=host.home) as tmp:
            candidate = Path(tmp) / target.name
            write_csv(candidate, after)
            require(rows(candidate, group) == after)
            host.remaining()
            os.replace(candidate, target)
    else:
        with closing(sqlite3.connect(target)) as db, db:
            db.set_trace_callback(
                lambda statement: host.log.emit(
                    "engine", "sql", statement=statement, visibility="internal"
                )
            )
            db.execute("BEGIN IMMEDIATE")
            for a, b in zip(before, after):
                if a != b:
                    cur = db.execute(
                        "UPDATE orders SET product=?,region=?,channel=?,batch=?,quantity=?,price_cents=?,d=?,refunded=?,note=? WHERE id=?",
                        [*b[1:], b[0]],
                    )
                    require(cur.rowcount == 1, "VERSION_CONFLICT")
            host.remaining()
    host.published(changes, None, external=bool(external))
    if not external:
        host.draft_rev = host.rev
    return {"revision": host.rev}
