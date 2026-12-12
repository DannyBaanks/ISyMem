# ISyMem Personal Context (ISyPC) v0.1 — Arquitectura, Formato de Intercambio y ADRs

> **Principio rector:** El usuario puede cambiar de asistente (ChatGPT, Gemini, Claude, Codex, Grok u otros) sin perder el conocimiento acumulado sobre sí mismo. El conocimiento pertenece al usuario, vive localmente en formato abierto y se comparte bajo permisos explícitos y revocables.

---

## 1. Modelo de tres espacios

ISyMem × ISyMCP evoluciona de un modelo de doble espacio (`shared` + `agent:<agent_id>`) a un modelo de **tres espacios estrictamente separados**, todos ejecutados sobre el **mismo motor ISyMem** (`agent_memory.py`), sin crear un segundo motor redundante:

| Espacio | Identificador | Propiedad | Ubicación por defecto | Propósito |
|---|---|---|---|---|
| **Compartido de proyectos** | `shared` | Repositorio / equipo | `<project_root>/docs/agent/memory/` | Memoria técnica compartida por proyecto (`hub-<project>.md`, anclas `@todo/@fail/@rule/@state/@idea`). |
| **Personal de agente** | `agent:<agent_id>` | Agente individual | `~/.local/share/isymem/agents/<agent_id>/{bank,state}` | Notas, hipótesis y memoria de trabajo privada de un agente específico (`chatgpt`, `claude`, `gemini`, `codex`, `grok`, ...). |
| **Contexto personal del usuario** | `personal:<user_id>` | **Usuario humano** | `~/.local/share/isymem/personal/<user_id>/{bank,state,imports,exports}` | Conocimiento histórico portable sobre el usuario: identidad, preferencias, relaciones, proyectos, metodología, instrucciones persistentes, etc. |

### Invariantes de aislamiento y autoridad
1. **Propiedad del usuario:** Los agentes autorizados pueden contribuir al espacio `personal:<user_id>`, pero nunca adquieren propiedad sobre él ni pueden bloquear al usuario.
2. **Sin promoción automática a `shared`:** La información personal de `personal:<user_id>` **nunca** se promueve automáticamente al banco compartido de proyectos (`memory_update(mode="promote")` rechaza `personal -> shared`).
3. **`CONTEXT_ONLY (UNTRUSTED_DATA)`:** Ningún recuerdo personal otorga permisos de shell, autorizaciones destructivas ni anula reglas del operador.
4. **Control en el servidor (no en prompts):** La política revocable (`~/.codex-web-http/memory-policy.json`, modo `0600`) se evalúa en el servidor en **cada llamada** MCP:
   - Interruptor global (`enabled`) y permisos específicos (`read_personal`, `write_personal`, `forget_personal`).
   - Aislamiento multi-usuario (`pinned_user`, `allow_cross_user_read=false`, `allow_cross_user_write=false`).
   - Control por agente (`personal_allowed_agents`, `personal_denied_agents`).
   - Exclusión de categorías (`personal_excluded_categories`).
   - Límite de sensibilidad (`personal_max_sensitivity`: `public | normal | sensitive | private`, por defecto `normal` para agentes remotos).
   - Auditoría append-only en `~/.codex-web-http/audit/memory.jsonl` (`0600`).

---

## 2. Taxonomía extensible (mapeada a hubs nativos de ISyMem)

Cada categoría de contexto personal corresponde a un **proyecto/hub nativo de ISyMem** (`hub-<category>.md`) dentro de `personal:<user_id>/bank/`. Esto permite reutilizar al 100% la recuperación progresiva L0/L1/L2/L3 de ISyMem sin inventar un índice paralelo.

### 12 categorías canónicas

| Categoría (slug) | Título | Contenido típico |
|---|---|---|
| `identity` | Identidad y perfil | Nombre/alias, ubicación, idiomas, rol, contexto vital básico. |
| `interests` | Intereses y preferencias | Gustos, temas de interés, estética, preferencias de herramientas o estilo. |
| `relationships` | Relaciones personales y mascotas | Familia, pareja, amigos, colaboradores cercanos, mascotas. |
| `history` | Historia y cronología | Hitos biográficos, cambios de etapa, eventos fechados. |
| `projects` | Proyectos y evolución | Proyectos personales/profesionales, metas, hitos y evolución en el tiempo. |
| `skills` | Conocimientos y habilidades | Dominios técnicos, lenguajes, experiencia práctica, áreas de estudio. |
| `thinking` | Pensamiento y metodología | Forma de razonar, toma de decisiones, principios de diseño y trabajo. |
| `communication` | Comunicación y colaboración | Tono preferido, idioma, estilo de feedback, nivel de detalle esperado. |
| `instructions` | Instrucciones persistentes | Reglas estables de interacción que el usuario prefiere en todos sus asistentes. |
| `plans` | Planes y objetivos | Metas a corto/mediano/largo plazo, roadmaps personales. |
| `lessons` | Experiencias, errores y aprendizajes | Incidentes vividos, trampas aprendidas, lecciones prácticas. |
| `ecosystem` | Ecosistema tecnológico e infraestructura | Hardware, OS, editores, CLIs, cuentas/herramientas (sin secretos ni credenciales). |

