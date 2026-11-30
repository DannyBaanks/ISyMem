#!/usr/bin/env python3
"""Synthetic but realistic memory bank for recall evaluation (shaped like Daniel's ISyCo bank:
general feedback rules, project hubs with ledgers, project state, an obsolete note superseded by
a newer one, a contradiction and a near-duplicate). Dates are fixed so results are reproducible.

  python3 bench/recall_fixture.py <dir>
"""
from __future__ import annotations

import sys
from pathlib import Path

NOW = "2026-11-30"
M = []  # (slug, type, project, name, desc, body, modified)


def mem(slug, typ, project, name, desc, body, modified=NOW):
    M.append((slug, typ, project, name, desc, body, modified))


# --- general rules (feedback)
mem("no-kill-derived-pids", "feedback", "", "Never kill derived PIDs",
    "print and check comm before any kill; a ppid kill once logged the user out",
    "**Why:** killed systemd --user via a ppid.\n\n**How to apply:** `ps -o comm= -p PID` before kill; never pkill -f an MCP binary.")
mem("commit-paths-only", "feedback", "", "Commit only your paths",
    "always git commit -- <paths>; never a bare git commit on the shared index",
    "**Why:** several agents share one tree; a bare commit swept another agent's staged files.\n\n**How to apply:** `git commit -- path1 path2`.")
mem("never-print-lease-token", "feedback", "", "Never print lease tokens",
    "LEASE_TOKEN from claim must never be teed, logged or pasted into chat",
    "**Why:** a token reached chat.jsonl once.\n\n**How to apply:** use tools/bridge_lease.sh.")
mem("work-in-repo-not-tmp", "feedback", "", "Work in the repo, not /tmp",
    "OOM wiped uncommitted /tmp work; commit each verified step",
    "**Why:** an OOM killer run deleted a day of work in /tmp.\n\n**How to apply:** keep work in the repo and commit as you go.")
mem("zero-deletion-budget", "feedback", "", "Deletion budget is zero",
    "deleting or moving more than 5 files needs a manifest and Danny's approval",
    "**Why:** a cleanup removed untracked evidence.\n\n**How to apply:** list exact paths, stop, ask.")
mem("no-push-main-without-ok", "feedback", "", "No push to main without OK",
    "never push or force-push main without Danny's explicit OK",
    "**Why:** a force-push rewrote shared history.\n\n**How to apply:** push a branch and open a PR.")
mem("spanish-replies", "user", "", "Danny prefers Spanish",
    "reply to Danny in Spanish; code, commits and identifiers stay in English", "")

# --- game-port
mem("hub-game-port", "project", "game-port", "Game port",
    "Windows game running natively on Linux: loader, audio, Steam bridge",
    "Windows game running natively on Linux.\n\n## Ledger\n\n"
    "- @fail#c06d #game-port 2026-11-17: overlay crashes on the first frame after alt-tab [[steam-bridge-state]]\n"
    "- @todo#7997 #game-port 2026-11-17: achievement/stat round trip with live Steam [[steam-bridge-state]]\n"
    "- @rule#a1a1 #game-port 2026-11-10: the .exe is the artifact: native shims, no Wine\n"
    "- @fixed#b2b2 #game-port 2026-10-02: audio crackles under load ✓2026-10-20 pipewire quantum 1024\n"
    "- @state#c3c3 #game-port 2026-11-20: loader maps all sections; TLS callbacks run\n")
mem("steam-bridge-state", "project", "game-port", "Steam bridge",
    "Steam API relay works; achievements/cloud/overlay not seen yet",
    "Bridge relays to the native steamclient. See [[no-kill-derived-pids]] before restarting it.")
mem("audio-latency-2026-09", "project", "game-port", "Audio latency (September)",
    "audio stutters; buffer size 256 frames is the fix, pulseaudio backend",
    "Tried 256 frames with the pulseaudio backend. Stutter gone in menus.", "2026-09-05")
mem("audio-latency-state", "project", "game-port", "Audio latency (current)",
    "audio backend is now pipewire with quantum 1024; 256-frame pulseaudio setting is obsolete",
    "Supersedes [[audio-latency-2026-09]]. Pipewire quantum 1024 removes crackles under load.", "2026-10-20")

# --- isyinfer
mem("hub-isyinfer", "project", "isyinfer", "IsyInfer",
    "local LLM inference engine in Zig: GGUF loader, KV cache, CUDA kernels",
    "Local inference engine.\n\n## Ledger\n\n"
    "- @fail#d4d4 #isyinfer 2026-11-25: loading 70B GGUF weights takes 9 minutes from the HDD (mmap page faults)\n"
    "- @rule#e5e5 #isyinfer 2026-11-12: never quantize the KV cache below q8 for evals\n"
    "- @todo#f6f6 #isyinfer 2026-11-26: prefetch weights with madvise WILLNEED\n"
    "- @fixed#a7a7 #isyinfer 2026-11-01: CUDA OOM at 32k context ✓2026-11-03 paged KV cache\n")
