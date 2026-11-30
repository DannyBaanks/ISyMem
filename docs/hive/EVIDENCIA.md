# ISyMem Hive V1: cómo reproducir la evidencia

Todo se corre desde la raíz del repo. Ningún comando toca tu `~/.claude`, tu banco de memoria ni tu
hive real: cada prueba usa carpetas temporales (`ISYMEM_HIVE_DIR`, `ISYMEM_STATE_DIR`, `HOME`).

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
