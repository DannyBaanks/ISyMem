#!/usr/bin/env bash
# RECALL-01: reproducible evaluation on YOUR real memory bank. Not run in CI or in the cloud (the bank is
# only on your machine). Read-only: it never writes to the bank.
#
#   bench/recall_real_bank.sh <bank-dir> <queries.json> [out-dir]
#
# queries.json: same format as bench/recall_queries.json — 20 to 30 real questions you asked your agents,
# each with the slug(s) that should answer it ("kind": rule|fact|fail|current|dup). Start from
# bench/recall_queries_real.template.json.
set -euo pipefail
bank=${1:?bank dir}; queries=${2:?queries json}; out=${3:-./recall-real-$(date +%Y%m%d)}
here=$(cd "$(dirname "$0")/.." && pwd)
mkdir -p "$out"
base=$(git -C "$here" rev-parse 4ab7273 2>/dev/null || true)
if [ -n "$base" ]; then   # baseline = the recall code merged in PR #1, for an honest before/after
  git -C "$here" show 4ab7273:agent_memory.py > "$out/agent_memory_v1.py"
  python3 "$here/bench/recall_eval.py" --bank "$bank" --queries "$queries" --impl "$out/agent_memory_v1.py" \
    --label v1 --out "$out/v1.json" > /dev/null
fi
python3 "$here/bench/recall_eval.py" --bank "$bank" --queries "$queries" --label v11 --out "$out/v11.json" > /dev/null
ISYMEM_DIR="$bank" python3 "$here/agent_memory.py" doctor > "$out/doctor.txt" 2>&1 || true
grep -E "Supersedes|ciclo|conflicto|no existe" "$out/doctor.txt" > "$out/supersession-warnings.txt" || true
python3 - "$out" <<'PY'
import json, sys, pathlib
out = pathlib.Path(sys.argv[1])
keys = ["hit@1", "hit@3", "mrr", "rule_recall@3", "fail_line_shown", "current_first", "obsolete_flagged", "dup_flagged", "tokens_mean"]
runs = {p.stem: json.loads(p.read_text()) for p in out.glob("v1*.json")}
print("metric".ljust(18), *[k.ljust(8) for k in runs])
for k in keys:
    print(k.ljust(18), *[str(r.get(k)).ljust(8) for r in runs.values()])
print("supersession warnings:", sum(1 for _ in open(out / "supersession-warnings.txt")))
PY
