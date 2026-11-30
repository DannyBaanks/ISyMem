#!/usr/bin/env python3
# Usage: git worktree add /tmp/v1 4ab7273 && python3 tests/migration_rehearsal.py /tmp/v1 "$PWD" "$(mktemp -d)"
"""Migration + rollback rehearsal: V1 creates state, V1.1 migrates it, then the documented rollback
brings V1 back with its original messages. Real processes, temporary dirs."""
import json, os, subprocess, sys, time, shutil, glob
v1, v11, tmp = sys.argv[1], sys.argv[2], sys.argv[3]
hive = os.path.join(tmp, "hive")
env = dict(os.environ, ISYMEM_HIVE_DIR=hive, ISYMEM_STATE_DIR=os.path.join(tmp, "state"), HOME=os.path.join(tmp, "home"))
env.pop("ISYMEM_HIVE_SESSION", None)
def harness(code_dir, name):
    return subprocess.Popen([sys.executable, os.path.join(code_dir, "tests", "hive_agent.py"), name],
                            stdin=subprocess.PIPE, stdout=subprocess.PIPE, text=True, env=env)
def run(h, *argv):
    h.stdin.write(json.dumps({"argv": list(argv)}) + "\n"); h.stdin.flush()
    return json.loads(h.stdout.readline())
def say(*a): print(*a, flush=True)
# 1. V1 state
a, b = harness(v1, "alfa"), harness(v1, "beta")
run(a, "join", "--nick", "alfa", "--project", "demo"); run(b, "join", "--nick", "beta", "--project", "demo")
ids = [run(a, "send", "beta", f"v1 mensaje {i}")["out"].split("id=")[1].split()[0] for i in range(3)]
run(b, "ack", ids[0])
say("V1 state:", sorted(os.listdir(hive)), "messages", ids)
# 2. V1.1 opens it (same harness processes, new code)
a11 = harness(v11, "alfa"); 
r = run(a11, "who", "--all")
say("V1.1 who --all after migration:\n" + r["out"].strip())
say("V1.1 dir:", sorted(os.listdir(hive)), "archive:", os.listdir(os.path.join(hive, "archive")))
vr = subprocess.run([sys.executable, os.path.join(v11, "agent_memory.py"), "hive", "verify"], env=env, capture_output=True, text=True)
say("V1.1 verify:", vr.stdout.strip())
import sqlite3
con = sqlite3.connect(os.path.join(hive, "hive.db"))
say("V1.1 rows:", con.execute("select id, state, subject_source from messages order by id").fetchall())
con.close()
# 3. documented rollback
os.rename(os.path.join(hive, "hive.db"), os.path.join(hive, "hive.db.v11"))
for f in ("hive.db-wal", "hive.db-shm"):
    if os.path.exists(os.path.join(hive, f)):
        os.rename(os.path.join(hive, f), os.path.join(hive, f.replace("hive.db", "hive.db.v11")))
arch = glob.glob(os.path.join(hive, "archive", "v1-*"))[0]
for d in ("sessions", "mailboxes", "sent"):
    if os.path.exists(os.path.join(arch, d)):
        shutil.move(os.path.join(arch, d), os.path.join(hive, d))
inbox = run(b, "inbox", "--json")
say("V1 after rollback, beta inbox:", [(m["id"], m["state"]) for m in json.loads(inbox["out"])])
vr = subprocess.run([sys.executable, os.path.join(v1, "agent_memory.py"), "hive", "verify"], env=env, capture_output=True, text=True)
say("V1 verify after rollback:", vr.stdout.strip().splitlines()[0])
for h in (a, b, a11):
    h.stdin.close(); h.wait()