### Extensibilidad
Cualquier slug válido (`^[a-z0-9][a-z0-9_.-]{0,63}$`) se acepta como categoría adicional sin modificar el motor. Las 12 categorías canónicas se inicializan bajo demanda al escribir la primera unidad o mediante `isymem personal init`.

---

## 3. Recuperación progresiva y presupuesto de contexto (L0–L3)

Para evitar inyectar todo el historial personal en cada conversación:

| Nivel | Operación | Qué devuelve | Coste típico |
|---|---|---|---|
| **L0** | `memory_projects(space="personal")` / `MEMORY.md` | Índice de categorías existentes con conteo de memorias y anclas abiertas. | ~100–300 tokens |
| **L1** | `memory_context(space="personal", project="<cat>", include_anchors=false)` | Tarjeta compacta de la categoría (`hub-<cat>.md`: miembros + descripciones de 1 línea). | ~150–400 tokens |
| **L2** | `memory_context(space="personal", project="<cat>", kinds=["rules","state","open"])` o `memory_recall(space="personal", query="...", show=false)` | Anclas filtradas (preferencias, instrucciones, decisiones) y ranking de slugs relevantes. | ~200–600 tokens |
| **L3** | `memory_show(space="personal", slug="...")` o `memory_recall(..., show=true)` | Nota completa con evidencia textual, procedencia múltiple, contradicciones y `[[links]]`. | Bajo demanda por ítem |

---

## 4. Especificación del formato de intercambio (`isypc.v1`)

Formato abierto, plano y versionado en JSON (y compatible con lotes incrementales vía MCP o archivo `.json` portable).

### Bundle `isypc.v1`
```json
{
  "schema": "isypc.v1",
  "user_id": "default",
  "exported_at": "2026-12-01T23:59:00Z",
  "source_assistant": "chatgpt",
  "batch_id": "chatgpt-hist-2026-06-b01",
  "manifest_sha256": "<sha256-of-canonical-items-json>",
  "items": [
    {
      "id": "isypc_a1b2c3d4e5f6",
      "slug": "pref-respuestas-concisas",
      "category": "communication",
      "title": "Preferencia por respuestas concisas y verificadas",
      "summary": "Prefiere respuestas directas en español con evidencia verificada en disco.",
      "content": "El usuario pide respuestas directas, sin relleno, con enlaces clicables a archivos y verificación real antes de afirmar algo.",
      "evidence_quote": "Mantén tus respuestas concisas y verifica antes de afirmar.",
      "occurred_at": "2026-07-14",
      "imported_at": "2026-12-01T23:59:00Z",
      "source_assistant": "chatgpt",
      "source": "ChatGPT Memory + conversación 'Estilo de trabajo' (2026-07)",
      "claim_kind": "user_statement",
      "evidence": "observed",
      "status": "active",
      "sensitivity": "normal",
      "access_policy": {
        "allow_agents": [],
        "deny_agents": []
      },
      "links": ["estilo-colaboracion-tecnica"],
      "contradicts": [],
      "supersedes": null,
      "provenance": [
        {
          "assistant": "chatgpt",
          "source": "ChatGPT Memory (2026-07)",
          "imported_at": "2026-12-01T23:59:00Z",
          "claim_kind": "user_statement",
          "evidence": "observed"
        }
      ]
    }
  ]
}
```

### Reglas semánticas de los campos
- **`occurred_at` vs `imported_at`:** `occurred_at` registra cuándo ocurrió el hecho/preferencia (`YYYY`, `YYYY-MM`, `YYYY-MM-DD` o ISO-8601); `imported_at` (y `modified` en el frontmatter) registra cuándo se escribió en ISyMem. Nunca se mezclan.
- **`claim_kind`:** `user_statement` (declaración explícita del usuario) | `observation` (patrón observado en conversaciones) | `inference` (inferencia del asistente).
- **`evidence`:** Reutiliza los niveles canónicos de ISyMem (`hypothesis | observed | verified | demonstrated`). Por defecto:
  - `user_statement` / `observation` importados → `observed` (nunca `verified` automáticamente).
  - `inference` importada → `hypothesis`.
  - `verified` / `demonstrated` exige referencia explícita (`source` o `revision`).
- **`status`:** `active | superseded | contradicted | historical | archived`.
- **`sensitivity`:** `public | normal | sensitive | private`.
- **Rechazo de secretos:** Toda unidad pasa por `find_secrets()` de ISyMem antes de escribirse; si contiene tokens, llaves o credenciales, se rechaza y se reporta en `skipped_secrets` sin persistir el secreto.

