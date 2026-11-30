#!/usr/bin/env python3
"""Regression tests for the ISyMem Hive V1.1 audit remediation (one class per finding).

Every agent is a real OS process (tests/hive_agent.py). Fault injection uses ISYMEM_HIVE_FAULT=<point>,
which kills the CLI with os._exit(137) at that exact point: no rollback, no cleanup, like kill -9.

Run: python3 test_hive_audit.py
"""
from __future__ import annotations

import json
import os
import signal
import sqlite3
import subprocess
import sys
import threading
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
import test_isymem_hive as base  # noqa: E402

sent_id, wait_for = base.sent_id, base.wait_for

ISYMEM = HERE / "agent_memory.py"


class Hive05FaultConsistency(base.HiveBase):
    """HIVE-05: every persistent change is one transaction; a kill at any point leaves a store that
    `verify` accepts, and either the whole change or none of it."""

    def pair(self):
        a = self.agent("alfa", ["--project", "demo"])
        b = self.agent("beta", ["--project", "demo"])
        return a, b

    def assert_consistent(self, who):
        r = who.run("verify")
        self.assertEqual(r["rc"], 0, r["out"] + r["err"])

    def test_send_faults(self):
        a, b = self.pair()
        for point, committed in (("send.after_insert_before_receipt", False), ("send.before_commit", False),
                                 ("send.after_commit", True)):
            before = self.sql("SELECT COUNT(*) n FROM messages")[0]["n"]
            r = a.run("send", "beta", f"x {point}", env={"ISYMEM_HIVE_FAULT": point})
            self.assertEqual(r["rc"], 137, point)
            after = self.sql("SELECT COUNT(*) n FROM messages")[0]["n"]
            self.assertEqual(after - before, 1 if committed else 0, point)
            self.assert_consistent(b)
        # the committed one is delivered normally
        self.assertEqual(len(json.loads(b.ok("inbox", "--json"))), 1)

    def test_transition_faults(self):
        a, b = self.pair()
        mid = sent_id(a.ok("send", "beta", "x"))
        for point in ("transition.after_state_before_receipt", "transition.after_receipt_before_commit"):
            r = b.run("ack", mid, env={"ISYMEM_HIVE_FAULT": point})
            self.assertEqual(r["rc"], 137, point)
            self.assertEqual(self.sql("SELECT state FROM messages WHERE id=?", (mid,))[0]["state"], "QUEUED", point)
            self.assert_consistent(b)
        self.assertIn("changed", b.ok("ack", mid))
        self.assertIn("changed", b.ok("done", mid))
        self.assert_consistent(b)

    def test_join_and_adopt_faults(self):
        x = self.agent("solo")
        r = x.run("join", "--nick", "solo", "--project", "demo", env={"ISYMEM_HIVE_FAULT": "join.before_commit"})
        self.assertEqual(r["rc"], 137)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM sessions")[0]["n"], 0)
        a = self.agent("alfa", ["--project", "demo"])
        g = self.agent("gamma", ["--project", "demo"])
        ids = [sent_id(a.ok("send", "gamma", f"m{i}")) for i in range(3)]
        g.kill()
        g2 = self.agent("gamma")
        r = g2.run("join", "--nick", "gamma", "--project", "demo", "--resume", env={"ISYMEM_HIVE_FAULT": "adopt.mid"})
        self.assertEqual(r["rc"], 137)
        # adoption is all-or-nothing: no message moved half-way
        moved = {m["to_session"] for m in self.sql("SELECT to_session FROM messages")}
        self.assertEqual(len(moved), 1)
        self.assert_consistent(a)
        g2.ok("join", "--nick", "gamma", "--project", "demo", "--resume")
        self.assertEqual(sorted(m["id"] for m in json.loads(g2.ok("inbox", "--json"))), sorted(ids))
        self.assert_consistent(a)

    def test_kill9_during_concurrent_traffic(self):
        a, b = self.pair()
        sess = json.loads(self.agent("c").ok("join", "--nick", "carga", "--project", "demo", "--json", "--print-token"))
        env = dict(self.env, ISYMEM_HIVE_SESSION=sess["session"], ISYMEM_HIVE_TOKEN=sess["token"], ISYMEM_HIVE_RATE="10000")
        procs = []
        for i in range(30):
            procs.append(subprocess.Popen([sys.executable, str(ISYMEM), "hive", "send", "beta", f"k{i}"],
                                          env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL))
            if i % 3 == 2:
                time.sleep(0.02)
                procs[-2].send_signal(signal.SIGKILL)
        for p in procs:
            p.wait(timeout=60)
        self.assert_consistent(b)
        stored = self.sql("SELECT COUNT(*) n FROM messages")[0]["n"]
        receipted = self.sql("SELECT COUNT(DISTINCT msg_id) n FROM receipts")[0]["n"]
        self.assertEqual(stored, receipted)
        ok = sum(1 for p in procs if p.returncode == 0)
        self.assertGreaterEqual(stored, ok)  # every send that reported success is stored

    def test_v1_store_is_migrated_and_archived(self):
        hive = self.tmp / "hive"
        sid, bsid = "a" * 32, "b" * 32
        (hive / "sessions").mkdir(parents=True)
        (hive / "mailboxes" / bsid / "msgs").mkdir(parents=True)
        base = {"nick": "beta", "harness": "cli", "project": "demo", "scopes": ["demo"], "receive": ["inbox"],
                "proc": {"pid": 1, "starttime": "0", "boot_id": ""}, "lease_s": 900, "status": "active",
                "token_sha256": "0" * 64, "uid": os.getuid(), "joined_at": 1.0, "heartbeat_at": 1.0,
                "lease_expires_at": 2.0, "capabilities": []}
        (hive / "sessions" / f"{bsid}.json").write_text(json.dumps(dict(base, session_id=bsid)))
        (hive / "sessions" / f"{sid}.json").write_text(json.dumps(dict(base, session_id=sid, nick="alfa")))
        msg = {"id": "0123456789abcdef01234567", "to": {"session": bsid, "nick": "beta"},
               "from": {"session": sid, "nick": "alfa", "harness": "cli"}, "scope": "demo", "type": "request",
               "subject": "v1", "body": "hola desde v1", "hops": 0, "ttl_s": 999999, "created_ts": time.time(),
               "expires_at": time.time() + 999999, "requires_reply": True, "state": "AVAILABLE"}
        (hive / "mailboxes" / bsid / "msgs" / f"{msg['id']}.json").write_text(json.dumps(msg))
        x = self.agent("x")
        r = x.run("who", "--all", env={"ISYMEM_HIVE_FAULT": "migrate.before_commit"})
        self.assertEqual(r["rc"], 137)
        self.assertTrue((hive / "mailboxes").is_dir())  # crash before commit: v1 untouched
        x.ok("who", "--all")
        self.assertFalse((hive / "mailboxes").exists())
        self.assertEqual(len(list((hive / "archive").glob("v1-*/mailboxes/*/msgs/*.json"))), 1)
        rows = self.sql("SELECT state, body FROM messages")
        self.assertEqual(rows, [{"state": "AVAILABLE", "body": "hola desde v1"}])
        self.assertEqual(x.run("verify")["rc"], 0)


