# ISyMem Hive V1: capacidades, evidencia y limitaciones

Clasificación: **DEMONSTRATED** (corrido y con evidencia en este repo), **INFERRED** (se sigue del
código o de tipos publicados, sin ejecución completa), **NOT_DEMONSTRATED** (no probado o no posible
hoy). Fecha: 2026-11-30. Entorno: Linux 6.18, Python 3.13, 4 CPUs, contenedor en la nube.

## Las seis cosas que no se deben confundir

| Capacidad | Estado | Evidencia |
|---|---|---|
| Comunicación entre procesos | DEMONSTRATED | `test_isymem_hive.py` (19 tests, procesos reales) |
| Comunicación entre harnesses reales | DEMONSTRATED | Claude Code → OpenCode (`evidence/claude-to-opencode-real.txt`); CLI ↔ Claude Code (`evidence/claude-real/`); CLI → OpenCode (`evidence/opencode-real.txt`) |
| Entrega persistente | DEMONSTRATED | tests 7, 8, 11, 16; benchmark 0 pérdidas en 300 mensajes |
| Notificación activa | DEMONSTRATED | socket: tests 3–6 y OpenCode real (`via=socket`); Claude Code: hook `PostToolUse` durante un turno activo (`via=claude-hook`) |
| Despertar autónomo de un agente **inactivo** | NOT_DEMONSTRATED | Claude Code: los hooks solo corren mientras trabaja. OpenCode: el plugin tiene un despertar opcional por `session.promptAsync`, no ejecutado (sin proveedor de modelo en la prueba) |
| Procesamiento del mensaje por el modelo | DEMONSTRATED (Claude Code) | `evidence/claude-real/reply`: leyó, hizo ack, respondió "pong", marcó done. `hostile`: rechazó y explicó |

## Matriz por harness

| Harness | Registro | Recibir aviso | Despertar si está idle | Procesar | Adaptador | Estado |
|---|---|---|---|---|---|---|
| CLI / script | `join` | `listen --json` o `inbox` | n/a (el script decide cuándo mirar) | n/a | ninguno | DEMONSTRATED |
| Claude Code | hook `SessionStart` (auto) | `UserPromptSubmit`/`PostToolUse` → `additionalContext` | No. `Stop` puede bloquear y seguir (`ISYMEM_HIVE_STOP=block`), pero eso no despierta una sesión ya parada | Sí, demostrado | `isymem hive install claude` | Registro/aviso/proceso DEMONSTRATED; despertar idle NOT_DEMONSTRATED |
| OpenCode 1.19 | plugin al cargar | listener del plugin + toast | opcional `ISYMEM_HIVE_OPENCODE_WAKE=1` (texto fijo) | no probado | `adapters/opencode/isymem-hive.js` | Registro, listener, salida por pidfd DEMONSTRATED; toast INFERRED (sin TUI); despertar NOT_DEMONSTRATED |
| ISyCode | `join` desde su event loop | consumir `listen --json` | depende de su event loop | — | no incluido (el código de ISyCode no está en este repo) | NOT_DEMONSTRATED; contrato en `INTEGRACION.md` |
| Codex, Gemini/AGY, Qwen, Crush, otros | `join` manual (la regla de `setup` lo enseña) | `inbox` en puntos seguros | no | — | ninguno | INFERRED (mismo CLI); sin adaptador de push |
| tmux (opcional) | `join --tmux %N` | barra de estado del cliente | no (inerte por diseño) | — | integrado | display-message INFERRED (en CI no hay servidor tmux; el fallo sin cliente sí está probado, test 16) |
| Terminal genérica | `join` | ninguno seguro | no | — | — | Limitación: el mensaje queda en el buzón |
| Bridge ISyCo | `--bridge-id` | espejo `kind: HIVE` en `chat.jsonl` | no | — | `ISYMEM_HIVE_BRIDGE` | DEMONSTRATED con copia de `handshake.py` (`evidence/bridge-mirror.txt`) |

## Escenarios obligatorios

