# ISyMem Hive V1.1: capacidades, evidencia y limitaciones

Clasificación: **DEMONSTRATED** (corrido y con evidencia en este repo), **INFERRED** (se sigue del
código, de tipos publicados o de una prueba parcial), **NOT_DEMONSTRATED** (no probado o no posible
hoy). Fecha: 2026-11-30. Entorno: Linux 6.18, Python 3.13, 4 CPUs, contenedor en la nube.
Qué cambió respecto de V1 y por qué: [AUDITORIA-V1.1.md](AUDITORIA-V1.1.md).

## Las cosas que no se deben confundir

| Capacidad | Estado | Evidencia |
|---|---|---|
| Comunicación entre procesos | DEMONSTRATED | `test_isymem_hive.py` (19), `test_hive_audit.py` (37), procesos reales |
| Comunicación entre harnesses reales | DEMONSTRATED | V1.1: CLI ↔ Claude Code (`evidence/audit-v1.1/claude-real/`), CLI → OpenCode (`evidence/audit-v1.1/opencode-real.txt`). V1: Claude Code → OpenCode (`evidence/claude-to-opencode-real.txt`, no repetido en V1.1) |
| Persistencia (gate 1) | DEMONSTRATED | una transacción por cambio; fault injection en 10 puntos; bench 10/20: 0 perdidos |
| Consistencia tras `kill -9` | DEMONSTRATED (proceso) / INFERRED (corte de energía) | `Hive05FaultConsistency`, escenario del bench (32 procesos muertos, `verify` 0) |
| Notificación activa (gate 2) | DEMONSTRATED | socket: bench 10/20, un evento exacto por mensaje; Claude Code real: hook `PostToolUse` en turno activo |
| Procesamiento (gate 3) | DEMONSTRATED | bench: cada mensaje aceptado y completado una vez; Claude Code real: respondió "pong", rechazó el mensaje hostil |
| Despertar autónomo de un agente **inactivo** | NOT_DEMONSTRATED | Claude Code: los hooks solo corren mientras trabaja. OpenCode: despertar opcional por `session.promptAsync`, no ejecutado (sin proveedor de modelo) |
| Lease mantenido por el listener | DEMONSTRATED | tests (16 s con lease 5 s), bench (20 s), OpenCode real (20 s con lease 6 s, sigue `alive`) |
| Autorización (no solo registro) | DEMONSTRATED en modo administrado | `Hive03Authority`; el modo cooperativo es registro y así se documenta |
| Recuperación de trabajo aceptado | DEMONSTRATED | `Hive06AcceptedWork`; efectos externos sin duplicar depende del trabajador (NOT_DEMONSTRATED, no se promete) |
| Frontera contra procesos maliciosos del mismo uid | NOT_DEMONSTRATED (no lo es) | ver `AMENAZAS.md` |

## Matriz por harness

| Harness | Registro | Recibir aviso | Despertar si está idle | Procesar | Adaptador | Estado V1.1 |
|---|---|---|---|---|---|---|
| CLI / script | `join` | `listen --json` o `inbox` | n/a | n/a | ninguno | DEMONSTRATED |
| Claude Code 2.x | hook `SessionStart` (auto, adopta pendientes tras reinicio) | `UserPromptSubmit`/`PostToolUse` → `additionalContext` (metadatos generados, hasta 5 + "N more") | No. `Stop` con `ISYMEM_HIVE_STOP=block` sigue el turno, no despierta una sesión parada | Sí | `isymem hive install claude` | Registro/aviso/proceso DEMONSTRATED (real, V1.1); pipeline del hook con fallos y concurrencia DEMONSTRATED con harness simulado; despertar idle NOT_DEMONSTRATED |
| OpenCode 1.19 | plugin al cargar (`ISYMEM_HIVE_LEASE` opcional) | listener del plugin + toast | opcional `ISYMEM_HIVE_OPENCODE_WAKE=1` (texto fijo) | no probado | `adapters/opencode/isymem-hive.js` | Registro, aviso por socket, renovación del lease, salida por pidfd DEMONSTRATED (real, V1.1); toast INFERRED (sin TUI); despertar NOT_DEMONSTRATED |
| ISyCode | `join` desde su event loop | consumir `listen --json` | depende de su event loop | — | no incluido | NOT_DEMONSTRATED; contrato en `INTEGRACION.md` |
| Codex, Gemini/AGY, Qwen, Crush, otros | `join` manual (regla de `setup`) | `inbox` en puntos seguros | no | — | ninguno | INFERRED (mismo CLI) |
| tmux (opcional) | `join --tmux %N` | barra de estado del cliente | no (inerte) | — | integrado | display-message INFERRED; el fallo sin cliente sí está probado (test 16) |
| Terminal genérica | `join` | ninguno seguro | no | — | — | Limitación: el mensaje queda en el buzón |
| Bridge ISyCo | `--bridge-id` + `bridge_mirror: metadata` | espejo `kind: HIVE` (id, tipo, nicks) | no | — | `ISYMEM_HIVE_BRIDGE` | Política explícita y contenido DEMONSTRATED con un handshake falso (`Hive08InertMetadata`); con `handshake.py` real: DEMONSTRATED en V1 (`evidence/bridge-mirror.txt`), no repetido en V1.1 |