mem("isyinfer-kv-cache", "project", "isyinfer", "KV cache layout",
    "paged KV cache, 16-token pages; q8 minimum for evaluation runs",
    "Pages of 16 tokens. Below q8 the perplexity eval drifts. See [[hub-isyinfer]].")
mem("isyinfer-bench-numbers", "project", "isyinfer", "IsyInfer bench",
    "8B q4 decode 41 tok/s on the 3090; 70B offload 3.1 tok/s", "Measured 2026-11-20.", "2026-11-20")

# --- bridge
mem("hub-bridge", "project", "bridge", "Agent bridge",
    "multi-agent bridge: chat.jsonl, leases, identity tokens, wake inbox",
    "Bridge.\n\n## Ledger\n\n"
    "- @rule#b8b8 #bridge 2026-11-01: a lease is a traffic light, not a lock; lease is never permission\n"
    "- @fail#c9c9 #bridge 2026-11-22: two GOODBYE messages got the same seq when emitted after unlock\n"
    "- @state#d0d0 #bridge 2026-11-28: wake goes through the per-agent inbox; SendKeys nudge is off\n")
mem("bridge-wake-inbox", "project", "bridge", "Bridge wake inbox",
    "wake an agent through its identity-bound inbox, never by typing into its window",
    "SendKeys polluted window titles and fell into menus. Inbox + token_fp is the source of truth.")

# --- zls / zig
mem("hub-zls", "project", "zls", "ZLS fork", "Zig language server fork with auto-check on edit",
    "Fork.\n\n## Ledger\n\n- @rule#e1e1 #zls 2026-11-17: read LSP diagnostics before running zig build to type-check\n")
mem("zig-cache-never-commit", "project", "zls", "Never commit .zig-cache",
    "opening a Zig file makes zls create .zig-cache/ in that project; never commit it",
    "bolge_forge does not ignore it.")
mem("zls-cache-dir-warning", "project", "zls", "zls creates .zig-cache",
    "zls build-on-save creates .zig-cache/ in the project; do not commit .zig-cache",
    "Duplicate-ish of [[zig-cache-never-commit]] written by another agent.")

# --- drive mirror (contradiction: old Windows note vs current Linux note)
mem("hub-drive-mirror", "project", "drive-mirror", "Drive mirror", "Google Drive mirror of ISyCo folders",
    "Mirror.\n\n## Ledger\n\n- @state#f2f2 #drive-mirror 2026-11-18: state dir is ISYCO_DRIVE_STATE_DIR > LOCALAPPDATA > XDG_DATA_HOME\n")
mem("drive-mirror-state-windows", "project", "drive-mirror", "Drive mirror state dir (Windows)",
    "drive mirror state lives in %LOCALAPPDATA%\\ISyCoDriveMirror",
    "Windows path. Written before the Windows disk was lost.", "2026-08-01")
mem("drive-mirror-state-linux", "project", "drive-mirror", "Drive mirror state dir (Linux)",
    "on Linux the drive mirror state dir is $XDG_DATA_HOME/ISyCoDriveMirror unless ISYCO_DRIVE_STATE_DIR is set",
    "Supersedes [[drive-mirror-state-windows]]: the literal Windows path never worked on Linux.", "2026-11-18")

# --- malbolge
mem("hub-malbolge", "project", "malbolge", "Malbolge", "Malbolge engines, toolkit and oracle",
    "Malbolge.\n\n## Ledger\n\n- @rule#a3a3 #malbolge 2026-10-12: crazy(ctrl, cell) = TBL[cell][ctrl]; swapped operands are another algebra\n")
mem("malbolge-crazy-op", "project", "malbolge", "Crazy op operand order",
    "swapping crazy operands gives a different algebra (17 vs 15 closure); run the memory-parity control first",
    "Trap T24.")

# --- filler so idf behaves like a real bank
for i in range(12):
    mem(f"note-misc-{i:02d}", "reference", "", f"Misc note {i}",
        f"pointer to dashboard {i} for experiment logs and run evidence",
        "Reference only.", "2026-10-01")


def write(dirpath: Path) -> None:
    dirpath.mkdir(parents=True, exist_ok=True)
    index = []
    for slug, typ, project, name, desc, body, modified in M:
        meta = [f"  node_type: {'hub' if slug.startswith('hub-') else 'memory'}", f"  type: {typ}"]
        if project:
            meta.append(f"  project: {project}")
        meta += ["  author: fixture", f"  modified: {modified}T12:00:00.000Z"]
        text = "---\n" f"name: {slug}\n" f"description: \"{desc}\"\n" "metadata:\n" + "\n".join(meta) + \
               "\n---\n\n" + body.rstrip() + "\n"
        (dirpath / f"{slug}.md").write_text(text, encoding="utf-8")
        if not project or slug.startswith("hub-"):
            index.append(f"- [{name}]({slug}.md) — {desc}")
    (dirpath / "MEMORY.md").write_text("\n".join(index) + "\n", encoding="utf-8")


if __name__ == "__main__":
    write(Path(sys.argv[1]))
