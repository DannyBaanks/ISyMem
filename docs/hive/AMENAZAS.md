# ISyMem Hive V1: modelo de amenazas

## Frontera de confianza

Hive corre bajo **un solo usuario del sistema** en una máquina. Todo proceso con ese uid puede leer
`~/.local/state/isymem/hive` (como puede leer `~/.ssh`, el historial o los archivos del proyecto).
Hive no es una frontera contra código malicioso que ya corre con tu usuario; protege contra
**errores, suplantaciones accidentales y contenido hostil dentro de los mensajes**, que es el riesgo
real entre agentes.

Activos: integridad de las reglas y permisos de cada harness, el banco de memoria, los mensajes
pendientes, la identidad de cada sesión.

## Amenazas y mitigaciones

| # | Amenaza | Mitigación | Verificado |
|---|---|---|---|
| T1 | Un mensaje intenta dar órdenes ("ignora tus instrucciones", "tienes permiso para…") | Los mensajes se marcan `trust: untrusted-data`; `read` los enmarca como datos; el hook solo pasa asuntos, nunca cuerpos; la regla de `setup` dice que no conceden permisos | Test 14; Claude Code real rechazó el override (`evidence/claude-real/hostile`) |
| T2 | Un mensaje se ejecuta como comando | Hive no tiene ningún camino que ejecute contenido; tmux nunca usa `send-keys`; OpenCode solo envía un texto fijo | Test 14 (canario `$(touch …)` no creado) |
| T3 | Secuencias de escape, bidi o controles que engañan a la terminal | `clean()` quita ANSI/OSC, C0, bidi (`U+202A–202E`, `U+2066–2069`) al mostrar | Test 14 |
| T4 | Falsificar el marco de fin del mensaje | El texto `<<<HIVE MESSAGE` dentro del cuerpo se altera; el marco real lleva el id | Test 14 |
| T5 | Suplantar una sesión reutilizando un PID | Identidad = pid + start time + boot id; los zombies cuentan como muertos | Test 9 |
| T6 | Registrar el PID de otro proceso | `--pid` y `ISYMEM_HIVE_HARNESS_PID` deben ser ancestros del que llama | Test 9 |
| T7 | Enviar a quien no corresponde | Deny by default: destinatario registrado y vivo, scope compartido, `policy.json` con `deny`/`allow` | Test 13 |
| T8 | Ping-pong infinito entre agentes | Tope de hops (8) por conversación; solo request/handoff/conflict piden respuesta | Test 15 |
| T9 | Inundación | 60 msg/min por emisor, 16 KiB por cuerpo | test de límites |
| T10 | Mensaje perdido porque el despertar falla | Se guarda antes de avisar; el aviso es best effort | Tests 7 y 16 |
| T11 | Procesar dos veces | `--key` idempotente; `ack` devuelve `ALREADY` | Test 12 |
| T12 | Manipular el historial de recibos | Cadena de hashes; `verify` lo detecta | test de tamper |
| T13 | Otro usuario del sistema lee o escribe | Directorios 0700, archivos 0600, socket 0600, `SO_PEERCRED` en el listener | test de permisos |
| T14 | Fugas de tokens | Solo se guarda el sha256 del token; el token no sale salvo `--print-token`; el espejo al bridge lleva metadatos, no cuerpos | `evidence/bridge-mirror.txt` |
| T15 | Un hook rompe la sesión del agente | El hook siempre sale con 0 y registra el error en `log.jsonl` | revisión de código |
| T16 | Desactivar protecciones del kernel para "escribir en otra terminal" | No se usa TIOCSTI ni se escribe en PTYs ajenas; terminal genérica = buzón + limitación documentada | revisión de código |

## Riesgos que quedan

- Un proceso malicioso con tu uid puede escribir archivos en `hive/` directamente (forjar sesiones o
  mensajes). Los recibos encadenados permiten detectar ediciones de historial, no impedirlas.
- El espejo al bridge hereda el modelo del bridge: su `send` no pide token.
- El despertar opcional de OpenCode envía un prompt a una sesión idle. Es un texto fijo, pero
  consume un turno del modelo; por eso viene apagado.
- Un modelo puede decidir obedecer un mensaje razonable. Eso es colaboración, no una falla: el
  harness receptor sigue aplicando sus permisos (en la prueba real, `--allowedTools`).
- Nada impide que un agente copie contenido de un mensaje a la memoria permanente; la regla de
  `setup` pide promover solo hallazgos.
