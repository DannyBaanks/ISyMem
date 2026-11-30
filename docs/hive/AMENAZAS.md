# ISyMem Hive: modelo de amenazas (V1.1)

## Frontera de confianza

Hive corre bajo **un solo usuario del sistema** en una máquina. Todo proceso con ese uid puede leer y
escribir `~/.local/state/isymem/hive/hive.db` (como puede leer `~/.ssh`, el historial o los archivos
del proyecto). **Hive no es una frontera de seguridad frente a procesos maliciosos con el mismo uid.**
Protege contra errores, fallos a mitad de operación, suplantaciones accidentales y contenido hostil
dentro de los mensajes, que es el riesgo real entre agentes que cooperan.

Activos: integridad de las reglas y permisos de cada harness, el banco de memoria, los mensajes
pendientes y su historial, la identidad de cada sesión, los archivos de configuración del usuario.

## Dos modos de autoridad (HIVE-03)

| | Cooperativo (por defecto) | Administrado |
|---|---|---|
| Qué es | Registro: el agente declara nick y scopes | Concesión: los scopes vienen de una política externa |
| Se activa | sin archivo de política | `~/.config/isymem/hive-policy.json`, `$ISYMEM_HIVE_POLICY` o `ISYMEM_HIVE_MODE=managed` |
| Ampliar scopes | el mismo proceso no puede; `leave` + `join` sí (por eso no es autorización) | imposible sin cambiar la política |
| Si algo falla | — | falla cerrado: sin política válida nadie se registra ni envía |
| Revalidación | — | `send` (ambos extremos), `heartbeat`, `--resume`, `reclaim` |
| Quién revoca | la propia sesión, el operador fuera de toda sesión | además, los `admins` de la política |

Requisitos de la política: archivo regular, dueño root o este uid, sin escritura de grupo u otros;
opcional `ISYMEM_HIVE_POLICY_SHA256` (fija el contenido) y `ISYMEM_HIVE_POLICY_ROOT_ONLY=1` (exige
root). Una política del propio uid es una comodidad del operador, no una barrera: cualquier proceso
del uid puede editarla. Con dueño root, la política deja de ser editable por los agentes, pero
`hive.db` sigue siéndolo.

## Amenazas y mitigaciones

| # | Amenaza | Mitigación | Verificado |
|---|---|---|---|
| T1 | Un mensaje intenta dar órdenes | `trust: untrusted-data`; `read` enmarca el cuerpo; el hook solo pasa metadatos generados; la regla de `setup` dice que no conceden permisos | Test 14; Claude Code real rechazó el override (V1, `evidence/claude-real/hostile`) |
| T2 | Un mensaje se ejecuta como comando | ningún camino ejecuta contenido; tmux sin `send-keys`; OpenCode envía texto fijo | Test 14 |
| T3 | Escapes, bidi o controles en la terminal | `clean()` quita ANSI/OSC, C0, bidi | Test 14 |
| T4 | Falsificar el marco del mensaje | `<<<HIVE MESSAGE` dentro del cuerpo se altera | Test 14 |
| T5 | Suplantar una sesión reutilizando un PID | identidad = pid + start time + boot id; zombies = muertos | Test 9 |
| T6 | Registrar el PID de otro proceso | `--pid`/`ISYMEM_HIVE_HARNESS_PID` deben ser ancestros | Test 9 |
| T7 | Enviar a quien no corresponde | destinatario vivo, scope compartido, `deny`/`allow`; en modo administrado, concesiones revalidadas | Test 13, `Hive03Authority` |
| T8 | Ping-pong infinito | tope de 8 hops por conversación | Test 15 |
| T9 | Inundación | 60 msg/min por nick y uid, contado dentro de la transacción; 16 KiB por cuerpo | `Hive07RateAndIdempotency` |
| T10 | Mensaje perdido porque el despertar falla | se guarda y se confirma antes de avisar | Tests 7, 16 |
| T11 | Procesar dos veces | clave idempotente con huella (`KEY CONFLICT` si cambia el contenido); `ack` = aceptación con intento; `reclaim`/`reassign` rechazados con aceptante vivo; effect key para efectos externos | `Hive06AcceptedWork`, `Hive07…` |
| T12 | Estado o historial inconsistentes tras un fallo | una transacción SQLite (WAL, `synchronous=FULL`) por cambio + recibo | `Hive05FaultConsistency`, bench |
| T13 | Corrupción accidental o edición ingenua | `verify`: `integrity_check`, cadena de recibos, hash de contenido, estado = último recibo | `test_verify_detects_tamper` |
| T14 | Otro usuario del sistema lee o escribe | directorios 0700, `hive.db`/WAL 0600, socket 0600, `SO_PEERCRED` | test de permisos |
| T15 | Fuga de tokens | solo se guarda el sha256; el token sale solo con `--print-token`; ninguna salida JSON ni el log lo contiene | `Hive08InertMetadata` |
| T16 | Fuga de contenido por metadatos | asunto generado por defecto; asunto del agente marcado y fuera del hook; espejo al bridge solo con `bridge_mirror: metadata` y sin texto | `Hive08InertMetadata` |
| T17 | Una sesión vencida, revocada o muerta recupera autoridad | `heartbeat` rechaza sesiones terminadas o sin proceso; una sesión vencida cuyo nick tomó otra pasa a `superseded`; el listener sale al revocarse | `Hive01LeaseAuthority` |
| T18 | Avisos perdidos o marcados sin emitir | descubrir → reclamar → emitir → confirmar; reclamo con vencimiento | `Hive02HookPipeline` |
| T19 | La instalación destruye configuración del usuario | JSON inválido intacto; solo entradas propias; lock + relectura antes del reemplazo; backups 0600 | `Hive04Install` |
| T20 | Un hook rompe la sesión del agente | el hook siempre sale con 0 y registra el error en `log.jsonl` | revisión de código |
| T21 | Desactivar protecciones del kernel | no se usa TIOCSTI ni se escribe en PTYs ajenas | revisión de código |

