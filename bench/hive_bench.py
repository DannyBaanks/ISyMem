#!/usr/bin/env python3
"""Reproducible Hive benchmark with SEPARATE gates (HIVE-09):

  persistence   every send that reported success is stored, once; the store verifies.
  notification  every stored message produced exactly one listener event for its recipient; no
                event for a message that does not exist.
  processing    every message was accepted and completed exactly once by its recipient.

Plus scenarios: concurrent sends from one identity, backlog > 5 replayed on listener restart,
kill -9 during transitions, revocation during traffic, expired messages never notified, and a
long session whose listener keeps a short lease alive. Measures RSS and PSS, idle CPU, and OS-level
wakeups of each listener (select() returns and voluntary context switches): zero duplicate
events is NOT the same as zero wakeups, and both are reported.

  python3 bench/hive_bench.py --agents 10 --per-agent 10 --out bench/results-10.json
  python3 bench/hive_bench.py --agents 20 --per-agent 10 --out bench/results-20.json
"""
from __future__ import annotations

import argparse
import json
import os
import random
import signal
import sqlite3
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

CLI = [sys.executable, str(HERE / "agent_memory.py"), "hive"]


def proc_stats(pid: int) -> dict:
    stat = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
    ticks = os.sysconf("SC_CLK_TCK")
    out = {"cpu_s": (int(stat[11]) + int(stat[12])) / ticks, "rss_kb": 0, "pss_kb": None, "vcsw": 0}
    for line in Path(f"/proc/{pid}/status").read_text().splitlines():
        if line.startswith("VmRSS:"):
            out["rss_kb"] = int(line.split()[1])
        elif line.startswith("voluntary_ctxt_switches:"):
            out["vcsw"] = int(line.split()[1])
    try:
        for line in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines():
            if line.startswith("Pss:"):
                out["pss_kb"] = int(line.split()[1])
    except OSError:
        pass
    return out


def pct(xs, p):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(round(p / 100 * (len(xs) - 1))))] if xs else None


def ms(xs):
    return {"p50": round(pct(xs, 50) * 1000, 1), "p95": round(pct(xs, 95) * 1000, 1),
            "max": round(max(xs) * 1000, 1)} if xs else None


def events(log: Path) -> list[dict]:
    out = []
    for line in log.read_text().splitlines() if log.exists() else []:
        try:
            out.append(json.loads(line))
        except ValueError:
            pass
    return out


def wait_listening(log: Path, timeout=15.0) -> bool:
    end = time.time() + timeout
    while time.time() < end:
        if any(e.get("event") == "listening" for e in events(log)):
            return True
        time.sleep(0.02)
    return False


