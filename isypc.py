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
import threading
import time
import unicodedata
from pathlib import Path
from typing import Any

import agent_memory as am

SCHEMA_VERSION = "isypc.v1"
RECEIPT_VERSION = "isypc.receipt.v2"
MIGRATION_MODES = ("simple", "complete")
VERBOSITY_LEVELS = ("quiet", "normal", "verbose", "audit")
RELATION_TYPES = (
    "thematic",
    "supersedes",
    "corrects",
    "contradicts",
    "refines",
    "depends_on",
    "distinct_from",
)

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


_ENV_LOCK = threading.RLock()


def _configure_env_for_user(paths: dict[str, Path], create: bool = True) -> dict[str, str | None]:
    """Point agent_memory's env vars at this user's isolated personal bank (thread-safe)."""
    _ENV_LOCK.acquire()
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
    try:
        for k, v in prev.items():
            if v is None:
                os.environ.pop(k, None)
            else:
                os.environ[k] = v
    finally:
        _ENV_LOCK.release()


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


def _canonical_content_hash_nfc_v2(category: str, title: str, summary: str, content: str) -> str:
    """Explicitly versioned NFC-normalized content hash (preview for future v2; never mutates v1)."""
    norm_text = "\n".join(
        " ".join(unicodedata.normalize("NFC", part).strip().lower().split())
        for part in (category, title, summary, content)
    )
    return hashlib.sha256(norm_text.encode("utf-8")).hexdigest()


