# Plan de Migración Histórica — ChatGPT Historical Context Migration (Danny)

> **Estado:** `PREPARED (AWAITING_USER_REVIEW)` — **NO iniciar transferencia de datos personales reales hasta que el usuario revise y apruebe este plan.**

---

## 1. Objetivo

Realizar la primera migración real a escala de ISyMem Personal Context (`personal:danny`) recuperando el conocimiento histórico legítimamente accesible que ChatGPT ha acumulado sobre Danny desde **junio de 2026 hasta la actualidad** (más cualquier registro previo disponible), utilizando exclusivamente:
- El prompt universal ([UNIVERSAL_MIGRATION_PROMPT.md](./UNIVERSAL_MIGRATION_PROMPT.md)), y
- Las herramientas MCP oficiales de ISyMCP (`memory_import`, `memory_projects`, `memory_context`, `memory_recall`, `memory_show`, `memory_export`).

Sin procedimientos especiales ni atajos exclusivos para Danny.

---

## 2. Prerrequisitos antes de transferir datos reales

1. **Reiniciar el backend del túnel `isymcp-native-media` y refrescar el conector en ChatGPT** para exponer las **10 herramientas `memory_*`** (55 tools totales, incluyendo `memory_import` y `memory_export`, todas sin `annotations`).
2. **Configurar política de privacidad inicial del usuario** en `~/.codex-web-http/memory-policy.json`:
   - `default_user: "danny"` (o pasar `user: "danny"` explícito).
   - `pinned_user: "danny"` (aislamiento estricto).
   - `forget_personal: false` (protección contra borrado/archivo accidental).
   - `personal_max_sensitivity: "normal"` inicialmente (subir a `"sensitive"` solo si Danny decide importar categorías sensibles tras revisarlas en dry-run).
   - Definir si desea excluir alguna categoría (`isymcp memory exclude-category <cat>`) antes de empezar.
3. **Backup previo:** confirmar que `~/.local/share/isymem/personal/danny/` está limpio o respaldado antes del Lote 1.

---

## 3. Fases de ejecución por lotes

| Fase | Alcance | `batch_id` sugerido | Modo | Gate de revisión |
|---|---|---|---|---|
| **Fase 0 — Descubrimiento** | Enviar el prompt universal a ChatGPT. ChatGPT declara exactamente qué fuentes históricas puede consultar (memorias guardadas, historial de chats desde jun-2026, registros previos) y sus limitaciones. | — | Solo lectura | Danny revisa el alcance declarado. |
| **Fase 1 — Perfil e Instrucciones** | Categorías `identity`, `communication`, `instructions`, `thinking`. | `chatgpt-danny-2026-b01` | `dry_run: true` → revisión → `dry_run: false` | Danny revisa dry-run (cero secretos, fechas `occurred_at`, sensibilidad). |
| **Fase 2 — Ecosistema, Skills y Proyectos** | Categorías `ecosystem`, `skills`, `projects`. | `chatgpt-danny-2026-b02` | `dry_run: true` → revisión → `dry_run: false` | Verificar deduplicación y que no se filtren credenciales ni rutas privadas no deseadas. |
| **Fase 3 — Historia, Planes y Lecciones** | Categorías `history`, `plans`, `lessons` (junio 2026 → presente + registros previos). | `chatgpt-danny-2026-b03` | `dry_run: true` → revisión → `dry_run: false` | Verificar preservación de contradicciones y evolución temporal. |
| **Fase 4 — Intereses y Relaciones (opcional/sensible)** | Categorías `interests`, `relationships` (y categorías personalizadas). | `chatgpt-danny-2026-b04` | `dry_run: true` → revisión estricta → `dry_run: false` | Danny decide qué ítems `sensitive` conservar o excluir. |

---

## 4. Verificación posterior a la migración

1. **Verificación en disco (terminal):**
   - `isymem personal status --user danny --json`
   - Verificar hashes SHA-256 en `verified_files` de cada lote y en `isymcp memory log --last 50`.
   - Exportar snapshot completo portable con manifest SHA-256:
     `isymem personal export --user danny --out ~/.local/share/isymem/personal/danny/exports/post_chatgpt_migration.json`
2. **Validación cruzada multiagente (sin haber participado en los chats originales):**
   - **Gemini (AGY):** consultar `memory_projects(space="personal", user="danny")` y `memory_recall(space="personal", user="danny", query="<tema>")`.
   - **Claude / Codex:** misma verificación progresiva L0 → L1 → L2 → L3.
3. **Medición de presupuesto de contexto:**
   - `isymem personal bench --user danny --query "<consulta real>"` para registrar la reducción real de tokens frente a carga monolítica.
4. **Prueba de revocación:**
   - Revocar un agente de prueba (`isymcp memory revoke-agent <agente>`), confirmar `DENIED` en auditoría, y restaurar si corresponde.