| # | Escenario | Estado | Dónde |
|---|---|---|---|
| 1 | Dos agentes independientes se registran | DEMONSTRATED | `test_01_02` |
| 2 | Descubrimiento por nickname | DEMONSTRATED | `test_01_02` |
| 3 | A envía a B | DEMONSTRATED | `test_03_to_06` |
| 4 | B recibe notificación por un adaptador | DEMONSTRATED | socket (`test_03_to_06`), hook Claude (`test_04`, prueba real) |
| 5 | B recupera y confirma recepción | DEMONSTRATED | `test_03_to_06` |
| 6 | B responde a A | DEMONSTRATED | `test_03_to_06`, Claude real |
| 7 | Sobrevive al reinicio del transporte | DEMONSTRATED | `test_07` (listener kill -9, socket viejo, backlog) |
| 8 | Agente desaparece y su lease expira | DEMONSTRATED | `test_08` (kill -9 → dead; lease 5 s → stale) |
| 9 | PID reutilizado no suplanta | DEMONSTRATED* | `test_09` |
| 10 | Nick duplicado determinista | DEMONSTRATED | `test_10` |
| 11 | Dos emisores concurrentes sin pérdidas | DEMONSTRATED | `test_11` (80 msgs), bench 10/20 |
| 12 | Duplicados sin procesamiento duplicado | DEMONSTRATED | `test_12` |
| 13 | Destinatario no autorizado rechazado | DEMONSTRATED | `test_13` |
| 14 | Mensajes maliciosos siguen siendo datos | DEMONSTRATED | `test_14`, Claude real `hostile` |
| 15 | Límite de hops corta ciclos | DEMONSTRATED | `test_15` |
| 16 | Despertar no disponible no pierde mensajes | DEMONSTRATED | `test_16` |
| 17 | Setup repetible sin duplicar | DEMONSTRATED | `test_17` |
| 18 | ISyMem anterior sigue funcionando | DEMONSTRATED | `test_agent_memory.py` 21/21, `test_18` |

\* El escenario 9 usa un registro cuyo PID pertenece hoy a otro proceso (mismo número, otro tiempo
de inicio), que es exactamente lo que ve el sistema tras un reciclaje. Forzar al kernel a reciclar un
PID concreto no es práctico en un test; la comprobación es la misma.

## Benchmark (`bench/hive_bench.py`)

| Métrica | 10 agentes × 10 msgs | 20 agentes × 10 msgs |
|---|---|---|
| Enviados / guardados / perdidos | 100 / 100 / 0 | 200 / 200 / 0 |
| Avisados por socket | 100 | 200 |
| Despertares innecesarios | 0 | 0 |
| Latencia de notificación p50 / p95 | 19 ms / 35 ms | 40 ms / 74 ms |
| Latencia del comando `send` p50 / p95 | 240 ms / 347 ms | 561 ms / 759 ms |
| Throughput agregado | 36.8 msg/s | 34.7 msg/s |
| RSS por listener | 22 MB | 22 MB |
| CPU del listener en reposo (10 s) | 0.0 % | 0.0 % |
| Listener sale al morir el dueño | sí (pidfd) | sí (pidfd) |
| `verify` | OK | OK |

La latencia de `send` es casi toda arranque de Python (~90 ms por comando en frío) más 10–20 procesos
compitiendo por 4 CPUs; el throughput está limitado por CPU, no por el protocolo. JSON completo en
`bench/results-10.json` y `bench/results-20.json`.

## Limitaciones conocidas

1. **No hay despertar universal de un agente inactivo.** Sin una interfaz del harness (plugin, API,
   event loop) el aviso solo puede quedar en el buzón. No se escribe en PTYs ajenas ni se usa TIOCSTI.
2. **Claude Code**: los hooks avisan dentro de un turno. Una sesión interactiva parada no se entera
   hasta el siguiente prompt del usuario.
3. **Mismo uid = misma confianza** (ver `AMENAZAS.md`).
4. **Comandos lanzados fuera del árbol del harness** (un daemon, otra terminal) no se identifican por
   ancestros; necesitan `ISYMEM_HIVE_SESSION` + `ISYMEM_HIVE_TOKEN`.
5. **Un mismo proceso de harness = una sesión.** Dos agentes dentro del mismo proceso (subagentes)
   comparten identidad.
6. **`isymem hive` toma el nombre `hive`**: un proyecto llamado `hive` ya no se abre con el atajo
   `isymem hive`; usa `isymem project hive`.
7. macOS: la identidad usa `ps -o lstart` (precisión de segundos) y no hay pidfd; no se probó en macOS.