class Bench:
    def __init__(self, a):
        self.a = a
        self.tmp = Path(tempfile.mkdtemp(prefix="hive-bench-"))
        self.env = dict(os.environ, ISYMEM_HIVE_DIR=str(self.tmp / "hive"), ISYMEM_STATE_DIR=str(self.tmp / "state"),
                        ISYMEM_HIVE_RATE="100000", HOME=str(self.tmp / "home"), ISYMEM_HIVE_MIN_TTL="1")
        self.env.pop("ISYMEM_HIVE_SESSION", None)
        (self.tmp / "home").mkdir()
        self.agents: list[Agent] = []

    def sql(self, q, args=()):
        con = sqlite3.connect(self.tmp / "hive" / "hive.db")
        con.row_factory = sqlite3.Row
        try:
            return [dict(r) for r in con.execute(q, args)]
        finally:
            con.close()

    def agent(self, name, *join):
        ag = Agent(name, self.env)
        self.agents.append(ag)
        ag.ok("join", "--nick", name, "--project", "bench", *join)
        return ag

    def verify(self) -> int:
        return subprocess.run(CLI + ["verify"], env=self.env, capture_output=True, text=True).returncode

    def close(self):
        for ag in self.agents:
            try:
                ag.kill()
            except Exception:  # noqa: BLE001
                pass

    # ---------------------------------------------------------------- main traffic
    def main_traffic(self) -> dict:
        a = self.a
        t0 = time.time()
        agents = [self.agent(f"a{i:02d}") for i in range(a.agents)]
        join_s = time.time() - t0
        listeners = {}
        for ag in agents:
            log = self.tmp / f"{ag.name}.log"
            listeners[ag.name] = (ag.spawn(log, "listen", "--json"), log)
        for _, (_, log) in listeners.items():
            wait_listening(log)
        rng = random.Random(42)
        plan = {ag.name: [rng.choice([o.name for o in agents if o is not ag]) for _ in range(a.per_agent)]
                for ag in agents}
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
                        sent[json.loads(r["out"])["id"]] = to
                        send_lat.append(d)
        t1 = time.time()
        ths = [threading.Thread(target=worker, args=(ag,)) for ag in agents]
        [t.start() for t in ths]
        [t.join() for t in ths]
        wall = time.time() - t1
        time.sleep(0.5)
        rows = {r["id"]: r for r in self.sql("SELECT id, to_nick, created_ts FROM messages")}
        ev_count, notify_lat, wrong_recipient = {}, [], 0
        for name, (_, log) in listeners.items():
            for ev in events(log):
                if ev.get("event") == "mail":
                    ev_count[ev["id"]] = ev_count.get(ev["id"], 0) + 1
                    r = rows.get(ev["id"])
                    if r is None or r["to_nick"] != name:
                        wrong_recipient += 1
                    else:
                        notify_lat.append(ev["ts"] - r["created_ts"])
        # idle: CPU, memory, OS wakeups
        before = {n: proc_stats(pid) for n, (pid, _) in listeners.items()}
        time.sleep(a.idle_seconds)
        after = {n: proc_stats(pid) for n, (pid, _) in listeners.items()}
        idle_cpu = [(after[n]["cpu_s"] - before[n]["cpu_s"]) / a.idle_seconds * 100 for n in listeners]
        idle_vcsw = [after[n]["vcsw"] - before[n]["vcsw"] for n in listeners]
        rss = [after[n]["rss_kb"] for n in listeners]
        pss = [after[n]["pss_kb"] for n in listeners if after[n]["pss_kb"] is not None]
        # processing: each recipient accepts and completes what it received
        by_agent = {ag.name: ag for ag in agents}
        proc_lat, proc_err = [], []

        def process(ag):
            for m in json.loads(ag.ok("inbox", "--json")):
                s = time.time()
                r1 = ag.run("ack", m["id"])
                r2 = ag.run("done", m["id"])
                with lock:
                    if r1["rc"] or r2["rc"]:
                        proc_err.append((m["id"], r1["err"] + r2["err"]))
                    else:
                        proc_lat.append(time.time() - s)
        ths = [threading.Thread(target=process, args=(ag,)) for ag in agents]
        [t.start() for t in ths]
        [t.join() for t in ths]
        states = {r["id"]: r for r in self.sql("SELECT id, state, attempt FROM messages")}
        done_receipts = {}
        for r in self.sql("SELECT msg_id, COUNT(*) n FROM receipts WHERE to_state='COMPLETED' GROUP BY msg_id"):
            done_receipts[r["msg_id"]] = r["n"]
        for ag in agents:
            ag.kill()
        time.sleep(1.0)
        stopped = {}
        for name, (_, log) in listeners.items():
            for ev in events(log):
                if ev.get("event") == "stopped":
                    stopped[name] = ev
        del by_agent
        return {
            "agents": a.agents, "per_agent": a.per_agent, "messages_planned": a.agents * a.per_agent,
            "persistence": {
                "sent_ok": len(sent), "stored": len(rows), "send_errors": len(errors),
                "lost": len(set(sent) - set(rows)), "unexpected_rows": len(set(rows) - set(sent)),
            },
            "notification": {
                "notified": len(ev_count), "unnotified": len(set(sent) - set(ev_count)),
                "duplicate_events": sum(v - 1 for v in ev_count.values()),
                "events_for_wrong_or_missing_message": wrong_recipient,
                "listener_duplicates_ignored": sum(s.get("duplicates_ignored", 0) for s in stopped.values()),
                "latency_ms": ms(notify_lat),
            },
            "processing": {
                "completed": sum(1 for i in sent if states.get(i, {}).get("state") == "COMPLETED"),
                "errors": len(proc_err), "completed_twice": sum(1 for v in done_receipts.values() if v > 1),
                "max_attempt": max((s["attempt"] for s in states.values()), default=0),
                "ack_done_latency_ms": ms(proc_lat),
            },
            "join_total_s": round(join_s, 3), "send_cli_latency_ms": ms(send_lat),
            "throughput_msgs_per_s": round(len(sent) / wall, 1), "send_wall_s": round(wall, 3),
            "listener_rss_kb": {"mean": int(statistics.mean(rss)), "max": max(rss)},
            "listener_pss_kb": {"mean": int(statistics.mean(pss)), "max": max(pss)} if pss else None,
            "listener_idle_cpu_pct": {"mean": round(statistics.mean(idle_cpu), 4), "max": round(max(idle_cpu), 4)},
            "listener_idle_os_wakeups": {
                "seconds": a.idle_seconds, "voluntary_ctxt_switches_mean": round(statistics.mean(idle_vcsw), 1),
                "voluntary_ctxt_switches_max": max(idle_vcsw),
                "note": "voluntary context switches of each listener during the idle window; outside it the "
                        "listener also wakes for select timeouts (30 s) and lease renewal (lease/3)"},
            "listener_loop_wakeups_total": sum(s.get("loop_wakeups", 0) for s in stopped.values()),
            "listener_lease_renewals_total": sum(s.get("renewals", 0) for s in stopped.values()),
            "listener_exit_on_owner_death": all(n in stopped for n in listeners),
        }

    # ---------------------------------------------------------------- scenarios
    def token_env(self, nick, *join):
        ag = Agent(nick, self.env)
        self.agents.append(ag)
        j = json.loads(ag.ok("join", "--nick", nick, "--project", "bench", "--json", "--print-token", *join))
        return ag, dict(self.env, ISYMEM_HIVE_SESSION=j["session"], ISYMEM_HIVE_TOKEN=j["token"])

    def scenario_single_identity_concurrency(self, n=30) -> dict:
        self.agent("sink1")
        _, env = self.token_env("burst")
        procs = [subprocess.Popen(CLI + ["send", "sink1", f"b{i}", "--json"], env=env, stdout=subprocess.PIPE,
                                  stderr=subprocess.PIPE, text=True) for i in range(n)]
        ids = []
        for p in procs:
            out, _ = p.communicate(timeout=120)
            if p.returncode == 0:
                ids.append(json.loads(out)["id"])
        stored = self.sql("SELECT COUNT(*) n FROM messages WHERE from_nick='burst'")[0]["n"]
        return {"concurrent_sends": n, "ok": len(ids), "unique_ids": len(set(ids)), "stored": stored,
                "pass": len(ids) == n == stored == len(set(ids))}

    def scenario_backlog_over_five(self, n=12) -> dict:
        src = self.agent("src2")
        dst = self.agent("dst2")
        ids = [json.loads(src.ok("send", "dst2", f"m{i}", "--json"))["id"] for i in range(n)]
        log = self.tmp / "dst2.log"
        dst.spawn(log, "listen", "--json", "--timeout", "2")
        wait_listening(log)
        bl = [e for e in events(log) if e.get("event") == "backlog"]
        avail = self.sql(f"SELECT COUNT(*) n FROM messages WHERE id IN ({','.join('?' * n)}) AND state='AVAILABLE'", ids)[0]["n"]
        return {"pending": n, "backlog_event_count": bl[0]["count"] if bl else 0, "marked_available": avail,
                "pass": bool(bl) and bl[0]["count"] == n and avail == n}

    def scenario_kill_during_transitions(self, n=20) -> dict:
        src = self.agent("src3")
        _, env = self.token_env("dst3")
        ids = [json.loads(src.ok("send", "dst3", f"m{i}", "--json"))["id"] for i in range(n)]
        points = ["transition.after_state_before_receipt", "transition.after_receipt_before_commit", ""]
        rng = random.Random(7)
        killed = 0
        for mid in ids:
            for cmd in ("ack", "done"):
                fp = rng.choice(points)
                p = subprocess.Popen(CLI + [cmd, mid], env=dict(env, ISYMEM_HIVE_FAULT=fp), stdout=subprocess.DEVNULL,
                                     stderr=subprocess.DEVNULL)
                if rng.random() < 0.2:
                    time.sleep(rng.random() * 0.05)
                    p.send_signal(signal.SIGKILL)
                p.wait(timeout=60)
                killed += p.returncode in (137, -9)
        mid_verify = self.verify()
        for mid in ids:  # restart: finish whatever is left
            subprocess.run(CLI + ["done", mid], env=env, capture_output=True)
        done = self.sql(f"SELECT COUNT(*) n FROM messages WHERE id IN ({','.join('?' * n)}) AND state='COMPLETED'", ids)[0]["n"]
        twice = self.sql("SELECT COUNT(*) n FROM (SELECT msg_id FROM receipts WHERE to_state='COMPLETED' "
                         "GROUP BY msg_id HAVING COUNT(*) > 1)")[0]["n"]
        return {"messages": n, "processes_killed": killed, "verify_after_kills": mid_verify, "completed": done,
                "completed_twice": twice, "pass": mid_verify == 0 and done == n and twice == 0 and self.verify() == 0}

    def scenario_revocation_during_traffic(self, n=40) -> dict:
        src = self.agent("src4")
        dst = self.agent("dst4")
        log = self.tmp / "dst4.log"
        dst.spawn(log, "listen", "--json")
        wait_listening(log)
        results = []

        def sender():
            for i in range(n):
                r = src.run("send", "dst4", f"m{i}", "--json")
                results.append((time.time(), r["rc"], json.loads(r["out"])["id"] if r["rc"] == 0 else None))
                time.sleep(0.01)
        th = threading.Thread(target=sender)
        th.start()
        time.sleep(0.4)
        t_rev = time.time()
        subprocess.run(CLI + ["revoke", "dst4", "--reason", "bench"], env=self.env, capture_output=True)
        th.join()
        ok_ids = [i for _, rc, i in results if rc == 0]
        stored = {r["id"] for r in self.sql("SELECT id FROM messages WHERE to_nick='dst4'")}
        stopped = [e for e in events(log) if e.get("event") == "stopped"]
        refused_after = sum(1 for t, rc, _ in results if t > t_rev + 0.2 and rc == 3)
        accepted_after = sum(1 for t, rc, _ in results if t > t_rev + 0.2 and rc == 0)
        return {"sends": n, "accepted": len(ok_ids), "accepted_and_stored": len(set(ok_ids) & stored),
                "refused_after_revoke": refused_after, "accepted_after_revoke": accepted_after,
                "listener_stopped": bool(stopped), "stop_reason": stopped[0].get("reason") if stopped else None,
                "pass": set(ok_ids) <= stored and accepted_after == 0 and bool(stopped)}

    def scenario_expired_not_notified(self) -> dict:
        src = self.agent("src5")
        dst = self.agent("dst5")
        dead = json.loads(src.ok("send", "dst5", "caduca", "--ttl", "1", "--json"))["id"]
        live = json.loads(src.ok("send", "dst5", "vigente", "--json"))["id"]
        time.sleep(1.5)
        log = self.tmp / "dst5.log"
        dst.spawn(log, "listen", "--json", "--timeout", "2")
        wait_listening(log)
        evs = events(log)
        mentioned = {e.get("id") for e in evs}
        bl = [e for e in evs if e.get("event") == "backlog"]
        state = self.sql("SELECT state FROM messages WHERE id=?", (dead,))[0]["state"]
        return {"expired_state": state, "backlog_count": bl[0]["count"] if bl else 0,
                "expired_mentioned": dead in mentioned,
                "pass": state == "EXPIRED" and bl and bl[0]["count"] == 1 and dead not in mentioned and live in mentioned}

    def scenario_long_session(self, seconds: float) -> dict:
        if seconds <= 0:
            return {"skipped": True, "pass": True}
        src = self.agent("src6")
        dst = self.agent("dst6", "--lease", "5")
        log = self.tmp / "dst6.log"
        pid = dst.spawn(log, "listen", "--json")
        wait_listening(log)
        start = proc_stats(pid)
        t0, sends, fails = time.time(), 0, 0
        while time.time() - t0 < seconds:
            time.sleep(2.5)
            r = src.run("send", "dst6", "tick", "--json")
            sends += 1
            fails += r["rc"] != 0
        end = proc_stats(pid)
        alive = [x for x in json.loads(src.ok("who", "--json")) if x["nick"] == "dst6"]
        return {"seconds": seconds, "lease_s": 5, "lease_periods": round(seconds / 5, 1), "sends": sends,
                "send_failures": fails, "still_alive": bool(alive),
                "vcsw": end["vcsw"] - start["vcsw"], "cpu_s": round(end["cpu_s"] - start["cpu_s"], 3),
                "pass": fails == 0 and bool(alive)}