class Hive07RateAndIdempotency(base.HiveBase):
    """HIVE-07: the rate limit is counted and reserved atomically; idempotency keys reject
    incompatible reuse instead of reporting success."""

    def token_env(self, nick, **extra):
        j = json.loads(self.agent(nick).ok("join", "--nick", nick, "--project", "demo", "--json", "--print-token"))
        return dict(self.env, ISYMEM_HIVE_SESSION=j["session"], ISYMEM_HIVE_TOKEN=j["token"], **extra)

    def cli(self, env, *args):
        return subprocess.run([sys.executable, str(ISYMEM), "hive", *args], env=env, capture_output=True, text=True)

    def test_concurrent_sends_respect_the_limit(self):
        self.agent("beta", ["--project", "demo"])
        env = self.token_env("rater", ISYMEM_HIVE_RATE="5")
        results = []
        ts = [threading.Thread(target=lambda: results.append(self.cli(env, "send", "beta", "x").returncode))
              for _ in range(16)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertEqual(results.count(0), 5, results)
        self.assertEqual(results.count(6), 11, results)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM messages")[0]["n"], 5)

    def test_rejoin_does_not_reset_the_budget(self):
        self.agent("beta", ["--project", "demo"])
        a = self.agent("alfa", ["--project", "demo"], ISYMEM_HIVE_RATE="3")
        for _ in range(3):
            a.ok("send", "beta", "x")
        a.ok("leave")
        a.ok("join", "--nick", "alfa", "--project", "demo")
        self.assertEqual(a.run("send", "beta", "x")["rc"], 6)

    def test_key_reuse(self):
        a = self.agent("alfa", ["--project", "demo"])
        b = self.agent("beta", ["--project", "demo"])
        mid = sent_id(a.ok("send", "beta", "pagar 10", "--key", "k1"))
        # same key, same content: duplicate, nothing re-sent
        self.assertIn("DUPLICATE", a.ok("send", "beta", "pagar 10", "--key", "k1"))
        # same key, different body / type / recipient: refused, nothing stored
        for extra in (["beta", "pagar 1000"], ["beta", "pagar 10", "--type", "request"]):
            r = a.run("send", *extra, "--key", "k1")
            self.assertEqual(r["rc"], 9, r)
            self.assertIn("KEY CONFLICT", r["err"])
        self.agent("gamma", ["--project", "demo"])
        self.assertEqual(a.run("send", "gamma", "pagar 10", "--key", "k1")["rc"], 9)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM messages")[0]["n"], 1)
        # concurrent duplicates with the same key and content: exactly one stored
        env = dict(self.env)
        j = json.loads(self.agent("c").ok("join", "--nick", "carga", "--project", "demo", "--json", "--print-token"))
        env.update(ISYMEM_HIVE_SESSION=j["session"], ISYMEM_HIVE_TOKEN=j["token"])
        rcs = []
        ts = [threading.Thread(target=lambda: rcs.append(self.cli(env, "send", "beta", "una vez", "--key", "k2")))
              for _ in range(8)]
        [t.start() for t in ts]
        [t.join() for t in ts]
        self.assertTrue(all(r.returncode == 0 for r in rcs))
        self.assertEqual(sum("HIVE SENT" in r.stdout for r in rcs), 1)
        self.assertEqual(self.sql("SELECT COUNT(*) n FROM messages WHERE idempotency_key='k2'")[0]["n"], 1)
        # after the first one is finished or expired, the key is still spent (no silent re-delivery)
        b.ok("done", mid)
        self.assertIn("DUPLICATE id=" + mid + " state=COMPLETED", a.ok("send", "beta", "pagar 10", "--key", "k1"))

    def test_key_survives_expiry_and_rejoin(self):
        a = self.agent("alfa", ["--project", "demo"], ISYMEM_HIVE_MIN_TTL="1")
        b = self.agent("beta", ["--project", "demo"])
        mid = sent_id(a.ok("send", "beta", "corto", "--key", "k3", "--ttl", "1"))
        time.sleep(1.3)
        b.ok("inbox")
        self.assertEqual(self.sql("SELECT state FROM messages WHERE id=?", (mid,))[0]["state"], "EXPIRED")
        self.assertIn("state=EXPIRED", a.ok("send", "beta", "corto", "--key", "k3", "--ttl", "1"))
        a.kill()
        a2 = self.agent("alfa", ["--project", "demo"])
        self.assertIn("DUPLICATE", a2.ok("send", "beta", "corto", "--key", "k3", "--ttl", "1"))
        self.assertEqual(a2.run("send", "beta", "otro", "--key", "k3")["rc"], 9)


if __name__ == "__main__":
    unittest.main(verbosity=1)