## Corrupción accidental frente a manipulación deliberada

`verify` distingue lo que puede distinguir:
- **accidental** (disco, proceso muerto, herramienta que edita mal): `integrity_check` de SQLite, hash
  de contenido que no coincide, estado sin recibo, cadena rota. Se detecta.
- **deliberada por el mismo uid**: un proceso puede reescribir filas y recalcular todos los hashes, o
  borrar `hive.db`. La cadena no lo impide ni, si se recalcula completa, lo detecta. Para eso haría
  falta un ancla externa (por ejemplo, publicar periódicamente el último hash fuera del alcance del
  uid), que no está implementada.

## Riesgos que quedan

- Procesos maliciosos del mismo uid (arriba).
- El espejo al bridge, cuando se activa, hereda el modelo del bridge: su `send` no pide token.
- El despertar opcional de OpenCode envía un prompt a una sesión idle (texto fijo, apagado por defecto).
- Un modelo puede decidir obedecer un mensaje razonable. Es colaboración: el harness receptor sigue
  aplicando sus permisos.
- Efectos externos de un pedido reintentado: Hive da la effect key; evitar el duplicado depende del
  trabajador (no se promete exactly-once).
- Un hook que muere justo después de emitir provoca un aviso repetido (al menos una vez, no exactamente una).

## Integración futura: Workspace Authority e IsySentinel (evaluación, sin cambios en sus repos)

- **Workspace Authority** sería la fuente natural de `grants` del modo administrado: ya decide qué
  agente trabaja en qué workspace. Camino propuesto: que genere `hive-policy.json` (dueño root o un
  usuario de servicio, con su sha256 fijado en el entorno de los harnesses) a partir de sus leases, de
  modo que un scope de Hive solo exista mientras exista la autorización de workspace. Hive ya revalida
  en cada envío y heartbeat, así que retirar la concesión corta la sesión en el siguiente uso.
- **IsySentinel** debe seguir siendo inmune a mensajes: Hive no tiene ningún camino para cambiar sus
  reglas, y no debe tenerlo. Integración útil y de solo lectura: que IsySentinel registre o bloquee
  comandos `isymem hive` según sus reglas (por ejemplo, prohibir `revoke` de otras sesiones o `install`
  fuera de un repo), igual que con cualquier otro comando.
- Ninguna de las dos se tocó. Hacerlo requiere acordar el formato de la política y quién la firma.