def compute_gates(main: dict, scen: dict, verify_rc: int) -> dict:
    """Each gate stands alone: a run can persist everything and still fail notification or processing."""
    p, n, pr = main["persistence"], main["notification"], main["processing"]
    return {
        "persistence": p["lost"] == 0 and p["send_errors"] == 0 and p["stored"] == p["sent_ok"] == main["messages_planned"]
        and p["unexpected_rows"] == 0 and verify_rc == 0,
        "notification": n["unnotified"] == 0 and n["duplicate_events"] == 0 and n["events_for_wrong_or_missing_message"] == 0,
        "processing": pr["completed"] == p["sent_ok"] and pr["errors"] == 0 and pr["completed_twice"] == 0,
        "scenarios": all(s["pass"] for s in scen.values()),
        "listener_exit": main["listener_exit_on_owner_death"],
    }


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--agents", type=int, default=10)
    ap.add_argument("--per-agent", type=int, default=10)
    ap.add_argument("--idle-seconds", type=float, default=10)
    ap.add_argument("--long-seconds", type=float, default=20)
    ap.add_argument("--out", default="")
    a = ap.parse_args()
    b = Bench(a)
    try:
        main = b.main_traffic()
        scen = {
            "single_identity_concurrency": b.scenario_single_identity_concurrency(),
            "backlog_over_five": b.scenario_backlog_over_five(),
            "kill_during_transitions": b.scenario_kill_during_transitions(),
            "revocation_during_traffic": b.scenario_revocation_during_traffic(),
            "expired_not_notified": b.scenario_expired_not_notified(),
            "long_session": b.scenario_long_session(a.long_seconds),
        }
        verify_rc = b.verify()
    finally:
        b.close()
    gates = compute_gates(main, scen, verify_rc)
    res = {"date": time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime()), "python": sys.version.split()[0],
           "kernel": os.uname().release, "cpus": os.cpu_count(), "gates": gates, "main": main,
           "scenarios": scen, "verify_rc": verify_rc}
    print(json.dumps(res, indent=1))
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1) + "\n")
    return 0 if all(gates.values()) else 1


if __name__ == "__main__":
    raise SystemExit(main())
