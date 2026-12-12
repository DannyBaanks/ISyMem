"""Regression cases for the visible Markdown and supersession used by recall."""

import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


class RecallVisibilityTest(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.bank = Path(self.temp.name)

    def note(self, slug, description, body):
        (self.bank / f"{slug}.md").write_text(
            f'---\nname: {slug}\ndescription: "{description}"\nmetadata:\n'
            f'  type: project\n  project: demo\n---\n\n{body}\n', encoding="utf-8")

    def cli(self, *args, code=0):
        cmd = [sys.executable, "-B", str(Path(__file__).with_name("agent_memory.py")), *args]
        env = {**os.environ, "ISYMEM_DIR": str(self.bank), "ISYMEM_STATE_DIR": str(self.bank / "state"),
               "PYTHONIOENCODING": "utf-8"}
        result = subprocess.run(cmd, env=env, capture_output=True, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, code, result.stdout + result.stderr)
        return result.stdout

    def test_visible_text_survives_comments_but_hidden_edges_and_rules_do_not(self):
        self.note("original", "Original", "Termómetro exterior.")
        body = """Prefacio. <!-- procedencia -->
<!--
Supersedes [[original]]
- @rule#aaaa #demo 2026-12-09: cuarzo violeta
-->
Cambio de témpera ultramarina."""
        self.note("bitacora", "Bitácora", body)
        self.assertIn("bitacora", self.cli("recall", "témpera ultramarina"))
        self.cli("recall", "cuarzo violeta", code=1)
        self.assertNotIn("bitacora", self.cli("graph", "original"))
        result = self.cli("recall", "termómetro exterior")
        self.assertNotIn("SUPERSEDED", result)
        self.assertNotIn("bitacora", result)

    def test_replaced_rules_remain_in_history_but_are_not_open_facts(self):
        self.note("anterior", "Anterior", "- @rule#aaaa #demo 2026-12-09: pintura calibrador siempre roja")
        self.assertIn("@rule#aaaa", self.cli("recall", "pintura calibrador"))
        self.note("vigente", "Vigente", "Supersedes [[anterior]]\n"
                  "- @rule#bbbb #demo 2026-12-10: pintura calibrador siempre azul")
        result = self.cli("recall", "pintura calibrador")
        self.assertIn("SUPERSEDED by vigente", result)
        self.assertIn("@rule#bbbb", result)
        self.assertNotIn("@rule#aaaa", result)
        self.assertIn("@rule#aaaa", self.cli("show", "anterior"))
        self.assertIn("vigente", self.cli("graph", "anterior"))

    def test_replacement_of_two_matching_notes_is_ranked_once(self):
        self.note("alfa", "Calibrador antiguo", "Medida calibrador")
        self.note("beta", "Calibrador rojo", "Tomo calibrador")
        self.note("vigente", "Dispositivo reciente", "Supersedes [[alfa]]\nSupersedes [[beta]]")
        result = self.cli("recall", "calibrador")
        self.assertEqual(self.ranked_slugs(result), ["vigente", "alfa", "beta"])

    def test_conflict_reached_through_a_chain_offers_both_current_choices(self):
        self.note("origen", "Calibrador", "Informe inicial")
        self.note("paso", "Intermedio", "Supersedes [[origen]]")
        self.note("verde", "Manual A", "Supersedes [[paso]]")
        self.note("azul", "Manual B", "Supersedes [[paso]]")
        result = self.cli("recall", "calibrador")
        self.assertEqual(set(self.ranked_slugs(result)[:2]), {"verde", "azul"})
        self.assertIn("conflicto", result)

    @staticmethod
    def ranked_slugs(output):
        return [parts[1] for line in output.splitlines() if (parts := line.split())
                and parts[0].replace(".", "", 1).isdigit()]


if __name__ == "__main__":
    unittest.main()
