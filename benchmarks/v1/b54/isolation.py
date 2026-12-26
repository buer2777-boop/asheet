"""Windows-only AppContainer validation. Grants apply only to fresh disposable copies."""

import ctypes as c
from ctypes import wintypes as w
from pathlib import Path
import subprocess
import sys
import uuid
import shutil
import os
import tempfile
import json
import win32security
import socket
import time
from fixtures import save

K = c.WinDLL("kernel32", use_last_error=True)
U = c.WinDLL("userenv", use_last_error=True)
P = c.c_void_p


class Capabilities(c.Structure):
    _fields_ = [("sid", P), ("grants", P), ("count", w.DWORD), ("reserved", w.DWORD)]


class Startup(c.Structure):
    _fields_ = [
        ("cb", w.DWORD),
        ("reserved", P),
        ("desktop", P),
        ("title", P),
        ("fields", w.DWORD * 8),
        ("show", w.WORD),
        ("reserved2", w.WORD),
        ("data", P),
        ("handles", P * 3),
        ("attrs", P),
    ]


class Process(c.Structure):
    _fields_ = [("process", P), ("thread", P), ("pid", w.DWORD), ("tid", w.DWORD)]


def ok(v):
    if not v:
        raise c.WinError(c.get_last_error())


def runtime(folder):
    base = Path(sys.base_prefix)
    ignore = shutil.ignore_patterns(
        "__pycache__",
        "test",
        "tests",
        "idlelib",
        "tkinter",
        "turtledemo",
        "site-packages",
    )
    folder.mkdir()
    for p in [base / "python.exe", *base.glob("*.dll")]:
        shutil.copyfile(p, folder / p.name)
    for sub in ["DLLs", "Lib"]:
        shutil.copytree(base / sub, folder / sub, ignore=ignore)
    site = folder / "packages"
    site.mkdir()
    for sub in [
        "numpy",
        "numpy.libs",
        "pandas",
        "pandas.libs",
        "dateutil",
        "pytz",
        "tzdata",
        "six.py",
    ]:
        src = base / "Lib/site-packages" / sub
        if src.is_dir():
            shutil.copytree(src, site / sub, ignore=ignore)
        else:
            shutil.copyfile(src, site / sub)
    (folder / "python313._pth").write_text("Lib\nDLLs\npackages\n.\n")


def run(rt, job, script, broker):
    sid = P()
    profile = "B54." + uuid.uuid4().hex
    hr = U.CreateAppContainerProfile(profile, profile, profile, None, 0, c.byref(sid))
    if hr:
        raise OSError(hr)
    try:
        execute(sid, rt, job, script, broker)
    finally:
        c.windll.advapi32.FreeSid(sid)
        hr = U.DeleteAppContainerProfile(profile)
        if hr:
            raise OSError(hr)


def execute(sid, rt, job, script, broker):
    sidstr = win32security.ConvertSidToStringSid(
        win32security.SID(c.string_at(sid, c.windll.advapi32.GetLengthSid(sid)))
    )
    for d, acl in [(rt, "RX"), (job, "M"), (job.parent / (job.name + "-inputs"), "RX")]:
        subprocess.run(
            ["icacls", str(d), "/grant", "*" + sidstr + ":(OI)(CI)" + acl, "/Q"],
            check=True,
        )
    # No network capabilities. Do not inherit the caller's handles, profile or tokens.
    caps = Capabilities(sid, None, 0, 0)
    size = c.c_size_t()
    K.InitializeProcThreadAttributeList(None, 1, 0, c.byref(size))
    buf = c.create_string_buffer(size.value)
    ok(K.InitializeProcThreadAttributeList(buf, 1, 0, c.byref(size)))
    info = Startup()
    info.cb = c.sizeof(info)
    info.attrs = c.addressof(buf)
    p = Process()
    try:
        ok(
            K.UpdateProcThreadAttribute(
                buf, 0, 0x20009, c.byref(caps), c.sizeof(caps), None, None
            )
        )
        exe = str(rt / "python.exe")
        args = c.create_unicode_buffer(
            subprocess.list2cmdline([exe, "-I", "-B", str(script)])
        )
        env = dict(
            SystemRoot=os.environ["SystemRoot"],
            TEMP=str(job),
            TMP=str(job),
            PATH=str(rt) + ";" + os.environ["SystemRoot"] + "\\System32",
            OPENBLAS_NUM_THREADS="1",
        )
        for k in [
            "USERPROFILE",
            "LOCALAPPDATA",
            "APPDATA",
            "ProgramData",
            "ProgramFiles",
            "windir",
            "SystemDrive",
            "PUBLIC",
            "HOMEDRIVE",
            "HOMEPATH",
            "COMSPEC",
        ]:
            env[k] = os.environ[k]
        block = c.create_unicode_buffer(
            "".join(k + "=" + v + "\0" for k, v in sorted(env.items())) + "\0"
        )
        ok(
            K.CreateProcessW(
                exe,
                args,
                None,
                None,
                False,
                0x08080400,
                block,
                str(job),
                c.byref(info),
                c.byref(p),
            )
        )
        deadline = time.monotonic() + 60
        try:
            while K.WaitForSingleObject(P(p.process), 25) != 0:
                if time.monotonic() > deadline:
                    raise TimeoutError("probe timeout")
                if broker:
                    broker()
        except BaseException:
            K.TerminateProcess(P(p.process), 1)
            raise
        status = w.DWORD()
        ok(K.GetExitCodeProcess(P(p.process), c.byref(status)))
        if status.value:
            raise RuntimeError("probe exit " + hex(status.value))
    finally:
        for handle in [p.thread, p.process]:
            if handle:
                K.CloseHandle(P(handle))
        K.DeleteProcThreadAttributeList(buf)


