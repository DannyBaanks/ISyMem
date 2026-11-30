# ISyMem Hive V1: arquitectura

Protocolo `isymem.hive/1`. Código: `isymem_hive.py` (solo stdlib de Python 3, Linux/macOS).
Se entra por `isymem hive …`; `agent_memory.py` solo enruta el subcomando.

## Qué resuelve

Agentes que corren en consolas, TUIs y harnesses distintos (Claude Code, OpenCode, Codex, ISyCode,
scripts) necesitan saber quién está vivo, mandarse mensajes y coordinar trabajo sin compartir
proveedor, interfaz ni contexto. Hive es infraestructura de cooperación, no de control: un mensaje
pide, y quien decide es el harness que lo recibe con sus propias reglas.

## Cuatro piezas independientes

| Pieza | Dónde | Responsabilidad | Si falla |
|---|---|---|---|
| Identidad | `sessions/<sid>.json` | quién es cada sesión, su proceso, su lease, sus scopes | `who` la muestra `dead`/`stale`; no recibe envíos nuevos |
| Transporte | `mailboxes/<sid>/msgs/<id>.json` | guardar el mensaje de forma atómica y única | el envío devuelve error; no hay mensaje a medias |
| Persistencia | estado dentro del mensaje + `receipts.jsonl` | ciclo de vida y prueba de cada transición | `verify` lo detecta; `gc` recupera envíos interrumpidos |
| Despertar | socket Unix, hooks, tmux, bridge | avisar de que hay algo pendiente | el mensaje se queda en el buzón; nunca se pierde |

El buzón es la fuente de verdad. El despertar solo avisa y nunca lleva el cuerpo del mensaje.

## Disposición en disco

`$ISYMEM_HIVE_DIR` (por defecto `~/.local/state/isymem/hive`), directorios `0700`, archivos `0600`:

```
hive/
  VERSION                     isymem.hive/1
  config.json                 opcional: {"policy": {...}, "bridge_handshake": "/ruta/handshake.py"}
  sessions/<sid>.json         registro de cada sesión (sid = 128 bits aleatorios)
  mailboxes/<sid>/
    msgs/<id>.json            un archivo por mensaje, con su estado
    tmp/                      temporales de escritura (gc borra los de más de 1 h)
    receipts.jsonl            recibos encadenados por hash
    announced.json            ids ya anunciados por el hook (evita repetir avisos)
  sent/<sid>.jsonl            lo que envió cada sesión (rate limit, track)
  sock/<sid16>.sock           socket del listener de esa sesión (0600)
  log.jsonl                   feed de metadatos (nunca cuerpos)
  archive/{msgs,sessions}/    estado terminal antiguo, movido (no borrado) por gc
```

## Identidad

- `join` registra el **proceso del harness**, no el del comando: busca el ancestro más cercano cuyo
  nombre sea un harness conocido (`claude`, `opencode`, `codex`, …) o usa `--pid`/`ISYMEM_HIVE_HARNESS_PID`,
  que **deben ser ancestros** del proceso que llama. Nadie puede registrar un proceso del que no desciende.
- Identidad del proceso = `pid` + tiempo de inicio del kernel (campo 22 de `/proc/<pid>/stat`) +
  `boot_id`. Un PID reciclado tiene otro tiempo de inicio y no resuelve a la sesión vieja. Un zombie
  (`Z`) cuenta como muerto. En macOS se usa `ps -o lstart`.
- Cada comando posterior sabe quién es caminando sus ancestros hasta un proceso registrado. Para
  harnesses cuyos comandos no son hijos del agente existe `ISYMEM_HIVE_SESSION` + `ISYMEM_HIVE_TOKEN`
  (`join --print-token`); solo se guarda el sha256 del token.
- `join` es idempotente para el mismo proceso de harness (misma sesión). `--resume` adopta los
  mensajes pendientes de sesiones anteriores ya no vivas con el mismo nick, proyecto y uid.
- Liveness: `alive` (proceso vivo y lease vigente), `stale` (proceso vivo, lease vencido), `dead`
  (proceso ausente), `left` (salió con `leave`). El lease se renueva con `heartbeat` (los hooks lo hacen).
- Colisión de nicks, regla determinista: si el nick lo tiene otra sesión **viva**, se asigna el
  menor sufijo libre (`gamma-2`, `gamma-3`, …). Un nick que solo tienen sesiones muertas se reutiliza.
- `pidfd`: si el kernel lo ofrece, el listener espera sobre el pidfd del dueño y sale en cuanto el
  proceso muere (41 ms medidos con OpenCode real). Sin pidfd, revisa el tiempo de inicio cada 5 s.
  No es una dependencia.

## Mensaje

```json
{
  "protocol": "isymem.hive/1",
  "id": "18eccf05516f6bb4ced70392",
  "idempotency_key": null,
  "from": {"session": "…", "nick": "alfa", "harness": "cli-agent"},
  "to":   {"session": "…", "nick": "beta"},
  "scope": "demo",
  "created_at": "2026-11-30T11:26:13Z", "created_ts": 1796037973.1,
  "type": "request",
  "subject": "ping", "body": "…",
  "correlation_id": "18eccf05516f6bb4ced70392", "in_reply_to": null, "hops": 0,
  "ttl_s": 604800, "expires_at": 1796642773.1, "requires_reply": true,
  "state": "QUEUED", "state_at": {"AVAILABLE": "…"},
  "trust": "untrusted-data"
}
```

