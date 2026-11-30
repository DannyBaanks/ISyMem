#!/usr/bin/env python3
"""Reproducible Hive benchmark: N simulated agents (real processes), each with a socket listener,
all sending concurrently. Measures lost messages, notification latency, CLI send latency,
throughput, listener memory and idle CPU, and unnecessary wakes.

  python3 bench/hive_bench.py --agents 10 --per-agent 10
  python3 bench/hive_bench.py --agents 20 --per-agent 10 --out bench/results-20.json
"""
from __future__ import annotations

import argparse
import json
import os
import random
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from test_isymem_hive import Agent  # noqa: E402


def proc_cpu_rss(pid: int) -> tuple[float, int]:
    stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    ticks = os.sysconf("SC_CLK_TCK")
    cpu = (int(stat[11]) + int(stat[12])) / ticks
    rss = 0
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            rss = int(line.split()[1])
    return cpu, rss


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] if xs else None


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", type=int, default=10)
    ap.add_argument("--per-agent", type=int, default=10)
    ap.add_argument("--idle-seconds", type=float, default=10)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    tmp = Path(tempfile.mkdtemp(prefix="hive-bench-"))
    env = dict(os.environ, ISYMEM_HIVE_DIR=str(tmp / "hive"), ISYMEM_STATE_DIR=str(tmp / "state"),
               ISYMEM_HIVE_RATE="100000", HOME=str(tmp / "home"))
    (tmp / "home").mkdir()
    agents = []
    t0 = time.time()
    for i in range(a.agents):
        ag = Agent(f"a{i:02d}", env)
        ag.ok("join", "--nick", ag.name, "--project", "bench")
        agents.append(ag)
    join_s = time.time() - t0
    listeners = {}
    for ag in agents:
        log = tmp / f"{ag.name}.log"
        listeners[ag.name] = (ag.spawn(log, "listen", "--json"), log)
    for name, (pid, log) in listeners.items():
        end = time.time() + 10
        while time.time() < end and not (log.exists() and '"listening"' in log.read_text()):
            time.sleep(0.02)
    rng = random.Random(42)
    plan = {ag.name: [rng.choice([o.name for o in agents if o is not ag]) for _ in range(a.per_agent)] for ag in agents}
    send_lat, errors, sent = [], [], {}
    lock = threading.Lock()

    def worker(ag):
        for j, to in enumerate(plan[ag.name]):
            s = time.time()
            r = ag.run("send", to, f"bench {ag.name}->{to} #{j}", "--json")
            d = time.time() - s
            with lock:
                if r["rc"] != 0:
                    errors.append(r["err"])
                else:
                    res = json.loads(r["out"])
                    sent[res["id"]] = to
                    send_lat.append(d)
    t1 = time.time()
    ths = [threading.Thread(target=worker, args=(ag,)) for ag in agents]
    [t.start() for t in ths]
    [t.join() for t in ths]
    wall = time.time() - t1
    time.sleep(0.5)
    # notification latency from listener logs
    import isymem_hive as hv  # noqa: E402
    os.environ["ISYMEM_HIVE_DIR"] = env["ISYMEM_HIVE_DIR"]
    created = {}
    for d in (tmp / "hive" / "mailboxes").iterdir():
        for m in hv.iter_msgs(d.name):
            created[m["id"]] = m["created_ts"]
    notify_lat, seen_events = [], {}
    for name, (pid, log) in listeners.items():
        for line in log.read_text().splitlines():
            ev = json.loads(line)
            if ev.get("event") == "mail":
                seen_events[ev["id"]] = seen_events.get(ev["id"], 0) + 1
                if ev["id"] in created:
                    notify_lat.append(ev["ts"] - created[ev["id"]])
    stored = len(created)
    # idle CPU + RSS of listeners
    before = {n: proc_cpu_rss(pid) for n, (pid, _) in listeners.items()}
    time.sleep(a.idle_seconds)
    after = {n: proc_cpu_rss(pid) for n, (pid, _) in listeners.items()}
    idle_cpu = [(after[n][0] - before[n][0]) / a.idle_seconds * 100 for n in listeners]
    rss = [after[n][1] for n in listeners]
    hive_bytes = sum(p.stat().st_size for p in (tmp / "hive").rglob("*") if p.is_file())
    for ag in agents:
        ag.kill()
    time.sleep(0.5)
    stopped = {}
    for name, (pid, log) in listeners.items():
        for line in log.read_text().splitlines():
            ev = json.loads(line)
            if ev.get("event") == "stopped":
                stopped[name] = ev
    unnecessary = sum(v - 1 for v in seen_events.values()) + sum(s.get("duplicates_ignored", 0) for s in stopped.values())
    res = {
        "date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "python": sys.version.split()[0],
        "kernel": os.uname().release, "agents": a.agents, "per_agent": a.per_agent,
        "messages_planned": a.agents * a.per_agent, "messages_sent_ok": len(sent), "messages_stored": stored,
        "send_errors": len(errors), "lost": len(set(sent) - set(created)),
        "notified_events": len(seen_events), "unnotified": len(set(sent) - set(seen_events)),
        "unnecessary_wakes": unnecessary,
        "join_total_s": round(join_s, 3),
        "send_cli_latency_ms": {"p50": round(pct(send_lat, 50) * 1000, 1), "p95": round(pct(send_lat, 95) * 1000, 1),
                                "max": round(max(send_lat) * 1000, 1)},
        "notify_latency_ms": {"p50": round(pct(notify_lat, 50) * 1000, 2), "p95": round(pct(notify_lat, 95) * 1000, 2),
                              "max": round(max(notify_lat) * 1000, 2)} if notify_lat else None,
        "throughput_msgs_per_s": round(len(sent) / wall, 1), "send_wall_s": round(wall, 3),
        "listener_rss_kb": {"mean": int(statistics.mean(rss)), "max": max(rss)},
        "listener_idle_cpu_pct": {"mean": round(statistics.mean(idle_cpu), 4), "max": round(max(idle_cpu), 4)},
        "listener_pidfd_exit": all(n in stopped for n in listeners),
        "hive_disk_bytes": hive_bytes,
        "verify_rc": None,
    }
    r = subprocess.run([sys.executable, str(HERE / "isymem_hive.py"), "verify"], env=env, capture_output=True, text=True)
    res["verify_rc"] = r.returncode
    print(json.dumps(res, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1) + "\n")
    return 0 if res["lost"] == 0 and res["send_errors"] == 0 and res["verify_rc"] == 0 else 1


if __name__ == "__main__":
    raise SystemExit(main())
