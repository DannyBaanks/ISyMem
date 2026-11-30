#!/usr/bin/env python3
"""Reproduce the static findings of the V1 audit against the code in this checkout.
Each check prints REPRODUCED (the defect is present) or NOT_REPRODUCED. Run before and after the
remediation: after it, every check must print NOT_REPRODUCED.

  python3 tests/audit_repro_v1.py
"""
from __future__ import annotations

import json
import re
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))
from test_isymem_hive import Agent, sent_id  # noqa: E402

RESULTS: list[tuple[str, bool, str]] = []


def check(fid: str, reproduced: bool, detail: str) -> None:
    RESULTS.append((fid, reproduced, detail))
    print(f"{fid:<10} {'REPRODUCED' if reproduced else 'NOT_REPRODUCED':<15} {detail}", flush=True)


def env_for(tmp: Path, **extra) -> dict:
    e = dict(os.environ, ISYMEM_HIVE_DIR=str(tmp / "hive"), ISYMEM_STATE_DIR=str(tmp / "state"),
             HOME=str(tmp / "home"), ISYMEM_DIR=str(tmp / "mem"), **extra)
    for k in ("ISYMEM_HIVE_SESSION", "ISYMEM_HIVE_TOKEN", "TMUX_PANE"):
        e.pop(k, None)
    (tmp / "home").mkdir(exist_ok=True)
    return e


def fresh(**extra):
    tmp = Path(tempfile.mkdtemp(prefix="audit-"))
    return tmp, env_for(tmp, **extra)


def run_cli(env, *args, stdin=""):
    return subprocess.run([sys.executable, str(HERE / "agent_memory.py"), *args], env=env, input=stdin,
                          capture_output=True, text=True)


def hook(agent, event, **payload):
    return agent.run("hook", "claude", stdin=json.dumps({"hook_event_name": event, **payload}))


