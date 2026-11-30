#!/usr/bin/env python3
"""isymem hive hook for harnesses with lifecycle hooks (Codex, AGY/Gemini, Grok, Qwen...).

The upstream `isymem hive hook` entry point only speaks Claude Code's dialect
(additionalContext, stop-hook blocking). This wrapper is deliberately dumb and
silent so it is safe in any harness:

  - session start (or first hook of a session)  -> `isymem hive join` (idempotent per harness pid)
  - any later hook                              -> `isymem hive heartbeat` (renews the lease)
  - session end                                 -> `isymem hive leave --set idle`

It never prints anything, never blocks the harness (4 s cap, failures ignored)
and never forwards message bodies: messages stay in the mailbox and the agent
reads them at a safe point (`isymem hive inbox` -> `read` -> `ack`/`done`),
which is exactly what the setup rule tells it to do.

Usage in a harness config:
    isymem-hive-hook --harness codex      (stdin: the harness hook JSON)

Opt out for one session: ISYMEM_HIVE_AUTOJOIN=0.
"""

from __future__ import annotations

import json
import os
import subprocess
import sys
from pathlib import Path

SHELLS = {"bash", "sh", "dash", "zsh", "fish", "python", "python3", "python3.12", "isymem-hive-hook"}
START = ("sessionstart", "preinvocation", "beforeagent", "startup", "start")
END = ("sessionend", "session_end")
TUI = "harness"


def read_payload() -> dict:
    if sys.stdin is None or sys.stdin.isatty():
        return {}
    try:
        data = sys.stdin.read()
    except OSError:
        return {}
    if not data.strip():
        return {}
    try:
        value = json.loads(data)
    except json.JSONDecodeError:
        return {"event": data.strip()[:80]}
    return value if isinstance(value, dict) else {}


def comm(pid: int) -> str:
    try:
        return Path(f"/proc/{pid}/comm").read_text().strip()
    except OSError:
        return ""


def ppid(pid: int) -> int:
    try:
        fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
        return int(fields[1])
    except (OSError, IndexError, ValueError):
        return 0


def harness_pid() -> int:
    """Nearest ancestor that is not a shell: in a hook that is the harness itself."""
    pid = os.getppid()
    for _ in range(24):
        if pid <= 1:
            break
        name = comm(pid)
        if name and name not in SHELLS and not name.startswith("isymem"):
            return pid
        pid = ppid(pid)
    return os.getppid()


def run(*args: str) -> None:
    try:
        subprocess.run(
            ["isymem", "hive", *args],
            stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=4,
            check=False,
        )
    except (OSError, subprocess.SubprocessError):
        pass


def main() -> int:
    if os.environ.get("ISYMEM_HIVE_AUTOJOIN", "1") == "0":
        return 0
    if len(sys.argv) < 2 or sys.argv[1] != "--harness":
        print("usage: isymem-hive-hook --harness <name>", file=sys.stderr)
        return 2
    tui = sys.argv[2] if len(sys.argv) > 2 else TUI

    payload = read_payload()
    raw = " ".join(str(payload.get(k, "")) for k in ("hook_event_name", "event_name", "event", "type"))
    event = raw.strip().lower()

    cwd = str(payload.get("cwd") or payload.get("workspace") or os.getcwd())
    project = os.environ.get("ISYMEM_HIVE_PROJECT") or Path(cwd).name or "general"
    session = str(payload.get("session_id") or payload.get("sessionId") or "")[:6]
    nick = os.environ.get("ISYMEM_HIVE_NICK") or f"{tui}-{session or format(harness_pid(), 'x')}"

    if any(token in event for token in END):
        run("leave", "--set", "idle")
        return 0
    if not event or any(token in event for token in START):
        run("join", "--nick", nick.lower(), "--project", project.lower(), "--harness", tui)
        return 0
    run("heartbeat")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:  # a hook must never break the harness
        sys.exit(0)
