#!/usr/bin/env python3
"""Reproducible evaluation of `isymem recall`.

  python3 bench/recall_eval.py                         # synthetic fixture bank (bench/recall_fixture.py)
  python3 bench/recall_eval.py --bank <memory dir> --queries <file.json>   # your real bank, your queries

Metrics (top-k = what `recall` prints with the default --limit 6; "top-3" = what an agent reads):
  hit@1, hit@3, MRR           an expected memory is ranked first / in the top 3
  rule_recall@3               for risky actions (kind=rule): the governing rule is in the top 3
  fail_line_shown             for known failures/rules recorded as anchor lines: the LINE itself is in
                              the recall output (not just its hub's name)
  current_first               for superseded knowledge (kind=current): the current note outranks the old one
  obsolete_flagged            ...and the old one, if printed, is marked as superseded
  dup_in_top3                 queries whose top 3 holds a known near-duplicate pair
  tokens_mean                 recall output size / 4 (rough token count)
  latency_ms                  in-process recall time (mean, p95)
"""
from __future__ import annotations

import argparse
import contextlib
import io
import re
import json
import os
import statistics
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--bank", default="")
    ap.add_argument("--queries", default=str(HERE / "recall_queries.json"))
    ap.add_argument("--limit", type=int, default=6)
    ap.add_argument("--out", default="")
    ap.add_argument("--label", default="")
    ap.add_argument("--impl", default="", help="agent_memory.py to evaluate (default: this checkout)")
    a = ap.parse_args()
    bank = Path(a.bank) if a.bank else Path(tempfile.mkdtemp(prefix="recall-bank-"))
    if not a.bank:
        sys.path.insert(0, str(HERE))
        import recall_fixture
        recall_fixture.write(bank)
    os.environ["ISYMEM_DIR"] = str(bank)
    os.environ.setdefault("ISYMEM_STATE_DIR", tempfile.mkdtemp())
    import importlib.util
    spec = importlib.util.spec_from_file_location("agent_memory", a.impl or HERE.parent / "agent_memory.py")
    am = importlib.util.module_from_spec(spec)
    sys.modules["agent_memory"] = am
    spec.loader.exec_module(am)

    queries = json.loads(Path(a.queries).read_text(encoding="utf-8"))
    rows, lat, toks = [], [], []
    for q in queries:
        t = time.perf_counter()
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            am.cmd_recall(argparse.Namespace(query=[q["q"]], limit=a.limit, show=False))
        lat.append((time.perf_counter() - t) * 1000)
        out = buf.getvalue()
        toks.append(len(out) / 4)
        # What the agent actually reads: the slugs printed, in order (near-duplicates folded by recall).
        ranked = [ln.split()[1] for ln in out.splitlines()[1:] if re.match(r"^\s+-?\d+\.\d+\s+\S+", ln)]
        exp = q.get("expect", [])
        pos = [ranked.index(s) + 1 for s in exp if s in ranked]
        best = min(pos) if pos else None
        r = {"q": q["q"], "kind": q.get("kind"), "top3": ranked[:3], "best_rank": best}
        if q.get("anchor"):
            r["fail_line_shown"] = q["anchor"].lower() in out.lower()
        if q.get("avoid"):
            new = min(pos) if pos else 99
            old = min((ranked.index(s) + 1 for s in q["avoid"] if s in ranked), default=99)
            r["current_first"] = new < old
            shown_old = [s for s in q["avoid"] if s in out]
            r["obsolete_flagged"] = all(any(line for line in out.splitlines() if s in line and
                                            ("superseded" in line.lower() or "obsolet" in line.lower()))
                                        for s in shown_old) if shown_old else True
        if q.get("dups"):
            r["dup_in_top3"] = any(all(s in ranked[:3] for s in pair) for pair in q["dups"])
            r["dup_flagged"] = any(pair[0] in out and pair[1] in out and "duplic" in out for pair in q["dups"])
        rows.append(r)

    def frac(key, sub=None):
        xs = [r[key] for r in rows if key in r and (sub is None or r["kind"] == sub)]
        return round(sum(1 for x in xs if x) / len(xs), 3) if xs else None
    n = len(rows)
    res = {
        "label": a.label, "bank": "fixture" if not a.bank else "custom", "queries": n,
        "hit@1": round(sum(1 for r in rows if r["best_rank"] == 1) / n, 3),
        "hit@3": round(sum(1 for r in rows if r["best_rank"] and r["best_rank"] <= 3) / n, 3),
        "mrr": round(sum(1 / r["best_rank"] for r in rows if r["best_rank"]) / n, 3),
        "rule_recall@3": round(sum(1 for r in rows if r["kind"] == "rule" and r["best_rank"] and r["best_rank"] <= 3)
                               / max(1, sum(1 for r in rows if r["kind"] == "rule")), 3),
        "fail_line_shown": frac("fail_line_shown"),
        "current_first": frac("current_first"),
        "obsolete_flagged": frac("obsolete_flagged"),
        "dup_in_top3": frac("dup_in_top3"),
        "dup_flagged": frac("dup_flagged"),
        "tokens_mean": round(statistics.mean(toks), 1),
        "latency_ms": {"mean": round(statistics.mean(lat), 2), "p95": round(sorted(lat)[int(0.95 * (n - 1))], 2)},
        "per_query": rows,
    }
    summary = {k: v for k, v in res.items() if k != "per_query"}
    print(json.dumps(summary, indent=1))
    for r in rows:
        flag = "" if r["best_rank"] == 1 else f"  <-- best_rank={r['best_rank']}"
        extra = " ".join(f"{k}={r[k]}" for k in ("fail_line_shown", "current_first", "obsolete_flagged", "dup_in_top3", "dup_flagged") if k in r)
        print(f"  [{r['kind']:<7}] {r['q'][:55]:<55} top3={r['top3']} {extra}{flag}")
    if a.out:
        Path(a.out).write_text(json.dumps(res, indent=1, ensure_ascii=False) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
