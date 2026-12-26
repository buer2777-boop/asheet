"""Host-only materialization. Always use a fresh directory."""

from fixtures import all_sets, save, packed, digest, PLAN, EXE
from pathlib import Path
import sys
import time
import platform

if __name__ == "__main__":
    if not __debug__ or sys.version_info[:2] != (3, 13):
        raise RuntimeError("Use CPython 3.13 without -O")
    root = Path(sys.argv[1]).resolve()
    root.mkdir(parents=True)
    t = time.monotonic()
    for name, rows in all_sets(root):
        with (root / name / "logical.jsonl").open("xb") as out:
            for r in rows:
                out.write((packed(r) + "\n").encode())
        print(name, len(rows), round(time.monotonic() - t, 2), flush=True)
    save(
        root / "generation.json",
        dict(
            python=platform.python_version(),
            engine=digest(EXE),
            spec=digest(PLAN),
            seeds=[26122601, 26122602, 26122603, 26122608],
            seconds=time.monotonic() - t,
        ),
    )
