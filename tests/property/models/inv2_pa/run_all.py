"""Sequential CrossHair escalation driver (M1, one process at a time).
Usage: run_all.py h002 h004 ...
Level ladder: (len, alpha) -> escalate only while the previous level was
'Confirmed over all paths'."""

import os
import signal
import subprocess
import sys
import time

PY = os.path.expanduser("~/lab-cw/inv1207/vcw/bin/python")
LADDER = [(4, "ab./:#[\\'\n"), (8, "ab./:#[\\'\n"), (8, "ab./-_:#[\\'\n\x00éı"), (16, None)]
T = int(os.environ.get("CH_T", "300"))
os.makedirs("out", exist_ok=True)
for f in sys.argv[1:]:
    for n, alpha in LADDER:
        env = dict(os.environ, PYTHONPATH="src:tests/property", INV2_PA_LEN=str(n))
        if alpha is not None:
            env["INV2_PA_ALPHA"] = alpha
        else:
            env["INV2_PA_ALPHA"] = "*"  # any code point
        tag = f"{f}_L{n}_{'full' if alpha is None else len(alpha)}"
        t0 = time.time()
        p = subprocess.Popen(
            [
                "nice",
                "-n",
                "10",
                PY,
                "-m",
                "crosshair",
                "check",
                "--analysis_kind=asserts",
                "--report_all",
                "--report_verbose",
                "--per_condition_timeout",
                str(T),
                f"crosshair_inv2_pa.{f}",
            ],
            env=env,
            stdout=subprocess.PIPE,
            stderr=subprocess.STDOUT,
            text=True,
            start_new_session=True,
        )
        try:
            out, _ = p.communicate(timeout=T + 300)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGKILL)
            out, _ = p.communicate()
            out += "\nHARD_TIMEOUT"
        open(f"out/ch_{tag}.txt", "w").write(out)
        res = (
            "CONFIRMED"
            if "Confirmed over all paths" in out
            else ("CEX" if "error" in out.lower() and "wasn't able" not in out else "NOT_CONFIRMED")
        )
        line = f"{tag} {res} {time.time() - t0:.0f}s"
        print(line, flush=True)
        open("out/summary.txt", "a").write(line + "\n")
        if res != "CONFIRMED":
            break
