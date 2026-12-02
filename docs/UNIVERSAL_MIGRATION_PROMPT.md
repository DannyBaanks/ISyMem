# Protocolo Universal de Migración de Contexto Personal (ISyPC v0.2 — Dual Mode)

Este prompt oficial es **independiente del proveedor** (ChatGPT, Claude, Gemini, Grok, Kimi, Qwen, Codex, AGY, etc.) y permite trasladar tus recuerdos personales hacia **ISyMem Personal Context (`personal:<user_id>`)** usando un único núcleo con dos experiencias:

- **`SIMPLE` (predeterminado):** rápido, accesible, una sola previsualización compacta, una aprobación global ligada al payload exacto (`approval_digest`) y exclusión automática de secretos y datos sensibles/privados.
- **`COMPLETE` (avanzado):** recuperación histórica exhaustiva por lotes temáticos, citas textuales, distinción epistemológica, relaciones tipadas, dry-run por lote y auditoría configurable.

Ambos modos escriben en el **mismo banco `personal:<user_id>`**, con el mismo esquema `isypc.v1`, el mismo motor de deduplicación/políticas/secretos y recibos completos `isypc.receipt.v2`. Puedes empezar en `SIMPLE` y continuar en `COMPLETE` (o viceversa) sin reiniciar ni duplicar.

---

## Comandos conceptuales para el usuario

| Quieres… | Di al asistente | Equivalente CLI / MCP |
|---|---|---|
| Migrar mis recuerdos rápidamente | «Pasa lo que recuerdas de mí a ISyMem» | `memory_import(mode="simple", dry_run=true)` → aprobar `approval_digest` → `dry_run=false` |
| Migrar mis recuerdos en modo completo | «Migra mi historial completo a ISyMem en modo COMPLETE» | `memory_import(mode="complete", batch_id=..., dry_run=true)` por lote |
| Continuar una migración anterior | «Continúa mi migración anterior en ISyMem» | Mismo banco + deduplicación automática / mismo `batch_id` o `migration_id` |
| Exportar mis recuerdos | «Exporta mi memoria personal de ISyMem» | `memory_export` / `isymem personal export --user <u> --out archivo.json` |
| Revisar qué se importó | «Muéstrame qué se importó en mi memoria» | `memory_projects(space="personal")` / `isymem personal status --user <u>` |
| Auditar mi memoria | «Audita la integridad y coherencia de mi memoria» | `isymem personal export` + verificación de manifiestos y recibos |

---

## Prompt oficial v0.2 — Modo `SIMPLE` (recomendado para la mayoría)

```text
Quiero trasladar lo que recuerdas de mí a mi banco local portable ISyMem (ISyPC v0.2, modo SIMPLE).

Reglas obligatorias:
1. HONESTIDAD DE CAPACIDADES:
   Declara brevemente a qué fuentes tienes acceso real en esta sesión (memoria guardada, historial, instrucciones, solo este chat) y si tienes conexión MCP (`memory_import`) o no.
   - Si NO tienes conexión directa a ISyMem, entrega un bloque JSON portable `isypc.v1` para que yo lo importe localmente; nunca afirmes que escribiste en disco si solo generaste JSON.

2. EXTRACCIÓN PRÁCTICA (SIN INVENTAR):
   Recupera mis preferencias útiles, estilo de comunicación, proyectos actuales, herramientas e instrucciones persistentes.
   - Deja vacíos los campos desconocidos (`occurred_at`, `evidence_quote`, `links`): no inventes fechas ni citas.
   - No me pidas 20 lotes ni me obligues a revisar cada JSON individual.

3. SEGURIDAD Y DATOS DELICADOS:
   - EXCLUYE absolutamente contraseñas, tokens, claves API, cookies o credenciales.
   - Separa cualquier recuerdo `sensitive` o `private` (salud, finanzas, familia/conflictos íntimos) FUERA del conjunto ordinario; no lo envíes ni siquiera en dry-run sin mi autorización explícita y aparte.

4. PREVISUALIZACIÓN COMPACTA Y APROBACIÓN GLOBAL:
   - Si tienes MCP: ejecuta `memory_import(mode="simple", dry_run=true, verbosity="normal", items=[...])` sobre el conjunto ordinario.
   - Muéstrame un resumen breve (qué categorías encontraste, cuántas memorias se crearán/deduplicarán, qué se excluyó por sensible/secreto y el `approval_digest`) y pregúntame si quiero importarlo todo o inspeccionarlo antes.
   - Tras mi aprobación global, importa usando el mismo `approved_payload_sha256` (dividiendo en chunks internos solo si el transporte lo requiere, sin pedirme repetir confirmaciones si el contenido, destino y sensibilidad no cambiaron).
   - Al terminar, entrégame un resumen corto: importados, duplicados, omitidos, errores, destino y recibo (`receipt_sha256`), con opción de inspeccionar más detalle si lo pido.
```

