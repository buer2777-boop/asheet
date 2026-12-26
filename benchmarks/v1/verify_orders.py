"""Offline checks only. No model calls or credentials."""

import csv
import io
import re
import tempfile
from pathlib import Path
from common import HERE, cli, money

source = (HERE / "orders.asheet").read_text(encoding="utf8")
prefix, data = source.split("@data\n")
body, formula = data.split("@formula\n")
base = list(csv.reader(io.StringIO(body)))
ids = [
    int(i)
    for row in (HERE / "TRIALS-54.md").read_text(encoding="utf8").splitlines()
    if re.match(r"^\|[1-9][AB] ", row)
    for i in row.split("|")[2:5]
]
assert ids == list(range(1, 55))
cases = [
    ("base", {}, 310014),
    ("3A", {2: 18}, 304014),
    ("3B", {8: -3}, 308514),
    ("4A", {5: 25}, 292014),
    ("4B", {7: (5, 0)}, 310015),
    ("5A", {2: (5, 5), 5: (5, 15), 10: (5, 5)}, 298014),
    ("5B", {3: 6, 7: 6}, 313027),
    ("6A", {2: 19, 4: 11}, 312014),
    ("6B-start", {2: 18, 4: 11}, 309014),
    ("6B-end", {4: 11}, 315014),
    ("7A", {3: 18}, 349014),
    ("8A", {2: 21}, 313014),
    ("8B", {2: 18, 4: 11}, 309014),
    ("9A", {2: 19, 6: (6, "false"), 10: 10}, 377014),
]
with tempfile.TemporaryDirectory() as folder:
    home = Path(folder)
    path = home / "orders.asheet"
    for label, patch, expected in cases:
        rows = [row.copy() for row in base]
        values = {}
        for row in rows:
            idx = int(row[0])
            if idx in patch:
                v = patch[idx]
                col, value = v if isinstance(v, tuple) else (3, v)
                row[col] = str(value)
            numerator = int(row[3]) * int(row[4].replace(".", "")) * (100 - int(row[5]))
            values[row[0]] = (
                0
                if row[6] == "true"
                else (-1 if numerator < 0 else 1) * ((abs(numerator) + 50) // 100)
            )
        assert sum(values.values()) == expected, label
        path.write_text(
            prefix
            + "@data\n"
            + "".join(",".join(row) + "\n" for row in rows)
            + "@formula\n"
            + formula,
            encoding="utf8",
            newline="",
        )
        result = cli(home, "calculate", path)
        assert result["summary"]["total"] == money(expected)
        assert {r["id"]: r["revenue"] for r in result["rows"]} == {
            k: money(v) for k, v in values.items()
        }
        print(label, money(expected))
