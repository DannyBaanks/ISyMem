#!/usr/bin/env python3
"""Install the isymem hive lifecycle hook in harnesses that use hook config files.

Idempotent: re-running never duplicates an entry. Every touched file is backed up
next to itself as `<name>.isymem-bak-<timestamp>` before the first write.

Targets (only the ones that exist on this machine):
  ~/.codex/hooks.json           Codex       (Claude-style hook JSON)
  ~/.gemini/config/hooks.json   AGY/Gemini  (named groups, PreInvocation/Stop)
  ~/.grok/config.toml           Grok        ([[hooks.<Event>]] tables)

Claude Code and OpenCode have their own upstream adapters (`isymem hive install
claude`, and the v2 plugin under packages/plugins) and are not touched here.

    python3 hooks/install_hooks.py [--dry-run]
"""

from __future__ import annotations

import json
import shutil
import sys
import time
from pathlib import Path

HOOK = str(Path.home() / ".local" / "bin" / "isymem-hive-hook")
HOME = Path.home()
STAMP = time.strftime("%Y%m%dT%H%M%S")
ARGS = set(sys.argv[1:])
DRY = "--dry-run" in ARGS


def backup(path: Path) -> None:
    if not path.exists():
        return
    dest = path.with_name(f"{path.name}.isymem-bak-{STAMP}")
    if not DRY:
        shutil.copy2(path, dest)
    print(f"  backup {dest}")


def entry(tui: str, timeout: int = 5) -> dict:
    return {"type": "command", "command": f"{HOOK} --harness {tui}", "timeout": timeout}


def has_hook(hooks: list) -> bool:
    """Accept both shapes: [{hooks: [...]}] (Codex/Claude) and [{type, command}] (Gemini/AGY)."""
    for item in hooks:
        if not isinstance(item, dict):
            continue
        if "isymem-hive-hook" in str(item.get("command", "")):
            return True
        for hook in item.get("hooks", []):
            if "isymem-hive-hook" in str(hook.get("command", "")):
                return True
    return False


def install_json(path: Path, tui: str, events: list[str], group: bool, group_name: str = "") -> None:
    if not path.exists():
        print(f"SKIP {path} (no existe)")
        return
    data = json.loads(path.read_text())
    # Gemini/AGY: the file itself is the mapping "group name -> {event: [hooks]}".
    # Codex/Claude: {"hooks": {event: [{hooks: [...]}]}}.
    root = data if group else data.setdefault("hooks", {})
    changed = False
    for event in events:
        if group:
            g = root.setdefault(group_name or tui, {})
            bucket = g.setdefault(event, [])
            if not has_hook(bucket):
                bucket.append(entry(tui))
                changed = True
        else:
            bucket = root.setdefault(event, [])
            if not has_hook(bucket):
                bucket.append({"hooks": [entry(tui)]})
                changed = True
    if not changed:
        print(f"OK    {path} (ya instalado)")
        return
    backup(path)
    if not DRY:
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n")
    print(f"WROTE {path} ({', '.join(events)})")


def install_toml(path: Path, tui: str, events: list[str]) -> None:
    if not path.exists():
        print(f"SKIP {path} (no existe)")
        return
    text = path.read_text()
    if "isymem-hive-hook" in text:
        print(f"OK    {path} (ya instalado)")
        return
    block = ["", "# isymem hive: presencia automática en el hive (ver ISyMem/docs/hive/INTEGRACION.md)"]
    for event in events:
        block += [
            f"[[hooks.{event}]]",
            f"  [[hooks.{event}.hooks]]",
            '  type = "command"',
            f'  command = "{HOOK} --harness {tui}"',
            "  timeout = 5",
            "",
        ]
    backup(path)
    if not DRY:
        path.write_text(text.rstrip("\n") + "\n" + "\n".join(block))
    print(f"WROTE {path} ({', '.join(events)})")


def main() -> int:
    print(f"isymem hive hooks -> {HOOK}{' [dry-run]' if DRY else ''}")
    install_json(HOME / ".codex" / "hooks.json", "codex",
                 ["SessionStart", "UserPromptSubmit", "Stop"], group=False)
    install_json(HOME / ".gemini" / "config" / "hooks.json", "agy",
                 ["PreInvocation", "Stop"], group=True, group_name="isymem-hive")
    install_toml(HOME / ".grok" / "config.toml", "grok",
                 ["SessionStart", "UserPromptSubmit", "Stop"])
    return 0


if __name__ == "__main__":
    sys.exit(main())