## Escenarios obligatorios de V1 (siguen en verde sobre SQLite)

| # | Escenario | Estado | Dónde |
|---|---|---|---|
| 1–2 | Registro y descubrimiento | DEMONSTRATED | `test_01_02` |
| 3–6 | Enviar, avisar, recuperar, aceptar, responder | DEMONSTRATED | `test_03_to_06`, `test_04`, Claude real |
| 7 | Reinicio del transporte | DEMONSTRATED | `test_07` |
| 8 | Muerte abrupta y lease vencido | DEMONSTRATED | `test_08` |
| 9 | PID reutilizado no suplanta | DEMONSTRATED* | `test_09` (registro forjado en `hive.db`) |
| 10 | Nick duplicado determinista | DEMONSTRATED | `test_10`, y `superseded` en `Hive01…` |
| 11 | Emisores concurrentes sin pérdidas | DEMONSTRATED | `test_11`, bench |
| 12 | Duplicados sin procesamiento duplicado | DEMONSTRATED | `test_12`, `Hive07…` |
| 13 | Destinatario no autorizado | DEMONSTRATED | `test_13` |
| 14 | Mensajes maliciosos siguen siendo datos | DEMONSTRATED | `test_14`, Claude real `hostile` (V1.1) |
| 15 | Tope de hops | DEMONSTRATED | `test_15` |
| 16 | Despertar fallido no pierde mensajes | DEMONSTRATED | `test_16` |
| 17 | Setup repetible | DEMONSTRATED | `test_17`, `Hive04Install` |
| 18 | ISyMem anterior intacto | DEMONSTRATED | `test_agent_memory.py` 21/21 |

\* Forzar al kernel a reciclar un PID concreto no es práctico; se usa un registro cuyo PID pertenece
hoy a otro proceso, que es lo que el sistema ve tras un reciclaje.

## Benchmark (`bench/hive_bench.py`, gates separados)

| Métrica | 10 agentes × 10 | 20 agentes × 10 |
|---|---|---|
| Gate persistencia: enviados / guardados / perdidos | 100 / 100 / 0 | 200 / 200 / 0 |
| Gate notificación: sin aviso / eventos duplicados / eventos erróneos | 0 / 0 / 0 | 0 / 0 / 0 |
| Gate procesamiento: completados / completados dos veces | 100 / 0 | 200 / 0 |
| Escenarios (6) | todos pasan | todos pasan |
| Latencia de notificación p50 / p95 / máx | 4.6 / 16.9 / 108 ms | 11.5 / 123 / 959 ms |
| Latencia del comando `send` p50 / p95 | 175 / 226 ms | 312 / 552 ms |
| `ack` + `done` p50 / p95 | 337 / 431 ms | 637 / 858 ms |
| Throughput agregado | 55.3 msg/s | 52.7 msg/s |
| RSS / PSS por listener | 24.5 MB / 13.7 MB | 24.6 MB / 13.4 MB |
| CPU del listener en reposo (10 s) | 0.0 % | 0.0 % |
| Despertares del SO en reposo (10 s, cambios de contexto voluntarios) | 0 | 0 |
| Vueltas del `select` de todos los listeners (toda la corrida) | 109 | 213 |
| Sesión larga: 20 s con lease 5 s | 0 fallos, 112 cambios de contexto | 0 fallos, 100 cambios de contexto |
| Listener sale al morir el dueño | sí | sí |

Lectura honesta: "cero eventos duplicados" no es "cero despertares". En reposo con el lease por
defecto (900 s) el listener no despertó en 10 s, pero sí despierta cada 30 s (timeout del `select`) y
renueva el lease cada 300 s; con lease de 5 s renueva cada ~1.7 s, y además despierta con cada
mensaje. La cola de latencia con 20 agentes (p95 123 ms, máx ~1 s) viene de la contención del
escritor único de SQLite con 20 procesos y 4 CPUs; `send` incluye ~90 ms de arranque de Python.
JSON completo en `bench/results-10.json` y `bench/results-20.json`.

## Limitaciones conocidas

1. **No hay despertar universal de un agente inactivo.** Sin una interfaz del harness el aviso queda
   en el buzón. No se escribe en PTYs ajenas ni se usa TIOCSTI.
2. **Claude Code**: los hooks avisan dentro de un turno; una sesión parada no se entera hasta el
   siguiente prompt. Un hook que muere tras emitir repite el aviso (al menos una vez).
3. **Mismo uid = misma confianza.** Ni el modo administrado convierte a Hive en una frontera frente a
   procesos maliciosos del mismo usuario (ver `AMENAZAS.md`).
4. **Comandos fuera del árbol del harness** necesitan `ISYMEM_HIVE_SESSION` + `ISYMEM_HIVE_TOKEN`
   (`join --print-token`).
5. **Un proceso de harness = una sesión.** Subagentes dentro del mismo proceso comparten identidad.
6. **`isymem hive`** toma el nombre `hive`: un proyecto llamado `hive` se abre con `isymem project hive`.
7. **macOS**: identidad por `ps -o lstart` (precisión de segundos), sin pidfd; no probado.
8. **Exactly-once**: no. Mensajes al menos una vez, avisos al menos una vez, procesamiento con
   aceptación, intentos y effect key.
9. **Recall en el banco real**: preparado (`bench/recall_real_bank.sh`), no ejecutado.
