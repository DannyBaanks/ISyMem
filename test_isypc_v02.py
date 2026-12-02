#!/usr/bin/env python3
"""ISyPC v0.2 comprehensive test suite (Blocks B, C, D, E, F, G, H01-H03, H05-H07).

All mutating tests run in isolated temporary directories via ISYMEM_PERSONAL_DIR.
Never mutates any real user corpus.
"""
import concurrent.futures
import json
import os
import stat
import sys
import tempfile
import time
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

import agent_memory as am
import isypc


def sample_items() -> list[dict]:
    return [
        {
            "category": "communication",
            "title": "Idioma preferido español",
            "summary": "Prefiere recibir respuestas en español claro y directo.",
            "content": "El usuario prefiere interactuar y recibir respuestas en español.",
            "claim_kind": "user_statement",
            "evidence": "observed",
            "status": "active",
            "sensitivity": "normal",
            "source_assistant": "chatgpt",
        },
        {
            "category": "instructions",
            "title": "Nunca guardar secretos",
            "summary": "Prohibido persistir tokens, claves API o contraseñas en memoria.",
            "content": "Regla persistente: nunca almacenar credenciales ni secretos en ISyMem.",
            "occurred_at": "2026-12-01",
            "claim_kind": "user_statement",
            "evidence": "observed",
            "status": "active",
            "sensitivity": "normal",
            "source_assistant": "chatgpt",
        },
        {
            "category": "instructions",
            "title": "Excepción histórica temporal",
            "summary": "Excepción puntual ya cerrada para un sprint antiguo.",
            "content": "Solo aplicó durante una intervención puntual del 2026-11-01.",
            "occurred_at": "2026-11-01",
            "claim_kind": "user_statement",
            "evidence": "observed",
            "status": "historical",
            "sensitivity": "normal",
            "source_assistant": "chatgpt",
        },
        {
            "category": "projects",
            "title": "Proyecto Atlas en Zig",
            "summary": "Motor experimental Atlas escrito en Zig con pruebas deterministas.",
            "content": "Atlas usa pruebas deterministas y verificación de hashes SHA-256.",
            "occurred_at": "2026-11-20",
            "source_date": "2026-11-21",
            "verification_hint": "verify_repo_state",
            "claim_kind": "observation",
            "evidence": "observed",
            "status": "active",
            "sensitivity": "normal",
            "source_assistant": "chatgpt",
            "relations": [{"type": "depends_on", "target": "instructions-nunca-guardar-secretos"}],
        },
        {
            "category": "relationships",
            "title": "Asunto familiar reservado",
            "summary": "Nota sensible separada para revisión explícita.",
            "content": "Información familiar sensible que no debe entrar automáticamente en modo SIMPLE.",
            "claim_kind": "user_statement",
            "evidence": "observed",
            "status": "active",
            "sensitivity": "sensitive",
            "source_assistant": "chatgpt",
        },
    ]