Tipos: `message`, `request`, `response`, `status`, `handoff`, `conflict`, `notification`. Solo
`request`, `handoff` y `conflict` piden respuesta. Una respuesta (`--reply-to`) hereda el
`correlation_id` y suma un hop.

Toma del esquema FIPA-lite de ISyCo Worlds (`HIVE.md` §4): `id`, `conversation` → `correlation_id`,
`in_reply_to`, `from`, `to`, acto → `type`, `subject`, `body`, `hops`, `requires_reply`. Añade versión,
scope, TTL y estado de entrega.

## Ciclo de vida

```
QUEUED ──► AVAILABLE ──► ACKNOWLEDGED ──► COMPLETED
  │            │              ├──► FAILED
  │            │              └──► REJECTED
  ├────────────┴──► REJECTED
  └── (cualquier estado no terminal) ──► EXPIRED (TTL)
```

- `QUEUED`: guardado, el destinatario aún no fue avisado.
- `AVAILABLE`: un aviso llegó a un endpoint vivo (socket, hook) o el destinatario lo listó o leyó.
- `ACKNOWLEDGED`: el destinatario confirma que lo **recibió**. No significa que lo hizo.
- `COMPLETED` / `FAILED` / `REJECTED`: resultado declarado por el destinatario.
- `EXPIRED`: venció el TTL sin terminar.

Las transiciones se hacen bajo el lock del buzón; repetir una (`ack` dos veces) es un no-op que
responde `ALREADY` para que nadie procese dos veces. Desde un estado terminal no se sale (exit 7).
Cada transición escribe un recibo `{seq, msg, from_state, to_state, by, via, at, prev, hash}` con
`hash = sha256(prev + recibo)`; `isymem hive verify` recorre todas las cadenas.

## Garantías de entrega

- Escritura atómica: temporal + `fsync` + `link(2)`; el lector nunca ve un mensaje a medias.
- Idempotencia: con `--key`, el id es `sha256(sesión|clave)`, así que reenviar no duplica (`DUPLICATE`).
  Sin `--key`, cada envío es un mensaje nuevo con id ordenable por tiempo.
- Recuperación: si un proceso muere entre publicar el mensaje y escribir su recibo, `gc` lo detecta y
  añade un recibo `recover`.
- Entrega **al menos una vez** hacia el buzón y **como mucho un procesamiento controlado** gracias a
  `ack`. No se promete exactly-once.
- Límites: cuerpo ≤ 16 KiB, asunto ≤ 200, 60 mensajes/min por emisor, 8 hops, TTL 60 s–30 días
  (por defecto 7 días). Ajustables por variables `ISYMEM_HIVE_*`.

## Política de retención

- Un destinatario desconectado no pierde mensajes: quedan en su buzón hasta su TTL.
- `send` a un agente muerto se rechaza, salvo `--allow-offline` (queda en `QUEUED`).
- `gc` marca `EXPIRED`, mueve a `archive/` los mensajes terminales de más de 7 días y las sesiones
  muertas sin pendientes de más de 7 días. Nunca borra un mensaje no terminal.

## Despertar (push)

| Adaptador | Mecanismo | Qué logra |
|---|---|---|
| Socket Unix | `isymem hive listen --json` crea `sock/<sid>.sock` (0600); el emisor se conecta tras guardar | notificación activa en ~20–40 ms; el listener emite una línea JSON por mensaje para el event loop del harness |
| Claude Code | hooks `SessionStart`, `UserPromptSubmit`, `PostToolUse`, `Stop`, `SessionEnd` | registro y aviso **mientras Claude trabaja**; no despierta una sesión inactiva |
| OpenCode | plugin `adapters/opencode/isymem-hive.js` | registro, listener, toast; despertar opcional de una sesión idle con texto fijo |
| tmux | `join --tmux %N` | mensaje en la barra de estado de los clientes de ese pane; inerte, sin `send-keys` |
| Bridge ISyCo | `ISYMEM_HIVE_BRIDGE=…/handshake.py` + `--bridge-id` | espeja metadatos (`kind: HIVE`) en `chat.jsonl` con el CLI del propio bridge |

El listener no confía en el aviso: solo emite si el id apunta a un mensaje real en su buzón, y
rechaza peers con otro uid (`SO_PEERCRED`). Avisos repetidos del mismo id se cuentan como
despertares innecesarios y se ignoran.

## Memoria

Hive no escribe en el banco de memoria. Los mensajes son coordinación efímera y viven en
`$ISYMEM_STATE_DIR`, fuera de `docs/agent/memory`. Lo que valga la pena conservar se promueve a mano
con lo que ya existe: `isymem add <proyecto> --fail|--todo|--rule|--state …` o `isymem save …`.
Los niveles L0–L3 no cambian.
