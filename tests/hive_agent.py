#!/usr/bin/env python3
"""Simulated harness for hive tests: a long-lived process whose commands run as its CHILDREN,
exactly like a TUI runs tool calls. Protocol on stdin/stdout, one JSON object per line:
  {"argv": [...], "stdin": "...", "env": {...}}  ->  {"rc": int, "out": str, "err": str}
  {"spawn": [...], "env": {...}}                 ->  {"pid": int}   (background child, stdout to a file)
"""
import json
import os
import subprocess
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ISYMEM = os.path.join(os.path.dirname(HERE), "agent_memory.py")
name = sys.argv[1] if len(sys.argv) > 1 else "sim"
base_env = dict(os.environ, ISYMEM_HIVE_HARNESS_PID=str(os.getpid()), ISYMEM_HIVE_HARNESS=name)
for line in sys.stdin:
    req = json.loads(line)
    env = dict(base_env, **req.get("env", {}))
    if "spawn" in req:
        out = open(req["out"], "w")
        p = subprocess.Popen([sys.executable, ISYMEM, "hive", *req["spawn"]], stdout=out,
                             stderr=subprocess.STDOUT, env=env)
        print(json.dumps({"pid": p.pid}), flush=True)
        continue
    r = subprocess.run([sys.executable, ISYMEM, "hive", *req["argv"]], input=req.get("stdin", ""),
                       capture_output=True, text=True, env=env)
    print(json.dumps({"rc": r.returncode, "out": r.stdout, "err": r.stderr}), flush=True)
