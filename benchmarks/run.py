"""Run from repository root after building the measure example. Requires psutil."""
import subprocess, time, psutil, statistics, platform, hashlib
from pathlib import Path
exe=Path("target/release/examples/measure.exe")
print(platform.platform(),platform.processor(),subprocess.check_output(["rustc","-V"],text=True).strip())
print("Cargo.lock SHA256",hashlib.sha256(Path("Cargo.lock").read_bytes()).hexdigest())
print("n workload mode pure_us_med/p95 parse_us_med/p95 full_us_med/p95 peak_bytes integer fixed division wide alignment")
for n in [100,10000,100000]:
    for workload in ["sales","count","wide","gap"]:
        for mode in ["reference","auto"]:
            p=psutil.Popen([str(exe),str(n),mode,workload],stdout=subprocess.PIPE,text=True)
            peak=0
            while p.poll() is None:
                try:
                    peak=max(peak,p.memory_info().peak_wset)
                except psutil.NoSuchProcess:
                    break
                time.sleep(.003)
            assert p.wait()==0
            data=[list(map(int,l.split())) for l in p.stdout][3:]
            assert len(data)==30
            def report(i):
                a=sorted(r[i] for r in data)
                return f"{statistics.median(a)}/{a[28]}"
            print(n,workload,mode,report(0),report(1),report(2),peak,*data[-1][3:],flush=True)
