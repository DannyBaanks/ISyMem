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

    def test_near_duplicates_are_folded(self):
        out = recall("should I commit the .zig-cache folder")
        self.assertIn("casi duplicado", out)
        self.assertEqual(sum(1 for ln in out.splitlines() if "zig-cache-never-commit" in ln), 1)

    def test_rule_outranks_project_noise_for_risky_action(self):
        slugs = [m.slug for _, m in am.rank(BANK, "borrar los archivos viejos de experimentos")]
        self.assertEqual(slugs[0], "zero-deletion-budget")

    def test_stemming_matches_inflections(self):
        self.assertEqual(am._stem("deleting"), am._stem("delete"))
        self.assertEqual(am._stem("agentes"), am._stem("agente"))
        self.assertEqual(am._stem("creates"), am._stem("create"))


if __name__ == "__main__":
    unittest.main(verbosity=1)
