"""Windows AppContainer. The only inherited handles are stdin, output and G6's request pipe."""

import ctypes as c
from ctypes import wintypes as w
from contextlib import ExitStack, contextmanager
import msvcrt
import os
from pathlib import Path
import shutil
import subprocess
import sys
import time
import uuid
from concurrent.futures import ThreadPoolExecutor

import win32job
import win32security

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]
sys.path.insert(1, str(HERE.parent / "b54"))
from isolation import K, U, P, Capabilities, Process, Startup, ok, runtime  # noqa: E402


def prepare(rt, group):
    runtime(rt)
    if group == "G6":
        pkg = rt / "packages/asheet"
        pkg.mkdir()
        for module in ("__init__", "_book", "_pages", "_protocol"):
            shutil.copyfile(ROOT / f"python/asheet/{module}.py", pkg / f"{module}.py")
        shutil.copyfile(HERE / "guest.py", pkg / "_session.py")


@contextmanager
def profile(rt, job, inputs):
    sid = P()
    name = "B2." + uuid.uuid4().hex
    hr = U.CreateAppContainerProfile(name, name, name, None, 0, c.byref(sid))
    if hr:
        raise OSError(hr)
    try:
        value = win32security.SID(c.string_at(sid, c.windll.advapi32.GetLengthSid(sid)))
        principal = "*" + win32security.ConvertSidToStringSid(value)
        for path, acl in ((rt, "RX"), (job, "M"), (inputs, "RX")):
            subprocess.run(
                ["icacls", str(path), "/grant", principal + ":(OI)(CI)" + acl, "/Q"],
                check=True,
                capture_output=True,
            )
        yield sid
    finally:
        c.windll.advapi32.FreeSid(sid)
        hr = U.DeleteAppContainerProfile(name)
        if hr:
            raise OSError(hr)


def _launch(sid, rt, job, script, handles):
    # Create suspended. Assign a kill-on-close job before running any guest code.
    caps = Capabilities(sid, None, 0, 0)
    size = c.c_size_t()
    K.InitializeProcThreadAttributeList(None, 2, 0, c.byref(size))
    buf = c.create_string_buffer(size.value)
    ok(K.InitializeProcThreadAttributeList(buf, 2, 0, c.byref(size)))
    info = Startup()
    info.cb = c.sizeof(info)
    info.attrs = c.addressof(buf)
    info.fields[7] = 0x100  # STARTF_USESTDHANDLES
    info.handles[:] = [handles[0], handles[1], handles[1]]
    allowed = (P * len(handles))(*handles)
    p = Process()
    try:
        for key, val in ((0x20009, caps), (0x20002, allowed)):
            ok(
                K.UpdateProcThreadAttribute(
                    buf, 0, key, c.byref(val), c.sizeof(val), None, None
                )
            )
        exe = str(rt / "python.exe")
        args = c.create_unicode_buffer(
            subprocess.list2cmdline([exe, "-I", "-B", "-X", "utf8", "-u", str(script)])
        )
        env = {
            k: os.environ[k]
            for k in (
                "SystemRoot",
                "windir",
                "SystemDrive",
                "USERPROFILE",
                "APPDATA",
                "LOCALAPPDATA",
                "ProgramData",
                "ProgramFiles",
                "PUBLIC",
                "COMSPEC",
                "HOMEDRIVE",
                "HOMEPATH",
            )
        }
        env.update(
            TEMP=str(job),
            TMP=str(job),
            PATH=str(rt) + ";" + os.environ["SystemRoot"] + "\\System32",
            OPENBLAS_NUM_THREADS="1",
        )
        if len(handles) == 3:
            env["B2_WRITE"] = str(handles[2])
        block = c.create_unicode_buffer(
            "".join(k + "=" + v + "\0" for k, v in sorted(env.items())) + "\0"
        )
        for handle in handles:
            os.set_handle_inheritable(handle, True)
        ok(
            K.CreateProcessW(
                exe,
                args,
                None,
                None,
                True,
                0x08080404,
                block,
                str(job),
                c.byref(info),
                c.byref(p),
            )
        )
        return p
    finally:
        for handle in handles:
            os.set_handle_inheritable(handle, False)
        K.DeleteProcThreadAttributeList(buf)


def _pipe(stack):
    r, w_fd = os.pipe()
    return stack.enter_context(os.fdopen(r, "rb")), stack.enter_context(
        os.fdopen(w_fd, "wb")
    )


def run(sid, rt, job, script, output, deadline, broker=None):
    with ExitStack() as stack:
        child_in, reply = _pipe(stack)
        child_out = stack.enter_context(output.open("xb"))
        files = [child_in, child_out]
        if broker:
            requests, child_write = _pipe(stack)
            files.append(child_write)
        else:
            reply.close()
        group = win32job.CreateJobObject(None, "B2." + uuid.uuid4().hex)
        stack.callback(group.Close)
        key = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(group, key)
        limits["BasicLimitInformation"].update(
            ActiveProcessLimit=1, LimitFlags=0x2000 | 0x8 | 0x100
        )
        limits["ProcessMemoryLimit"] = 2 << 30
        win32job.SetInformationJobObject(group, key, limits)
        proc = _launch(
            sid, rt, job, script, [msvcrt.get_osfhandle(f.fileno()) for f in files]
        )
        process = P(proc.process)
        stack.callback(K.CloseHandle, process)
        stack.callback(K.CloseHandle, P(proc.thread))
        pool = stack.enter_context(ThreadPoolExecutor(max_workers=1))
        task = None
        try:
            win32job.AssignProcessToJobObject(group, proc.process)
            for f in files:
                f.close()
            if broker:
                task = pool.submit(broker, requests, reply)
            if K.ResumeThread(P(proc.thread)) == -1:
                raise c.WinError(c.get_last_error())
            while K.WaitForSingleObject(process, 20) != 0:
                if task and task.done():
                    task.result()
                if time.monotonic() >= deadline or output.stat().st_size > 64 << 20:
                    raise TimeoutError("script budget exhausted")
            status = w.DWORD()
            ok(K.GetExitCodeProcess(process, c.byref(status)))
            if task:
                task.result()
            return status.value
        finally:
            for f in files:
                f.close()
            K.TerminateProcess(process, 1)
            K.WaitForSingleObject(process, 5000)
