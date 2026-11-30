#!/usr/bin/env python3
"""REAL OpenCode E2E (no model provider needed): `opencode serve` loads adapters/opencode/isymem-hive.js,
which joins the hive and runs `isymem hive listen --json`. A CLI agent sends; the plugin's listener
receives through the socket; kill -9 of OpenCode makes the listener exit (pidfd) and the session dead.
Shows registration, socket notification, lease renewal by the listener, owner-death exit. Does NOT show
toast rendering (no TUI) or the optional idle wake (needs a model).

  python3 tests/e2e_opencode_real.py --out evidence/audit-v1.1/opencode-real.txt [--lease 6]
"""
from __future__ import annotations

import argparse
import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.request
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from test_isymem_hive import Agent, sent_id  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default="evidence/audit-v1.1/opencode-real.txt")
    ap.add_argument("--lease", type=int, default=6)
    ap.add_argument("--port", type=int, default=4198)
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="hive-oc-"))
    (tmp / "proj" / ".opencode" / "plugin").mkdir(parents=True)
    (tmp / "bin").mkdir()
    shutil.copy(HERE / "adapters" / "opencode" / "isymem-hive.js", tmp / "proj" / ".opencode" / "plugin")
    (tmp / "bin" / "isymem").symlink_to(HERE / "agent_memory.py")
    env = dict(os.environ, PATH=f"{tmp / 'bin'}:{os.environ['PATH']}", ISYMEM_HIVE_DIR=str(tmp / "hive"),
               ISYMEM_STATE_DIR=str(tmp / "state"), ISYMEM_HIVE_NICK="oc-beta", ISYMEM_HIVE_PROJECT="demo",
               ISYMEM_HIVE_LEASE=str(a.lease))
    env.pop("ISYMEM_HIVE_SESSION", None)
    log: list[str] = [f"# Real OpenCode ({subprocess.run(['opencode', '--version'], capture_output=True, text=True).stdout.strip()}) "
                      f"+ ISyMem Hive V1.1, {time.strftime('%Y-%m-%dT%H:%M:%SZ', time.gmtime())}"]
    oc = subprocess.Popen(["opencode", "serve", "--port", str(a.port)], cwd=tmp / "proj", env=env,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        end = time.time() + 60
        while time.time() < end:
            try:
                urllib.request.urlopen(f"http://127.0.0.1:{a.port}/session?directory={tmp / 'proj'}", timeout=2).read()
                break
            except OSError:
                time.sleep(0.5)
        alfa = Agent("alfa", env)
        log.append(alfa.ok("join", "--nick", "alfa", "--project", "demo").strip())
        end = time.time() + 30
        while time.time() < end and "oc-beta" not in alfa.ok("who"):
            time.sleep(0.5)
        log.append(alfa.ok("who").strip())
        mid = sent_id(out := alfa.ok("send", "oc-beta", "hola desde la CLI", "--type", "request"))
        log.append(out.strip())
        time.sleep(1)
        log.append(alfa.ok("receipts", mid).rstrip())
        wait = a.lease * 3 + 2
        time.sleep(wait)  # > 3 lease periods with no hook or command from OpenCode: only the listener renews
        live = {x["nick"]: x["liveness"] for x in json.loads(alfa.ok("who", "--json", "--all"))}
        r = alfa.run("send", "oc-beta", "after three lease periods")
        log.append(f"after {wait}s (lease {a.lease}s): oc-beta liveness={live.get('oc-beta')}; "
                   f"send rc={r['rc']} {r['out'].strip()}")
        procs = subprocess.run(["ps", "-o", "pid,ppid,args", "--ppid", str(oc.pid)], capture_output=True, text=True).stdout
        log.append(procs.rstrip())
        listener = [ln.split()[0] for ln in procs.splitlines() if "hive listen" in ln]
        t0 = time.time()
        os.kill(oc.pid, signal.SIGKILL)
        oc.wait()
        log.append(f"kill -9 opencode pid={oc.pid}")
        if listener:
            lp = int(listener[0])
            while time.time() - t0 < 10 and Path(f"/proc/{lp}").exists() and \
                    Path(f"/proc/{lp}/stat").read_text().split()[2] not in ("Z", "X"):
                time.sleep(0.01)
            log.append(f"listener exited after {time.time() - t0:.3f}s")
        log.append(alfa.ok("who", "--all").strip())
        r = alfa.run("send", "oc-beta", "x")
        log.append(f"send to dead oc-beta: rc={r['rc']} {r['err'].strip()}")
        log.append(alfa.ok("verify").strip())
        alfa.close()
    finally:
        if oc.poll() is None:
            oc.kill()
    text = "\n\n".join(log) + "\n"
    Path(a.out).parent.mkdir(parents=True, exist_ok=True)
    Path(a.out).write_text(text)
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
