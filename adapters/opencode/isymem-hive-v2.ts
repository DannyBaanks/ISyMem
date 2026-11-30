// isymem hive adapter for OpenCode v2 (OpenISy's `opencode` 2.x).
//
// The v1 adapter next to this file (isymem-hive.js) targets the v1 plugin API
// (`export const X = async ({client, $})`) and does NOT load in v2: v2 plugins
// are `{ id, setup(ctx) }` and OpenCode discovers every file in
// `<config>/plugins/` (~/.openisy/config/plugins/ in OpenISy).
//
// Install (explicit, per user): copy this file to <config>/plugins/ and restart
// OpenCode (the config watcher usually hot-loads it). Requires `isymem` on PATH.
//
// What it does
//  - registers this TUI process in the hive (`isymem hive join --harness opencode`)
//  - keeps `isymem hive listen --json` alive as a child; it exits by itself when
//    OpenCode dies (pidfd), so there is nothing to clean up
//  - renews the lease every 2 minutes, otherwise `isymem hive who` marks the
//    session stale while it is still open
//  - shows NOTHING: message bodies are untrusted data and stay in the mailbox.
//    The agent reads them at a safe point (`isymem hive inbox` -> read -> ack/done).
//
// No imports from the SDK on purpose: a plain `{ id, setup }` object is a valid
// default export (packages/core/src/plugin/module.ts accepts it, and
// Plugin.define is the identity function), so this file cannot fail on module
// resolution.
//
// Opt out for one run: ISYMEM_HIVE_AUTOJOIN=0 opencode
import { spawn } from "node:child_process"
import { basename } from "node:path"

const slug = (value: string) =>
  value
    .toLowerCase()
    .replace(/[^a-z0-9._-]/g, "-")
    .replace(/^-+|-+$/g, "")

export default {
  id: "isyco.isymem-hive",
  async setup(ctx: { location?: { directory?: string } } = {}) {
    if (process.env.ISYMEM_HIVE_AUTOJOIN === "0") return
    const nick = slug(process.env.ISYMEM_HIVE_NICK || `opencode-${process.pid.toString(16)}`) || "opencode"
    const directory = ctx?.location?.directory || process.cwd()
    const project = slug(process.env.ISYMEM_HIVE_PROJECT || basename(directory)) || "general"

    try {
      // Child of this process: `join` records the ancestor pid, so the session
      // dies with OpenCode.
      spawn("isymem", ["hive", "join", "--nick", nick, "--project", project, "--harness", "opencode"], {
        stdio: "ignore",
        detached: false,
      }).on("error", () => {})
    } catch {
      return
    }
    try {
      spawn("isymem", ["hive", "listen", "--json"], { stdio: "ignore", detached: false }).on("error", () => {})
    } catch {
      // the mailbox is still readable with `isymem hive inbox`
    }

    const timer = setInterval(() => {
      try {
        spawn("isymem", ["hive", "heartbeat"], { stdio: "ignore", detached: false }).on("error", () => {})
      } catch {}
    }, 120_000)
    ;(timer as unknown as { unref?: () => void }).unref?.()
  },
}
