#!/usr/bin/env python3
"""ISyMem Personal Context (ISyPC) v0.1 — portable user-owned personal context engine.

Reuses ISyMem's native Markdown bank (`agent_memory.py`) with zero external dependencies:
  - Space: personal:<user_id> at ~/.local/share/isymem/personal/<user_id>/{bank,state,imports,exports}
  - Taxonomy: 12 canonical categories mapped to native ISyMem hubs (`hub-<category>.md`) + extensible custom categories
  - Progressive retrieval: L0 (index/categories) -> L1 (hub card) -> L2 (anchors/recall) -> L3 (full note + provenance)
  - Batch import: dry-run, exact & semantic deduplication, idempotency, resume via batch_id,
    contradiction preservation (never auto-deletes), multi-assistant provenance, secret rejection
  - Portable exchange format: isypc.v1 JSON with SHA-256 manifest (export & restore)
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import sys
import time
import unicodedata
from pathlib import Path
from typing import Any

import agent_memory as am

SCHEMA_VERSION = "isypc.v1"

CANONICAL_CATEGORIES: dict[str, tuple[str, str]] = {
    "identity": ("Identidad y perfil", "Nombre, alias, ubicación, idiomas, rol y contexto vital básico."),
    "interests": ("Intereses y preferencias", "Gustos, temas de interés, estética y preferencias personales."),
    "relationships": ("Relaciones personales y mascotas", "Familia, pareja, amigos, colaboradores cercanos y mascotas."),
    "history": ("Historia y cronología", "Hitos biográficos, etapas vitales y acontecimientos fechados."),
    "projects": ("Proyectos y evolución", "Proyectos personales/profesionales, metas y evolución temporal."),
    "skills": ("Conocimientos y habilidades", "Dominios técnicos, lenguajes, experiencia práctica y estudio."),
    "thinking": ("Pensamiento y metodología", "Forma de razonar, toma de decisiones y principios de trabajo."),
    "communication": ("Comunicación y colaboración", "Tono preferido, idioma, estilo de feedback y detalle."),
    "instructions": ("Instrucciones persistentes", "Reglas estables de interacción que el usuario prefiere en sus asistentes."),
    "plans": ("Planes y objetivos", "Metas a corto, mediano y largo plazo y roadmaps personales."),
    "lessons": ("Experiencias, errores y aprendizajes", "Incidentes vividos, errores y aprendizajes prácticos."),
    "ecosystem": ("Ecosistema tecnológico e infraestructura", "Hardware, sistemas operativos, editores y herramientas (sin secretos)."),
}

CLAIM_KINDS = ("user_statement", "observation", "inference")
EVIDENCE_LEVELS = ("hypothesis", "observed", "verified", "demonstrated")
STATUS_VALUES = ("active", "superseded", "contradicted", "historical", "archived")
SENSITIVITY_ORDER = ("public", "normal", "sensitive", "private")

USER_ID_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")
CATEGORY_RX = re.compile(r"^[a-z0-9][a-z0-9_.-]{0,63}$")
BATCH_ID_RX = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,79}$")
AGENT_ID_RX = re.compile(r"^[a-z0-9][a-z0-9_-]{0,31}$")

# Polarity markers for lightweight bilingual (ES/EN) contradiction detection
_POS_MARKERS = {
    "prefiere", "prefiero", "gusta", "encanta", "ama", "usa", "utiliza", "siempre", "favorito", "favorita",
    "acepta", "quiere", "trabaja", "vive", "activo", "activa", "habilitado",
    "prefer", "prefers", "like", "likes", "love", "loves", "uses", "use", "always", "favorite", "wants", "enjoys",
}
_NEG_MARKERS = {
    "evita", "evito", "odia", "detesta", "nunca", "jamas", "rechaza", "abandono", "dejo", "descarta",
    "prohibe", "prohibido", "inactivo", "deshabilitado",
    "avoid", "avoids", "hate", "hates", "dislike", "dislikes", "never", "stopped", "dropped", "forbid", "refuses",
}
_NEG_PHRASES = (
    "no le gusta", "no me gusta", "no usa", "no utiliza", "no quiere", "no prefiere", "dejo de", "dejó de",
    "does not like", "doesn't like", "do not like", "don't like", "does not use", "doesn't use",
    "no longer", "stopped using", "not anymore", "ya no",
)


def normalize_user_id(raw: str | None, fallback: str = "default") -> str:
    cleaned = (raw or "").strip().lower() or fallback
    if not USER_ID_RX.test(cleaned) if hasattr(USER_ID_RX, "test") else not USER_ID_RX.match(cleaned):
        raise ValueError(f"user_id inválido '{raw}': usa minúsculas, dígitos, '-' o '_' (1-32 chars)")
    return cleaned


def normalize_category(raw: str | None, fallback: str = "identity") -> str:
    cleaned = (raw or "").strip().lower() or fallback
    if ".." in cleaned or not CATEGORY_RX.match(cleaned):
        raise ValueError(f"category inválida '{raw}': usa kebab-case alfanumérico (sin '..' ni '/')")
    return cleaned


def normalize_batch_id(raw: str | None) -> str:
    cleaned = (raw or "").strip()
    if not cleaned:
        return f"batch-{dt.datetime.now(dt.timezone.utc).strftime('%Y%m%d-%H%M%S')}"
    if ".." in cleaned or not BATCH_ID_RX.match(cleaned):
        raise ValueError(f"batch_id inválido '{raw}'")
    return cleaned


def normalize_assistant(raw: str | None, fallback: str = "unknown") -> str:
    cleaned = (raw or "").strip().lower() or fallback
    cleaned = re.sub(r"[^a-z0-9_-]+", "-", cleaned).strip("-")[:32] or fallback
    return cleaned


def sensitivity_rank(level: str | None) -> int:
    lvl = (level or "normal").strip().lower()
    try:
        return SENSITIVITY_ORDER.index(lvl)
    except ValueError:
        return SENSITIVITY_ORDER.index("normal")


def resolve_personal_base_dir() -> Path:
    override = os.environ.get("ISYMEM_PERSONAL_DIR", "").strip()
    if override:
        return Path(override).expanduser().resolve()
    xdg = os.environ.get("XDG_DATA_HOME", "").strip()
    base = Path(xdg).expanduser() if xdg else Path.home() / ".local" / "share"
    return base / "isymem" / "personal"


def resolve_user_paths(user_id: str) -> dict[str, Path]:
    safe_user = normalize_user_id(user_id)
    root = resolve_personal_base_dir() / safe_user
    return {
        "root": root,
        "bank": root / "bank",
        "state": root / "state",
        "imports": root / "imports",
        "exports": root / "exports",
    }


def _configure_env_for_user(paths: dict[str, Path], create: bool = True) -> dict[str, str | None]:
    """Point agent_memory's env vars at this user's isolated personal bank."""
    if create:
        for p in paths.values():
            p.mkdir(parents=True, exist_ok=True, mode=0o700)
    prev = {
        "ISYMEM_DIR": os.environ.get("ISYMEM_DIR"),
        "ISYMEM_STATE_DIR": os.environ.get("ISYMEM_STATE_DIR"),
        "ISYMEM_SYNC_TARGETS": os.environ.get("ISYMEM_SYNC_TARGETS"),
    }
    os.environ["ISYMEM_DIR"] = str(paths["bank"])
    os.environ["ISYMEM_STATE_DIR"] = str(paths["state"])
    os.environ["ISYMEM_SYNC_TARGETS"] = ""
    return prev


def _restore_env(prev: dict[str, str | None]) -> None:
    for k, v in prev.items():
        if v is None:
            os.environ.pop(k, None)
        else:
            os.environ[k] = v


def _slugify(text: str) -> str:
    norm = unicodedata.normalize("NFD", text)
    ascii_str = "".join(ch for ch in norm if unicodedata.category(ch) != "Mn").lower()
    slug = re.sub(r"[^a-z0-9]+", "-", ascii_str).strip("-")[:72]
    return slug or "personal-note"


def _canonical_content_hash(category: str, title: str, summary: str, content: str) -> str:
    norm_text = "\n".join(
        " ".join(part.strip().lower().split())
        for part in (category, title, summary, content)
    )
    return hashlib.sha256(norm_text.encode("utf-8")).hexdigest()


def _manifest_sha256(items: list[dict[str, Any]]) -> str:
    payload = json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _polarity_of(text: str) -> int:
    """Return +1 (positive/affirmative), -1 (negative/avoidance), or 0 (neutral/mixed)."""
    low = am._fold(text)
    neg_hits = sum(1 for ph in _NEG_PHRASES if ph in low)
    toks = set(re.findall(r"[a-z0-9]+", low))
    neg_hits += len(toks & _NEG_MARKERS)
    pos_hits = len(toks & _POS_MARKERS)
    if neg_hits > 0 and pos_hits == 0:
        return -1
    if pos_hits > 0 and neg_hits == 0:
        return 1
    if neg_hits > pos_hits:
        return -1
    if pos_hits > neg_hits:
        return 1
    return 0


def _clean_note_body_for_nlp(body: str) -> str:
    """Strip machine-readable comments and provenance footer lines before semantic/polarity analysis."""
    clean = re.sub(r"<!--\s*isypc:(?:provenance|access)[\s\S]*?-->", "", body)
    lines = []
    for line in clean.splitlines():
        if line.startswith("**Evidence:**") or line.startswith("Contradicts:") or line.startswith("Links:") or line.startswith("Supersedes [["):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _topic_tokens(text: str) -> set[str]:
    """Content tokens stripped of polarity words for topic/semantic comparison."""
    toks = set(am._keys(text))
    return toks - _POS_MARKERS - _NEG_MARKERS - {"no", "not", "ni", "sin", "ya"}


def _jaccard(a: set[str], b: set[str]) -> float:
    if not a or not b:
        return 0.0
    inter = len(a & b)
    union = len(a | b)
    return inter / union if union else 0.0


def _parse_provenance_from_body(body: str) -> list[dict[str, Any]]:
    """Extract structured provenance entries from the <!-- isypc:provenance ... --> block if present."""
    m = re.search(r"<!--\s*isypc:provenance\s*(\[[\s\S]*?\])\s*-->", body)
    if not m:
        return []
    try:
        data = json.loads(m.group(1))
        if isinstance(data, list):
            return [x for x in data if isinstance(x, dict)]
    except Exception:
        pass
    return []


def _parse_access_policy_from_body(body: str) -> dict[str, list[str]]:
    m = re.search(r"<!--\s*isypc:access\s*(\{[\s\S]*?\})\s*-->", body)
    if not m:
        return {"allow_agents": [], "deny_agents": []}
    try:
        data = json.loads(m.group(1))
        if isinstance(data, dict):
            return {
                "allow_agents": [str(x).lower() for x in data.get("allow_agents", []) if str(x).strip()],
                "deny_agents": [str(x).lower() for x in data.get("deny_agents", []) if str(x).strip()],
            }
    except Exception:
        pass
    return {"allow_agents": [], "deny_agents": []}


def _render_note_markdown(item: dict[str, Any], provenance: list[dict[str, Any]]) -> str:
    slug = item["slug"]
    desc = " ".join(str(item["summary"]).split())
    title = " ".join(str(item["title"]).split())
    category = item["category"]
    occurred_at = item.get("occurred_at") or ""
    imported_at = item["imported_at"]
    source_assistant = item["source_assistant"]
    source = " ".join(str(item.get("source") or "").split())
    claim_kind = item["claim_kind"]
    evidence = item["evidence"]
    status = item["status"]
    sensitivity = item["sensitivity"]
    content_hash = item["content_hash"]
    isypc_id = item["id"]
    links = item.get("links") or []
    contradicts = item.get("contradicts") or []
    supersedes = item.get("supersedes") or ""
    evidence_quote = (item.get("evidence_quote") or "").strip()
    access_policy = item.get("access_policy") or {"allow_agents": [], "deny_agents": []}

    fm_lines = [
        "---",
        f"name: {am.yaml_str(title)}",
        f"description: {am.yaml_str(desc)}",
        "metadata:",
        "  node_type: memory",
        "  type: user",
        f"  project: {category}",
        f"  category: {category}",
        f"  isypc_id: {isypc_id}",
        f"  author: {source_assistant}",
        f"  source_assistant: {source_assistant}",
        f"  claim_kind: {claim_kind}",
        f"  evidence: {evidence}",
        f"  status: {status}",
        f"  sensitivity: {sensitivity}",
        f"  occurred_at: {am.yaml_str(occurred_at)}",
        f"  imported_at: {imported_at}",
        f"  modified: {imported_at}",
        f"  content_hash: {content_hash}",
        f"  provenance_count: {len(provenance)}",
        "---",
    ]

    body_parts = [item["content"].strip()]
    if evidence_quote:
        body_parts.append(f"> **Evidencia textual:** \"{evidence_quote}\"")
    if supersedes:
        body_parts.append(f"Supersedes [[{supersedes}]]")
    if contradicts:
        body_parts.append("Contradicts: " + ", ".join(f"[[{c}]]" for c in contradicts))
    if links:
        body_parts.append("Links: " + ", ".join(f"[[{lk}]]" for lk in links))

    prov_line_parts = [
        f"**Evidence:** {evidence}",
        f"**Claim:** {claim_kind}",
        f"**Assistant:** {source_assistant}",
    ]
    if occurred_at:
        prov_line_parts.append(f"**Occurred:** {occurred_at}")
    if source:
        prov_line_parts.append(f"**Source:** {source}")
    body_parts.append(" · ".join(prov_line_parts))

    # Machine-readable provenance & access policy comments (ignored by link parser)
    body_parts.append(f"<!-- isypc:provenance {json.dumps(provenance, ensure_ascii=False, sort_keys=True)} -->")
    if access_policy.get("allow_agents") or access_policy.get("deny_agents"):
        body_parts.append(f"<!-- isypc:access {json.dumps(access_policy, ensure_ascii=False, sort_keys=True)} -->")

    return "\n".join(fm_lines) + "\n\n" + "\n\n".join(p for p in body_parts if p) + "\n"


def _normalize_item(raw: dict[str, Any], default_assistant: str = "unknown") -> dict[str, Any]:
    if not isinstance(raw, dict):
        raise ValueError("Cada ítem debe ser un objeto JSON")
    category = normalize_category(raw.get("category") or raw.get("project"), "identity")
    content = str(raw.get("content") or raw.get("body") or raw.get("summary") or "").strip()
    title = str(raw.get("title") or raw.get("name") or "").strip()
    summary = str(raw.get("summary") or raw.get("desc") or raw.get("description") or "").strip()
    if not content and not summary:
        raise ValueError("Cada ítem requiere al menos 'content' o 'summary'")
    if not summary:
        summary = " ".join(content.split())[:150]
    if not content:
        content = summary
    if not title:
        title = summary[:80]

    source_assistant = normalize_assistant(raw.get("source_assistant") or raw.get("assistant") or raw.get("author"), default_assistant)
    source = str(raw.get("source") or "").strip()
    occurred_at = str(raw.get("occurred_at") or "").strip()
    imported_at = str(raw.get("imported_at") or "").strip() or am.iso_now()

    claim_kind = str(raw.get("claim_kind") or "user_statement").strip().lower()
    if claim_kind not in CLAIM_KINDS:
        claim_kind = "observation"

    raw_evidence = str(raw.get("evidence") or "").strip().lower()
    if raw_evidence in EVIDENCE_LEVELS:
        # Enforce evidence invariant: never auto-verify without explicit backing
        if raw_evidence in ("verified", "demonstrated") and not source and not raw.get("revision"):
            evidence = "observed"
        else:
            evidence = raw_evidence
    else:
        evidence = "hypothesis" if claim_kind == "inference" else "observed"

    status = str(raw.get("status") or "active").strip().lower()
    if status not in STATUS_VALUES:
        status = "active"

    sensitivity = str(raw.get("sensitivity") or "normal").strip().lower()
    if sensitivity not in SENSITIVITY_ORDER:
        sensitivity = "normal"

    content_hash = _canonical_content_hash(category, title, summary, content)
    raw_id = str(raw.get("id") or "").strip()
    item_id = raw_id if raw_id else f"isypc_{content_hash[:12]}"

    raw_slug = str(raw.get("slug") or "").strip()
    if raw_slug:
        slug = am.normalize_slug(raw_slug)
    else:
        slug = am.normalize_slug(f"{category}-{_slugify(title)}-{content_hash[:6]}")

    evidence_quote = str(raw.get("evidence_quote") or "").strip()
    links = [am.normalize_slug(str(x)) for x in (raw.get("links") or []) if str(x).strip()]
    contradicts = [am.normalize_slug(str(x)) for x in (raw.get("contradicts") or []) if str(x).strip()]
    supersedes = am.normalize_slug(str(raw["supersedes"])) if raw.get("supersedes") else ""

    ap_raw = raw.get("access_policy") if isinstance(raw.get("access_policy"), dict) else {}
    access_policy = {
        "allow_agents": [normalize_assistant(x) for x in (ap_raw.get("allow_agents") or []) if str(x).strip()],
        "deny_agents": [normalize_assistant(x) for x in (ap_raw.get("deny_agents") or []) if str(x).strip()],
    }

    provenance_in = raw.get("provenance") if isinstance(raw.get("provenance"), list) else []
    provenance: list[dict[str, Any]] = [p for p in provenance_in if isinstance(p, dict)]
    if not provenance:
        provenance = [{
            "assistant": source_assistant,
            "source": source or f"import:{source_assistant}",
            "imported_at": imported_at,
            "claim_kind": claim_kind,
            "evidence": evidence,
        }]

    return {
        "id": item_id,
        "slug": slug,
        "category": category,
        "title": title,
        "summary": summary,
        "content": content,
        "evidence_quote": evidence_quote,
        "occurred_at": occurred_at,
        "imported_at": imported_at,
        "source_assistant": source_assistant,
        "source": source,
        "claim_kind": claim_kind,
        "evidence": evidence,
        "status": status,
        "sensitivity": sensitivity,
        "access_policy": access_policy,
        "links": sorted(set(links)),
        "contradicts": sorted(set(contradicts)),
        "supersedes": supersedes or None,
        "content_hash": content_hash,
        "provenance": provenance,
    }


def _secret_check_item(item: dict[str, Any]) -> list[str]:
    blob = "\n".join(
        str(item.get(k) or "")
        for k in ("title", "summary", "content", "evidence_quote", "source")
    )
    return am.find_secrets(blob)


def _merge_provenance_into_existing(
    mem_dir: Path,
    existing: am.Memory,
    incoming: dict[str, Any],
    *,
    append_text: str | None = None,
    contradicts_slug: str | None = None,
) -> bool:
    """Update an existing memory with additional provenance (and optional complementary note or contradiction link)."""
    prov = _parse_provenance_from_body(existing.body)
    new_entries = incoming.get("provenance") or []
    changed = False
    existing_keys = {
        (p.get("assistant", ""), p.get("source", ""), p.get("claim_kind", ""))
        for p in prov
    }
    for entry in new_entries:
        k = (entry.get("assistant", ""), entry.get("source", ""), entry.get("claim_kind", ""))
        if k not in existing_keys:
            prov.append(entry)
            existing_keys.add(k)
            changed = True

    if not changed and not append_text and not contradicts_slug:
        return False

    fm = list(existing.fm) if existing.fm is not None else [f"name: {existing.slug}", "metadata:"]
    fm = am.fm_set(fm, "modified", am.iso_now(), nested=True)
    fm = am.fm_set(fm, "provenance_count", str(len(prov)), nested=True)
    if contradicts_slug:
        fm = am.fm_set(fm, "status", "contradicted", nested=True)

    body = existing.body
    if append_text:
        day = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d")
        body = body.rstrip() + f"\n\n_Corroborado {day} ({incoming['source_assistant']}):_ {append_text.strip()}\n"
    if contradicts_slug and f"[[{contradicts_slug}]]" not in body:
        body = body.rstrip() + f"\n\nContradicts: [[{contradicts_slug}]]\n"

    prov_comment = f"<!-- isypc:provenance {json.dumps(prov, ensure_ascii=False, sort_keys=True)} -->"
    if re.search(r"<!--\s*isypc:provenance\s*\[[\s\S]*?\]\s*-->", body):
        body = re.sub(r"<!--\s*isypc:provenance\s*\[[\s\S]*?\]\s*-->", prov_comment, body, count=1)
    else:
        body = body.rstrip() + "\n\n" + prov_comment + "\n"

    am.snapshot(existing.path)
    content = "---\n" + "\n".join(fm) + "\n---\n" + body
    am.atomic_write(existing.path, content)
    return True


def import_items(
    user_id: str,
    raw_items: list[dict[str, Any]],
    *,
    batch_id: str | None = None,
    dry_run: bool = False,
    source_assistant: str = "unknown",
    semantic_threshold: float = 0.72,
    exclude_categories: set[str] | None = None,
    max_sensitivity: str = "private",
) -> dict[str, Any]:
    paths = resolve_user_paths(user_id)
    bid = normalize_batch_id(batch_id)
    excl = {c.strip().lower() for c in (exclude_categories or set()) if c.strip()}
    max_sens = sensitivity_rank(max_sensitivity)

    prev_env = _configure_env_for_user(paths, create=not dry_run)
    try:
        mem_dir = paths["bank"]
        ckpt_path = paths["imports"] / f"{bid}.json"
        completed_ids: set[str] = set()
        resumed = False
        if ckpt_path.is_file():
            try:
                ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
                completed_ids = set(ckpt.get("completed_ids") or [])
                resumed = len(completed_ids) > 0
            except Exception:
                completed_ids = set()

        report: dict[str, Any] = {
            "ok": True,
            "schema": SCHEMA_VERSION,
            "user_id": normalize_user_id(user_id),
            "batch_id": bid,
            "dry_run": dry_run,
            "resumed_from_batch": resumed,
            "created": [],
            "deduplicated_exact": [],
            "deduplicated_semantic": [],
            "provenance_merged": [],
            "contradictions": [],
            "skipped_secrets": [],
            "skipped_policy": [],
            "skipped_resumed": [],
            "errors": [],
            "verified_files": [],
        }

        def _process() -> None:
            bank = [m for m in am.load_bank(mem_dir) if not m.is_hub] if mem_dir.is_dir() else []
            by_id: dict[str, am.Memory] = {}
            by_hash: dict[str, am.Memory] = {}
            by_slug: dict[str, am.Memory] = {}
            for m in bank:
                by_slug[m.slug] = m
                mid = m.get("isypc_id")
                if mid:
                    by_id[mid] = m
                mh = m.get("content_hash")
                if mh:
                    by_hash[mh] = m

            touched_slugs: set[str] = set()
            touched_categories: set[str] = set()

            for idx, raw in enumerate(raw_items):
                try:
                    item = _normalize_item(raw, default_assistant=source_assistant)
                except Exception as exc:
                    report["errors"].append({"index": idx, "error": str(exc)})
                    continue

                # Resume checkpoint check
                if item["id"] in completed_ids or item["content_hash"] in completed_ids:
                    report["skipped_resumed"].append({"id": item["id"], "slug": item["slug"]})
                    continue

                # Secret check
                leaked = _secret_check_item(item)
                if leaked:
                    report["skipped_secrets"].append({
                        "id": item["id"],
                        "slug": item["slug"],
                        "category": item["category"],
                        "reasons": leaked,
                    })
                    continue

                # Policy checks (excluded category / max sensitivity)
                if item["category"] in excl:
                    report["skipped_policy"].append({
                        "id": item["id"],
                        "slug": item["slug"],
                        "reason": f"category_excluded:{item['category']}",
                    })
                    continue
                if sensitivity_rank(item["sensitivity"]) > max_sens:
                    report["skipped_policy"].append({
                        "id": item["id"],
                        "slug": item["slug"],
                        "reason": f"sensitivity_exceeds_max:{item['sensitivity']}",
                    })
                    continue

                # 1. Exact deduplication by id or content_hash
                exact = by_id.get(item["id"]) or by_hash.get(item["content_hash"])
                if exact is not None:
                    merged = False
                    if not dry_run:
                        merged = _merge_provenance_into_existing(mem_dir, exact, item)
                        if merged:
                            touched_slugs.add(exact.slug)
                    else:
                        existing_prov = _parse_provenance_from_body(exact.body)
                        ekeys = {(p.get("assistant", ""), p.get("source", ""), p.get("claim_kind", "")) for p in existing_prov}
                        merged = any(
                            (p.get("assistant", ""), p.get("source", ""), p.get("claim_kind", "")) not in ekeys
                            for p in item["provenance"]
                        )
                    if merged:
                        report["provenance_merged"].append({
                            "id": item["id"],
                            "existing_slug": exact.slug,
                            "assistant": item["source_assistant"],
                            "match": "exact",
                        })
                    else:
                        report["deduplicated_exact"].append({
                            "id": item["id"],
                            "existing_slug": exact.slug,
                        })
                    if not dry_run:
                        completed_ids.add(item["id"])
                        completed_ids.add(item["content_hash"])
                    continue

                # 2. Semantic & contradiction scan within same category
                inc_text = f"{item['title']} {item['summary']} {item['content']}"
                inc_toks = _topic_tokens(inc_text)
                inc_pol = _polarity_of(inc_text)

                contradiction_targets: list[am.Memory] = []
                for cslug in item["contradicts"]:
                    if cslug in by_slug:
                        contradiction_targets.append(by_slug[cslug])

                best_sim = 0.0
                best_mem: am.Memory | None = None
                for m in bank:
                    if m.project != item["category"]:
                        continue
                    m_text = f"{m.get('name') or m.title} {m.description} {_clean_note_body_for_nlp(m.body)}"
                    m_toks = _topic_tokens(m_text)
                    sim = _jaccard(inc_toks, m_toks)
                    if sim >= 0.35 and inc_pol != 0:
                        m_pol = _polarity_of(m_text)
                        if m_pol != 0 and m_pol != inc_pol:
                            if m not in contradiction_targets:
                                contradiction_targets.append(m)
                            continue
                    if sim > best_sim:
                        best_sim = sim
                        best_mem = m

                # If semantic near-duplicate and NOT a contradiction
                if best_mem is not None and best_sim >= semantic_threshold and not contradiction_targets:
                    if not dry_run:
                        _merge_provenance_into_existing(
                            mem_dir,
                            best_mem,
                            item,
                            append_text=item["summary"] if item["summary"].lower() not in best_mem.body.lower() else None,
                        )
                        touched_slugs.add(best_mem.slug)
                        completed_ids.add(item["id"])
                        completed_ids.add(item["content_hash"])
                    report["deduplicated_semantic"].append({
                        "id": item["id"],
                        "existing_slug": best_mem.slug,
                        "similarity": round(best_sim, 3),
                        "assistant": item["source_assistant"],
                    })
                    report["provenance_merged"].append({
                        "id": item["id"],
                        "existing_slug": best_mem.slug,
                        "assistant": item["source_assistant"],
                        "match": "semantic",
                    })
                    continue

                # 3. Create new note (preserving contradictions if detected — NEVER deletes older version)
                if contradiction_targets:
                    item["status"] = "contradicted"
                    item["contradicts"] = sorted(set(item["contradicts"] + [m.slug for m in contradiction_targets]))
                    for cm in contradiction_targets:
                        report["contradictions"].append({
                            "incoming_id": item["id"],
                            "incoming_slug": item["slug"],
                            "existing_slug": cm.slug,
                            "category": item["category"],
                            "action": "preserved_both_versions",
                        })

                # Avoid slug collision with unrelated existing note
                slug = item["slug"]
                if slug in by_slug:
                    slug = am.normalize_slug(f"{slug}-{item['content_hash'][:6]}")
                    item["slug"] = slug

                if not dry_run:
                    cat = item["category"]
                    cat_title, cat_desc = CANONICAL_CATEGORIES.get(
                        cat, (cat.replace("-", " ").title(), f"Contexto personal: {cat}.")
                    )
                    am.ensure_hub(mem_dir, cat, name=cat_title, desc=cat_desc, author=item["source_assistant"])
                    target = mem_dir / f"{slug}.md"
                    md = _render_note_markdown(item, item["provenance"])
                    am.atomic_write(target, md)
                    am._write_index_entry(mem_dir, f"{slug}.md", None)
                    saved = am.Memory(target)
                    bank.append(saved)
                    by_slug[saved.slug] = saved
                    by_id[item["id"]] = saved
                    by_hash[item["content_hash"]] = saved
                    touched_slugs.add(saved.slug)
                    touched_categories.add(cat)

                    for cm in contradiction_targets:
                        _merge_provenance_into_existing(mem_dir, cm, item, contradicts_slug=saved.slug)
                        touched_slugs.add(cm.slug)

                    completed_ids.add(item["id"])
                    completed_ids.add(item["content_hash"])
                    # Atomic checkpoint after every item for true crash-resume
                    ckpt_payload = {
                        "schema": SCHEMA_VERSION,
                        "batch_id": bid,
                        "user_id": report["user_id"],
                        "updated_at": am.iso_now(),
                        "completed_ids": sorted(completed_ids),
                    }
                    am.atomic_write(ckpt_path, json.dumps(ckpt_payload, indent=2) + "\n")

                report["created"].append({
                    "id": item["id"],
                    "slug": item["slug"],
                    "category": item["category"],
                    "status": item["status"],
                    "evidence": item["evidence"],
                    "sensitivity": item["sensitivity"],
                })

            if not dry_run:
                for cat in sorted(touched_categories):
                    am.refresh_hub_members(mem_dir, cat)
                for s in sorted(touched_slugs):
                    p = mem_dir / f"{s}.md"
                    if p.is_file():
                        report["verified_files"].append({
                            "slug": s,
                            "path": str(p),
                            "bytes": p.stat().st_size,
                            "sha256": _file_sha256(p),
                        })

        if dry_run:
            _process()
        else:
            with am.bank_lock():
                _process()

        report["counts"] = {
            "input": len(raw_items),
            "created": len(report["created"]),
            "deduplicated_exact": len(report["deduplicated_exact"]),
            "deduplicated_semantic": len(report["deduplicated_semantic"]),
            "provenance_merged": len(report["provenance_merged"]),
            "contradictions": len(report["contradictions"]),
            "skipped_secrets": len(report["skipped_secrets"]),
            "skipped_policy": len(report["skipped_policy"]),
            "skipped_resumed": len(report["skipped_resumed"]),
            "errors": len(report["errors"]),
            "verified_on_disk": len(report["verified_files"]),
        }
        return report
    finally:
        _restore_env(prev_env)


def _memory_to_isypc_item(mem: am.Memory) -> dict[str, Any]:
    body_clean = re.sub(r"<!--\s*isypc:(?:provenance|access)[\s\S]*?-->", "", mem.body).strip()
    quote_m = re.search(r'^>\s*\*\*Evidencia textual:\*\*\s*"(.*?)"\s*$', body_clean, flags=re.M)
    evidence_quote = quote_m.group(1) if quote_m else ""
    contradicts = re.findall(r"Contradicts:\s*([^\n]+)", body_clean)
    contra_slugs: list[str] = []
    for line in contradicts:
        contra_slugs.extend(re.findall(r"\[\[([^\]|#]+)\]\]", line))
    sup_m = re.search(r"Supersedes\s+\[\[([^\]|#]+)\]\]", body_clean)
    supersedes = sup_m.group(1) if sup_m else None
    src_m = re.search(r"\*\*Source:\*\*\s*([^·\n]+)", body_clean)
    source = src_m.group(1).strip() if src_m else ""

    # Strip metadata footer lines from content for clean round-trip
    content_lines = []
    for line in body_clean.splitlines():
        if line.startswith("> **Evidencia textual:**"):
            continue
        if line.startswith("Contradicts:") or line.startswith("Links:") or line.startswith("Supersedes [["):
            continue
        if line.startswith("**Evidence:**"):
            continue
        content_lines.append(line)
    content = "\n".join(content_lines).strip()

    prov = _parse_provenance_from_body(mem.body)
    access_policy = _parse_access_policy_from_body(mem.body)
    category = mem.get("category") or mem.project
    title = mem.get("name") or mem.title or mem.slug
    summary = mem.description or title
    content_hash = mem.get("content_hash") or _canonical_content_hash(category, title, summary, content)

    return {
        "id": mem.get("isypc_id") or f"isypc_{content_hash[:12]}",
        "slug": mem.slug,
        "category": category,
        "title": title,
        "summary": summary,
        "content": content,
        "evidence_quote": evidence_quote,
        "occurred_at": mem.get("occurred_at") or "",
        "imported_at": mem.get("imported_at") or mem.get("modified") or am.iso_now(),
        "source_assistant": mem.get("source_assistant") or mem.get("author") or "unknown",
        "source": source,
        "claim_kind": mem.get("claim_kind") or "user_statement",
        "evidence": mem.get("evidence") or "observed",
        "status": mem.get("status") or "active",
        "sensitivity": mem.get("sensitivity") or "normal",
        "access_policy": access_policy,
        "links": [lk for lk in mem.links() if lk not in contra_slugs and lk != supersedes],
        "contradicts": sorted(set(contra_slugs)),
        "supersedes": supersedes,
        "content_hash": content_hash,
        "provenance": prov or [{
            "assistant": mem.get("source_assistant") or mem.get("author") or "unknown",
            "source": source or "exported",
            "imported_at": mem.get("imported_at") or mem.get("modified") or am.iso_now(),
            "claim_kind": mem.get("claim_kind") or "user_statement",
            "evidence": mem.get("evidence") or "observed",
        }],
    }


def export_personal(
    user_id: str,
    *,
    categories: set[str] | None = None,
    exclude_categories: set[str] | None = None,
    max_sensitivity: str = "private",
    agent_filter: str | None = None,
) -> dict[str, Any]:
    paths = resolve_user_paths(user_id)
    safe_user = normalize_user_id(user_id)
    inc = {c.strip().lower() for c in (categories or set()) if c.strip()}
    excl = {c.strip().lower() for c in (exclude_categories or set()) if c.strip()}
    max_sens = sensitivity_rank(max_sensitivity)
    agent = normalize_assistant(agent_filter) if agent_filter else None

    if not paths["bank"].is_dir():
        return {
            "ok": True,
            "schema": SCHEMA_VERSION,
            "user_id": safe_user,
            "exported_at": am.iso_now(),
            "count": 0,
            "manifest_sha256": _manifest_sha256([]),
            "items": [],
        }

    items: list[dict[str, Any]] = []
    for mem in am.load_bank(paths["bank"]):
        if mem.is_hub:
            continue
        item = _memory_to_isypc_item(mem)
        if inc and item["category"] not in inc:
            continue
        if item["category"] in excl:
            continue
        if sensitivity_rank(item["sensitivity"]) > max_sens:
            continue
        if agent:
            ap = item.get("access_policy") or {}
            if agent in (ap.get("deny_agents") or []):
                continue
            allow = ap.get("allow_agents") or []
            if allow and agent not in allow:
                continue
        items.append(item)

    items.sort(key=lambda x: (x["category"], x["slug"]))
    return {
        "ok": True,
        "schema": SCHEMA_VERSION,
        "user_id": safe_user,
        "exported_at": am.iso_now(),
        "count": len(items),
        "manifest_sha256": _manifest_sha256(items),
        "items": items,
    }


def personal_status(user_id: str) -> dict[str, Any]:
    paths = resolve_user_paths(user_id)
    safe_user = normalize_user_id(user_id)
    initialized = paths["bank"].is_dir()
    by_category: dict[str, int] = {}
    by_assistant: dict[str, int] = {}
    by_sensitivity: dict[str, int] = {}
    contradictions = 0
    total_notes = 0
    if initialized:
        for mem in am.load_bank(paths["bank"]):
            if mem.is_hub:
                continue
            total_notes += 1
            cat = mem.get("category") or mem.project
            by_category[cat] = by_category.get(cat, 0) + 1
            asst = mem.get("source_assistant") or mem.get("author") or "unknown"
            by_assistant[asst] = by_assistant.get(asst, 0) + 1
            sens = mem.get("sensitivity") or "normal"
            by_sensitivity[sens] = by_sensitivity.get(sens, 0) + 1
            if (mem.get("status") or "") == "contradicted":
                contradictions += 1
    batches = sorted(p.stem for p in paths["imports"].glob("*.json")) if paths["imports"].is_dir() else []
    return {
        "ok": True,
        "schema": SCHEMA_VERSION,
        "user_id": safe_user,
        "initialized": initialized,
        "bank_dir": str(paths["bank"]),
        "total_notes": total_notes,
        "by_category": by_category,
        "by_assistant": by_assistant,
        "by_sensitivity": by_sensitivity,
        "contradictions": contradictions,
        "import_batches": batches,
    }


def bench_progressive_vs_monolithic(user_id: str, query: str, limit: int = 4) -> dict[str, Any]:
    """Measure token estimate (chars/4) and latency (ms) of L0->L1/L2->L3 vs monolithic full-bank load."""
    paths = resolve_user_paths(user_id)
    safe_user = normalize_user_id(user_id)
    if not paths["bank"].is_dir():
        return {"ok": False, "error": f"personal:{safe_user} no está inicializado"}

    # Monolithic: read every note in full
    t0 = time.perf_counter()
    bank = [m for m in am.load_bank(paths["bank"]) if not m.is_hub]
    mono_chars = sum(len(m.text) for m in bank)
    mono_ms = (time.perf_counter() - t0) * 1000.0

    # Progressive L0 (projects/categories index)
    t1 = time.perf_counter()
    idx_path = paths["bank"] / "MEMORY.md"
    l0_text = idx_path.read_text(encoding="utf-8", errors="replace") if idx_path.is_file() else ""
    l0_ms = (time.perf_counter() - t1) * 1000.0

    # Progressive L2 (ranked recall without full bodies)
    t2 = time.perf_counter()
    ranked = am.rank(paths["bank"], query, bank=bank)[:limit]
    l2_lines = [f"{sc:.2f} {m.slug} [{m.project}] {m.description}" for sc, m in ranked]
    l2_text = "\n".join(l2_lines)
    l2_ms = (time.perf_counter() - t2) * 1000.0

    # Progressive L3 (only top-k full notes)
    t3 = time.perf_counter()
    l3_chars = sum(len(m.text) for _, m in ranked)
    l3_ms = (time.perf_counter() - t3) * 1000.0

    est_tok = lambda c: max(1, round(c / 4)) if c else 0
    mono_tok = est_tok(mono_chars)
    prog_l2_tok = est_tok(len(l0_text) + len(l2_text))
    prog_l3_tok = est_tok(len(l0_text) + l3_chars)

    return {
        "ok": True,
        "user_id": safe_user,
        "query": query,
        "total_notes": len(bank),
        "hits": len(ranked),
        "monolithic": {"chars": mono_chars, "est_tokens": mono_tok, "latency_ms": round(mono_ms, 3)},
        "progressive_l0": {"chars": len(l0_text), "est_tokens": est_tok(len(l0_text)), "latency_ms": round(l0_ms, 3)},
        "progressive_l0_l2": {
            "chars": len(l0_text) + len(l2_text),
            "est_tokens": prog_l2_tok,
            "latency_ms": round(l0_ms + l2_ms, 3),
            "token_reduction_pct": round((1 - prog_l2_tok / mono_tok) * 100, 1) if mono_tok else 0.0,
        },
        "progressive_l0_l3_topk": {
            "chars": len(l0_text) + l3_chars,
            "est_tokens": prog_l3_tok,
            "latency_ms": round(l0_ms + l2_ms + l3_ms, 3),
            "token_reduction_pct": round((1 - prog_l3_tok / mono_tok) * 100, 1) if mono_tok else 0.0,
        },
    }


def _load_items_from_source(file_path: str | None, from_stdin: bool) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    raw_text = sys.stdin.read() if from_stdin else Path(file_path or "").read_text(encoding="utf-8")
    data = json.loads(raw_text)
    if isinstance(data, list):
        return data, {}
    if isinstance(data, dict) and isinstance(data.get("items"), list):
        return data["items"], data
    raise ValueError("Formato inválido: se esperaba un objeto isypc.v1 con 'items' o un array JSON de ítems.")


def build_parser() -> argparse.ArgumentParser:
    ap = argparse.ArgumentParser(prog="isymem personal", description="ISyMem Personal Context (ISyPC) v0.1")
    sub = ap.add_subparsers(dest="subcmd")

    p = sub.add_parser("init", help="Initialize personal:<user_id> bank and canonical category hubs")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--categories", default="", help="Comma-separated categories or 'all' (default: lazy on write)")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("categories", help="List canonical and custom personal categories")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("status", help="Show personal context summary")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("import", help="Batch/incremental import of isypc.v1 units")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--file", default="")
    p.add_argument("--stdin", action="store_true")
    p.add_argument("--batch-id", default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--source-assistant", default="unknown")
    p.add_argument("--semantic-threshold", type=float, default=0.72)
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--max-sensitivity", default="private", choices=SENSITIVITY_ORDER)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("export", help="Export personal:<user_id> to portable isypc.v1 JSON")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--out", default="")
    p.add_argument("--categories", default="")
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--max-sensitivity", default="private", choices=SENSITIVITY_ORDER)
    p.add_argument("--agent", default="")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("restore", help="Verify manifest SHA-256 and restore an isypc.v1 export bundle")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--file", required=True)
    p.add_argument("--batch-id", default="")
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--no-verify-hash", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("bench", help="Benchmark progressive retrieval vs monolithic load")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--query", required=True)
    p.add_argument("--limit", type=int, default=4)
    p.add_argument("--json", action="store_true")

    return ap


def main(argv: list[str] | None = None) -> int:
    ap = build_parser()
    args = ap.parse_args(argv)
    if not args.subcmd:
        ap.print_help()
        return 0

    try:
        if args.subcmd == "init":
            paths = resolve_user_paths(args.user)
            prev = _configure_env_for_user(paths, create=True)
            created_hubs: list[str] = []
            try:
                cats = list(CANONICAL_CATEGORIES.keys()) if args.categories == "all" else [
                    normalize_category(c) for c in args.categories.split(",") if c.strip()
                ]
                with am.bank_lock():
                    for cat in cats:
                        title, desc = CANONICAL_CATEGORIES.get(cat, (cat.title(), f"Contexto personal: {cat}."))
                        am.ensure_hub(paths["bank"], cat, name=title, desc=desc, author="operator")
                        created_hubs.append(cat)
            finally:
                _restore_env(prev)
            out = {"ok": True, "user_id": normalize_user_id(args.user), "bank_dir": str(paths["bank"]), "hubs": created_hubs}
            print(json.dumps(out, ensure_ascii=False, indent=2) if args.json else f"INITIALIZED personal:{out['user_id']} at {out['bank_dir']}")
            return 0

        if args.subcmd == "categories":
            st = personal_status(args.user)
            custom = sorted(set(st["by_category"].keys()) - set(CANONICAL_CATEGORIES.keys()))
            out = {
                "ok": True,
                "user_id": st["user_id"],
                "canonical": [{"slug": k, "title": v[0], "desc": v[1], "notes": st["by_category"].get(k, 0)} for k, v in CANONICAL_CATEGORIES.items()],
                "custom": [{"slug": c, "notes": st["by_category"].get(c, 0)} for c in custom],
            }
            if args.json:
                print(json.dumps(out, ensure_ascii=False, indent=2))
            else:
                for c in out["canonical"]:
                    print(f"  {c['slug']:15s} ({c['notes']:3d})  {c['title']} — {c['desc']}")
                for c in out["custom"]:
                    print(f"  {c['slug']:15s} ({c['notes']:3d})  [custom]")
            return 0

        if args.subcmd == "status":
            st = personal_status(args.user)
            if args.json:
                print(json.dumps(st, ensure_ascii=False, indent=2))
            else:
                print(f"personal:{st['user_id']}  initialized={st['initialized']}  notes={st['total_notes']}  contradictions={st['contradictions']}")
                print(f"  bank: {st['bank_dir']}")
                if st["by_category"]:
                    print("  categories:", ", ".join(f"{k}({v})" for k, v in sorted(st["by_category"].items())))
                if st["by_assistant"]:
                    print("  assistants:", ", ".join(f"{k}({v})" for k, v in sorted(st["by_assistant"].items())))
            return 0

        if args.subcmd == "import":
            items, meta = _load_items_from_source(args.file, args.stdin)
            excl = {c.strip().lower() for c in args.exclude_categories.split(",") if c.strip()}
            bid = args.batch_id or meta.get("batch_id") or None
            asst = args.source_assistant if args.source_assistant != "unknown" else (meta.get("source_assistant") or "unknown")
            rep = import_items(
                args.user,
                items,
                batch_id=bid,
                dry_run=args.dry_run,
                source_assistant=asst,
                semantic_threshold=args.semantic_threshold,
                exclude_categories=excl,
                max_sensitivity=args.max_sensitivity,
            )
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0 if rep.get("ok") else 1

        if args.subcmd == "export":
            cats = {c.strip().lower() for c in args.categories.split(",") if c.strip()}
            excl = {c.strip().lower() for c in args.exclude_categories.split(",") if c.strip()}
            bundle = export_personal(
                args.user,
                categories=cats or None,
                exclude_categories=excl or None,
                max_sensitivity=args.max_sensitivity,
                agent_filter=args.agent or None,
            )
            if args.out:
                out_path = Path(args.out).expanduser().resolve()
                out_path.parent.mkdir(parents=True, exist_ok=True)
                am.atomic_write(out_path, json.dumps(bundle, ensure_ascii=False, indent=2) + "\n")
                bundle["written_to"] = str(out_path)
                bundle["file_sha256"] = _file_sha256(out_path)
            print(json.dumps(bundle, ensure_ascii=False, indent=2))
            return 0

        if args.subcmd == "restore":
            items, meta = _load_items_from_source(args.file, False)
            expected = meta.get("manifest_sha256")
            actual = _manifest_sha256(items)
            if expected and not args.no_verify_hash and expected != actual:
                err = {"ok": False, "error": f"manifest_sha256 mismatch: expected {expected}, got {actual}"}
                print(json.dumps(err, ensure_ascii=False, indent=2), file=sys.stderr)
                return 2
            rep = import_items(
                args.user,
                items,
                batch_id=args.batch_id or f"restore-{actual[:10]}",
                dry_run=args.dry_run,
                source_assistant=meta.get("source_assistant") or "restore",
            )
            rep["manifest_verified"] = bool(expected and expected == actual)
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0 if rep.get("ok") else 1

        if args.subcmd == "bench":
            res = bench_progressive_vs_monolithic(args.user, args.query, limit=args.limit)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

    except Exception as exc:
        print(json.dumps({"ok": False, "error": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
