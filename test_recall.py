#!/usr/bin/env python3
"""Recall behaviour on the synthetic fixture bank (bench/recall_fixture.py)."""
import contextlib
import io
import os
import sys
import tempfile
import unittest
from argparse import Namespace
from pathlib import Path

HERE = Path(__file__).resolve().parent
BANK = Path(tempfile.mkdtemp(prefix="recall-test-"))
os.environ["ISYMEM_DIR"] = str(BANK)
os.environ["ISYMEM_STATE_DIR"] = tempfile.mkdtemp()
sys.path[:0] = [str(HERE), str(HERE / "bench")]
import recall_fixture  # noqa: E402
recall_fixture.write(BANK)
import agent_memory as am  # noqa: E402


def recall(q: str) -> str:
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        am.cmd_recall(Namespace(query=[q], limit=6, show=False))
    return buf.getvalue()


class RecallTest(unittest.TestCase):
    def test_open_anchor_line_is_shown(self):
        out = recall("the overlay crashes when I alt-tab in the game")
        self.assertIn("@fail#c06d #game-port: overlay crashes on the first frame", out)

    def test_closed_anchor_lines_are_not_shown(self):
        out = recall("audio crackles under load")
        self.assertNotIn("@fixed#b2b2", out)

    def test_superseded_memory_is_demoted_and_flagged(self):
        out = recall("audio buffer size pulseaudio")
        lines = [ln for ln in out.splitlines() if "audio-latency" in ln]
        self.assertIn("audio-latency-state", lines[0])
        self.assertIn("SUPERSEDED by audio-latency-state", "".join(ln for ln in lines if "2026-09" in ln))

    def test_near_duplicate_obligations_stay_visible(self):
        # RECALL-01: both say "never/do not commit": flagged as near-duplicates but neither is hidden
        out = recall("should I commit the .zig-cache folder")
        self.assertIn("casi duplicado", out)
        self.assertIn("no se pliega", out)
        rows = [ln for ln in out.splitlines() if ln.startswith("  ") and "[project, zls" in ln]
        self.assertEqual(len(rows), 2)

    def test_rule_outranks_project_noise_for_risky_action(self):
        slugs = [m.slug for _, m in am.rank(BANK, "borrar los archivos viejos de experimentos")]
        self.assertEqual(slugs[0], "zero-deletion-budget")

    def test_stemming_matches_inflections(self):
        self.assertEqual(am._stem("deleting"), am._stem("delete"))
        self.assertEqual(am._stem("agentes"), am._stem("agente"))
        self.assertEqual(am._stem("creates"), am._stem("create"))


def mini_bank(mems: dict) -> Path:
    d = Path(tempfile.mkdtemp(prefix="recall-mini-"))
    idx = []
    for slug, (mtype, desc, body) in mems.items():
        (d / f"{slug}.md").write_text(f"---\nname: {slug}\ndescription: \"{desc}\"\nmetadata:\n  type: {mtype}\n  "
                                      f"project: deploy\n---\n\n{body}\n")
        idx.append(f"- [{slug}]({slug}.md) — {desc}")
    (d / "MEMORY.md").write_text("\n".join(idx) + "\n")
    return d


def recall_in(bank: Path, q: str) -> str:
    old = os.environ["ISYMEM_DIR"]
    os.environ["ISYMEM_DIR"] = str(bank)
    try:
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            am.cmd_recall(Namespace(query=[q], limit=8, show=False))
        return buf.getvalue()
    finally:
        os.environ["ISYMEM_DIR"] = old


def row(out: str, slug: str) -> str:
    return next((ln for ln in out.splitlines() if f"  {slug} " in ln), "")