def main() -> int:
    agents = []

    def mk(name, env, join=None):
        a = Agent(name, env)
        agents.append(a)
        if join is not None:
            a.ok("join", "--nick", name, *join)
        return a
    try:
        # HIVE-01: a listener does not keep the lease alive
        tmp, env = fresh()
        a = mk("alfa", env, ["--project", "demo"])
        b = mk("beta", env, ["--project", "demo", "--lease", "5"])
        b.spawn(tmp / "l.log", "listen", "--json")
        time.sleep(6.5)
        r = a.run("send", "beta", "hola")
        check("HIVE-01", r["rc"] != 0, f"send to a listening agent after one short lease: rc={r['rc']} {r['err'].strip()[:80]}")

        # HIVE-02a: default Stop hook marks messages announced without emitting anything
        tmp, env = fresh()
        a = mk("alfa", env, ["--project", "demo"])
        b = mk("beta", env, ["--project", "demo"])
        mid = sent_id(a.ok("send", "beta", "x"))
        stop = hook(b, "Stop")
        nxt = hook(b, "UserPromptSubmit")
        check("HIVE-02a", stop["out"].strip() == "" and mid not in nxt["out"],
              f"Stop emitted {len(stop['out'].strip())} bytes; next UserPromptSubmit mentions message: {mid in nxt['out']}")
        # HIVE-02b: more than five new messages: the rest are marked announced but never shown
        ids = [sent_id(a.ok("send", "beta", f"m{i}")) for i in range(8)]
        first = hook(b, "UserPromptSubmit")["out"]
        second = hook(b, "UserPromptSubmit")["out"]
        hidden = [i for i in ids if i not in first and i not in second]
        check("HIVE-02b", bool(hidden), f"{len(hidden)} of 8 messages never shown by any hook")

        # HIVE-03: join can widen its own scopes unilaterally
        tmp, env = fresh()
        c = mk("gamma", env, ["--project", "demo"])
        r = c.run("join", "--nick", "gamma", "--project", "demo", "--scope", "prod-secrets")
        st = json.loads(c.ok("status", "--json"))
        check("HIVE-03", "prod-secrets" in st["scopes"], f"rejoin added scope: scopes={st['scopes']}")

        # HIVE-04a: invalid settings.json is overwritten
        tmp, env = fresh()
        s = tmp / "home" / ".claude" / "settings.json"
        s.parent.mkdir(parents=True)
        s.write_text("{ invalid json, // user is mid-edit\n")
        before = s.read_text()
        run_cli(env, "hive", "install", "claude")
        check("HIVE-04a", s.read_text() != before, "install rewrote an unparseable settings.json")
        # HIVE-04b: undo removes a foreign hook sharing the group
        s.write_text(json.dumps({"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "mine"},
                                                              {"type": "command", "command": "isymem hive hook claude"}]}]}}))
        run_cli(env, "hive", "install", "claude", "--undo")
        data = json.loads(s.read_text())
        left = [h["command"] for g in data.get("hooks", {}).get("Stop", []) for h in g["hooks"]]
        check("HIVE-04b", "mine" not in left, f"after undo, Stop hooks left: {left}")

        # HIVE-05: state write and receipt are two independent writes (crash between them)
        tmp, env = fresh()
        a = mk("alfa", env, ["--project", "demo"])
        plain = json.loads(mk("plain-proc", env).ok("join", "--nick", "plain", "--project", "demo", "--json"))
        check("HIVE-08b", "token" in plain, "join --json prints the session token without --print-token")
        bj = json.loads(mk("beta-proc", env).ok("join", "--nick", "beta", "--project", "demo", "--json", "--print-token"))
        mid = sent_id(a.ok("send", "beta", "x"))
        code = ("import sys,os; sys.path.insert(0,%r); import isymem_hive as h\n"
                "h.add_receipt=lambda *a,**k: os._exit(137)\n"
                "sys.exit(h.main(['ack',%r]))") % (str(HERE), mid)
        p = subprocess.run([sys.executable, "-c", code], env=dict(env, ISYMEM_HIVE_SESSION=bj["session"],
                           ISYMEM_HIVE_TOKEN=bj.get("token", "")), capture_output=True, text=True)
        v = run_cli(env, "hive", "verify")
        check("HIVE-05", p.returncode == 137 and v.returncode != 0,
              f"kill between state write and receipt: exit={p.returncode}; verify rc={v.returncode}: "
              f"{(v.stdout.strip().splitlines() or [''])[-1].strip()[:90]}")

        # HIVE-06: setup rule treats ALREADY ACKNOWLEDGED as 'handled'
        import importlib
        sys.path.insert(0, str(HERE))
        os.environ["ISYMEM_DIR"] = str(tmp / "mem")
        am = importlib.import_module("agent_memory")
        rule = am.RULE_TEMPLATE
        check("HIVE-06", "it was handled: do not process it again" in rule,
              "setup rule: 'If `ack` says ALREADY, it was handled: do not process it again.'")

        # HIVE-07a: rate limit check-then-write race (a race: up to 5 rounds of 12 concurrent sends)
        rounds = []
        for _ in range(5):
            tmp, env = fresh(ISYMEM_HIVE_RATE="5")
            a = mk("alfa", env, ["--project", "demo"])
            mk("beta", env, ["--project", "demo"])
            oks = []
            j = json.loads(mk("rater", env).ok("join", "--nick", "rater", "--project", "demo", "--json", "--print-token"))
            renv = dict(env, ISYMEM_HIVE_SESSION=j["session"], ISYMEM_HIVE_TOKEN=j.get("token", ""))

            def one():
                oks.append(subprocess.run([sys.executable, str(HERE / "agent_memory.py"), "hive", "send", "beta", "x"],
                                          env=renv, capture_output=True, text=True).returncode == 0)
            ts = [threading.Thread(target=one) for _ in range(12)]
            [t.start() for t in ts]
            [t.join() for t in ts]
            rounds.append(sum(oks))
            if sum(oks) > 5:
                break
        check("HIVE-07a", max(rounds) > 5, f"accepted per round of 12 concurrent sends, limit 5/min: {rounds}")
        # HIVE-07b: reusing an idempotency key with different content reports success
        a.ok("send", "beta", "pagar 10", "--key", "k1")
        r = a.run("send", "beta", "pagar 1000", "--key", "k1")
        check("HIVE-07b", r["rc"] == 0, f"same key, different body: rc={r['rc']} out={r['out'].strip()[:60]}")

        # HIVE-08: subject derived from body leaks into hook context
        tmp, env = fresh()
        a = mk("alfa", env, ["--project", "demo"])
        b = mk("beta", env, ["--project", "demo"])
        a.ok("send", "beta", "la clave del staging es hunter2")
        ctx = hook(b, "UserPromptSubmit")["out"]
        check("HIVE-08", "hunter2" in ctx, "body text appears in hook context through the default subject")

        # HIVE-09: bench success condition ignores unnotified / unnecessary wakes
        src = (HERE / "bench" / "hive_bench.py").read_text()
        if "def compute_gates" in src:
            sys.path.insert(0, str(HERE / "bench"))
            import hive_bench as hb
            ok_main = {"messages_planned": 2, "listener_exit_on_owner_death": True,
                       "persistence": {"lost": 0, "send_errors": 0, "stored": 2, "sent_ok": 2, "unexpected_rows": 0},
                       "notification": {"unnotified": 1, "duplicate_events": 1, "events_for_wrong_or_missing_message": 0},
                       "processing": {"completed": 2, "errors": 0, "completed_twice": 0}}
            g = hb.compute_gates(ok_main, {}, 0)
            check("HIVE-09", all(g.values()), f"bench gates with 1 unnotified + 1 duplicate event: {g}")
        else:
            cond = src[src.rindex("return 0 if"):].splitlines()[0]
            check("HIVE-09", "unnotified" not in cond, f"bench exit condition: {cond.strip()}")

        # RECALL-01: supersession cycle demotes both; transitive chain flags the middle one
        mem = tmp / "mem2"
        mem.mkdir()
        def w(slug, body, desc):
            (mem / f"{slug}.md").write_text(f"---\nname: {slug}\ndescription: \"{desc}\"\nmetadata:\n  type: project\n---\n\n{body}\n")
        w("a", "Supersedes [[b]]", "deploy uses port 8080")
        w("b", "Supersedes [[a]]", "deploy uses port 9090")
        (mem / "MEMORY.md").write_text("- [A](a.md) — x\n- [B](b.md) — y\n")
        out = run_cli(dict(env, ISYMEM_DIR=str(mem)), "recall", "deploy port").stdout
        rows = [ln.split()[1] for ln in out.splitlines()[1:] if re.match(r"^\s+-?\d+\.\d+\s+\S+", ln)]
        warned = "cycle" in out.lower() or "ciclo" in out.lower()
        check("RECALL-01", not warned or not {"a", "b"} <= set(rows),
              f"supersession cycle a<->b, no warning; contradictory b folded away as a duplicate: {out.strip().splitlines()[-1].strip()[:110]}")
    finally:
        for a in agents:
            try:
                a.close()
            except Exception:
                pass
    n = sum(1 for _, r, _ in RESULTS if r)
    print(f"\n{n} of {len(RESULTS)} findings reproduced")
    return 1 if n and "--expect-none" in sys.argv else 0


if __name__ == "__main__":
    raise SystemExit(main())
