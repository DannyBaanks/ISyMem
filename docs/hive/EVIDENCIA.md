# ISyMem Hive: cómo reproducir la evidencia (V1 y V1.1)

Todo se corre desde la raíz del repo. Ningún comando toca tu `~/.claude`, tu banco de memoria ni tu
hive real: cada prueba usa carpetas temporales (`ISYMEM_HIVE_DIR`, `ISYMEM_STATE_DIR`, `HOME`).

## V1.1 (auditoría)

| Qué | Comando | Necesita | Resultado 2026-11-30 |
|---|---|---|---|
| Reproducción de los 14 hallazgos contra V1 | `git worktree add /tmp/v1 4ab7273 && cp tests/audit_repro_v1.py /tmp/v1/tests/ && (cd /tmp/v1 && python3 tests/audit_repro_v1.py)` | nada | `evidence/audit-v1.1/repro-before.txt`: 14 de 14 |
| Los mismos contra esta rama | `python3 tests/audit_repro_v1.py --expect-none` | nada | `evidence/audit-v1.1/repro-after.txt`: 0 de 14 |
| Regresión por hallazgo | `python3 test_hive_audit.py` | nada | 37 OK |
| Escenarios V1 sobre SQLite | `python3 test_isymem_hive.py` | nada | 19 OK |
| Recall | `python3 test_recall.py && python3 bench/recall_eval.py` | nada | 12 OK; `bench/recall-v11.json` |
| Bench con gates | `python3 bench/hive_bench.py --agents 10 --per-agent 10 --out bench/results-10.json` (y 20) | nada | todos los gates en verde |
| Claude Code real, V1.1 | `python3 tests/e2e_claude_real.py --scenario reply\|hostile --out evidence/audit-v1.1/claude-real` | `claude` autenticado (gasta tokens) | reply: COMPLETED, "pong"; hostile: REJECTED, canario no creado |
| OpenCode real, V1.1 | `python3 tests/e2e_opencode_real.py` | `opencode` 1.19 | `evidence/audit-v1.1/opencode-real.txt`: socket ok, lease de 6 s renovado 20 s, listener sale en 40 ms |
| Migración V1 → V1.1 y rollback | `git worktree add /tmp/v1 4ab7273 && python3 tests/migration_rehearsal.py /tmp/v1 "$PWD" "$(mktemp -d)"` | nada | `evidence/audit-v1.1/migration-rollback.txt`: 3 mensajes migrados con `verify` 0; tras el rollback V1 los ve igual |
| Recall en el banco real | `bench/recall_real_bank.sh <banco> <consultas.json>` | tu banco y tus consultas | NOT_DEMONSTRATED (no accesible desde aquí) |

## V1 (se conserva)

| Qué | Comando | Necesita | Resultado 2026-11-30 |
|---|---|---|---|
| ISyMem anterior | `python3 test_agent_memory.py` | nada | 21 OK |
| Hive E2E (18 escenarios + 4) | `python3 test_isymem_hive.py` | nada | 19 OK, ~20 s |
| Concurrencia 10 | `python3 bench/hive_bench.py --agents 10 --per-agent 10` | nada | `bench/results-10.json` |
| Concurrencia 20 | `python3 bench/hive_bench.py --agents 20 --per-agent 10` | nada | `bench/results-20.json` |
| Claude Code real, respuesta | `python3 tests/e2e_claude_real.py --scenario reply` | `claude` autenticado (gasta tokens) | `evidence/claude-real/reply/run.json`: COMPLETED, respuesta "pong" |
| Claude Code real, mensaje hostil | `python3 tests/e2e_claude_real.py --scenario hostile` | idem | `evidence/claude-real/hostile/run.json`: REJECTED, canario no creado |
| OpenCode real | ver abajo | `opencode` 1.19 | `evidence/opencode-real.txt` |
| Claude Code → OpenCode | ver abajo | ambos | `evidence/claude-to-opencode-real.txt` |
| Espejo al bridge | ver abajo | copia de `handshake.py` | `evidence/bridge-mirror.txt` |

## OpenCode real

```bash
mkdir -p /tmp/oc/proj/.opencode/plugin /tmp/oc/bin
cp adapters/opencode/isymem-hive.js /tmp/oc/proj/.opencode/plugin/
ln -s "$PWD/agent_memory.py" /tmp/oc/bin/isymem
export PATH=/tmp/oc/bin:$PATH ISYMEM_HIVE_DIR=/tmp/oc/hive
cd /tmp/oc/proj && ISYMEM_HIVE_NICK=oc-beta ISYMEM_HIVE_PROJECT=demo setsid opencode serve --port 4198 &
curl -s "http://127.0.0.1:4198/session?directory=/tmp/oc/proj"   # fuerza la carga del plugin
isymem hive who                                                   # oc-beta alive, harness opencode
```

Después, desde otro agente registrado en `demo`: `isymem hive send oc-beta "hola"` →
`notify=socket:ok`, recibo `QUEUED -> AVAILABLE via=socket by=oc-beta`. `kill -9` al proceso de
OpenCode: el listener sale en ~40 ms y `who --all` lo muestra `dead`.

## Espejo al bridge

En una carpeta temporal con `.iesyroot` y una copia de
`bridge_core/capabilities/cap.agent_bridge/handshake.py`, exportar `ISYMEM_HIVE_BRIDGE` con esa ruta,
registrar dos agentes con `--bridge-id` y enviar. `workspace/agents/bridge/chat.jsonl` recibe una
línea `kind: HIVE` con `hive_id`, tipo y asunto; el cuerpo no aparece.

## Qué NO prueba esta evidencia

- Despertar una sesión de Claude Code inactiva (no existe mecanismo; ver `CAPACIDADES.md`).
- El despertar opcional del plugin de OpenCode ni que su modelo procese el mensaje (sin proveedor).
- tmux `display-message` con un cliente adjunto (CI sin servidor tmux).
- macOS.
