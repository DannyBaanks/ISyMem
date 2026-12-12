#!/usr/bin/env python3
"""Automated tests for ISyMem Personal Context (ISyPC) v0.1."""
from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))

import isypc  # noqa: E402


class TestISyPC(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = tempfile.TemporaryDirectory()
        self.personal_dir = Path(self.tmp.name) / "personal"
        self.prev_env = os.environ.get("ISYMEM_PERSONAL_DIR")
        os.environ["ISYMEM_PERSONAL_DIR"] = str(self.personal_dir)

    def tearDown(self) -> None:
        if self.prev_env is None:
            os.environ.pop("ISYMEM_PERSONAL_DIR", None)
        else:
            os.environ["ISYMEM_PERSONAL_DIR"] = self.prev_env
        self.tmp.cleanup()

    def _run_cli(self, *args: str, stdin_data: str | None = None) -> subprocess.CompletedProcess[str]:
        env = os.environ.copy()
        env["ISYMEM_PERSONAL_DIR"] = str(self.personal_dir)
        return subprocess.run(
            [sys.executable, str(ROOT / "agent_memory.py"), "personal", *args],
            input=stdin_data,
            capture_output=True,
            text=True,
            env=env,
            check=False,
        )

    def test_01_init_categories_and_extensibility(self) -> None:
        r = self._run_cli("init", "--user", "alice", "--categories", "all", "--json")
        self.assertEqual(r.returncode, 0, r.stderr)
        data = json.loads(r.stdout)
        self.assertEqual(len(data["hubs"]), 12)

        # Custom category works without modifying engine
        rep = isypc.import_items(
            "alice",
            [{
                "category": "music-production",
                "title": "Produce ambient modular synths",
                "summary": "Compone música ambient con sintetizadores modulares.",
                "content": "Usa Eurorack y grabadoras de cinta los fines de semana.",
                "occurred_at": "2026-06-15",
                "source_assistant": "chatgpt",
            }],
        )
        self.assertEqual(rep["counts"]["created"], 1)
        cats = json.loads(self._run_cli("categories", "--user", "alice", "--json").stdout)
        self.assertIn("music-production", [c["slug"] for c in cats["custom"]])

    def test_02_dry_run_does_not_write_and_evidence_invariants(self) -> None:
        items = [
            {
                "category": "communication",
                "title": "Direct technical answers",
                "summary": "Prefers direct answers with file links.",
                "content": "Always include clickable file links and avoid filler.",
                "occurred_at": "2026-07-01",
                "claim_kind": "user_statement",
                "evidence": "verified",  # unbacked verified -> downgraded to observed
                "source_assistant": "chatgpt",
            },
            {
                "category": "thinking",
                "title": "Likely prefers bottom-up debugging",
                "summary": "Seems to inspect logs before theorizing.",
                "content": "Inferred from debugging sessions.",
                "claim_kind": "inference",
                "source_assistant": "chatgpt",
            },
        ]
        dry = isypc.import_items("bob", items, batch_id="b-dry", dry_run=True)
        self.assertTrue(dry["dry_run"])
        self.assertEqual(dry["counts"]["created"], 2)
        self.assertFalse((self.personal_dir / "bob" / "bank").exists())

        real = isypc.import_items("bob", items, batch_id="b-real", dry_run=False)
        self.assertEqual(real["counts"]["created"], 2)
        self.assertEqual(real["counts"]["verified_on_disk"], 2)
        ev_by_cat = {c["category"]: c["evidence"] for c in real["created"]}
        self.assertEqual(ev_by_cat["communication"], "observed")
        self.assertEqual(ev_by_cat["thinking"], "hypothesis")

        # Verify occurred_at is preserved separately from imported_at
        comm_slug = next(c["slug"] for c in real["created"] if c["category"] == "communication")
        md_text = (self.personal_dir / "bob" / "bank" / f"{comm_slug}.md").read_text(encoding="utf-8")
        self.assertIn('occurred_at: "2026-07-01"', md_text)
        self.assertIn("imported_at:", md_text)

    def test_03_exact_dedup_idempotency_and_multi_provenance(self) -> None:
        item = {
            "category": "interests",
            "title": "Likes espresso",
            "summary": "Drinks double espresso in the morning.",
            "content": "Prefers dark roast double espresso without sugar.",
            "occurred_at": "2026-08-10",
            "source_assistant": "chatgpt",
            "source": "ChatGPT Memory",
        }
        r1 = isypc.import_items("carol", [item], batch_id="b1")
        self.assertEqual(r1["counts"]["created"], 1)

        # Same item, same assistant, different batch -> exact dedup (idempotent)
        r2 = isypc.import_items("carol", [item], batch_id="b2")
        self.assertEqual(r2["counts"]["created"], 0)
        self.assertEqual(r2["counts"]["deduplicated_exact"], 1)

        # Same item corroborated by Gemini -> merges provenance without duplicating note
        item_gemini = {**item, "source_assistant": "gemini", "source": "Gemini session 2026-11"}
        r3 = isypc.import_items("carol", [item_gemini], batch_id="b3")
        self.assertEqual(r3["counts"]["created"], 0)
        self.assertEqual(r3["counts"]["provenance_merged"], 1)

        exp = isypc.export_personal("carol")
        self.assertEqual(exp["count"], 1)
        assistants = {p["assistant"] for p in exp["items"][0]["provenance"]}
        self.assertEqual(assistants, {"chatgpt", "gemini"})

    def test_04_semantic_dedup_and_contradiction_preservation(self) -> None:
        base = {
            "category": "ecosystem",
            "title": "Uses Neovim as primary editor",
            "summary": "Uses Neovim as primary code editor on Linux.",
            "content": "Uses Neovim with Zig LSP as primary code editor on Ubuntu Linux.",
            "source_assistant": "chatgpt",
        }
        near_dup = {
            "category": "ecosystem",
            "title": "Primary code editor is Neovim on Linux",
            "summary": "Uses Neovim with Zig LSP as primary code editor on Ubuntu Linux.",
            "content": "Uses Neovim with Zig LSP as primary code editor on Ubuntu Linux daily.",
            "source_assistant": "claude",
        }
        contra = {
            "category": "ecosystem",
            "title": "Avoids Neovim on Linux now",
            "summary": "Stopped using Neovim as primary code editor on Ubuntu Linux.",
            "content": "Avoids Neovim and no longer uses Neovim as primary code editor on Ubuntu Linux.",
            "occurred_at": "2026-11-20",
            "source_assistant": "gemini",
        }

        r1 = isypc.import_items("dave", [base], batch_id="sem-1")
        self.assertEqual(r1["counts"]["created"], 1)

        r2 = isypc.import_items("dave", [near_dup], batch_id="sem-2")
        self.assertEqual(r2["counts"]["created"], 0)
        self.assertEqual(r2["counts"]["deduplicated_semantic"], 1)

        r3 = isypc.import_items("dave", [contra], batch_id="sem-3")
        self.assertEqual(r3["counts"]["created"], 1)
        self.assertEqual(r3["counts"]["contradictions"], 1)

        # BOTH versions must be preserved on disk (never auto-deleted!)
        exp = isypc.export_personal("dave")
        self.assertEqual(exp["count"], 2)
        statuses = {it["status"] for it in exp["items"]}
        self.assertIn("contradicted", statuses)

    def test_05_resume_after_interruption_and_secret_rejection(self) -> None:
        item1 = {
            "id": "isypc_resume_001",
            "category": "projects",
            "title": "Project Alpha",
            "summary": "Building Project Alpha compiler.",
            "content": "Project Alpha compiles custom DSLs.",
            "source_assistant": "chatgpt",
        }
        item2 = {
            "id": "isypc_resume_002",
            "category": "projects",
            "title": "Project Beta",
            "summary": "Building Project Beta runtime.",
            "content": "Project Beta executes deterministic workloads.",
            "source_assistant": "chatgpt",
        }
        synthetic_token = "sk-" + "proj-" + ("a" * 24) + "1234567890"
        secret_item = {
            "id": "isypc_secret_003",
            "category": "ecosystem",
            "title": "OpenAI key",
            "summary": "API token",
            "content": f"My key is {synthetic_token}",
            "source_assistant": "chatgpt",
        }

        # Simulate interrupted batch where only item1 completed
        r1 = isypc.import_items("eve", [item1], batch_id="resume-batch-1")
        self.assertEqual(r1["counts"]["created"], 1)

        # Resume same batch_id with full list including item1, item2, and secret_item
        r2 = isypc.import_items("eve", [item1, item2, secret_item], batch_id="resume-batch-1")
        self.assertTrue(r2["resumed_from_batch"])
        self.assertEqual(r2["counts"]["skipped_resumed"], 1)
        self.assertEqual(r2["counts"]["created"], 1)
        self.assertEqual(r2["counts"]["skipped_secrets"], 1)

    def test_06_export_restore_roundtrip_and_tamper_detection(self) -> None:
        items = [
            {
                "category": "identity",
                "title": "Lives in Mexico",
                "summary": "Based in Mexico, CST timezone.",
                "content": "Native Spanish speaker, works bilingually in ES/EN.",
                "occurred_at": "2026-06",
                "sensitivity": "normal",
                "source_assistant": "chatgpt",
            },
            {
                "category": "relationships",
                "title": "Has a dog named Luna",
                "summary": "Pet dog named Luna.",
                "content": "Adopted Luna in 2024.",
                "sensitivity": "sensitive",
                "source_assistant": "chatgpt",
            },
        ]
        isypc.import_items("frank", items, batch_id="exp-1")

        # Export excluding sensitive / relationships
        filtered = isypc.export_personal("frank", exclude_categories={"relationships"}, max_sensitivity="normal")
        self.assertEqual(filtered["count"], 1)
        self.assertEqual(filtered["items"][0]["category"], "identity")

        # Full export to file + restore to clean user
        export_file = Path(self.tmp.name) / "frank_export.json"
        r_exp = self._run_cli("export", "--user", "frank", "--out", str(export_file), "--json")
        self.assertEqual(r_exp.returncode, 0, r_exp.stderr)
        self.assertTrue(export_file.is_file())

        r_res = self._run_cli("restore", "--user", "frank-restored", "--file", str(export_file), "--json")
        self.assertEqual(r_res.returncode, 0, r_res.stderr)
        res_data = json.loads(r_res.stdout)
        self.assertTrue(res_data["manifest_verified"])
        self.assertEqual(res_data["counts"]["created"], 2)

        # Tampered manifest must fail closed
        tampered = json.loads(export_file.read_text(encoding="utf-8"))
        tampered["items"][0]["title"] = "TAMPERED"
        tampered_file = Path(self.tmp.name) / "tampered.json"
        tampered_file.write_text(json.dumps(tampered), encoding="utf-8")
        r_bad = self._run_cli("restore", "--user", "frank-bad", "--file", str(tampered_file), "--json")
        self.assertNotEqual(r_bad.returncode, 0)

    def test_07_progressive_retrieval_token_budget_benchmark(self) -> None:
        # Populate 24 notes across 12 categories (~moderate real-world bank)
        cats = list(isypc.CANONICAL_CATEGORIES.keys())
        profiles = [
            ("astronomy", "telescopes nebulae spectroscopy observatory starlight"),
            ("ceramics", "kiln stoneware glaze wheel pottery porcelain"),
            ("botany", "orchids chlorophyll greenhouse grafting germination"),
            ("linguistics", "phonology morphology syntax etymology dialects"),
            ("carpentry", "joinery mortise chisel walnut workbench"),
            ("origami", "creases tessellation washi folding geometry"),
            ("jazz", "saxophones bebop syncopation modal improvisation"),
            ("chess", "gambits endgames sicilian rooks zugzwang"),
            ("cycling", "cadence peloton gravel derailleur climbs"),
            ("cooking", "sourdough braising emulsions spices reduction"),
            ("architecture", "cantilevers acoustics daylight concrete timber"),
            ("calligraphy", "nib sumi brushwork parchment flourishes"),
            ("compilers", "parsers llvm bytecode register allocation"),
            ("kernels", "syscalls scheduler paging interrupts virtio"),
            ("robotics", "kinematics actuators lidar odometry servos"),
            ("acoustics", "resonators waveguides decibels harmonics reverb"),
            ("cryptography", "elliptic lattices zero-knowledge hashes ciphers"),
            ("cartography", "projections contours bathymetry meridians gis"),
            ("photogrammetry", "pointclouds triangulation meshes parallax lidar"),
            ("typography", "kerning serifs ligatures baselines hinting"),
            ("fermentation", "lactobacillus koji kombucha brine cultures"),
            ("mycology", "mycelium spores substrate fruiting chanterelles"),
            ("hydroponics", "nutrients aeroponics reservoirs ph-balance leds"),
            ("metallurgy", "annealing quenching alloys forge tempering"),
        ]
        items = []
        for i, (topic, vocab) in enumerate(profiles):
            cat = cats[i % len(cats)]
            items.append({
                "category": cat,
                "title": f"{topic.title()} background",
                "summary": f"Focuses on {topic}: {vocab}.",
                "content": (
                    f"Longitudinal note on {topic} covering {vocab}. " * 10
                    + ("Special keyword: tungsten-otter-starlight." if i == 7 else "")
                ),
                "source_assistant": "chatgpt",
            })
        isypc.import_items("grace", items, batch_id="bench-1")
        bench = isypc.bench_progressive_vs_monolithic("grace", "tungsten-otter-starlight", limit=3)
        self.assertTrue(bench["ok"])
        self.assertEqual(bench["total_notes"], 24)
        self.assertGreater(bench["progressive_l0_l2"]["token_reduction_pct"], 50.0)
        self.assertGreater(bench["progressive_l0_l3_topk"]["token_reduction_pct"], 50.0)


if __name__ == "__main__":
    unittest.main()