class TestISyPCv02(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory(prefix="isypc-v02-test-")
        self._prev_dir = os.environ.get("ISYMEM_PERSONAL_DIR")
        os.environ["ISYMEM_PERSONAL_DIR"] = self._tmp.name

    def tearDown(self) -> None:
        if self._prev_dir is None:
            os.environ.pop("ISYMEM_PERSONAL_DIR", None)
        else:
            os.environ["ISYMEM_PERSONAL_DIR"] = self._prev_dir
        self._tmp.cleanup()

    def test_h01_simple_e2e_preview_approval_receipt_and_recall(self) -> None:
        items = sample_items()
        # 1. Compact SIMPLE preview automatically separates sensitive items and emits approval_digest
        prev = isypc.preview_migration("alice", items, mode="simple", source_assistant="chatgpt")
        self.assertTrue(prev["ok"])
        self.assertEqual(prev["mode"], "simple")
        self.assertEqual(prev["summary"]["total_input"], 5)
        self.assertEqual(prev["summary"]["ordinary_ready"], 4)
        self.assertEqual(prev["summary"]["held_sensitive_for_separate_review"], 1)
        self.assertEqual(len(prev["held_sensitive"]), 1)
        self.assertTrue(len(prev["approval_digest"]) == 64)

        # 2. Import ordinary items using the exact global approval_digest
        ordinary = [it for it in items if it["sensitivity"] == "normal"]
        imp = isypc.import_items(
            "alice",
            ordinary,
            batch_id="simple-mig-01",
            migration_id="mig-alice-01",
            mode="simple",
            source_assistant="chatgpt",
            imported_by="chatgpt",
            max_sensitivity="normal",
            approved_payload_sha256=prev["approval_digest"],
            verbosity="normal",
        )
        self.assertTrue(imp["ok"])
        self.assertEqual(imp["counts"]["created"], 4)
        self.assertEqual(imp["transaction_status"], "completed")
        self.assertTrue(len(imp["receipt_sha256"]) == 64)

        # Verify v2 receipt persisted with 0600 permissions and valid self-hash
        rpath = Path(imp["receipt_path"])
        self.assertTrue(rpath.is_file())
        self.assertEqual(stat.S_IMODE(rpath.stat().st_mode), 0o600)
        rec = json.loads(rpath.read_text(encoding="utf-8"))
        self.assertEqual(rec["receipt_version"], isypc.RECEIPT_VERSION)
        self.assertEqual(rec["receipt_sha256"], isypc._receipt_sha256(rec))
        self.assertEqual(len(rec["entries"]), 4)
        self.assertTrue(all(len(e["file_sha256"]) == 64 and e["bytes"] > 0 for e in rec["entries"]))

        # 3. Natural Spanish retrieval & abstention
        rec_lang = isypc.personal_recall_view("alice", "¿En qué idioma prefiere que le respondan?", agent="chatgpt", max_sensitivity="normal")
        self.assertEqual(rec_lang["status"], "OK")
        self.assertIn("idioma", rec_lang["items"][0]["slug"])

        rec_neg = isypc.personal_recall_view("alice", "receta tradicional de paella valenciana mariscos", agent="chatgpt", max_sensitivity="normal")
        self.assertEqual(rec_neg["status"], am.NO_RELEVANT_MEMORY)
        self.assertEqual(rec_neg["hits"], 0)

        # 4. Export includes versioned manifests
        exp = isypc.export_personal("alice")
        self.assertEqual(exp["count"], 4)
        self.assertIn("content_v1", exp["manifests"])
        self.assertIn("physical_v1", exp["manifests"])
        self.assertIn("unicode_nfc_preview_v2", exp["manifests"])

    def test_h02_complete_e2e_batches_relations_contradictions_and_l2(self) -> None:
        b1 = sample_items()[:4]
        # Dry-run first
        d1 = isypc.import_items("bob", b1, batch_id="comp-b01", migration_id="mig-bob", mode="complete", dry_run=True, source_assistant="chatgpt")
        self.assertTrue(d1["ok"])
        self.assertEqual(d1["counts"]["created"], 4)

        # Commit batch 1
        r1 = isypc.import_items("bob", b1, batch_id="comp-b01", migration_id="mig-bob", mode="complete", dry_run=False, source_assistant="chatgpt")
        self.assertTrue(r1["ok"])
        self.assertEqual(r1["counts"]["created"], 4)

        # Batch 2: contradiction + inference + duplicate from another assistant
        b2 = [
            {**b1[0], "source_assistant": "claude"},  # exact dup from another assistant -> provenance merge
            {
                "category": "communication",
                "title": "Cambio de idioma a inglés",
                "summary": "Ahora evita español y prefiere respuestas en inglés.",
                "content": "El usuario ya no usa español y evita respuestas en español.",
                "claim_kind": "observation",
                "evidence": "observed",
                "status": "active",
                "sensitivity": "normal",
                "source_assistant": "claude",
            },
            {
                "category": "thinking",
                "title": "Tendencia a verificación empírica",
                "summary": "Inferencia sobre preferencia metodológica.",
                "content": "El asistente infiere una inclinación fuerte por controles negativos.",
                "claim_kind": "inference",
                "status": "active",
                "sensitivity": "normal",
                "source_assistant": "claude",
            },
        ]
        r2 = isypc.import_items("bob", b2, batch_id="comp-b02", migration_id="mig-bob", mode="complete", source_assistant="claude")
        self.assertTrue(r2["ok"])
        self.assertEqual(r2["counts"]["provenance_merged"], 1)
        self.assertGreaterEqual(r2["counts"]["contradictions"], 1)
        # Verify inference defaulted to evidence=hypothesis
        inf_created = [c for c in r2["created"] if c["category"] == "thinking"][0]
        self.assertEqual(inf_created["evidence"], "hypothesis")

        # Dynamic L2: instructions has 1 active @rule and 1 historical (historical MUST NOT be projected as active)
        ctx = isypc.personal_context_view("bob", "instructions", agent="chatgpt", max_sensitivity="normal")
        self.assertTrue(ctx["ok"])
        self.assertEqual(ctx["active_count"], 1)
        self.assertEqual(ctx["historical_count"], 1)
        self.assertEqual(ctx["l2_count"], 1)
        self.assertIn("@rule #instructions", ctx["anchors"])
        self.assertNotIn("Excepción histórica temporal", ctx["anchors"])

    def test_h03_interoperability_simple_to_complete_and_back(self) -> None:
        ordinary = [it for it in sample_items() if it["sensitivity"] == "normal"]
        # Start in SIMPLE with 2 items
        r_s1 = isypc.import_items("carol", ordinary[:2], batch_id="s-01", mode="simple", source_assistant="chatgpt", max_sensitivity="normal")
        self.assertEqual(r_s1["counts"]["created"], 2)

        # Continue in COMPLETE with all 4 items (same bank, no duplicates!)
        r_c1 = isypc.import_items("carol", [{**x, "source_assistant": "claude"} for x in ordinary], batch_id="c-01", mode="complete", source_assistant="claude")
        self.assertEqual(r_c1["counts"]["provenance_merged"], 2)
        self.assertEqual(r_c1["counts"]["created"], 2)

        # Return to SIMPLE with an overlapping + 1 new item (from gemini)
        extra = {
            "category": "plans",
            "title": "Publicar herramienta open source",
            "summary": "Quiere publicar la herramienta cuando pase pruebas.",
            "content": "Objetivo de publicación pública tras auditoría.",
            "source_assistant": "gemini",
        }
        r_s2 = isypc.import_items("carol", [{**ordinary[0], "source_assistant": "gemini"}, extra], batch_id="s-02", mode="simple", source_assistant="gemini", max_sensitivity="normal")
        self.assertEqual(r_s2["counts"]["provenance_merged"], 1)
        self.assertEqual(r_s2["counts"]["created"], 1)

        # Verify total unique notes = 5, provenance merged across chatgpt+claude+gemini on ordinary[0]
        exp = isypc.export_personal("carol")
        self.assertEqual(exp["count"], 5)
        lang_note = [it for it in exp["items"] if it["category"] == "communication"][0]
        provs = {p["assistant"] for p in lang_note["provenance"]}
        self.assertEqual(provs, {"chatgpt", "claude", "gemini"})

        # Round-trip access_policy + relations survival through export -> restore to new user
        acl_item = {
            "category": "projects",
            "title": "Nota con ACL individual",
            "summary": "Visible solo para claude.",
            "content": "Contenido restringido a claude.",
            "access_policy": {"allow_agents": ["claude"], "deny_agents": ["chatgpt"]},
            "relations": [{"type": "refines", "target": lang_note["slug"]}],
            "source_assistant": "claude",
        }
        isypc.import_items("carol", [acl_item], batch_id="c-acl", mode="complete", source_assistant="claude")
        bundle = isypc.export_personal("carol")
        restored = isypc.import_items("carol_copy", bundle["items"], batch_id="restore-1", mode="complete", source_assistant="restore")
        self.assertTrue(restored["ok"])
        exp_copy = isypc.export_personal("carol_copy")
        acl_copy = [it for it in exp_copy["items"] if it["title"] == "Nota con ACL individual"][0]
        self.assertEqual(acl_copy["access_policy"], {"allow_agents": ["claude"], "deny_agents": ["chatgpt"]})
        self.assertEqual(acl_copy["relations"], [{"type": "refines", "target": lang_note["slug"]}])

    def test_h05_operational_failures_tamper_conflict_and_concurrency(self) -> None:
        ordinary = [it for it in sample_items() if it["sensitivity"] == "normal"]
        prev = isypc.preview_migration("dave", ordinary[:2], mode="simple", source_assistant="chatgpt")

        # 1. Altered payload after approval MUST fail closed
        tampered = list(ordinary[:2]) + [ordinary[2]]
        bad = isypc.import_items(
            "dave",
            tampered,
            batch_id="tamper-1",
            mode="simple",
            max_sensitivity="normal",
            approved_payload_sha256=prev["approval_digest"],
        )
        self.assertFalse(bad["ok"])
        self.assertEqual(bad["error"], "approval_payload_mismatch")

        # 2. Valid import under batch-1, then disjoint reuse of batch-1 -> batch_id_conflict
        ok1 = isypc.import_items("dave", [ordinary[0]], batch_id="batch-1", mode="complete", source_assistant="chatgpt")
        self.assertTrue(ok1["ok"])
        conflict = isypc.import_items("dave", [ordinary[1]], batch_id="batch-1", mode="complete", source_assistant="chatgpt")
        self.assertFalse(conflict["ok"])
        self.assertEqual(conflict["error"], "batch_id_conflict")

        # 3. Verbosity levels never hide material errors or secrets
        bad_secret = "sk-" + "ant-" + ("z" * 28)
        mixed = [
            {"category": "identity"},  # invalid: missing content/summary
            {"category": "ecosystem", "title": "Leak", "content": f"key={bad_secret}"},
        ]
        q_rep = isypc.import_items("dave", mixed, batch_id="err-quiet", mode="simple", verbosity="quiet")
        self.assertEqual(q_rep["counts"]["errors"], 1)
        self.assertEqual(q_rep["counts"]["skipped_secrets"], 1)
        self.assertTrue(len(q_rep["errors"]) == 1)
        self.assertTrue(len(q_rep["skipped_secrets"]) == 1)
        self.assertNotIn(bad_secret, json.dumps(q_rep))

        # 4. Concurrent imports on separate batches lose zero notes (distinct topics to avoid intentional semantic dedup)
        conc_topics = [
            ("Compilador Zig", "Optimiza compilación cruzada aarch64 con caché incremental."),
            ("Motor Audio DSP", "Calcula espectrogramas FFT en tiempo real sin latencia."),
            ("Simulador Clima", "Modela lluvia, viento y ciclos estacionales deterministas."),
            ("Cliente Bluetooth", "Gestiona emparejamiento seguro con dispositivos BLE locales."),
            ("Parser Binario ELF", "Extrae tablas de símbolos y secciones ejecutables Linux."),
            ("Planificador Tareas", "Coordina colas asíncronas con prioridad y backoff."),
            ("Índice Léxico BM25", "Rankea documentos técnicos usando frecuencias inversas."),
            ("Monitor Térmico GPU", "Supervisa temperatura VRAM y frecuencias bajo carga CUDA."),
        ]

        def _worker(i: int) -> dict:
            t, c = conc_topics[i]
            return isypc.import_items(
                "dave_conc",
                [{"category": "projects", "title": t, "summary": c, "content": c}],
                batch_id=f"conc-{i}",
                mode="simple",
                source_assistant="chatgpt",
            )

        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as ex:
            results = list(ex.map(_worker, range(8)))
        self.assertTrue(all(r["ok"] and r["counts"]["created"] == 1 for r in results))
        self.assertEqual(isypc.export_personal("dave_conc")["count"], 8)

    def test_h06_ergonomics_simple_vs_complete_controlled_dataset(self) -> None:
        # 12 distinct controlled ordinary units across 4 categories
        raw_specs = [
            ("communication", "Idioma español", "Prefiere respuestas claras en español."),
            ("communication", "Tono directo", "Aprecia explicaciones directas sin relleno."),
            ("communication", "Crítica técnica", "Valora fricción constructiva y verificación."),
            ("instructions", "Cero secretos", "Nunca almacenar tokens ni contraseñas en memoria."),
            ("instructions", "Inspección previa", "Revisar git status y contratos antes de editar."),
            ("instructions", "Commits atómicos", "Confirmar cada paso verificado con rutas explícitas."),
            ("projects", "Motor Decimalbolge", "Aritmética decimal multiprecisión en Zig."),
            ("projects", "Reproductor ISyMusic", "PWA offline local-first con ecualizador WebAudio."),
            ("projects", "Memoria ISyMem", "Banco Markdown portable con recuperación progresiva."),
            ("skills", "Arquitectura modular", "Divide sistemas complejos en contratos desacoplados."),
            ("skills", "Diagnóstico empírico", "Aísla regresiones mediante controles negativos."),
            ("skills", "Gestión de grafos", "Modela dependencias y relaciones entre componentes."),
        ]
        dataset = [
            {"category": cat, "title": title, "summary": body, "content": body, "source_assistant": "chatgpt"}
            for cat, title, body in raw_specs
        ]
        # SIMPLE: 1 preview + 1 global approval + 1 normal-verbosity import
        t0 = time.perf_counter()
        p_simple = isypc.preview_migration("ergo_simple", dataset, mode="simple", source_assistant="chatgpt")
        r_simple = isypc.import_items(
            "ergo_simple", dataset, batch_id="s-all", mode="simple",
            source_assistant="chatgpt", max_sensitivity="normal",
            approved_payload_sha256=p_simple["approval_digest"], verbosity="normal",
        )
        t_simple_ms = (time.perf_counter() - t0) * 1000.0
        bytes_simple = len(json.dumps(p_simple)) + len(json.dumps(r_simple))

        # COMPLETE: 3 thematic batches x (dry-run + verbose import)
        t1 = time.perf_counter()
        bytes_complete = 0
        for b_idx in range(3):
            chunk = dataset[b_idx * 4 : (b_idx + 1) * 4]
            dr = isypc.import_items("ergo_complete", chunk, batch_id=f"c-{b_idx}", mode="complete", dry_run=True, verbosity="verbose")
            im = isypc.import_items("ergo_complete", chunk, batch_id=f"c-{b_idx}", mode="complete", dry_run=False, verbosity="verbose")
            bytes_complete += len(json.dumps(dr)) + len(json.dumps(im))
        t_complete_ms = (time.perf_counter() - t1) * 1000.0

        # Both yield identical 12-unit coverage; SIMPLE uses fewer approvals (1 vs 3) and smaller output volume
        self.assertEqual(isypc.export_personal("ergo_simple")["count"], 12)
        self.assertEqual(isypc.export_personal("ergo_complete")["count"], 12)
        self.assertLess(bytes_simple, bytes_complete)
        self.assertGreater(t_simple_ms, 0)
        self.assertGreater(t_complete_ms, 0)

    def test_h07_real_corpus_readonly_compatibility(self) -> None:
        # Strictly read-only check against real personal:danny if present on machine
        real_dir = Path.home() / ".local" / "share" / "isymem" / "personal"
        if not (real_dir / "danny" / "bank").is_dir():
            self.skipTest("Real personal:danny corpus not present")
        os.environ["ISYMEM_PERSONAL_DIR"] = str(real_dir)
        exp = isypc.export_personal("danny")
        self.assertEqual(exp["count"], 379)
        self.assertEqual(exp["manifest_sha256"], "7e96d32a231567a9e960e4a745c6bd3ca86eded295b13659a20d431de05650fc")
        rec = isypc.reconstruct_receipt_state("danny", "chatgpt-personal-b01-identity-communication")
        self.assertTrue(rec["ok"])
        self.assertEqual(rec["provenance_tag"], "RECONSTRUCTED_CURRENT_STATE")
        self.assertEqual(rec["matched_count"], 16)


if __name__ == "__main__":
    unittest.main(verbosity=2)