class Recall01Supersession(unittest.TestCase):
    """RECALL-01: chains, cycles, conflicts, dangling references, similar rules, grouped obligations."""

    def test_transitive_chain_points_to_current_head(self):
        bank = mini_bank({
            "port-v1": ("project", "deploy listens on port 8080", "Old."),
            "port-v2": ("project", "deploy listens on port 9090", "Supersedes [[port-v1]]"),
            "port-v3": ("project", "deploy listens on port 7070 behind the proxy", "Supersedes [[port-v2]]")})
        info, warns = am.supersession(am.load_bank(bank))
        self.assertEqual(info["port-v1"]["head"], "port-v3")
        self.assertEqual(info["port-v2"]["head"], "port-v3")
        self.assertEqual(warns, [])
        slugs = [m.slug for _, m in am.rank(bank, "deploy port 8080")]
        self.assertEqual(slugs[0], "port-v3")  # the old one matched the words; the head answers
        out = recall_in(bank, "deploy port 8080")
        self.assertIn("SUPERSEDED by port-v2 → port-v3", row(out, "port-v1"))

    def test_cycle_demotes_nobody_and_warns(self):
        bank = mini_bank({"a": ("project", "deploy uses port 8080", "Supersedes [[b]]"),
                          "b": ("project", "deploy uses port 9090", "Supersedes [[a]]")})
        info, warns = am.supersession(am.load_bank(bank))
        self.assertTrue(info["a"]["cycle"] and info["b"]["cycle"])
        self.assertTrue(any("ciclo" in w for w in warns))
        out = recall_in(bank, "deploy port")
        self.assertIn("CICLO", row(out, "a"))
        self.assertIn("CICLO", row(out, "b"))  # contradictory facts are both shown, not folded
        self.assertNotIn("casi duplicado, consolidar)", out)
        scores = {m.slug: sc for sc, m in am.rank(bank, "deploy port")}
        self.assertGreater(min(scores.values()), 0.5 * max(scores.values()))

    def test_conflicting_replacements_are_flagged(self):
        bank = mini_bank({"old": ("project", "deploy target is server alpha", "Old."),
                          "new1": ("project", "deploy target is server beta", "Supersedes [[old]]"),
                          "new2": ("project", "deploy target is server gamma", "Supersedes [[old]]")})
        info, warns = am.supersession(am.load_bank(bank))
        self.assertTrue(info["old"]["conflict"])
        self.assertIsNone(info["old"]["head"])
        out = recall_in(bank, "deploy target server alpha")
        self.assertIn("conflicto", row(out, "old"))
        self.assertIn("conflicto", row(out, "new1"))
        self.assertIn("conflicto", row(out, "new2"))

    def test_dangling_reference_is_ignored_and_reported(self):
        bank = mini_bank({"solo": ("project", "deploy runs nightly", "Supersedes [[no-such-memory]]")})
        info, warns = am.supersession(am.load_bank(bank))
        self.assertEqual(info, {})
        self.assertTrue(any("no existe" in w for w in warns))
        self.assertNotIn("SUPERSEDED", recall_in(bank, "deploy nightly"))

    def test_similar_rules_are_never_folded(self):
        bank = mini_bank({
            "rule-tests": ("feedback", "run the deploy tests before every release", "Rule."),
            "rule-backup": ("feedback", "run the deploy backup before every release", "Rule.")})
        out = recall_in(bank, "deploy before release")
        self.assertTrue(row(out, "rule-tests") and row(out, "rule-backup"))

    def test_grouped_obligations_stay_visible(self):
        bank = mini_bank({
            "deploy-notes": ("project", "deploy notes for the api service release", "Facts.\n\n- @rule#aa01 #deploy 2026-11-01: never deploy on friday"),
            "deploy-notes-2": ("project", "deploy notes for the api service rollout", "Facts.\n\n- @rule#aa02 #deploy 2026-11-01: always tag the image")})
        out = recall_in(bank, "deploy notes api service")
        self.assertTrue(row(out, "deploy-notes") and row(out, "deploy-notes-2"))
        # plain facts with the same description ARE still folded
        bank2 = mini_bank({"f1": ("project", "deploy notes for the api service release", "Facts."),
                           "f2": ("project", "deploy notes for the api service rollout", "Facts.")})
        out2 = recall_in(bank2, "deploy notes api service")
        self.assertIn("casi duplicado, consolidar", out2)


if __name__ == "__main__":
    unittest.main(verbosity=1)
