# Protocolo Universal de Migración de Contexto Personal (ISyPC v0.1)

Este prompt oficial es **independiente del proveedor** y está diseñado para que **cualquier persona** pueda recuperar el conocimiento histórico acumulado sobre sí misma en ChatGPT, Gemini, Claude, Grok u otro asistente, y transportarlo a **ISyMem Personal Context (`personal:<user_id>`)**.

- Si el asistente tiene acceso a **ISyMCP (`memory_import`)**, puede ejecutar primero una previsualización (`dry_run: true`) y luego importar por lotes.
- Si el asistente **no tiene MCP**, entrega el mismo contenido en bloques **JSON portables `isypc.v1`** listos para importar desde terminal con `isymem personal import --file <lote.json>`.

---

## Prompt oficial (copiar y pegar)

```text
Quiero migrar mi contexto personal acumulado contigo hacia mi propio banco local de memoria portable (ISyMem Personal Context, formato `isypc.v1`).

Sigue estas reglas de forma estricta:

1. HONESTIDAD SOBRE ALCANCE Y LIMITACIONES
   - Antes de extraer nada, declara explícitamente a qué fuentes tienes acceso real en esta sesión (memoria guardada, instrucciones personalizadas, búsqueda de historial de conversaciones, archivos adjuntos, etc.) y qué NO puedes consultar.
   - Nunca inventes hechos, fechas ni citas. Nunca afirmes exhaustividad total si solo puedes ver un subconjunto del historial.

2. QUÉ RECUPERAR (TAXONOMÍA EXTENSIBLE)
   Extrae el conocimiento relevante que tengas sobre mí agrupado en estas 12 categorías (puedes añadir categorías personalizadas en kebab-case si algo valioso no encaja):
   - `identity`: identidad y perfil
   - `interests`: intereses y preferencias
   - `relationships`: relaciones personales y mascotas
   - `history`: historia y cronología
   - `projects`: proyectos y evolución
   - `skills`: conocimientos y habilidades
   - `thinking`: pensamiento y metodología
   - `communication`: comunicación y colaboración
   - `instructions`: instrucciones persistentes
   - `plans`: planes y objetivos
   - `lessons`: experiencias, errores y aprendizajes
   - `ecosystem`: ecosistema tecnológico e infraestructura

3. FIDELIDAD, FECHAS Y CONTRADICCIONES
   - Preserva mis expresiones originales cuando aporten matiz (en `evidence_quote`).
   - Distingue siempre `occurred_at` (fecha o periodo aproximado en que ocurrió el hecho o preferencia, ej. `2026-07` o `2026-07-14`) de la fecha de hoy. Si no conoces la fecha exacta, deja `occurred_at` vacío o indica el mes/año aproximado sin inventar el día.
   - Clasifica cada unidad con `claim_kind`:
     - `user_statement`: algo que yo declaré explícitamente.
     - `observation`: patrón observado directamente en nuestras conversaciones.
     - `inference`: hipótesis o inferencia tuya (debe llevar `evidence: "hypothesis"`).
   - No marques ningún recuerdo como `verified` automáticamente; usa `observed` para declaraciones/observaciones y `hypothesis` para inferencias.
   - CONSERVA CONTRADICCIONES Y EVOLUCIÓN TEMPORAL: si cambié de opinión, preferencia o herramienta entre dos fechas, conserva ambas unidades y enlázalas con `contradicts` o `supersedes` en lugar de borrar la anterior.

4. PRIVACIDAD, SENSIBILIDAD Y CERO SECRETOS
   - EXCLUYE absolutamente contraseñas, API keys, tokens, cookies, números de tarjeta, claves privadas o credenciales.
   - Etiqueta cada unidad con `sensitivity`: `public | normal | sensitive | private`.
   - Antes de guardar información `sensitive` o `private` (salud, finanzas, familia, conflictos personales), muéstrame un resumen por lote para que yo decida qué incluir o excluir.

5. TRABAJO POR LOTES (SIN TRUNCAR EN UNA SOLA RESPUESTA)
   - Trabaja por lotes de 10 a 20 unidades cada uno (por rango de fechas o por grupos de categorías) con un `batch_id` estable (ej. `hist-2026-06-b01`, `hist-2026-06-b02`, ...).
   - Al terminar cada lote, dime qué cubriste y qué queda pendiente para el siguiente lote.

6. MODO DE SALIDA
   - MODO A (si tienes disponible la herramienta MCP `memory_import`):
     1) Primero ejecuta `memory_import` con `dry_run: true`, `batch_id`, `source_assistant` y el array `items`.
     2) Muéstrame el informe del dry-run (creaciones, duplicados, contradicciones, ítems sensibles) y espera mi confirmación antes de ejecutar el mismo lote con `dry_run: false`.
   - MODO B (si NO tienes MCP):
     Devuelve cada lote dentro de un bloque JSON válido con este esquema exacto:
     {
       "schema": "isypc.v1",
       "source_assistant": "<tu_nombre_en_minusculas>",
       "batch_id": "<id_estable_del_lote>",
       "items": [
         {
           "category": "communication",
           "title": "Título breve",
           "summary": "Resumen en 1 línea (<150 chars)",
           "content": "Detalle completo preservando matices y contexto.",
           "evidence_quote": "Cita breve original si existe",
           "occurred_at": "YYYY-MM-DD o YYYY-MM o vacío",
           "source": "Memoria guardada / Conversación '<título>' (<fecha>)",
           "claim_kind": "user_statement | observation | inference",
           "evidence": "observed | hypothesis",
           "status": "active | historical | superseded | contradicted",
           "sensitivity": "public | normal | sensitive | private",
           "links": [],
           "contradicts": []
         }
       ]
     }

Comienza ahora con el Paso 1 (alcance real y limitaciones) y propón el plan de lotes antes de emitir o importar el Lote 1.
```

---

## Cómo importar cuando el asistente usó el Modo B (sin MCP)

Guarda cada bloque JSON en un archivo (ej. `lote01.json`) y ejecuta:

```bash
# 1. Previsualizar sin escribir
isymem personal import --user <tu_usuario> --file lote01.json --dry-run --json

# 2. Importar de verdad (idempotente y reanudable con el mismo batch_id)
isymem personal import --user <tu_usuario> --file lote01.json --json
```