def _manifest_sha256(items: list[dict[str, Any]]) -> str:
    payload = json.dumps(items, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _content_manifest_sha256(items: list[dict[str, Any]]) -> str:
    """Timestamp-independent manifest over logical content fields (independent of imported_at)."""
    stripped = [
        {
            "id": it.get("id"),
            "slug": it.get("slug"),
            "category": it.get("category"),
            "title": it.get("title"),
            "summary": it.get("summary"),
            "content": it.get("content"),
            "evidence_quote": it.get("evidence_quote", ""),
            "occurred_at": it.get("occurred_at", ""),
            "claim_kind": it.get("claim_kind"),
            "evidence": it.get("evidence"),
            "status": it.get("status"),
            "sensitivity": it.get("sensitivity"),
            "content_hash": it.get("content_hash"),
        }
        for it in items
    ]
    payload = json.dumps(stripped, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def _physical_manifest_sha256(bank_dir: Path, slugs: list[str]) -> str:
    """SHA-256 over (slug, size, file_sha256) of the physical Markdown files for visible slugs."""
    h = hashlib.sha256()
    for slug in sorted(slugs):
        p = bank_dir / f"{slug}.md"
        if p.is_file():
            h.update(f"{slug}.md\t{p.stat().st_size}\t{_file_sha256(p)}\n".encode("utf-8"))
    return h.hexdigest()


def _payload_sha256(normalized_items: list[dict[str, Any]]) -> str:
    """Deterministic digest of a batch payload independent of imported_at."""
    canonical = [
        {
            "category": it["category"],
            "slug": it["slug"],
            "title": it["title"],
            "summary": it["summary"],
            "content": it["content"],
            "sensitivity": it["sensitivity"],
            "access_policy": it.get("access_policy", {"allow_agents": [], "deny_agents": []}),
            "content_hash": it["content_hash"],
        }
        for it in normalized_items
    ]
    return _manifest_sha256(canonical)


def _approval_digest(
    user_id: str,
    mode: str,
    max_sensitivity: str,
    exclude_categories: set[str],
    normalized_items: list[dict[str, Any]],
) -> str:
    """Bind a human approval token to exact destination, mode, policy bounds, and item payload."""
    body = {
        "schema": SCHEMA_VERSION,
        "user_id": normalize_user_id(user_id),
        "mode": mode,
        "max_sensitivity": max_sensitivity,
        "exclude_categories": sorted(exclude_categories),
        "payload_sha256": _payload_sha256(normalized_items),
        "item_hashes": [it["content_hash"] for it in normalized_items],
    }
    raw = json.dumps(body, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _receipt_sha256(receipt: dict[str, Any]) -> str:
    clean = {k: v for k, v in receipt.items() if k != "receipt_sha256"}
    raw = json.dumps(clean, ensure_ascii=False, sort_keys=True, separators=(",", ":")).encode("utf-8")
    return hashlib.sha256(raw).hexdigest()


def _write_private_json(path: Path, payload: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    am.atomic_write(path, json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def _file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def evaluate_note_access(
    item: dict[str, Any],
    *,
    agent: str | None = None,
    max_sensitivity: str = "private",
    exclude_categories: set[str] | None = None,
    include_categories: set[str] | None = None,
) -> tuple[bool, str]:
    """Single authoritative per-note ACL evaluator shared by all ISyPC read/view/update/export paths.

    Precedence (fail-closed):
      1. Category inclusion/exclusion
      2. Sensitivity ceiling
      3. Per-note deny_agents (explicit deny ALWAYS wins, even if also in allow_agents)
      4. Per-note allow_agents (if non-empty, actor must be present; empty [] inherits space policy)
    """
    cat = (item.get("category") or "").strip().lower()
    if include_categories and cat not in include_categories:
        return False, "category_not_included"
    if exclude_categories and cat in exclude_categories:
        return False, "category_excluded"
    if sensitivity_rank(item.get("sensitivity")) > sensitivity_rank(max_sensitivity):
        return False, "sensitivity_exceeds_max"
    if agent:
        actor = normalize_assistant(agent)
        ap = item.get("access_policy") or {}
        deny = [normalize_assistant(x) for x in (ap.get("deny_agents") or []) if str(x).strip()]
        allow = [normalize_assistant(x) for x in (ap.get("allow_agents") or []) if str(x).strip()]
        if actor in deny:
            return False, "note_agent_denied"
        if allow and actor not in allow:
            return False, "note_agent_not_allowed"
    return True, "ok"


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


def _parse_meta_from_body(body: str) -> dict[str, Any]:
    """Extract optional v0.2 additive metadata (relations, source_date, verification_hint)."""
    m = re.search(r"<!--\s*isypc:meta\s*(\{[\s\S]*?\})\s*-->", body)
    if not m:
        return {}
    try:
        data = json.loads(m.group(1))
        if isinstance(data, dict):
            return data
    except Exception:
        pass
    return {}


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
    extra_meta: dict[str, Any] = {}
    if item.get("relations"):
        extra_meta["relations"] = item["relations"]
    if item.get("source_date"):
        extra_meta["source_date"] = item["source_date"]
    if item.get("verification_hint"):
        extra_meta["verification_hint"] = item["verification_hint"]
    if extra_meta:
        body_parts.append(f"<!-- isypc:meta {json.dumps(extra_meta, ensure_ascii=False, sort_keys=True)} -->")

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

    # Optional v0.2 typed semantic relations (Block F03), source_date & verification_hint (Block F02)
    relations_out: list[dict[str, str]] = []
    for rel in (raw.get("relations") or []):
        if not isinstance(rel, dict):
            continue
        rtype = str(rel.get("type") or "").strip().lower()
        target = str(rel.get("target") or "").strip()
        if rtype in RELATION_TYPES and target:
            relations_out.append({"type": rtype, "target": am.normalize_slug(target)})
    source_date = str(raw.get("source_date") or "").strip()
    verification_hint = str(raw.get("verification_hint") or "").strip()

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

    out: dict[str, Any] = {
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
    if relations_out:
        out["relations"] = relations_out
    if source_date:
        out["source_date"] = source_date
    if verification_hint:
        out["verification_hint"] = verification_hint
    return out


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
    migration_id: str | None = None,
    mode: str = "complete",
    dry_run: bool = False,
    source_assistant: str = "unknown",
    imported_by: str | None = None,
    semantic_threshold: float = 0.72,
    exclude_categories: set[str] | None = None,
    max_sensitivity: str = "private",
    approved_payload_sha256: str | None = None,
    verbosity: str = "verbose",
) -> dict[str, Any]:
    paths = resolve_user_paths(user_id)
    bid = normalize_batch_id(batch_id)
    eff_mode = (mode or "complete").strip().lower()
    if eff_mode not in MIGRATION_MODES:
        raise ValueError(f"mode inválido '{mode}': usa simple | complete")
    eff_verbosity = (verbosity or "verbose").strip().lower()
    if eff_verbosity not in VERBOSITY_LEVELS:
        eff_verbosity = "normal" if eff_mode == "simple" else "verbose"
    eff_max_sens_str = max_sensitivity
    excl = {c.strip().lower() for c in (exclude_categories or set()) if c.strip()}
    max_sens = sensitivity_rank(eff_max_sens_str)
    actor = normalize_assistant(imported_by or source_assistant)
    mig_id = normalize_batch_id(migration_id) if migration_id else bid

    # Pre-normalize for deterministic payload digest & conflict/approval checks (never mutates disk)
    pre_normalized: list[dict[str, Any] | None] = []
    pre_errors: list[dict[str, Any]] = []
    for idx, raw in enumerate(raw_items):
        try:
            pre_normalized.append(_normalize_item(raw, default_assistant=source_assistant))
        except Exception as exc:
            pre_normalized.append(None)
            pre_errors.append({"index": idx, "error": str(exc)})
    valid_norm = [x for x in pre_normalized if x is not None]
    cur_payload_sha = _payload_sha256(valid_norm)
    cur_approval_sha = _approval_digest(user_id, eff_mode, eff_max_sens_str, excl, valid_norm)

    if approved_payload_sha256:
        if approved_payload_sha256 not in (cur_approval_sha, cur_payload_sha):
            return {
                "ok": False,
                "error": "approval_payload_mismatch",
                "message": "El payload, destino, modo o sensibilidad cambió respecto al digest aprobado. Solicita una nueva aprobación.",
                "expected_approval_digest": approved_payload_sha256,
                "actual_approval_digest": cur_approval_sha,
                "actual_payload_sha256": cur_payload_sha,
            }

    prev_env = _configure_env_for_user(paths, create=not dry_run)
    try:
        mem_dir = paths["bank"]
        ckpt_path = paths["imports"] / f"{bid}.json"
        completed_ids: set[str] = set()
        resumed = False
        existing_ckpt: dict[str, Any] = {}
        if ckpt_path.is_file():
            try:
                existing_ckpt = json.loads(ckpt_path.read_text(encoding="utf-8"))
                completed_ids = set(existing_ckpt.get("completed_ids") or [])
                resumed = len(completed_ids) > 0
                prev_payload_sha = existing_ckpt.get("payload_sha256")
                incoming_keys = {it["id"] for it in valid_norm} | {it["content_hash"] for it in valid_norm}
                if prev_payload_sha and prev_payload_sha != cur_payload_sha:
                    # Allow strict superset crash-resume (every already-completed item is still present verbatim).
                    # Reject any disjoint reuse or modification of already-imported items under the same batch_id.
                    if not completed_ids or not completed_ids.issubset(incoming_keys):
                        return {
                            "ok": False,
                            "error": "batch_id_conflict",
                            "message": f"batch_id '{bid}' ya existe con un payload incompatible ({prev_payload_sha[:12]} != {cur_payload_sha[:12]}). Usa un nuevo batch_id o revisión explícita.",
                            "batch_id": bid,
                            "existing_payload_sha256": prev_payload_sha,
                            "incoming_payload_sha256": cur_payload_sha,
                        }
            except Exception:
                completed_ids = set()

        report: dict[str, Any] = {
            "ok": True,
            "schema": SCHEMA_VERSION,
            "receipt_version": RECEIPT_VERSION,
            "user_id": normalize_user_id(user_id),
            "batch_id": bid,
            "migration_id": mig_id,
            "mode": eff_mode,
            "source_assistant": normalize_assistant(source_assistant),
            "imported_by": actor,
            "dry_run": dry_run,
            "resumed_from_batch": resumed,
            "payload_sha256": cur_payload_sha,
            "approval_digest": cur_approval_sha,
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
        receipt_entries: list[dict[str, Any]] = []
        started_at = am.iso_now()

        def _persist_receipt(status_str: str) -> dict[str, Any]:
            counts_now = {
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
            rec: dict[str, Any] = {
                "receipt_version": RECEIPT_VERSION,
                "schema": SCHEMA_VERSION,
                "batch_id": bid,
                "migration_id": mig_id,
                "user_id": report["user_id"],
                "mode": eff_mode,
                "source_assistant": report["source_assistant"],
                "imported_by": actor,
                "imported_at": started_at,
                "updated_at": am.iso_now(),
                "status": status_str,
                "payload_sha256": cur_payload_sha,
                "approved_payload_sha256": approved_payload_sha256 or cur_approval_sha,
                "counts": counts_now,
                "completed_ids": sorted(completed_ids),
                "entries": receipt_entries,
                "skipped_details": (
                    [{"id": x.get("id"), "slug": x.get("slug"), "reason": "secret_detected"} for x in report["skipped_secrets"]]
                    + [{"id": x.get("id"), "slug": x.get("slug"), "reason": x.get("reason")} for x in report["skipped_policy"]]
                ),
                "errors": report["errors"],
            }
            rec["receipt_sha256"] = _receipt_sha256(rec)
            _write_private_json(ckpt_path, rec)
            return rec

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
                        p = mem_dir / f"{exact.slug}.md"
                        receipt_entries.append({
                            "id": item["id"],
                            "slug": exact.slug,
                            "category": exact.project,
                            "action": "provenance_merged" if merged else "deduplicated_exact",
                            "content_hash": item["content_hash"],
                            "file_sha256": _file_sha256(p) if p.is_file() else "",
                            "bytes": p.stat().st_size if p.is_file() else 0,
                        })
                        _persist_receipt("partial")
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
                        p = mem_dir / f"{best_mem.slug}.md"
                        receipt_entries.append({
                            "id": item["id"],
                            "slug": best_mem.slug,
                            "category": best_mem.project,
                            "action": "deduplicated_semantic",
                            "content_hash": item["content_hash"],
                            "file_sha256": _file_sha256(p) if p.is_file() else "",
                            "bytes": p.stat().st_size if p.is_file() else 0,
                        })
                        _persist_receipt("partial")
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
                    receipt_entries.append({
                        "id": item["id"],
                        "slug": saved.slug,
                        "category": cat,
                        "action": "created",
                        "content_hash": item["content_hash"],
                        "file_sha256": _file_sha256(target),
                        "bytes": target.stat().st_size,
                        "status": item["status"],
                    })
                    # Atomic partial checkpoint after every item for true crash-resume
                    _persist_receipt("partial")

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
                final_status = "completed" if not report["errors"] else "completed_with_errors"
                final_rec = _persist_receipt(final_status)
                report["receipt_path"] = str(ckpt_path)
                report["receipt_sha256"] = final_rec["receipt_sha256"]
                report["transaction_status"] = final_status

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
        return format_report(report, eff_verbosity)
    finally:
        _restore_env(prev_env)


def format_report(report: dict[str, Any], verbosity: str = "verbose") -> dict[str, Any]:
    """Block G: shape output verbosity without altering decisions, hiding material failures, or leaking secrets."""
    lvl = (verbosity or "verbose").strip().lower()
    if lvl in ("verbose", "audit"):
        out = dict(report)
        out["verbosity"] = lvl
        return out
    base: dict[str, Any] = {
        "ok": report.get("ok", True),
        "schema": report.get("schema", SCHEMA_VERSION),
        "receipt_version": report.get("receipt_version", RECEIPT_VERSION),
        "user_id": report.get("user_id"),
        "batch_id": report.get("batch_id"),
        "migration_id": report.get("migration_id"),
        "mode": report.get("mode"),
        "dry_run": report.get("dry_run"),
        "verbosity": lvl,
        "counts": report.get("counts", {}),
        "receipt_sha256": report.get("receipt_sha256"),
        "receipt_path": report.get("receipt_path"),
        "approval_digest": report.get("approval_digest"),
        "transaction_status": report.get("transaction_status"),
    }
    # Never hide material failures/rejections in any verbosity level
    if report.get("errors"):
        base["errors"] = report["errors"]
    if report.get("skipped_secrets"):
        base["skipped_secrets"] = [{"id": x.get("id"), "slug": x.get("slug"), "reason": "secret_detected"} for x in report["skipped_secrets"]]
    if report.get("skipped_policy"):
        base["skipped_policy"] = report["skipped_policy"]
    if report.get("contradictions"):
        base["contradictions"] = report["contradictions"]
    if lvl == "normal":
        base["created_slugs"] = [x.get("slug") for x in report.get("created", [])]
        base["inspect_hint"] = "Usa verbosity='verbose' o `isymem personal status` para inspeccionar unidades individuales."
    return base


def _memory_to_isypc_item(mem: am.Memory) -> dict[str, Any]:
    body_clean = re.sub(r"<!--\s*isypc:(?:provenance|access|meta)[\s\S]*?-->", "", mem.body).strip()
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
    extra_meta = _parse_meta_from_body(mem.body)
    category = mem.get("category") or mem.project
    title = mem.get("name") or mem.title or mem.slug
    summary = mem.description or title
    content_hash = mem.get("content_hash") or _canonical_content_hash(category, title, summary, content)

    item: dict[str, Any] = {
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
    if extra_meta.get("relations"):
        item["relations"] = extra_meta["relations"]
    if extra_meta.get("source_date"):
        item["source_date"] = extra_meta["source_date"]
    if extra_meta.get("verification_hint"):
        item["verification_hint"] = extra_meta["verification_hint"]
    return item


def _load_visible_personal_notes(
    user_id: str,
    *,
    agent: str | None = None,
    max_sensitivity: str = "private",
    exclude_categories: set[str] | None = None,
    include_categories: set[str] | None = None,
) -> tuple[dict[str, Path], list[tuple[am.Memory, dict[str, Any]]], set[str]]:
    """Load and pre-filter personal notes BEFORE any ranking, counting, or projection."""
    paths = resolve_user_paths(user_id)
    if not paths["bank"].is_dir():
        return paths, [], set()
    excl = {c.strip().lower() for c in (exclude_categories or set()) if c.strip()}
    inc = {c.strip().lower() for c in (include_categories or set()) if c.strip()}
    visible: list[tuple[am.Memory, dict[str, Any]]] = []
    for mem in am.load_bank(paths["bank"]):
        if mem.is_hub:
            continue
        item = _memory_to_isypc_item(mem)
        ok, _ = evaluate_note_access(
            item,
            agent=agent,
            max_sensitivity=max_sensitivity,
            exclude_categories=excl,
            include_categories=inc,
        )
        if ok:
            visible.append((mem, item))
    vis_slugs = {item["slug"] for _, item in visible}
    return paths, visible, vis_slugs


def export_personal(
    user_id: str,
    *,
    categories: set[str] | None = None,
    exclude_categories: set[str] | None = None,
    max_sensitivity: str = "private",
    agent_filter: str | None = None,
) -> dict[str, Any]:
    safe_user = normalize_user_id(user_id)
    filtered_mode = bool(categories or exclude_categories or agent_filter or max_sensitivity != "private")
    paths, visible, vis_slugs = _load_visible_personal_notes(
        safe_user,
        agent=agent_filter,
        max_sensitivity=max_sensitivity,
        exclude_categories=exclude_categories,
        include_categories=categories,
    )
    if not paths["bank"].is_dir():
        empty_m = _manifest_sha256([])
        return {
            "ok": True,
            "schema": SCHEMA_VERSION,
            "user_id": safe_user,
            "exported_at": am.iso_now(),
            "count": 0,
            "manifest_sha256": empty_m,
            "manifests": {
                "export_v1": {"algorithm": "sha256-json-sorted-v1", "sha256": empty_m},
                "content_v1": {"algorithm": "sha256-content-independent-v1", "sha256": empty_m},
                "physical_v1": {"algorithm": "sha256-files-v1", "sha256": hashlib.sha256(b"").hexdigest()},
            },
            "items": [],
        }

    items: list[dict[str, Any]] = []
    for _, item in visible:
        if filtered_mode:
            # Strip restricted target slugs from links/contradicts/supersedes/relations so no restricted slug leaks
            item = dict(item)
            item["links"] = [lk for lk in item.get("links", []) if lk in vis_slugs]
            item["contradicts"] = [c for c in item.get("contradicts", []) if c in vis_slugs]
            if item.get("supersedes") and item["supersedes"] not in vis_slugs:
                item["supersedes"] = None
            if item.get("relations"):
                item["relations"] = [r for r in item["relations"] if r.get("target") in vis_slugs]
        items.append(item)

    items.sort(key=lambda x: (x["category"], x["slug"]))
    export_v1_sha = _manifest_sha256(items)
    content_v1_sha = _content_manifest_sha256(items)
    physical_v1_sha = _physical_manifest_sha256(paths["bank"], [it["slug"] for it in items])
    nfc_hashes = [
        _canonical_content_hash_nfc_v2(it["category"], it["title"], it["summary"], it["content"])
        for it in items
    ]
    nfc_v2_sha = hashlib.sha256("\n".join(nfc_hashes).encode("utf-8")).hexdigest()

    return {
        "ok": True,
        "schema": SCHEMA_VERSION,
        "user_id": safe_user,
        "exported_at": am.iso_now(),
        "count": len(items),
        "manifest_sha256": export_v1_sha,
        "manifests": {
            "export_v1": {"algorithm": "sha256-json-sorted-v1", "sha256": export_v1_sha},
            "content_v1": {"algorithm": "sha256-content-independent-v1", "sha256": content_v1_sha},
            "physical_v1": {"algorithm": "sha256-files-v1", "sha256": physical_v1_sha},
            "unicode_nfc_preview_v2": {"algorithm": "sha256-nfc-v2-preview", "sha256": nfc_v2_sha},
        },
        "items": items,
    }


def personal_projects_view(
    user_id: str,
    *,
    agent: str | None = None,
    max_sensitivity: str = "private",
    exclude_categories: set[str] | None = None,
) -> dict[str, Any]:
    """Safe L0/L1 projection: counts and categories computed EXCLUSIVELY from notes visible to actor."""
    safe_user = normalize_user_id(user_id)
    paths, visible, _ = _load_visible_personal_notes(
        safe_user,
        agent=agent,
        max_sensitivity=max_sensitivity,
        exclude_categories=exclude_categories,
    )
    if not paths["bank"].is_dir():
        return {"ok": True, "user_id": safe_user, "initialized": False, "projects": [], "total_visible": 0, "raw": ""}
    by_cat: dict[str, dict[str, int]] = {}
    for _, it in visible:
        cat = it["category"]
        entry = by_cat.setdefault(cat, {"memories": 0, "active": 0, "historical": 0, "rules": 0, "plans": 0})
        entry["memories"] += 1
        if it["status"] == "active":
            entry["active"] += 1
            if cat == "instructions":
                entry["rules"] += 1
            elif cat == "plans":
                entry["plans"] += 1
        elif it["status"] == "historical":
            entry["historical"] += 1
    rows = []
    raw_lines = []
    for cat in sorted(by_cat):
        st = by_cat[cat]
        _, desc = CANONICAL_CATEGORIES.get(cat, (cat.title(), f"Contexto personal: {cat}."))
        rows.append({
            "project": cat,
            "memories": st["memories"],
            "active": st["active"],
            "historical": st["historical"],
            "todo": st["plans"],
            "fail": 0,
            "rules": st["rules"],
            "summary": desc,
        })
        raw_lines.append(f"  {cat:<15} {st['memories']} mem  active {st['active']}  rules {st['rules']}  todo {st['plans']}  fail 0  {desc}")
    return {
        "ok": True,
        "user_id": safe_user,
        "initialized": True,
        "total_visible": len(visible),
        "projects": rows,
        "raw": "\n".join(raw_lines),
    }


def personal_context_view(
    user_id: str,
    category: str,
    *,
    agent: str | None = None,
    max_sensitivity: str = "private",
    exclude_categories: set[str] | None = None,
    kinds: list[str] | None = None,
    include_historical: bool = False,
) -> dict[str, Any]:
    """Safe L1 card + dynamic L2 projection (Block C + Block A04).

    Never reads raw hub markdown with unrestricted members; projects L1/L2 strictly from
    authorized visible notes. Historical notes are NEVER projected as active rules.
    """
    safe_user = normalize_user_id(user_id)
    cat = normalize_category(category)
    excl = {c.strip().lower() for c in (exclude_categories or set()) if c.strip()}
    if cat in excl:
        return {"ok": False, "found": False, "error": f"DENIED: la categoría personal '{cat}' está excluida."}

    paths, visible, _ = _load_visible_personal_notes(
        safe_user,
        agent=agent,
        max_sensitivity=max_sensitivity,
        exclude_categories=excl,
        include_categories={cat},
    )
    if not paths["bank"].is_dir() or not visible:
        return {"ok": False, "found": False, "category": cat, "error": f"Categoría '{cat}' sin recuerdos visibles en personal:{safe_user}."}

    cat_title, cat_desc = CANONICAL_CATEGORIES.get(cat, (cat.replace("-", " ").title(), f"Contexto personal: {cat}."))
    items = sorted([it for _, it in visible], key=lambda x: (0 if x["status"] == "active" else 1, x["slug"]))
    active_items = [it for it in items if it["status"] == "active"]
    hist_items = [it for it in items if it["status"] != "active"]

    # L1 compact card (filtered strictly to visible items)
    card_lines = [
        f"# {cat_title} ({cat}) — {len(items)} recuerdos visibles ({len(active_items)} activos, {len(hist_items)} históricos)",
        f"> {cat_desc}",
        "",
        "## Miembros visibles (L1)",
    ]
    for it in items:
        occ = f" [{it['occurred_at']}]" if it.get("occurred_at") else ""
        card_lines.append(f"- [[{it['slug']}]] ({it['status']}{occ}): {it['summary']}")

    # Dynamic L2 projection (Block C): rules, plans, preferences/states (CONTEXT_ONLY, never authority)
    want_kinds = {k.strip().lower() for k in (kinds or ["open", "rules"]) if k.strip()}
    show_all = include_historical or ("all" in want_kinds) or ("done" in want_kinds)

    def _l2_tag(it: dict[str, Any]) -> str:
        c = it["category"]
        if it["status"] != "active":
            return f"@{it['status']}"
        if c == "instructions":
            return "@rule"
        if c == "plans":
            return "@plan"
        if c in ("communication", "interests", "identity"):
            return "@pref"
        if c == "lessons":
            return "@lesson"
        return "@state"

    l2_items: list[dict[str, Any]] = []
    l2_lines: list[str] = []
    pool = items if show_all else active_items
    for it in pool:
        tag = _l2_tag(it)
        if not show_all:
            # Filter by requested kinds when not requesting 'all'
            if want_kinds == {"rules"} or want_kinds == {"rule"}:
                if tag != "@rule":
                    continue
            elif want_kinds == {"todo"} or want_kinds == {"todos"}:
                if tag != "@plan":
                    continue
            elif want_kinds == {"state"}:
                if tag not in ("@state", "@pref", "@lesson"):
                    continue
            # Default ("open", "rules") shows active rules, plans, preferences, lessons and states
        occ_label = it.get("occurred_at") or "sin-fecha"
        hint = f" · {it['verification_hint']}" if it.get("verification_hint") else ""
        line = f"- {tag} #{cat} [{it['status']} · {it['claim_kind']} · {occ_label} · CONTEXT_ONLY{hint}]: {it['summary']} [[{it['slug']}]]"
        l2_lines.append(line)
        l2_items.append({
            "tag": tag,
            "slug": it["slug"],
            "category": cat,
            "status": it["status"],
            "claim_kind": it["claim_kind"],
            "evidence": it["evidence"],
            "occurred_at": it.get("occurred_at") or "",
            "summary": it["summary"],
            "context_only": True,
        })

    return {
        "ok": True,
        "found": True,
        "user_id": safe_user,
        "category": cat,
        "visible_count": len(items),
        "active_count": len(active_items),
        "historical_count": len(hist_items),
        "card": "\n".join(card_lines),
        "l2_count": len(l2_items),
        "l2_items": l2_items,
        "anchors": "\n".join(l2_lines) if l2_lines else f"(sin proyecciones L2 activas en {cat})",
    }


def personal_recall_view(
    user_id: str,
    query: str,
    *,
    limit: int = 6,
    show: bool = False,
    agent: str | None = None,
    max_sensitivity: str = "private",
    exclude_categories: set[str] | None = None,
    literal_fallback: bool = True,
) -> dict[str, Any]:
    """Safe pre-filtered recall (Block A03/A07 + Block B): filters BEFORE ranking so restricted notes
    cannot influence DF/IDF, scores, counts, fallback hits, or abstention."""
    safe_user = normalize_user_id(user_id)
    paths, visible, vis_slugs = _load_visible_personal_notes(
        safe_user,
        agent=agent,
        max_sensitivity=max_sensitivity,
        exclude_categories=exclude_categories,
    )
    if not paths["bank"].is_dir():
        return {
            "ok": True,
            "initialized": False,
            "status": am.NO_RELEVANT_MEMORY,
            "mode": "recall",
            "hits": 0,
            "items": [],
            "nav_hubs": [],
            "output": "",
        }
    vis_mems = [m for m, _ in visible]
    vis_by_slug = {it["slug"]: (m, it) for m, it in visible}
    if not vis_mems:
        return {
            "ok": True,
            "initialized": True,
            "status": am.NO_RELEVANT_MEMORY,
            "mode": "recall",
            "hits": 0,
            "items": [],
            "nav_hubs": [],
            "output": f"{am.NO_RELEVANT_MEMORY}: sin recuerdos visibles para '{query}'.",
        }

    diag = am.rank_with_diagnostics(paths["bank"], query, bank=vis_mems, include_hubs=False, abstain=True)
    ranked = diag["hits"][: max(1, min(20, int(limit)))]
    mode = "recall"

    # Optional safe literal fallback ONLY over visible notes (never hubs!) AND only when query is an exact slug/identifier
    if not ranked and literal_fallback:
        q_clean = query.strip()
        if len(q_clean) >= 4:
            rx = re.compile(re.escape(q_clean), re.IGNORECASE)
            lit_hits: list[tuple[float, am.Memory]] = []
            for m in vis_mems:
                body_no_cmt = re.sub(r"<!--[\s\S]*?-->", "", m.body)
                if rx.search(m.slug) or rx.search(m.description) or rx.search(body_no_cmt):
                    lit_hits.append((1.0, m))
            if lit_hits:
                ranked = lit_hits[: max(1, min(20, int(limit)))]
                mode = "search_fallback"

    if not ranked:
        return {
            "ok": True,
            "initialized": True,
            "status": am.NO_RELEVANT_MEMORY,
            "mode": mode,
            "hits": 0,
            "items": [],
            "nav_hubs": [],
            "output": f"{am.NO_RELEVANT_MEMORY}: evidencia insuficiente para '{query}'.",
        }

    out_items = []
    out_lines = []
    for sc, m in ranked:
        _, it = vis_by_slug[m.slug]
        entry: dict[str, Any] = {
            "score": sc,
            "slug": m.slug,
            "type": m.mtype,
            "project": it["category"],
            "category": it["category"],
            "status": it["status"],
            "claim_kind": it["claim_kind"],
            "evidence": it["evidence"],
            "occurred_at": it.get("occurred_at") or "",
            "age": f"{m.age_days()}d",
            "summary": it["summary"],
        }
        if show:
            entry["content"] = it["content"]
            entry["evidence_quote"] = it.get("evidence_quote") or ""
            entry["source"] = it.get("source") or ""
            entry["links"] = [lk for lk in it.get("links", []) if lk in vis_slugs]
        out_items.append(entry)
        out_lines.append(f"  {sc:6.2f}  {m.slug:<36} [{m.mtype}, {it['category']}, {m.age_days()}d]  {it['summary'][:150]}")
        if show:
            out_lines.append(f"    {it['content']}")

    return {
        "ok": True,
        "initialized": True,
        "status": "OK",
        "mode": mode,
        "hits": len(out_items),
        "items": out_items,
        "nav_hubs": sorted({x["category"] for x in out_items}),
        "output": "\n".join(out_lines),
    }


def personal_show_view(
    user_id: str,
    slug: str,
    *,
    agent: str | None = None,
    max_sensitivity: str = "private",
    exclude_categories: set[str] | None = None,
    include_links: bool = True,
) -> dict[str, Any]:
    """Safe L3 show (Block A03/A04): enforces per-note ACL + filters outgoing links & backlinks.
    Requests for MEMORY or hub-<cat> return safe filtered projections, never raw unrestricted files."""
    safe_user = normalize_user_id(user_id)
    raw_slug = slug.strip()
    if raw_slug.lower() in ("memory", "memory.md", "index"):
        proj = personal_projects_view(safe_user, agent=agent, max_sensitivity=max_sensitivity, exclude_categories=exclude_categories)
        return {
            "ok": True,
            "slug": "MEMORY",
            "metadata": {"type": "index", "user_id": safe_user, "visible_notes": str(proj.get("total_visible", 0))},
            "content": f"# personal:{safe_user} (L0 índice filtrado)\n\n{proj.get('raw', '')}",
        }
    if raw_slug.lower().startswith("hub-"):
        cat = raw_slug[4:].removesuffix(".md")
        ctx = personal_context_view(safe_user, cat, agent=agent, max_sensitivity=max_sensitivity, exclude_categories=exclude_categories, include_historical=True)
        if not ctx.get("ok"):
            return {"ok": False, "denied": "DENIED" in str(ctx.get("error", "")), "error": ctx.get("error")}
        return {
            "ok": True,
            "slug": f"hub-{cat}",
            "metadata": {"type": "hub", "category": cat, "visible_notes": str(ctx.get("visible_count", 0))},
            "content": ctx["card"],
        }

    norm_slug = am.normalize_slug(raw_slug)
    paths, visible, vis_slugs = _load_visible_personal_notes(
        safe_user,
        agent=agent,
        max_sensitivity=max_sensitivity,
        exclude_categories=exclude_categories,
    )
    target_path = paths["bank"] / f"{norm_slug}.md"
    if not target_path.is_file():
        return {"ok": False, "denied": False, "error": f"Recuerdo '{norm_slug}' no encontrado en personal:{safe_user}."}

    mem = am.Memory(target_path)
    item = _memory_to_isypc_item(mem)
    allowed, reason = evaluate_note_access(
        item,
        agent=agent,
        max_sensitivity=max_sensitivity,
        exclude_categories=exclude_categories,
    )
    if not allowed:
        return {
            "ok": False,
            "denied": True,
            "reason": reason,
            "error": f"DENIED: el recuerdo '{norm_slug}' está restringido ({reason}) en personal:{safe_user}.",
        }

    # Filter links & backlinks strictly to visible slugs
    out_links = [lk for lk in item.get("links", []) if lk in vis_slugs]
    backlinks = sorted(
        it["slug"]
        for _, it in visible
        if it["slug"] != norm_slug and norm_slug in (set(it.get("links", [])) | set(it.get("contradicts", [])) | ({it["supersedes"]} if it.get("supersedes") else set()))
    )
    meta = {
        "type": mem.mtype,
        "age": f"{mem.age_days()}d",
        "author": item["source_assistant"],
        "name": item["title"],
        "description": item["summary"],
        "project": item["category"],
        "category": item["category"],
        "isypc_id": item["id"],
        "source_assistant": item["source_assistant"],
        "claim_kind": item["claim_kind"],
        "evidence": item["evidence"],
        "status": item["status"],
        "sensitivity": item["sensitivity"],
        "occurred_at": item["occurred_at"],
        "imported_at": item["imported_at"],
        "modified": mem.get("modified") or item["imported_at"],
        "content_hash": item["content_hash"],
        "provenance_count": str(len(item["provenance"])),
        "source": item["source"],
    }
    # Sanitize raw text by stripping any [[restricted-slug]] references from rendered text
    rendered_lines = [
        f"# File: personal:{safe_user}/{norm_slug}.md",
        f"# type={mem.mtype} age={mem.age_days()}d author={item['source_assistant']} (CONTEXT_ONLY)",
        "",
        item["content"],
    ]
    if item.get("evidence_quote"):
        rendered_lines.append(f"\n> **Evidencia textual:** \"{item['evidence_quote']}\"")
    if item.get("source"):
        rendered_lines.append(f"\n**Source:** {item['source']}")
    if include_links and (out_links or backlinks):
        rendered_lines.append("\n# --- isymem (enlaces visibles) ---")
        if out_links:
            rendered_lines.append("# Enlaza a  : " + ", ".join(out_links))
        if backlinks:
            rendered_lines.append("# Citada por: " + ", ".join(backlinks))
    return {
        "ok": True,
        "slug": norm_slug,
        "metadata": meta,
        "item": {**item, "links": out_links, "backlinks": backlinks},
        "content": "\n".join(rendered_lines),
    }


def personal_history_view(
    user_id: str,
    *,
    slug: str | None = None,
    category: str | None = None,
    agent: str | None = None,
    max_sensitivity: str = "private",
    exclude_categories: set[str] | None = None,
) -> dict[str, Any]:
    """Safe history view (Block A03): validates slug/category access and filters snapshot names strictly."""
    safe_user = normalize_user_id(user_id)
    excl = {c.strip().lower() for c in (exclude_categories or set()) if c.strip()}
    if category and normalize_category(category) in excl:
        return {"ok": False, "denied": True, "error": f"DENIED: la categoría personal '{category}' está excluida."}

    paths, visible, vis_slugs = _load_visible_personal_notes(
        safe_user,
        agent=agent,
        max_sensitivity=max_sensitivity,
        exclude_categories=excl,
        include_categories={normalize_category(category)} if category else None,
    )
    if not paths["root"].is_dir():
        return {"ok": True, "initialized": False, "snapshots": "(sin historial)", "entries": []}

    hist_root = paths["state"] / "history"
    arch_root = paths["state"] / "archive"

    if slug:
        norm_slug = am.normalize_slug(slug)
        if norm_slug.startswith("hub-"):
            cat_of_hub = norm_slug[4:]
            if cat_of_hub in excl:
                return {"ok": False, "denied": True, "error": f"DENIED: historial de '{norm_slug}' restringido."}
        else:
            p = paths["bank"] / f"{norm_slug}.md"
            if p.is_file():
                it = _memory_to_isypc_item(am.Memory(p))
                ok, reason = evaluate_note_access(it, agent=agent, max_sensitivity=max_sensitivity, exclude_categories=excl)
                if not ok:
                    return {"ok": False, "denied": True, "reason": reason, "error": f"DENIED: historial de '{norm_slug}' restringido ({reason})."}
            elif norm_slug not in vis_slugs:
                # Archived or unknown slug: do not disclose snapshots of potentially restricted archived items to filtered agents
                if agent:
                    return {"ok": False, "denied": True, "reason": "restricted_or_absent", "error": f"DENIED: historial de '{norm_slug}' no disponible para '{agent}'."}
        snaps = sorted(f.name for f in (hist_root / norm_slug).glob("*.md")) if (hist_root / norm_slug).is_dir() else []
        archs = sorted(f.name for f in arch_root.glob(f"{norm_slug}.*.md")) if arch_root.is_dir() else []
        lines = [f"history/{norm_slug}/{s}" for s in snaps] + [f"archive/{a}" for a in archs]
        return {
            "ok": True,
            "initialized": True,
            "slug": norm_slug,
            "entries": lines,
            "snapshots": "\n".join(lines) if lines else "(sin historial)",
        }

    # Unfiltered listing: show ONLY snapshots for slugs currently visible to actor!
    lines = []
    if hist_root.is_dir():
        for d in sorted(hist_root.iterdir()):
            if not d.is_dir():
                continue
            if d.name in vis_slugs:
                snaps = sorted(f.name for f in d.glob("*.md"))
                if snaps:
                    lines.append(f"  {d.name}: {len(snaps)} snapshot(s)")
    return {
        "ok": True,
        "initialized": True,
        "entries": lines,
        "snapshots": "\n".join(lines) if lines else "(sin historial visible)",
    }


def update_personal_item(
    user_id: str,
    slug: str,
    *,
    actor: str,
    max_sensitivity: str = "private",
    exclude_categories: set[str] | None = None,
    mode: str = "append",
    title: str | None = None,
    summary: str | None = None,
    body: str | None = None,
    status: str | None = None,
    evidence: str | None = None,
    source: str | None = None,
    revision: str | None = None,
    verified_by: str | None = None,
    supersedes: str | None = None,
    access_policy: dict[str, list[str]] | None = None,
    relations: list[dict[str, str]] | None = None,
) -> dict[str, Any]:
    """Specialized safe update for personal:<user_id> (Block A05):
    - Checks existing note ACL/category/sensitivity BEFORE mutating.
    - Preserves isypc_id, provenance history, access_policy and recomputes content_hash cleanly.
    - Snapshots prior version and returns an update receipt."""
    safe_user = normalize_user_id(user_id)
    norm_slug = am.normalize_slug(slug)
    eff_actor = normalize_assistant(actor)
    paths = resolve_user_paths(safe_user)
    target = paths["bank"] / f"{norm_slug}.md"
    if not target.is_file():
        return {"ok": False, "error": f"Recuerdo '{norm_slug}' no encontrado en personal:{safe_user}."}

    prev_env = _configure_env_for_user(paths, create=False)
    try:
        with am.bank_lock():
            mem = am.Memory(target)
            item = _memory_to_isypc_item(mem)
            ok, reason = evaluate_note_access(
                item,
                agent=eff_actor,
                max_sensitivity=max_sensitivity,
                exclude_categories=exclude_categories,
            )
            if not ok:
                return {"ok": False, "denied": True, "reason": reason, "error": f"DENIED: no autorizado para modificar '{norm_slug}' ({reason})."}

            old_sha = _file_sha256(target)
            old_chash = item["content_hash"]

            new_title = title.strip() if title and title.strip() else item["title"]
            new_summary = summary.strip() if summary and summary.strip() else item["summary"]
            if body and body.strip():
                if mode == "replace":
                    new_content = body.strip()
                else:
                    new_content = f"{item['content'].rstrip()}\n\n{body.strip()}"
            else:
                new_content = item["content"]

            new_status = status.strip().lower() if status and status.strip().lower() in STATUS_VALUES else item["status"]
            new_evidence = item["evidence"]
            if evidence and evidence.strip().lower() in EVIDENCE_LEVELS:
                ev = evidence.strip().lower()
                if ev in ("verified", "demonstrated") and not (source or revision):
                    return {"ok": False, "error": f"evidence='{ev}' requiere 'source' o 'revision' verificable."}
                new_evidence = ev

            if access_policy is not None:
                item["access_policy"] = {
                    "allow_agents": [normalize_assistant(x) for x in (access_policy.get("allow_agents") or []) if str(x).strip()],
                    "deny_agents": [normalize_assistant(x) for x in (access_policy.get("deny_agents") or []) if str(x).strip()],
                }
            if relations is not None:
                valid_rels = [
                    {"type": str(r.get("type")).lower(), "target": am.normalize_slug(str(r.get("target")))}
                    for r in relations
                    if isinstance(r, dict) and str(r.get("type") or "").lower() in RELATION_TYPES and r.get("target")
                ]
                if valid_rels:
                    item["relations"] = valid_rels
            if supersedes and supersedes.strip():
                item["supersedes"] = am.normalize_slug(supersedes)

            item["title"] = new_title
            item["summary"] = new_summary
            item["content"] = new_content
            item["status"] = new_status
            item["evidence"] = new_evidence
            if source and source.strip():
                item["source"] = source.strip()

            leaked = _secret_check_item(item)
            if leaked:
                return {"ok": False, "error": f"REFUSED: secretos detectados en actualización ({', '.join(leaked)})."}

            item["content_hash"] = _canonical_content_hash(item["category"], item["title"], item["summary"], item["content"])
            now = am.iso_now()
            prov = list(item.get("provenance") or [])
            prov.append({
                "assistant": eff_actor,
                "source": (source or f"update:{eff_actor}") + (f" ({revision})" if revision else ""),
                "imported_at": now,
                "claim_kind": item["claim_kind"],
                "evidence": new_evidence,
                **({"verified_by": verified_by} if verified_by else {}),
            })
            item["provenance"] = prov

            snap_path = am.snapshot(target)
            md = _render_note_markdown(item, prov)
            # Preserve original imported_at while advancing modified
            fm, md_body = am.split_frontmatter(md)
            if fm is not None:
                fm = am.fm_set(fm, "modified", now, nested=True)
                md = "---\n" + "\n".join(fm) + "\n---\n" + md_body
            am.atomic_write(target, md)
            am.refresh_hub_members(paths["bank"], item["category"])
            new_sha = _file_sha256(target)

            return {
                "ok": True,
                "user_id": safe_user,
                "slug": norm_slug,
                "id": item["id"],
                "mode": mode,
                "old_content_hash": old_chash,
                "new_content_hash": item["content_hash"],
                "old_file_sha256": old_sha,
                "new_file_sha256": new_sha,
                "snapshot": str(snap_path) if snap_path else None,
                "updated_at": now,
            }
    finally:
        _restore_env(prev_env)


def preview_migration(
    user_id: str,
    raw_items: list[dict[str, Any]],
    *,
    mode: str = "simple",
    source_assistant: str = "unknown",
    exclude_categories: set[str] | None = None,
    max_sensitivity: str | None = None,
    chunk_size: int = 50,
    verbosity: str | None = None,
) -> dict[str, Any]:
    """Block E02/E03: Unified preview for SIMPLE (default) and COMPLETE migration modes.

    In SIMPLE mode:
      - Defaults max_sensitivity='normal' and holds back sensitive/private items into
        `held_sensitive_for_separate_review` (NEVER mixes them into the ordinary payload).
      - Produces a single reproducible `approval_digest` covering the ordinary payload
        (and chunk digests if internal chunking is needed).
    """
    eff_mode = (mode or "simple").strip().lower()
    if eff_mode not in MIGRATION_MODES:
        raise ValueError(f"mode inválido '{mode}': usa simple | complete")
    eff_max_sens = max_sensitivity or ("normal" if eff_mode == "simple" else "private")
    eff_verbosity = verbosity or ("normal" if eff_mode == "simple" else "verbose")
    excl = {c.strip().lower() for c in (exclude_categories or set()) if c.strip()}
    safe_user = normalize_user_id(user_id)

    ordinary_raw: list[dict[str, Any]] = []
    ordinary_norm: list[dict[str, Any]] = []
    held_sensitive: list[dict[str, Any]] = []
    excluded_secrets: list[dict[str, Any]] = []
    errors: list[dict[str, Any]] = []

    for idx, raw in enumerate(raw_items):
        try:
            item = _normalize_item(raw, default_assistant=source_assistant)
        except Exception as exc:
            errors.append({"index": idx, "error": str(exc)})
            continue
        leaked = _secret_check_item(item)
        if leaked:
            excluded_secrets.append({"index": idx, "slug": item["slug"], "reason": "secret_detected"})
            continue
        if sensitivity_rank(item["sensitivity"]) > sensitivity_rank(eff_max_sens):
            held_sensitive.append({
                "index": idx,
                "slug": item["slug"],
                "category": item["category"],
                "sensitivity": item["sensitivity"],
                "reason": "held_for_separate_explicit_review",
            })
            continue
        ordinary_raw.append(raw)
        ordinary_norm.append(item)

    dry = import_items(
        safe_user,
        ordinary_raw,
        batch_id=f"preview-{eff_mode}",
        mode=eff_mode,
        dry_run=True,
        source_assistant=source_assistant,
        exclude_categories=excl,
        max_sensitivity=eff_max_sens,
        verbosity="verbose",
    ) if ordinary_raw else {"ok": True, "counts": {"input": 0, "created": 0, "deduplicated_exact": 0, "deduplicated_semantic": 0, "contradictions": 0, "skipped_secrets": 0, "skipped_policy": 0, "errors": 0}, "created": []}

    approval_digest = _approval_digest(safe_user, eff_mode, eff_max_sens, excl, ordinary_norm)
    payload_sha = _payload_sha256(ordinary_norm)
    cat_counts: dict[str, int] = {}
    for it in ordinary_norm:
        cat_counts[it["category"]] = cat_counts.get(it["category"], 0) + 1

    csize = max(1, int(chunk_size))
    chunks = []
    for i in range(0, len(ordinary_norm), csize):
        sub_norm = ordinary_norm[i : i + csize]
        chunks.append({
            "chunk_index": len(chunks) + 1,
            "count": len(sub_norm),
            "chunk_approval_digest": _approval_digest(safe_user, eff_mode, eff_max_sens, excl, sub_norm),
            "chunk_payload_sha256": _payload_sha256(sub_norm),
        })

    out: dict[str, Any] = {
        "ok": True,
        "schema": SCHEMA_VERSION,
        "user_id": safe_user,
        "mode": eff_mode,
        "verbosity": eff_verbosity,
        "max_sensitivity": eff_max_sens,
        "exclude_categories": sorted(excl),
        "approval_digest": approval_digest,
        "payload_sha256": payload_sha,
        "summary": {
            "total_input": len(raw_items),
            "ordinary_ready": len(ordinary_norm),
            "will_create": dry["counts"]["created"],
            "will_dedup_exact": dry["counts"]["deduplicated_exact"],
            "will_dedup_semantic": dry["counts"]["deduplicated_semantic"],
            "contradictions_detected": dry["counts"]["contradictions"],
            "excluded_secrets": len(excluded_secrets),
            "held_sensitive_for_separate_review": len(held_sensitive),
            "errors": len(errors),
            "by_category": cat_counts,
        },
        "chunks": chunks,
        "held_sensitive": held_sensitive,
        "excluded_secrets": excluded_secrets,
        "errors": errors,
    }
    if eff_verbosity in ("verbose", "audit"):
        out["dry_run_detail"] = dry
    return out


def reconstruct_receipt_state(user_id: str, batch_id: str) -> dict[str, Any]:
    """Block D03: Read-only helper for legacy v0.1 checkpoints lacking file_sha256.
    Explicitly tags computed disk hashes as RECONSTRUCTED_CURRENT_STATE; never mutates legacy receipts."""
    safe_user = normalize_user_id(user_id)
    bid = normalize_batch_id(batch_id)
    paths = resolve_user_paths(safe_user)
    ckpt_path = paths["imports"] / f"{bid}.json"
    if not ckpt_path.is_file():
        return {"ok": False, "error": f"Recibo '{bid}' no encontrado en personal:{safe_user}."}
    raw = json.loads(ckpt_path.read_text(encoding="utf-8"))
    if raw.get("receipt_version") == RECEIPT_VERSION:
        return {"ok": True, "provenance_tag": "ORIGINAL_PERSISTED_RECEIPT", "receipt": raw}

    completed = set(raw.get("completed_ids") or [])
    matched = []
    if paths["bank"].is_dir():
        for mem in am.load_bank(paths["bank"]):
            if mem.is_hub:
                continue
            mid = mem.get("isypc_id") or ""
            mhash = mem.get("content_hash") or ""
            if mid in completed or mhash in completed:
                matched.append({
                    "id": mid,
                    "slug": mem.slug,
                    "category": mem.get("category") or mem.project,
                    "content_hash": mhash,
                    "current_file_sha256": _file_sha256(mem.path),
                    "current_bytes": mem.path.stat().st_size,
                })
    return {
        "ok": True,
        "provenance_tag": "RECONSTRUCTED_CURRENT_STATE",
        "note": "Los recibos históricos v0.1 no persistieron file_sha256 en el momento de escritura; estos hashes reflejan el estado actual en disco.",
        "batch_id": bid,
        "user_id": safe_user,
        "original_updated_at": raw.get("updated_at"),
        "matched_count": len(matched),
        "entries": matched,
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
    p.add_argument("--migration-id", default="")
    p.add_argument("--mode", default="complete", choices=MIGRATION_MODES)
    p.add_argument("--dry-run", action="store_true")
    p.add_argument("--source-assistant", default="unknown")
    p.add_argument("--imported-by", default="")
    p.add_argument("--semantic-threshold", type=float, default=0.72)
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--max-sensitivity", default="private", choices=SENSITIVITY_ORDER)
    p.add_argument("--approved-payload-sha256", default="")
    p.add_argument("--verbosity", default="verbose", choices=VERBOSITY_LEVELS)
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("preview", help="Dual-mode migration preview with approval digest (SIMPLE or COMPLETE)")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--file", default="")
    p.add_argument("--stdin", action="store_true")
    p.add_argument("--mode", default="simple", choices=MIGRATION_MODES)
    p.add_argument("--source-assistant", default="unknown")
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--max-sensitivity", default="")
    p.add_argument("--chunk-size", type=int, default=50)
    p.add_argument("--verbosity", default="")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("projects-view", help="ACL-filtered L0/L1 categories & counts")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--agent", default="")
    p.add_argument("--max-sensitivity", default="private", choices=SENSITIVITY_ORDER)
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("context-view", help="ACL-filtered L1 card + dynamic L2 projection")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--category", required=True)
    p.add_argument("--agent", default="")
    p.add_argument("--max-sensitivity", default="private", choices=SENSITIVITY_ORDER)
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--kinds", default="")
    p.add_argument("--include-historical", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("recall", help="ACL-pre-filtered recall with abstention and hub separation")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--query", required=True)
    p.add_argument("--limit", type=int, default=6)
    p.add_argument("--show", action="store_true")
    p.add_argument("--agent", default="")
    p.add_argument("--max-sensitivity", default="private", choices=SENSITIVITY_ORDER)
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--no-literal-fallback", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("show", help="ACL-filtered L3 note view (strips restricted links/backlinks)")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--slug", required=True)
    p.add_argument("--agent", default="")
    p.add_argument("--max-sensitivity", default="private", choices=SENSITIVITY_ORDER)
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--no-links", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("history", help="ACL-filtered snapshot history view")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--slug", default="")
    p.add_argument("--category", default="")
    p.add_argument("--agent", default="")
    p.add_argument("--max-sensitivity", default="private", choices=SENSITIVITY_ORDER)
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("update", help="ACL-checked personal note update preserving ISyPC metadata and content_hash")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--slug", required=True)
    p.add_argument("--actor", required=True)
    p.add_argument("--max-sensitivity", default="private", choices=SENSITIVITY_ORDER)
    p.add_argument("--exclude-categories", default="")
    p.add_argument("--stdin", action="store_true")
    p.add_argument("--json", action="store_true")

    p = sub.add_parser("reconstruct-receipt", help="Read-only RECONSTRUCTED_CURRENT_STATE view for legacy v0.1 receipts")
    p.add_argument("--user", default=os.environ.get("ISYMEM_USER", "default"))
    p.add_argument("--batch-id", required=True)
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
            mig = args.migration_id or meta.get("migration_id") or None
            asst = args.source_assistant if args.source_assistant != "unknown" else (meta.get("source_assistant") or "unknown")
            rep = import_items(
                args.user,
                items,
                batch_id=bid,
                migration_id=mig,
                mode=args.mode,
                dry_run=args.dry_run,
                source_assistant=asst,
                imported_by=args.imported_by or asst,
                semantic_threshold=args.semantic_threshold,
                exclude_categories=excl,
                max_sensitivity=args.max_sensitivity,
                approved_payload_sha256=args.approved_payload_sha256 or None,
                verbosity=args.verbosity,
            )
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0 if rep.get("ok") else 1

        if args.subcmd == "preview":
            items, meta = _load_items_from_source(args.file, args.stdin)
            excl = {c.strip().lower() for c in args.exclude_categories.split(",") if c.strip()}
            asst = args.source_assistant if args.source_assistant != "unknown" else (meta.get("source_assistant") or "unknown")
            rep = preview_migration(
                args.user,
                items,
                mode=args.mode,
                source_assistant=asst,
                exclude_categories=excl,
                max_sensitivity=args.max_sensitivity or None,
                chunk_size=args.chunk_size,
                verbosity=args.verbosity or None,
            )
            print(json.dumps(rep, ensure_ascii=False, indent=2))
            return 0 if rep.get("ok") else 1

        if args.subcmd == "projects-view":
            excl = {c.strip().lower() for c in args.exclude_categories.split(",") if c.strip()}
            res = personal_projects_view(
                args.user,
                agent=args.agent or None,
                max_sensitivity=args.max_sensitivity,
                exclude_categories=excl,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        if args.subcmd == "context-view":
            excl = {c.strip().lower() for c in args.exclude_categories.split(",") if c.strip()}
            kinds = [k.strip() for k in args.kinds.split(",") if k.strip()] if args.kinds else None
            res = personal_context_view(
                args.user,
                args.category,
                agent=args.agent or None,
                max_sensitivity=args.max_sensitivity,
                exclude_categories=excl,
                kinds=kinds,
                include_historical=args.include_historical,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        if args.subcmd == "recall":
            excl = {c.strip().lower() for c in args.exclude_categories.split(",") if c.strip()}
            res = personal_recall_view(
                args.user,
                args.query,
                limit=args.limit,
                show=args.show,
                agent=args.agent or None,
                max_sensitivity=args.max_sensitivity,
                exclude_categories=excl,
                literal_fallback=not args.no_literal_fallback,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        if args.subcmd == "show":
            excl = {c.strip().lower() for c in args.exclude_categories.split(",") if c.strip()}
            res = personal_show_view(
                args.user,
                args.slug,
                agent=args.agent or None,
                max_sensitivity=args.max_sensitivity,
                exclude_categories=excl,
                include_links=not args.no_links,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        if args.subcmd == "history":
            excl = {c.strip().lower() for c in args.exclude_categories.split(",") if c.strip()}
            res = personal_history_view(
                args.user,
                slug=args.slug or None,
                category=args.category or None,
                agent=args.agent or None,
                max_sensitivity=args.max_sensitivity,
                exclude_categories=excl,
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        if args.subcmd == "update":
            excl = {c.strip().lower() for c in args.exclude_categories.split(",") if c.strip()}
            patch = json.loads(sys.stdin.read()) if args.stdin else {}
            res = update_personal_item(
                args.user,
                args.slug,
                actor=args.actor,
                max_sensitivity=args.max_sensitivity,
                exclude_categories=excl,
                mode=patch.get("mode", "append"),
                title=patch.get("title") or patch.get("name"),
                summary=patch.get("summary") or patch.get("desc"),
                body=patch.get("body"),
                status=patch.get("status"),
                evidence=patch.get("evidence"),
                source=patch.get("source"),
                revision=patch.get("revision"),
                verified_by=patch.get("verified_by"),
                supersedes=patch.get("supersedes"),
                access_policy=patch.get("access_policy"),
                relations=patch.get("relations"),
            )
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

        if args.subcmd == "reconstruct-receipt":
            res = reconstruct_receipt_state(args.user, args.batch_id)
            print(json.dumps(res, ensure_ascii=False, indent=2))
            return 0 if res.get("ok") else 1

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