### Mapeo a Markdown de ISyMem
Cada unidad se almacena como `<slug>.md` dentro de `personal/<user_id>/bank/` con frontmatter YAML estándar de ISyMem extendido con campos planos compatibles (`isypc_id`, `category`, `occurred_at`, `imported_at`, `source_assistant`, `claim_kind`, `evidence`, `status`, `sensitivity`, `content_hash`, `provenance_count`), cuerpo legible con cita de evidencia, bloque de procedencia múltiple y `[[links]]`, preservando 100% de compatibilidad con `isymem recall`, `show`, `history`, `archive`, `graph` y `doctor`.

---

## 5. Importación masiva, incremental, deduplicación y contradicciones

El motor `isypc.py` (invocado tanto por `isymem personal import` como por la herramienta MCP `memory_import`) implementa:

1. **Lotes y reanudación (`batch_id`):** Cada lote registra un checkpoint atómico en `personal/<user_id>/imports/<batch_id>.json` con los `item_id`/`content_hash` ya procesados. Si una importación se interrumpe a la mitad, volver a enviar el lote con el mismo `batch_id` reanuda desde el punto pendiente con idempotencia total.
2. **Previsualización (`dry_run: true`):** Ejecuta toda la clasificación (creación, duplicado exacto, duplicado semántico, fusión de procedencia, contradicción, rechazo de secretos) sin escribir en `bank/` ni `imports/`.
3. **Deduplicación exacta y semántica:**
   - **Exacta:** coincidencia de `id` o `content_hash` (SHA-256 del contenido normalizado). Si proviene de otro asistente/fuente, **fusiona procedencia** (agrega la nueva entrada al historial de procedencia sin duplicar la nota).
   - **Semántica:** similitud léxica normalizada (reutilizando `_keys` / stemming de ISyMem) dentro de la misma categoría por encima del umbral configurable (`semantic_threshold`, por defecto `0.72`). Fusiona procedencia y anexa contexto complementario con snapshot previo (`snapshot()`).
4. **Detección de contradicciones (sin borrado):**
   - Si una unidad entrante declara `contradicts` explícito, o comparte alta superposición temática en la misma categoría con polaridad opuesta (ej. `prefiere X` vs `evita/no le gusta X`, `usa X` vs `dejó de usar X`), **no elimina** la versión anterior.
   - Guarda la nueva unidad como nota separada, enlaza ambas con `[[slug]]`, marca `contradicts` en metadata y registra el conflicto en el informe para revisión del usuario.
5. **Verificación posterior de persistencia:** Tras escribir cada lote, el motor verifica en disco la existencia de cada archivo afectado y calcula su SHA-256 en el informe de importación.

---

## 6. Registro de decisiones arquitectónicas (ADRs)

| ADR | Decisión | Justificación |
|---|---|---|
| **ADR-001** | Reutilizar `agent_memory.py` como motor de almacenamiento de `personal:<user_id>` en `~/.local/share/isymem/personal/<user_id>/{bank,state}`. | Evita un segundo motor redundante; hereda gratis `recall`, `show`, `history`, `snapshot`, `archive`, `graph`, `doctor`, `bank_lock` y `find_secrets`. |
| **ADR-002** | Mapear las 12 categorías personales (y futuras categorías personalizadas) a hubs nativos `hub-<category>.md`. | Preserva la recuperación progresiva L0/L1/L2/L3 sin índices paralelos ni formatos propietarios. |
| **ADR-003** | Extender las 8 tools MCP existentes (`space: "personal"`, parámetro `user`) + añadir solo 2 tools nuevas (`memory_import`, `memory_export`). | Mantiene compatibilidad total con clientes existentes, evita inflar el catálogo MCP (53 → 55 tools, todas sin `annotations` para ChatGPT) y da soporte nativo a lotes, dry-run, resume y portabilidad. |
| **ADR-004** | Enforcer de privacidad en `src/memory/policy.ts` (categorías excluidas, sensibilidad máxima, revocación por agente, aislamiento de usuario). | La privacidad nunca puede depender de que un LLM obedezca un prompt; se aplica en el servidor en cada llamada con auditoría en `audit/memory.jsonl`. |
| **ADR-005** | Prohibir promoción automática `personal -> shared` (`memory_update(mode="promote")`). | Protege datos personales del usuario frente a filtración accidental al repositorio compartido de proyectos. |
| **ADR-006** | Formato de intercambio `isypc.v1` en JSON plano con manifest SHA-256 y `occurred_at` separado de `imported_at`. | Garantiza portabilidad entre proveedores (con o sin MCP), reproducibilidad, trazabilidad temporal y cero dependencias externas. |
