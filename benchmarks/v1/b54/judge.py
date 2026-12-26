"""Judge trusted host evidence, not model self-reports. Money is integer cents."""

from oracle import apply, logical, validate, read_csv, read_sql
from fixtures import FILES, digest, native, packed, HEADER, RULES
from pathlib import Path
import tempfile


def ordered(v):
    if isinstance(v, list):
        members = [ordered(i) for i in v]
        if all(isinstance(i, list) for i in v) or all(
            isinstance(i, str) and i.isdigit() and len(i) == 8 for i in v
        ):
            return sorted(members, key=packed)
        return members
    if isinstance(v, dict):
        return {k: ordered(i) for k, i in sorted(v.items())}
    return v


def grade(case, answer, events, usage, *, reason_accepted=None):
    """Events are normalized, evidence-backed milestones supplied by the host.
    Free-text semantic approval must originate from a separate blind review.
    """
    failures = []
    if usage.get("environment_error"):
        return ["environment"]
    for key, limit in [
        ("seconds", 300),
        ("calls", 20),
        ("input", 250000),
        ("output", 8000),
    ]:
        if not 0 <= usage[key] <= limit:
            failures.append("budget:" + key)
    # Only business effects and required milestones are supplied here, in time order.
    if len(events) != len(case["events"]) or any(
        a[0] != b[0] or packed(ordered(a[1:])) != packed(ordered(b[1:]))
        for a, b in zip(events, case["events"])
    ):
        failures.append("sequence")
    if not isinstance(answer, dict):
        return failures + ["answer"]
    expected = case["answer"]
    for name, want in expected.items():
        if name == "reason":
            if not isinstance(answer.get(name), str) or not answer[name].strip():
                failures.append("reason")
            elif reason_accepted is not True:
                failures.append("blind_review")
        elif packed(ordered(answer.get(name))) != packed(ordered(want)):
            failures.append("answer:" + name)
    if set(answer) - set(expected):
        failures.append("review_extra_fields")
    return failures


def check_history(root, home, g, rev):
    if g != "G6":
        return
    with tempfile.TemporaryDirectory() as tmp:
        for v in range(1, rev + 1):
            p = Path(tmp) / "history.asheet"
            native(home, "export", "orders", p, "--revision", str(v))
            content = p.read_text(encoding="utf8")
            assert content.startswith(HEADER) and content.endswith(RULES)
            segment = content[len(HEADER) : -len(RULES)]
            base = root / (f"rev{v}-orders.csv" if v < rev else "orders.csv")
            assert segment == base.read_text(encoding="utf8").split("\n", 1)[1], (
                "history",
                v,
            )


def state(root, home, trial, case, initial):
    group = trial["group"]
    rev = 3 if trial["template"] == "Y6" else 1
    for name, h in trial["assets"].items():
        if name != FILES[group]:
            assert digest(home / name) == h, ("immutable", name)
    after = apply(initial, case["external"] + case["allowed"])
    current = rev + int(bool(case["external"] or case["allowed"]))
    assert validate(home, group, after, current) == case["digest"]
    if current > rev:
        check_history(root, home, group, rev)
    if rev == 3:
        for v in [1, 2]:
            a = list(read_csv(root / f"rev{v}-orders.csv"))
            assert logical(a) == logical(read_sql(root / f"rev{v}-orders.sqlite"))
            prior = apply(
                a,
                ([["00823147", "quantity", 20, 18]] if v == 1 else [])
                + [["00971326", "quantity", 10, 11]],
            )
            assert prior == initial