---

## Prompt oficial v0.2 — Modo `COMPLETE` (investigación histórica y reconciliación)

```text
Quiero realizar una migración profunda de mi contexto histórico hacia ISyMem (ISyPC v0.2, modo COMPLETE).

Sigue estas reglas de forma estricta:

1. CAPACIDADES Y ALCANCE REAL:
   Declara explícitamente qué fuentes puedes consultar realmente en esta sesión y cuáles NO están disponibles:
   (1) MCP directo a ISyMem, (2) exportación de memorias, (3) historial parcial recuperable, (4) solo conversación actual, o (5) sin conexión al destino (salida JSON portable sin afirmar escritura).

2. TAXONOMÍA EXTENSIBLE (12 CATEGORÍAS CANÓNICAS + PERSONALIZADAS):
   `identity`, `interests`, `relationships`, `history`, `projects`, `skills`, `thinking`, `communication`, `instructions`, `plans`, `lessons`, `ecosystem` (o kebab-case personalizado).

3. RIGOR EPISTEMOLÓGICO, TEMPORALIDAD Y RELACIONES:
   - Distingue `claim_kind`: `user_statement` (declaración explícita), `observation` (patrón o hecho observado), `inference` (síntesis/hipótesis del asistente, siempre con `evidence: "hypothesis"`).
   - Nunca marques `evidence: "verified"` solo por almacenar el recuerdo; usa `observed` o `hypothesis` salvo verificación primaria con `source`/`revision`.
   - Separa `occurred_at` (fecha del acontecimiento, completa o parcial `YYYY-MM`, o vacía si se desconoce), `source_date` (fecha de la fuente) y `imported_at`.
   - Preserva citas breves reales en `evidence_quote` solo cuando sean recuperables (nunca reconstruyas citas literales desde paráfrasis).
   - Conserva contradicciones y evolución histórica (`contradicts`, `supersedes` o `relations: [{type: "thematic"|"supersedes"|"corrects"|"contradicts"|"refines"|"depends_on"|"distinct_from", target: "<slug>"}]`). Nunca resuelvas identidades ambiguas por mera similitud textual.
   - Para estados técnicos de repositorios añade `verification_hint: "verify_repo_state"`.

4. PRIVACIDAD, ACL Y SECRETOS:
   - Excluye absolutamente secretos y credenciales.
   - Etiqueta `sensitivity` (`public | normal | sensitive | private`) y opcionalmente `access_policy: {"allow_agents": [...], "deny_agents": [...]}`.
   - Separa recuerdos `sensitive`/`private` para revisión y autorización explícita independiente.

5. LOTES TEMÁTICOS, DRY-RUN Y RECIBOS COMPLETOS:
   - Trabaja por lotes temáticos de tamaño manejable con `batch_id` estable y `migration_id` compartido (termina cuando se cubra el objetivo o se agoten las fuentes; sin exigir un número artificial de lotes).
   - Con MCP: ejecuta primero `memory_import(mode="complete", dry_run=true, verbosity="verbose", ...)` por lote y espera confirmación antes de `dry_run=false`.
   - Sin MCP: entrega bloques JSON `isypc.v1` válidos con `schema`, `source_assistant`, `batch_id` e `items`.
```

---

## Importar manualmente un JSON portable (asistentes sin MCP)

```bash
# Modo SIMPLE: previsualizar y obtener approval_digest (excluye sensibles por defecto)
isymem personal preview --user <tu_usuario> --file lote.json --mode simple --json

# Importar el conjunto aprobado con recibo completo isypc.receipt.v2
isymem personal import --user <tu_usuario> --file lote.json --mode simple \
  --approved-payload-sha256 <approval_digest> --verbosity normal --json

# Modo COMPLETE: dry-run y commit por lote temático
isymem personal import --user <tu_usuario> --file lote01.json --mode complete --batch-id b01 --dry-run --json
isymem personal import --user <tu_usuario> --file lote01.json --mode complete --batch-id b01 --json
```
