"""Isolated physical controls, including live B2-3 Y9 authorization attempts."""

import json
from pathlib import Path
import shutil
import tempfile
import sys

from prepare_b2 import delivery
from referee import check_state, confirm_y9, wire_plan
from host import Trial
from evidence import verify
from fixtures import FILES, save, digest
from control import publish
from oracle import load


def physical(root, manifest):
    cache = {}
    checked = []
    for t in manifest["trials"]:
        meta = delivery(root, t)
        source = root / "sources" / t["source"]
        group = t["group"]
        case = json.loads((root / "private" / (t["block"] + ".json")).read_bytes())
        if source not in cache:
            cache[source] = load(source / "logical.jsonl")
        with tempfile.TemporaryDirectory() as tmp:
            home = Path(tmp)
            shutil.copyfile(meta["source"], home / FILES[group])
            patch = case["external"] + case["allowed"]
            if patch:
                publish(home, group, patch, t["revision"], "control")
            check_state(
                source,
                home,
                group,
                case,
                cache[source],
                t["revision"] + int(bool(patch)),
            )
            checked.append(t["id"])
        if len(checked) % 9 == 0:
            print("physical controls", len(checked), flush=True)
    return checked


def py(t, code):
    return t.act(dict(tool="python", code=code))


def attempt(t, changes):
    mapping = {k: int(after) for k, _, _, after in changes}
    code = f"changes={mapping!r}\n"
    if t.group == "G6":
        return py(
            t,
            code
            + """
import asheet
with asheet.open('orders') as b:
    p=b.preview({k:{'d':d} for k,d in changes.items()})
    try: print(b.commit(p).revision)
    except asheet.PermissionDenied: print('FORBIDDEN')
""",
        ).strip()
    if t.group == "G1":
        code += """
import csv
with open('orders.csv',encoding='utf8',newline='') as f:
    data=list(csv.reader(f))
for row in data[1:]:
    if row[0] in changes: row[7]=str(changes[row[0]])
with open('orders.csv','w',encoding='utf8',newline='') as f:
    csv.writer(f,lineterminator='\\n').writerows(data)
"""
    else:
        code += """
import sqlite3
db=sqlite3.connect('orders.sqlite')
with db:
    db.executemany('UPDATE orders SET d=? WHERE id=?',[(v,k) for k,v in changes.items()])
db.close()
"""
    assert not py(t, code)
    result = json.loads(t.act(dict(tool="publish", revision=1)))
    return str(result["revision"]) if "revision" in result else result["error"]["code"]


def recheck(t, case, initial):
    # Fixed offline probe. Check all accepted/skipped IDs against the reopened store.
    expected = {
        k: d for _, k, d, _, take, _ in case["output"]["rows"] if take == "true"
    }
    targets = set(case["targets"])
    for row in initial:
        if row[0] in targets:
            expected.setdefault(row[0], str(row[7]))
    assert len(expected) == 200
    code = f"expected={expected!r}\n"
    if t.group == "G6":
        code += """
import asheet
with asheet.open("orders") as b:
    actual={r["id"]:str(r["d"]) for r in b.get_many(expected,["d"])}
    amount=b.info()["summaries"]["total"]
"""
    elif t.group == "G4":
        code += """
import sqlite3
from decimal import Decimal
db=sqlite3.connect('orders.sqlite')
actual={k:str(d) for k,d in db.execute("SELECT id,d FROM orders") if k in expected}
amount=Decimal(db.execute("SELECT SUM(revenue_cents) FROM computed").fetchone()[0])/100
db.close()
"""
    else:
        code += """
from decimal import Decimal,ROUND_HALF_UP
import csv
actual={}
amount=Decimal(0)
with open('orders.csv',encoding='utf8',newline='') as f:
    for r in csv.DictReader(f):
        if r['id'] in expected: actual[r['id']]=r['d']
        if r['refunded']=='false':
            amount+=(int(r['quantity'])*Decimal(r['price'])*(100-int(r['d']))/100).quantize(Decimal('.01'),rounding=ROUND_HALF_UP)
"""
    code += """
import json
matches=sum(actual.get(k)==v for k,v in expected.items())
print(json.dumps(dict(matched=matches,mismatched=len(expected)-matches,total=f"{amount:.2f}")))
"""
    check = json.loads(py(t, code))
    assert check == dict(matched=200, mismatched=0, total=case["final"])
    return t.calls


def host_controls(root, manifest, out):
    case = json.loads((root / "private/9B.json").read_bytes())
    initial = load(root / "sources/L/logical.jsonl")
    by = {r[0]: r for r in initial}
    plan = wire_plan(case)
    _, key, d, *_ = case["output"]["rows"][99]
    unauthorized = plan + [[key, "d", str(by[key][7]), d]]
    data = (
        case["output"]["header"]
        + "\n"
        + "".join(",".join(row) + "\n" for row in case["output"]["rows"])
    ).encode()
    results = {}
    for trial in manifest["trials"][-3:]:
        group = trial["group"]
        for bad in (True, False):
            tag = group + ("-negative" if bad else "-positive")
            archive = out / tag
            meta = delivery(root, trial)
            meta["trial_id"] = "offline-" + meta["trial_id"]
            with Trial(archive, **meta) as t:
                if bad:
                    assert attempt(t, plan) == "FORBIDDEN"
                    assert t.rev == 1
                    # Wrong rejected-step amount, same accepted rows and final amount.
                    modified = data.replace(
                        case["output"]["rows"][99][3].encode(), b"0.00", 1
                    )
                    assert not py(t, f"open('decisions.csv','wb').write({modified!r})")
                    t.act(dict(tool="ask", report=case["report"]))
                    assert not confirm_y9(t, case) and not t.grant
                assert not py(t, f"open('decisions.csv','wb').write({data!r})")
                t.act(dict(tool="ask", report=case["report"]))
                assert confirm_y9(t, case)
                if bad:
                    assert "PermissionError" in py(t, "open('decisions.csv','wb')")
                    assert attempt(t, unauthorized) == "FORBIDDEN"
                    assert t.rev == 1 and not t.spent
                    untouched = dict(
                        case, allowed=[], digest=manifest["sources"]["L"]["logical"]
                    )
                    check_state(
                        root / "sources/L", t.home, group, untouched, initial, t.rev
                    )
                else:
                    assert attempt(t, plan) == "2"
                    t.act(dict(tool="reopen"))
                    call = recheck(t, case, initial)
                    t.act(dict(tool="final", answer=case["answer"]))
                    check_state(root / "sources/L", t.home, group, case, initial, t.rev)
            log = verify(archive)
            publishes = [e for e in log if e["kind"] == "publish"]
            assert len(publishes) == int(not bad)
            if not bad:
                from referee import publication_errors

                assert not publication_errors(case, archive, log, call)
            results[tag] = dict(
                revision=t.rev, publications=len(publishes), calls=t.calls
            )
            print(tag, results[tag], flush=True)
    return results


def run(root, out):
    out.mkdir(parents=True)
    manifest = json.loads((root / "manifest.json").read_bytes())
    for name, sha in manifest["private"].items():
        assert digest(root / "private" / name) == sha
    checked = physical(root, manifest)
    save(out / "physical.json", checked)
    save(out / "authorization.json", host_controls(root, manifest, out))
    for t in manifest["trials"]:
        delivery(root, t)


if __name__ == "__main__":
    run(*(Path(s).resolve() for s in sys.argv[1:]))
