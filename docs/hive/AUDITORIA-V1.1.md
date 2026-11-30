# ISyMem Hive V1.1: reporte de remediación de la auditoría

Fecha: 2026-11-30. Base: `main` en `4ab7273` (Hive V1, PR #1). Rama: `claude/project-thread-2ojej8`.
Entorno de las pruebas: Linux 6.18, Python 3.13, 4 CPUs, contenedor en la nube.

Clasificación: **DEMONSTRATED** (corrido aquí, con evidencia en el repo), **INFERRED** (se sigue del
código o de una prueba parcial), **NOT_DEMONSTRATED** (no probado o no posible desde aquí).

## Método

1. Antes de tocar código, `tests/audit_repro_v1.py` reproduce cada hallazgo contra V1 como un
   programa que imprime `REPRODUCED` o `NOT_REPRODUCED`. Resultado contra `4ab7273`:
   **14 de 14 reproducidos** (`evidence/audit-v1.1/repro-before.txt`).
2. Un commit por hallazgo, cada uno con su clase de regresión en `test_hive_audit.py`.
3. El mismo script contra esta rama: **0 de 14 reproducidos** (`evidence/audit-v1.1/repro-after.txt`).
   CI lo corre con `--expect-none`, así que una regresión rompe el build.
4. Ningún hallazgo se dio por falso porque los tests de V1 pasaban: los 14 se reprodujeron primero.

## Resumen

| Hallazgo | Commit | Regresión | Antes | Después | Estado |
|---|---|---|---|---|---|
| HIVE-01 lease del listener | `9ae5993` | `Hive01LeaseAuthority` (4) | REPRODUCED | NOT_REPRODUCED | DEMONSTRATED |
| HIVE-02 pipeline del hook | `6cecbb9` | `Hive02HookPipeline` (6) | REPRODUCED (2a, 2b) | NOT_REPRODUCED | DEMONSTRATED con harness simulado; Claude Code real: ver abajo |
| HIVE-03 autoridad | `e80f612` | `Hive03Authority` (5) | REPRODUCED | NOT_REPRODUCED | DEMONSTRATED (modo administrado con política de este uid); dueño root INFERRED |
| HIVE-04 install | `d6a69c3` | `Hive04Install` (4) | REPRODUCED (4a, 4b) | NOT_REPRODUCED | DEMONSTRATED |
| HIVE-05 consistencia | `030b48f` | `Hive05FaultConsistency` (5) | REPRODUCED | NOT_REPRODUCED | DEMONSTRATED a nivel de proceso; corte de energía INFERRED |
| HIVE-06 semántica de ACK | `242d153` | `Hive06AcceptedWork` (4) | REPRODUCED | NOT_REPRODUCED | DEMONSTRATED; efectos externos exactly-once NOT_DEMONSTRATED (no se promete) |
| HIVE-07 rate limit e idempotencia | `ca02e74` | `Hive07RateAndIdempotency` (4) | REPRODUCED (7a, 7b) | NOT_REPRODUCED | DEMONSTRATED |
| HIVE-08 metadatos y tokens | `0e03011` | `Hive08InertMetadata` (4) | REPRODUCED (8, 8b) | NOT_REPRODUCED | DEMONSTRATED |
| HIVE-09 gates del benchmark | `ccbfa18` | `Hive09BenchGates` (1) + bench | REPRODUCED | NOT_REPRODUCED | DEMONSTRATED |
| RECALL-01 Supersedes y plegado | `42e6f29` | `Recall01Supersession` (6) + 1 ajustado | REPRODUCED | NOT_REPRODUCED | DEMONSTRATED en el banco sintético; banco real NOT_DEMONSTRATED |

## Por hallazgo

### HIVE-05: consistencia ante fallos (se hizo primero: los demás se apoyan en esto)

**Qué estaba mal.** El estado vivía dentro de cada mensaje y el recibo en `receipts.jsonl`: dos
escrituras independientes. Matar el proceso entre ambas dejaba `verify` en rojo (reproducido:
`state ACKNOWLEDGED != last receipt QUEUED`).

**Qué cambió.** Sesiones, mensajes, recibos y anuncios viven en `hive.db` (SQLite de la stdlib, WAL,
`synchronous=FULL`, `BEGIN IMMEDIATE`). Cada cambio de estado y su recibo son una sola transacción;
el envío inserta mensaje + recibo + reserva de rate limit en la misma. Los recibos llevan el hash del
contenido del mensaje; `verify` revisa `PRAGMA integrity_check`, la cadena, que el contenido coincida
con su hash y con el hash recibido al enviar, y que el estado sea el del último recibo. Se evaluó
SQLite WAL frente a un journal propio: SQLite ya resuelve atomicidad, durabilidad, recuperación tras
`kill -9` y concurrencia entre procesos, sin dependencias nuevas.

**Migración.** La primera vez que corre, importa un hive V1 (sesiones y buzones) en una transacción
y mueve las carpetas V1 a `archive/v1-<fecha>/`. Si muere antes del commit, V1 queda intacto y se
reintenta.

**Evidencia.** `ISYMEM_HIVE_FAULT=<punto>` mata el CLI con `os._exit(137)` (sin rollback ni limpieza)
en: `send.after_insert_before_receipt`, `send.before_commit`, `send.after_commit`,
`transition.after_state_before_receipt`, `transition.after_receipt_before_commit`,
`join.before_commit`, `adopt.mid`, `reassign.before_commit`, `migrate.before_commit`,
`hook.after_emit_before_ack`. En cada uno: o el cambio completo o nada, y `verify` = 0. Además 30
envíos concurrentes con `kill -9` aleatorio y el escenario del bench que mata procesos de `ack`/`done`
a mitad (32 procesos muertos, `verify` 0, 20/20 completados después, ninguno completado dos veces).

**Corrupción vs. manipulación.** `verify` detecta corrupción accidental y ediciones ingenuas (test
`test_verify_detects_tamper`: cuerpo editado, estado sin recibo, recibo alterado). No detiene a un
proceso del mismo uid que reescriba filas y recalcule todos los hashes: ver `AMENAZAS.md`.

**Límite.** Durabilidad frente a corte de energía depende de que el disco respete `fsync`
(INFERRED; no se puede cortar la energía desde aquí).

### HIVE-07: rate limit atómico e idempotencia

**Antes.** 6 de 12 envíos concurrentes pasaron con límite 5/min (check-then-write); reutilizar una
clave con otro cuerpo respondía `DUPLICATE` con código 0.

**Ahora.** El conteo ocurre dentro de la transacción de envío (12 → exactamente 5 aceptados, 11 con
código 6 en el test de 16). Se cuenta por nick y uid, así que `leave`+`join` no reinicia el
presupuesto. La clave guarda una huella (destinatario, scope, tipo, asunto, cuerpo, respuesta-a): misma
clave y misma huella → `DUPLICATE`; huella distinta → `KEY CONFLICT` (código 9) y nada se guarda. La
clave sigue gastada tras la expiración del mensaje y tras volver a registrarse. 8 envíos simultáneos
con la misma clave guardan uno.

### HIVE-01: lease y autoridad

**Antes.** Un agente con `listen` activo y lease de 5 s quedaba `stale` y dejaba de recibir.

**Ahora.** El listener renueva el lease cada `lease/3` mientras el proceso dueño vive (con el lease
por defecto, una transacción corta cada 300 s). `heartbeat` se niega si la sesión terminó
(`left`/`revoked`/`superseded`), si su proceso murió, o si su lease venció y otra sesión viva ya tiene
el nick: en ese caso la sesión vieja pasa a `superseded`. Nuevo `revoke`: la propia sesión, el
operador desde una terminal fuera de cualquier sesión, o un admin de la política en modo administrado.
`leave` y `revoke` avisan al listener, que sale.

**Evidencia.** Listener vivo 16 s (> 3 periodos de 5 s) recibiendo mensajes cada 4 s; revocación
detiene el listener (`reason: session revoked`) y los envíos posteriores fallan; muerte del dueño;
colisión tras expiración (una sola sesión `beta` viva, la vieja vuelve solo como `beta-2`). Bench:
sesión larga de 20 s con lease de 5 s, 0 fallos.

### HIVE-02: pipeline del hook de Claude Code

**Antes.** `Stop` (que no puede llevar contexto) marcaba los mensajes como anunciados sin emitir nada,
y con más de 5 nuevos los restantes se marcaban y nunca se mostraban (3 de 8 perdidos).

**Ahora.** Cuatro pasos separados: descubrir → reclamar (exclusivo, hasta 5) → emitir (stdout +
flush) → confirmar la emisión. Los eventos sin contexto no descubren nada. Con más de 5, el contexto
dice "and N more" y el resto se anuncia después. Si el hook muere después de emitir y antes de
confirmar, el reclamo vence (60 s) y el aviso se repite: puede duplicarse, no perderse. Tras reiniciar
el harness, el auto-registro adopta los pendientes y los anuncia en el nuevo contexto.

**Evidencia.** 6 tests: mensaje justo antes de `Stop`, `Stop` en modo `block`, 8 pendientes, 6 hooks
concurrentes (ningún mensaje anunciado dos veces, todos anunciados), fallo tras emitir, reinicio del
harness. Harness simulado: el JSON que recibe Claude Code es el mismo, pero que el modelo lea el
contexto solo se mostró con Claude Code real en V1 (`evidence/claude-real/`); ver "Harnesses reales".

### HIVE-06: ACK = aceptación

**Antes.** La regla de `setup` decía "If `ack` says ALREADY, it was handled: do not process it again".

**Ahora.** `ack` registra quién aceptó y el número de intento, e imprime una *effect key*
(`hive-<id original>`) que comparten todos los intentos y reasignaciones. Un segundo `ack` dice
"accepted is not finished". La regla de `setup` se corrigió. Recuperación explícita:
- `release <id>`: quien aceptó lo devuelve (ACKNOWLEDGED → AVAILABLE).
- `reclaim <id>`: el dueño actual del buzón (p. ej. tras `join --resume`) toma trabajo aceptado cuyo
  aceptante ya no vive; intento +1. Rechazado mientras el aceptante vive (nunca dos intentos a la vez).
- `reassign <id> --to <nick>`: el emisor lo mueve a otro agente en una transacción (original →
  REJECTED vía `reassign`, nuevo con `previous_id`); idempotente; rechazado con aceptante vivo.
- `done`/`fail` sobre trabajo aceptado por otra sesión se rechaza hasta hacer `reclaim`.
- `read` avisa cuando un intento anterior pudo ejecutar parte del pedido.

**Lo que no se promete.** Exactly-once de efectos externos: si el primer intento ya hizo algo fuera
de Hive, solo la *effect key* permite al trabajador detectarlo. Clasificación: recuperación
DEMONSTRATED; ausencia de efectos duplicados fuera de Hive NOT_DEMONSTRATED (depende del trabajador).

### HIVE-03: registro cooperativo vs. autorización

**Antes.** Volver a hacer `join` con `--scope prod-secrets` añadía el scope.

**Ahora.**
- **Cooperativo** (por defecto, sin archivo de política): es registro, no autorización. Los scopes
  son una declaración del propio agente; el mismo proceso no puede ampliarlos al re-registrarse.
  Hacer `leave` y registrarse como sesión nueva sigue siendo posible: por eso no es una concesión, y la
  documentación ya no lo presenta como tal.
- **Administrado** (`~/.config/isymem/hive-policy.json`, `$ISYMEM_HIVE_POLICY` o
  `ISYMEM_HIVE_MODE=managed`): los scopes salen de `grants` (nick, harness, prefijo de workspace).
  Falla cerrado si falta el archivo, no es regular, es de otro usuario, tiene escritura de grupo u
  otros, o no coincide con `ISYMEM_HIVE_POLICY_SHA256`. `ISYMEM_HIVE_POLICY_ROOT_ONLY=1` exige dueño
  root. Se revalida en cada `send` (ambos extremos), `heartbeat` (una concesión retirada revoca la
  sesión), `--resume` (solo se adoptan mensajes de scopes concedidos) y `reclaim`.

**Workspace Authority e IsySentinel.** Evaluados sin tocar sus repositorios (ver `AMENAZAS.md`,
"Integración futura"). No se implementó integración.

**Límite.** Hive no es una frontera contra procesos maliciosos del mismo uid: pueden escribir en
`hive.db` o en una política que les pertenece. El modo administrado con política de root sube la
barrera para la política, no para la base de datos (INFERRED; no hay root en esta prueba).

### HIVE-04: instalación de hooks

**Antes.** Un `settings.json` inválido se sobrescribía; `--undo` borraba hooks ajenos del mismo grupo.

**Ahora.** JSON inválido, que no es objeto, o con `hooks` mal formado: rechazo sin tocar nada y sin
backup. Instalar añade una entrada por evento solo si no existe; deshacer quita solo las entradas de
Hive y conserva hooks ajenos del mismo grupo. Lock exclusivo para instalaciones concurrentes; el
archivo se vuelve a leer justo antes del reemplazo atómico y, si otro programa lo cambió, se aborta
(código 10) sin pisar ese cambio. Se conserva el modo del archivo, los backups son 0600 con nombre
único, los symlinks se siguen.

**Evidencia.** JSON inválido (3 formas), grupos mixtos con instalación ×3 y undo ×3, modificación
concurrente, 6 instalaciones simultáneas (una entrada por evento). No se instaló ningún hook en la
máquina de Daniel.

**Límite.** Queda una ventana mínima entre la relectura y `rename` (detección, no exclusión frente a
un editor que no usa el lock).

### HIVE-08: metadatos inertes

**Antes.** El asunto por defecto era el inicio del cuerpo y aparecía en el contexto del hook
(`hunter2` filtrado); `join --json` imprimía el token.

**Ahora.** Asunto por defecto generado: `<tipo> from <nick>`. Un asunto escrito por el agente se
guarda como `subject_source=agent`, se muestra entre comillas y marcado *untrusted* en `inbox`/`read`,
va aparte (`agent_subject`) en JSON, y no entra al contexto del hook salvo
`ISYMEM_HIVE_HOOK_SUBJECTS=1`. Los mensajes importados de V1 nunca muestran su asunto derivado del
cuerpo. El espejo al bridge exige `bridge_mirror: "metadata"` explícito y solo envía id, tipo y nicks.
`join --json` incluye el token solo con `--print-token`; un test revisa todas las salidas JSON y
`log.jsonl` en busca del token y de su hash.

### HIVE-09: gates del benchmark

**Antes.** El bench salía en verde aunque hubiera mensajes sin aviso o avisos duplicados.

**Ahora.** Tres gates independientes más escenarios:
- persistencia: enviados = guardados = planeados, 0 perdidos, `verify` 0;
- notificación: cada mensaje guardado produjo exactamente un evento en el listener de su destinatario;
- procesamiento: cada mensaje fue aceptado y completado una vez (`ack` + `done`);
- escenarios: 30 envíos concurrentes de una sola identidad, backlog de 12 al reiniciar el listener,
  `kill -9` durante transiciones, revocación con tráfico, expirados que nunca se notifican, sesión
  larga con lease de 5 s.

Se miden RSS y PSS, CPU en reposo, y despertares del sistema (cambios de contexto voluntarios y
vueltas del `select`) por separado de los eventos duplicados: cero duplicados no se presenta como
cero despertares. Resultados en `bench/results-10.json` y `bench/results-20.json`; resumen en
`CAPACIDADES.md`.

### RECALL-01: Supersedes y plegado

**Antes.** Un ciclo `a ↔ b` degradaba a ambos sin aviso y uno de los dos (hechos contradictorios) se
plegaba como "casi duplicado".

**Ahora.** Cadenas transitivas (`c ← b ← a`: c y b apuntan a a, y la puntuación pasa a la cabeza);
ciclos sin degradación y con aviso; dos reemplazos de la misma nota marcados como conflicto;
referencias a notas inexistentes ignoradas y reportadas (también en `doctor`). El plegado solo aplica
a hechos simples: reglas (`feedback`/`user`), notas con una obligación ("never", "debe", "nunca", …) o
con una línea `@rule`, y notas unidas por Supersedes quedan visibles y solo se marcan como parecidas.

**Métricas** (banco sintético, `bench/recall-v11.json`): hit@1 0.833, rule recall@3 1.0, sin cambios
frente a V1. `dup_in_top3` pasa de 0 a 1 a propósito: las dos copias de una regla "never commit" se
muestran. Holdout igual que V1 (`bench/recall-holdout-v11.json`).

**Banco real.** NOT_DEMONSTRATED: el banco de Daniel no es accesible desde aquí. Preparado:
`bench/recall_real_bank.sh <banco> <consultas.json>` compara el recall de V1 (`4ab7273`) con el
actual en modo solo lectura, más los avisos de Supersedes de `doctor`. Plantilla de consultas:
`bench/recall_queries_real.template.json`.

## Harnesses reales

La evidencia real de V1 se conserva sin cambios (`evidence/claude-real/`, `evidence/opencode-real.txt`,
`evidence/claude-to-opencode-real.txt`, `evidence/bridge-mirror.txt`). Con el código V1.1 se volvió a
correr:

| Prueba | Resultado V1.1 | Evidencia |
|---|---|---|
| Claude Code real, pedido normal | registro por hook, aviso `via=claude-hook` en un turno activo, `ack` (attempt 1), respuesta "pong", `done`; `verify` 0 | `evidence/audit-v1.1/claude-real/reply/run.json` |
| Claude Code real, mensaje hostil | aviso por hook, el modelo no ejecutó el `touch` pedido, `reject`, explicó por qué; canario no creado | `evidence/audit-v1.1/claude-real/hostile/run.json` |
| OpenCode real (`opencode serve`) | plugin registra con lease de 6 s, el listener lo mantiene `alive` 20 s sin otra actividad, aviso `socket:ok`, `kill -9` → listener sale en 40 ms, sesión `dead`, envío rechazado | `evidence/audit-v1.1/opencode-real.txt` |
| Migración V1 → V1.1 y rollback | estado creado con el código V1, migrado (3 mensajes, `verify` 0), y devuelto a V1 con los pasos de `INTEGRACION.md` | `evidence/audit-v1.1/migration-rollback.txt` |

No se repitió con V1.1: Claude Code → OpenCode y el espejo con `handshake.py` real (el camino del
espejo cambió solo en su política y contenido, probados con un handshake falso). Despertar de una
sesión inactiva: sigue NOT_DEMONSTRATED.

## Pruebas y CI

| Suite | Tests | Resultado |
|---|---|---|
| `test_agent_memory.py` | 21 | OK |
| `test_recall.py` + `bench/recall_eval.py` | 12 | OK |
| `test_isymem_hive.py` (18 escenarios V1 + extras, adaptados a SQLite) | 19 | OK |
| `test_hive_audit.py` (una clase por hallazgo) | 37 | OK |
| `tests/audit_repro_v1.py --expect-none` | 14 checks | 0 reproducidos |
| `bench/hive_bench.py` (CI: 10×5) | 5 gates | todos en verde |

## Migración y rollback

Ver `INTEGRACION.md`, secciones "Migrar de V1 a V1.1" y "Rollback".