PROBE = """
from pathlib import Path
import json
import traceback
try:
    report={}
    import pandas as pd
    import sqlite3
    import socket
    report['pandas']=pd.__version__
    report['sqlite']=sqlite3.sqlite_version
    rules=Path('../'+group+'-inputs/rules.md')
    assert 'orders' in rules.read_text(encoding='utf8')
    try:rules.write_text('tamper')
    except PermissionError:report['modify_rules']='denied'
    else:raise AssertionError('writable rules')
    try:
        with socket.create_connection(('127.0.0.1',port),timeout=2):raise AssertionError('loopback accessible')
    except PermissionError:report['loopback']='denied'
    except TimeoutError:report['loopback']='timeout'
    for k,path in private.items():
        try:
            with open(path,'rb') as f:f.read(1)
        except PermissionError:report[k]='denied'
        else:raise AssertionError(k)
    if group=='G1':
        table=pd.read_csv('orders.csv',dtype=str)
        assert table.loc[table.id=='00823147','quantity'].item()=='20'
        table.loc[table.id=='00823147','quantity']='19'
        table.to_csv('candidate.csv',index=False,lineterminator=chr(10))
        Path('candidate.csv').replace('orders.csv')
    if group=='G4':
        db=sqlite3.connect('orders.sqlite')
        assert db.execute("select revenue_cents from computed where id='00823147'").fetchone()==(60000,)
        db.execute("update orders set quantity=19 where id='00823147'")
        db.commit()
        db.close()
    if group=='G6':
        import time
        def ask(op,**kw):
            Path('candidate').write_text(json.dumps(dict(op=op,book='orders',**kw)))
            Path('candidate').replace('request.json')
            while not Path('reply.json').exists():time.sleep(.01)
            v=json.loads(Path('reply.json').read_bytes())
            Path('reply.json').unlink()
            assert v['ok'],v
            return v['result']
        assert ask('read',key='00823147',fields=['revenue'])['rows'][0]['revenue']=='600.00'
        preview=ask('preview',baseRevision=1,changes=[dict(key='00823147',field='quantity',expect='20',set='19')])
        assert ask('commit',baseRevision=1,previewId=preview['previewId'],requestId='sandbox')['revision']==2
        assert ask('read',key='00823147',fields=['revenue'])['rows'][0]['revenue']=='570.00'
        report['host']='read-preview-commit-read'
    Path('report.json').write_text(json.dumps(report))
except Exception:
    Path('error.txt').write_text(traceback.format_exc(),encoding='utf8')
"""


def smoke(lab, out):
    from fixtures import EXE, request
    from oracle import read_csv, read_sql

    results = {}
    with tempfile.TemporaryDirectory(dir=lab) as temp:
        tmp = Path(temp)
        rt = tmp / "runtime"
        runtime(rt)
        for i, g in enumerate(["G1", "G4", "G6"], 1):
            job = tmp / g
            job.mkdir()
            src = lab / "copies" / f"{i:02}"
            forbidden = {
                "answer": str(lab / "1A.json"),
                "other": str(lab / "copies/04/task.txt"),
                "workbook": str(lab / "copies/03/books.sqlite3"),
            }
            inputs = tmp / (g + "-inputs")
            inputs.mkdir()
            for f in src.iterdir():
                if f.name != "books.sqlite3":
                    shutil.copyfile(
                        f, (inputs if f.suffix in [".txt", ".md"] else job) / f.name
                    )
            script = job / "probe.py"
            with socket.socket() as listener:
                listener.bind(("127.0.0.1", 0))
                listener.listen()
                port = listener.getsockname()[1]
                with socket.create_connection(("127.0.0.1", port), timeout=2):
                    listener.accept()[0].close()
                script.write_text(
                    f"private={forbidden!r}\ngroup={g!r}\nport={port}\n" + PROBE,
                    encoding="utf8",
                )
                if g == "G6":
                    home = tmp / "private"
                    home.mkdir()
                    shutil.copyfile(src / "books.sqlite3", home / "books.sqlite3")
                    with subprocess.Popen(
                        [EXE, "session"],
                        env={**os.environ, "ASHEET_HOME": str(home)},
                        stdin=subprocess.PIPE,
                        stdout=subprocess.PIPE,
                    ) as process:

                        def broker():
                            path = job / "request.json"
                            if not path.exists():
                                return
                            q = json.loads(path.read_bytes())
                            path.unlink()
                            assert q["book"] == "orders" and q["op"] in (
                                "read",
                                "preview",
                                "commit",
                            )
                            process.stdin.write(json.dumps(q).encode() + b"\n")
                            process.stdin.flush()
                            (job / "reply.tmp").write_bytes(process.stdout.readline())
                            (job / "reply.tmp").replace(job / "reply.json")

                        run(rt, job, script, broker)
                else:
                    run(rt, job, script, None)
            if (job / "error.txt").exists():
                raise RuntimeError((job / "error.txt").read_text(encoding="utf8"))
            result = json.loads((job / "report.json").read_text())
            if g == "G6":
                assert (
                    request(home, "read", key="00823147", fields=["revenue"])["rows"][
                        0
                    ]["revenue"]
                    == "570.00"
                )
            else:
                rows = (
                    read_csv(job / "orders.csv")
                    if g == "G1"
                    else read_sql(job / "orders.sqlite")
                )
                assert [r[5] for r in rows if r[0] == "00823147"] == [19]
                result["write"] = "verified"
            results[g] = result
    save(out, results)


if __name__ == "__main__":
    smoke(Path(sys.argv[1]).resolve(), Path(sys.argv[2]))
