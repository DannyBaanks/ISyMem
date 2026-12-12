#!/usr/bin/env python3
"""Tests for tools/agent_memory.py (isymem). Run: python3 tools/test_agent_memory.py

Every test uses a throwaway bank (ISYMEM_DIR / ISYMEM_STATE_DIR / HOME in a
temp dir): the real shared memory and TUI configs are never touched.
"""
from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
import json
import os
import re
import subprocess
import sys
import tempfile
import threading
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "agent_memory.py"


class IsymemTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        base = Path(self.tmp.name)
        self.mem = base / "memory"
        self.state = base / "state"
        self.home = base / "home"
        self.home.mkdir()
        self.env = {**os.environ, "ISYMEM_DIR": str(self.mem), "ISYMEM_STATE_DIR": str(self.state),
                    "HOME": str(self.home), "ISYMEM_AUTHOR": "test_agent", "PYTHONDONTWRITEBYTECODE": "1"}
        self.env.pop("ISYMEM_SYNC_TARGETS", None)

    def tearDown(self):
        self.tmp.cleanup()

    def run_cli(self, *args, ok=True, env=None):
        p = subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                           env=env or self.env, timeout=60)
        if ok:
            self.assertEqual(p.returncode, 0, f"{args}\nstdout={p.stdout}\nstderr={p.stderr}")
        return p

    def save(self, slug, *extra):
        return self.run_cli("save", slug, *extra)

    def test_create_writes_file_and_index(self):
        self.save("gpu-cap", "--name", "GPU cap", "--desc", "cap \"27B\" runs", "--type", "feedback",
                  "--why", "laptop froze", "--how", "use systemd-run")
        text = (self.mem / "gpu-cap.md").read_text()
        self.assertIn('description: "cap \\"27B\\" runs"', text)  # valid YAML double-quoted
        self.assertIn("  type: feedback", text)
        self.assertIn("  author: test_agent", text)
        self.assertIn("**Why:** laptop froze", text)
        self.assertEqual((self.mem / "MEMORY.md").read_text(),
                         '- [GPU cap](gpu-cap.md) — cap "27B" runs\n')

    def test_new_memory_requires_name_and_desc(self):
        p = self.run_cli("save", "x", "--desc", "d", ok=False)
        self.assertEqual(p.returncode, 2)
        self.assertFalse((self.mem / "x.md").exists())

    def test_update_appends_and_keeps_foreign_frontmatter(self):
        self.mem.mkdir(parents=True)
        (self.mem / "rule.md").write_text(
            "---\nname: rule\ndescription: \"old\"\nmetadata:\n  node_type: memory\n  type: feedback\n"
            "  originSessionId: abc-123\n  modified: 2026-01-01T00:00:00.000Z\n---\n\nOriginal body.\n")
        (self.mem / "MEMORY.md").write_text("- [Keep this title](rule.md) — old\n")
        self.save("rule", "--desc", "new desc", "--body", "Second fact.")
        text = (self.mem / "rule.md").read_text()
        self.assertIn("Original body.", text)
        self.assertIn("Second fact.", text)
        self.assertIn("originSessionId: abc-123", text)
        self.assertIn("  type: feedback", text)  # no --type => type kept, not reset to project
        self.assertIn('description: "new desc"', text)
        self.assertEqual((self.mem / "MEMORY.md").read_text(), "- [Keep this title](rule.md) — new desc\n")
        hist = list((self.state / "history" / "rule").glob("*.md"))
        self.assertEqual(len(hist), 1)
        self.assertIn("Original body.", hist[0].read_text())

    def test_replace_rewrites_body(self):
        self.save("s", "--name", "S", "--desc", "d", "--body", "old fact")
        self.save("s", "--body", "new fact", "--replace")
        text = (self.mem / "s.md").read_text()
        self.assertNotIn("old fact", text)
        self.assertIn("new fact", text)

    def test_refuses_secrets(self):
        for leak in ("LEASE_" + "TOKEN=abcdef0123456789", "ghp_" + "a" * 36, "api_key = " + "Z" * 24):
            p = self.run_cli("save", "leak", "--name", "L", "--desc", "d", "--body", leak, ok=False)
            self.assertEqual(p.returncode, 2, leak)
            self.assertIn("REFUSED", p.stderr)
        self.assertFalse((self.mem / "leak.md").exists())
        # A redacted placeholder is fine.
        self.save("ok", "--name", "OK", "--desc", "d", "--body", "LEASE_TOKEN=<redacted-in-raw-file>")

    def test_archive_never_deletes(self):
        self.save("a", "--name", "A", "--desc", "d")
        self.save("b", "--name", "B", "--desc", "d")
        self.run_cli("archive", "a")
        self.assertFalse((self.mem / "a.md").exists())
        self.assertEqual(len(list((self.state / "archive").glob("a.*.md"))), 1)
        self.assertEqual((self.mem / "MEMORY.md").read_text(), "- [B](b.md) — d\n")
        self.assertIn("archived", self.run_cli("history", "a").stdout)
        self.run_cli("remove", "b")  # alias, same behaviour
        self.assertEqual(len(list((self.state / "archive").glob("b.*.md"))), 1)

    def test_recall_ranks_relevant_memory_first(self):
        self.save("never-kill-parent-pid", "--name", "Never kill derived PIDs", "--desc",
                  "print and check comm before any kill of a ppid", "--type", "feedback")
        self.save("gpu-cap", "--name", "GPU cap", "--desc", "llama.cpp runs under systemd-run MemoryMax")
        self.save("ziggrep", "--name", "ziggrep", "--desc", "search with ziggrep")
        out = self.run_cli("recall", "voy a matar un proceso colgado").stdout  # Spanish gloss -> kill
        first = out.splitlines()[1]
        self.assertIn("never-kill-parent-pid", first)
        out = self.run_cli("recall", "benchmark llama.cpp on the GPU").stdout
        self.assertIn("gpu-cap", out.splitlines()[1])
        self.assertEqual(self.run_cli("recall", "zzzz qqqq", ok=False).returncode, 1)

    def test_show_links_and_backlinks(self):
        self.save("a", "--name", "A", "--desc", "d", "--body", "see [[b]] and [[ghost]]")
        self.save("b", "--name", "B", "--desc", "d")
        out = self.run_cli("show", "a").stdout
        self.assertIn("Enlaza a  : b, ghost (no existe aun)", out)
        self.assertIn("Citada por: a", self.run_cli("show", "b").stdout)

    def test_doctor_flags_problems(self):
        self.save("good", "--name", "G", "--desc", "d")
        (self.mem / "orphan.md").write_text("no frontmatter\n")
        with open(self.mem / "MEMORY.md", "a") as fh:
            fh.write("- [Gone](gone.md) — missing file\n")
        p = self.run_cli("doctor", ok=False)
        self.assertEqual(p.returncode, 1)
        self.assertIn("index points to missing file: gone.md", p.stdout)
        self.assertIn("unindexed file, not reachable from any indexed hub: orphan.md", p.stdout)
        self.assertIn("orphan.md: no YAML frontmatter", p.stdout)

    def test_concurrent_saves_lose_nothing(self):
        errors = []

        def worker(i):
            p = subprocess.run([sys.executable, str(TOOL), "save", f"m{i}", "--name", f"M{i}", "--desc", "d"],
                               capture_output=True, text=True, env=self.env, timeout=60)
            if p.returncode:
                errors.append(p.stderr)

        threads = [threading.Thread(target=worker, args=(i,)) for i in range(12)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(errors, [])
        lines = (self.mem / "MEMORY.md").read_text().splitlines()
        self.assertEqual(sorted(lines), sorted(f"- [M{i}](m{i}.md) — d" for i in range(12)))

    def test_concurrent_writers_with_separate_state_dirs(self):
        self.save("shared", "--name", "Shared", "--desc", "d")
        if os.name == "nt":
            # Also runs on Windows accounts without symlink creation rights.
            alias = self.home / ".." / self.mem.name
        else:
            alias = self.home / "bank-link"
            alias.symlink_to(self.mem, target_is_directory=True)
        writers = range(16)

        def save_entry_and_update(i):
            env = {**self.env, "ISYMEM_DIR": str(alias if i % 2 else self.mem),
                   "ISYMEM_STATE_DIR": str(self.state / str(i) if i else self.mem)}
            self.run_cli("save", f"m{i}", "--name", f"M{i}", "--desc", "d", env=env)
            self.run_cli("save", "shared", "--body", f"update [{i}]", env=env)

        with ThreadPoolExecutor(max_workers=8) as pool:
            list(pool.map(save_entry_and_update, writers))
        lines = (self.mem / "MEMORY.md").read_text(encoding="utf-8").splitlines()
        self.assertCountEqual(lines, ["- [Shared](shared.md) — d"] +
                              [f"- [M{i}](m{i}.md) — d" for i in writers])
        updates = re.findall(r"update \[(\d+)\]", (self.mem / "shared.md").read_text(encoding="utf-8"))
        self.assertCountEqual(updates, [str(i) for i in writers])

    def test_setup_inline_index_and_sync(self):
        (self.home / ".codex").mkdir()
        (self.home / ".codex" / "AGENTS.md").write_text("# my own codex rules\n")
        self.save("a", "--name", "A", "--desc", "first")
        out = self.run_cli("setup").stdout
        self.assertIn("qwen", out)
        self.assertIn("skipped (harness not installed", out)
        codex = (self.home / ".codex" / "AGENTS.md").read_text()
        self.assertTrue(codex.startswith("# my own codex rules\n"))
        self.assertIn("- [A](a.md) — first", codex)
        env = {**self.env, "ISYMEM_SYNC_TARGETS": "1"}
        self.run_cli("save", "b", "--name", "B", "--desc", "second", env=env)
        codex = (self.home / ".codex" / "AGENTS.md").read_text()
        self.assertIn("- [B](b.md) — second", codex)
        self.assertEqual(codex.count("<!-- isymem:setup begin -->"), 1)
        self.run_cli("setup", "--undo")
        self.assertEqual((self.home / ".codex" / "AGENTS.md").read_text(), "# my own codex rules\n")

    # ---- configuration (no personal paths in code)

    def test_unconfigured_project_explains_how_to_configure(self):
        env = {k: v for k, v in self.env.items() if k != "ISYMEM_DIR"}
        env["ISYMEM_PROJECT_ROOT"] = ""
        env["ISYMEM_CONFIG_DIR"] = str(self.home / "cfg")  # no config.json there
        # Run a copy outside any project so the "tools/ inside a repo" default does not apply.
        lone = self.home / "lone" / "agent_memory.py"
        lone.parent.mkdir()
        self._copy_tool(lone)
        p = subprocess.run([sys.executable, str(lone), "list"], capture_output=True, text=True, env=env)
        self.assertNotEqual(p.returncode, 0)
        self.assertIn("no memory bank configured", p.stderr)
        self.assertIn("Nothing was created", p.stderr)

    def test_config_sets_root_user_and_claude_dir(self):
        proj = self.home / "work" / "My.Proj"
        (proj / "docs" / "agent").mkdir(parents=True)
        cfg = self.home / "cfg"
        cfg.mkdir()
        (cfg / "config.json").write_text(json.dumps({"project_root": str(proj), "user": "Ana"}))
        env = {k: v for k, v in self.env.items() if k != "ISYMEM_DIR"}
        env["ISYMEM_CONFIG_DIR"] = str(cfg)
        self.run_cli("save", "r", "--name", "R", "--desc", "d", env=env)
        claude_mem = self.home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(proj)) / "memory"
        self.assertTrue((claude_mem / "r.md").is_file())  # stored where Claude Code looks
        self.assertTrue((proj / "docs" / "agent" / "memory").is_symlink())
        self.run_cli("setup", env=env)
        rule = (cfg / "agents.md").read_text()
        self.assertIn("when Ana corrects you", rule)
        self.assertIn(f"`{proj}/docs/agent/memory/`", rule)

    # ---- projects / anchors / graph

    def test_anchor_lifecycle_and_shortcut(self):
        out = self.run_cli("add", "isycode", "--todo", "fix daemon relaunch", "--link", "isycode-modes").stdout
        self.assertIn("(hub nuevo)", out)
        aid = out.split("#", 1)[1][:4]
        self.run_cli("add", "isycode", "--fail", "WDA cert expired on device")
        self.run_cli("add", "wins", "--todo", "SteamAPI relay")
        hub = (self.mem / "hub-isycode.md").read_text()
        self.assertRegex(hub, rf"- @todo#{aid} #isycode \d{{4}}-\d{{2}}-\d{{2}}: fix daemon relaunch \[\[isycode-modes\]\]")
        self.assertIn("[isycode](hub-isycode.md)", (self.mem / "MEMORY.md").read_text())
        # shortcut form: isymem <project> --fails --pending
        out = self.run_cli("isycode", "--fails", "--pendientes").stdout
        self.assertIn("fix daemon relaunch", out)
        self.assertIn("WDA cert expired", out)
        self.assertNotIn("SteamAPI", out)
        self.assertIn("SteamAPI", self.run_cli("--open").stdout)  # all projects
        self.run_cli("close", aid, "--note", "fixed in PR 31")
        self.assertRegex((self.mem / "hub-isycode.md").read_text(), rf"@done#{aid} .*✓\d{{4}}-\d{{2}}-\d{{2}} fixed in PR 31")
        self.assertNotIn("fix daemon relaunch", self.run_cli("isycode", "--todo", ok=False).stdout)
        self.assertIn("fixed in PR 31", self.run_cli("isycode", "--done").stdout)
        self.assertEqual(self.run_cli("close", aid, ok=False).returncode, 1)  # done is not closable
        card = self.run_cli("isycode").stdout
        self.assertIn("abiertos: 0 todo · 1 fail", card)

    def test_anchor_query_without_ziggrep(self):
        self.run_cli("add", "p1", "--rule", "never push on friday")
        env = {**self.env, "PATH": "/nonexistent"}
        p = subprocess.run(["/usr/bin/env", "-i", *[f"{k}={v}" for k, v in env.items()],
                            sys.executable, str(TOOL), "p1", "--rules"], capture_output=True, text=True)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("never push on friday", p.stdout)

    def test_project_memories_leave_index_and_compact(self):
        self.save("rule-a", "--name", "Rule A", "--desc", "general rule", "--type", "feedback")
        self.save("isy-state", "--name", "Isy state", "--desc", "before hub", "--project", "isy")
        self.assertIn("isy-state.md", (self.mem / "MEMORY.md").read_text())  # no hub yet: indexed
        self.run_cli("hub", "isy", "--name", "ISy", "--desc", "the isy project")
        out = self.run_cli("compact").stdout
        self.assertIn("1 memories reached via hubs", out)
        idx = (self.mem / "MEMORY.md").read_text()
        self.assertNotIn("isy-state.md", idx)
        self.assertIn("- [Rule A](rule-a.md) — general rule", idx)
        self.assertIn("- [ISy](hub-isy.md) — the isy project", idx)
        self.assertLess(idx.index("rule-a.md"), idx.index("## Proyectos"))
        self.assertIn("[[isy-state]]", (self.mem / "hub-isy.md").read_text())
        # new project memory goes straight to the hub, general one before the projects section
        self.save("isy-more", "--name", "More", "--desc", "x", "--project", "isy")
        self.save("rule-b", "--name", "Rule B", "--desc", "y")
        idx = (self.mem / "MEMORY.md").read_text()
        self.assertNotIn("isy-more.md", idx)
        self.assertLess(idx.index("rule-b.md"), idx.index("## Proyectos"))
        self.assertIn("[[isy-more]]", (self.mem / "hub-isy.md").read_text())
        p = self.run_cli("doctor")
        self.assertNotIn("WARN", p.stdout)
        self.run_cli("archive", "isy-more")
        self.assertNotIn("[[isy-more]]", (self.mem / "hub-isy.md").read_text())

    def test_graph_neighbors(self):
        self.save("a", "--name", "A", "--desc", "d", "--project", "alpha", "--body", "uses [[b]]")
        self.save("b", "--name", "B", "--desc", "d", "--project", "beta")
        self.run_cli("hub", "alpha", "--desc", "alpha")
        self.run_cli("hub", "beta", "--desc", "beta")
        self.assertIn("vecinos (grafo por [[links]]): beta(1)", self.run_cli("alpha").stdout)
        out = self.run_cli("graph", "b").stdout
        self.assertIn("← a (alpha)", out)
        self.assertIn("a: → b (beta)", self.run_cli("graph", "alpha").stdout)

    # ---- bank resolution must never depend on the cwd (@fail#1d08) ----

    def _lone_copy(self) -> Path:
        """A copy of the tool outside any project: the 'repo holding this file' fallback cannot apply."""
        lone = self.home / "lone" / "agent_memory.py"
        lone.parent.mkdir(exist_ok=True)
        self._copy_tool(lone)
        return lone

    @staticmethod
    def _copy_tool(destination: Path) -> None:
        """Copy the CLI and its sibling platform adapters as one runnable unit."""
        destination.write_text(TOOL.read_text(encoding="utf-8"), encoding="utf-8")
        for name in ("isy_lock.py", "isy_proc.py", "isy_secure.py", "isy_signals.py"):
            source = TOOL.parent / name
            (destination.parent / name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")

    def _cfg_env(self, cfg: Path, project_root=None) -> dict:
        env = {k: v for k, v in self.env.items() if k != "ISYMEM_DIR"}
        env.pop("ISYMEM_PROJECT_ROOT", None)
        env["ISYMEM_CONFIG_DIR"] = str(cfg)
        if project_root is not None:
            cfg.mkdir(parents=True, exist_ok=True)
            (cfg / "config.json").write_text(json.dumps({"project_root": str(project_root), "user": "Ana"}))
        return env

    def test_unconfigured_from_any_cwd_fails_and_creates_nothing(self):
        lone = self._lone_copy()
        cfg = self.home / "cfg-empty"  # exists but no config.json
        cfg.mkdir()
        env = self._cfg_env(cfg)
        for cwd in (self.tmp.name, self.home, "/tmp"):
            before = set(self.home.rglob("*"))
            p = subprocess.run([sys.executable, str(lone), "list"], capture_output=True, text=True,
                               env=env, cwd=cwd, timeout=60)
            self.assertNotEqual(p.returncode, 0, f"cwd={cwd} should fail without configuration")
            self.assertIn("no memory bank configured", p.stderr)
            self.assertIn("Nothing was created", p.stderr)
            after = set(self.home.rglob("*"))
            self.assertEqual(before, after, f"cwd={cwd}: files were created by a read command")
            self.assertFalse((Path(cwd) / "docs" / "agent" / "memory").exists(),
                             f"cwd={cwd}: a bank was silently created in the cwd")
            self.assertFalse((self.home / ".claude" / "projects").exists(), f"cwd={cwd}: ~/.claude/projects created")

    def test_configured_project_resolves_same_bank_from_every_cwd(self):
        lone = self._lone_copy()
        proj = self.home / "work" / "Shared.Proj"
        cfg = self.home / "cfg"
        env = self._cfg_env(cfg, project_root=proj)
        bank = self.home / ".claude" / "projects" / re.sub(r"[^A-Za-z0-9]", "-", str(proj)) / "memory"
        # seed the bank from the project itself (the project dir need not exist yet; cwd is the home)
        p = subprocess.run([sys.executable, str(lone), "save", "one", "--name", "One", "--desc", "d"],
                           capture_output=True, text=True, env=env, cwd=str(self.home), timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertTrue((bank / "one.md").is_file())
        other_repo = self.home / "other-repo"
        other_repo.mkdir()
        for cwd in ("/tmp", str(other_repo), str(self.home), str(proj)):
            p = subprocess.run([sys.executable, str(lone), "show", "one"], capture_output=True, text=True,
                               env=env, cwd=cwd, timeout=60)
            self.assertEqual(p.returncode, 0, f"cwd={cwd}: {p.stderr}")
            shown = p.stdout.splitlines()[0].removeprefix("# File: ")
            self.assertEqual(Path(shown).resolve(), (bank / "one.md").resolve(), f"cwd={cwd}: not the configured bank")
            self.assertFalse((other_repo / "docs").exists(), f"cwd={cwd}: wrote into an unrelated repo")
        doc = subprocess.run([sys.executable, str(lone), "doctor"], capture_output=True, text=True,
                             env=env, cwd="/tmp", timeout=60)
        self.assertIn("Resolved via     : config", doc.stdout)
        self.assertIn(str(bank), doc.stdout)

    def test_repo_fallback_only_when_bank_already_exists(self):
        # A copy inside <repo>/tools/ whose repo has NO bank yet must not become a bank by itself.
        repo = self.home / "repo-without-bank"
        (repo / "tools").mkdir(parents=True)
        tool = repo / "tools" / "agent_memory.py"
        self._copy_tool(tool)
        cfg = self.home / "cfg-none"  # does not exist at all
        env = self._cfg_env(cfg)
        p = subprocess.run([sys.executable, str(tool), "list"], capture_output=True, text=True,
                           env=env, cwd=str(repo), timeout=60)
        self.assertNotEqual(p.returncode, 0)
        self.assertFalse((repo / "docs").exists(), "fallback created a bank in a repo that had none")
        # Once the bank exists (e.g. created by an explicitly configured run), the fallback finds it.
        (repo / "docs" / "agent" / "memory").mkdir(parents=True)
        (repo / "docs" / "agent" / "memory" / "x.md").write_text(
            "---\nname: x\ndescription: \"d\"\nmetadata:\n  type: project\n  project: p\n---\nbody\n")
        p = subprocess.run([sys.executable, str(tool), "show", "x"], capture_output=True, text=True,
                           env=env, cwd="/tmp", timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertIn("body", p.stdout)
        doc = subprocess.run([sys.executable, str(tool), "doctor"], capture_output=True, text=True,
                             env=env, cwd="/tmp", timeout=60)
        self.assertIn("Resolved via     : repo containing this file", doc.stdout)

    def test_env_dir_override_beats_config_and_reports_it(self):
        lone = self._lone_copy()
        proj = self.home / "work" / "P"
        env = self._cfg_env(self.home / "cfg", project_root=proj)
        env["ISYMEM_DIR"] = str(self.mem)
        self.run_cli("save", "z", "--name", "Z", "--desc", "d", env=env)
        doc = subprocess.run([sys.executable, str(lone), "doctor"], capture_output=True, text=True,
                             env=env, cwd="/tmp", timeout=60)
        self.assertIn("Resolved via     : env ISYMEM_DIR", doc.stdout)
        self.assertIn(str(self.mem.resolve()), doc.stdout)

    def test_bootstrap_compact_prevents_truncation_and_backs_up(self):
        # Create a large MEMORY.md (>2400 B) with hubs + general rules.
        self.run_cli("hub", "alpha", "--name", "Alpha", "--desc", "Alpha project")
        self.run_cli("hub", "beta", "--name", "Beta", "--desc", "Beta project")
        for i in range(25):
            self.save(f"rule-{i:02d}", "--name", f"Rule {i:02d}",
                      "--desc", f"Detailed general rule number {i:02d} with extra context padding to exceed inline budget")
        gem_dir = self.home / ".gemini"
        gem_dir.mkdir(parents=True)
        gem_file = gem_dir / "GEMINI.md"
        # Seed oversized >24KB GEMINI.md with handoff + isymem + rtk blocks
        gem_file.write_text(
            "<!-- agy-dash:handoff begin -->\n# Handoff\n<!-- agy-dash:handoff end -->\n\n"
            "<!-- isymem:setup begin -->\n" + ("x" * 25000) + "\n<!-- isymem:setup end -->\n\n"
            "<!-- rtk:setup begin -->\n# RTK\n<!-- rtk:setup end -->\n",
            encoding="utf-8",
        )
        # Before sync: bootstrap --check must flag TRUNCATION_RISK (exit 1)
        chk_before = self.run_cli("bootstrap", "--check", "--json", ok=False)
        self.assertNotEqual(chk_before.returncode, 0)
        data_before = json.loads(chk_before.stdout)
        self.assertFalse(data_before["ok"])
        agy_before = next(t for t in data_before["targets"] if t["label"] == "agy/gemini")
        self.assertGreater(agy_before["truncated_bytes"], 0)

        # Sync with explicit backup dir: shrinks well below 8 KiB, preserves handoff & rtk, writes SHA-256 manifest
        bdir = self.home / "backups"
        synced = self.run_cli("bootstrap", "--sync", "--backup-dir", str(bdir), "--json")
        data_after = json.loads(synced.stdout)
        self.assertTrue(data_after["ok"])
        agy_after = next(t for t in data_after["targets"] if t["label"] == "agy/gemini")
        self.assertEqual(agy_after["truncated_bytes"], 0)
        self.assertLess(agy_after["bytes"], 8192)
        self.assertIn("agy-dash:handoff", agy_after["blocks"])
        self.assertIn("rtk:setup", agy_after["blocks"])
        self.assertIn("isymem:setup", agy_after["blocks"])
        manifest = json.loads((bdir / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(len(manifest["files"]), 1)
        self.assertEqual(manifest["files"][0]["sha256"], agy_before["sha256"])

    def test_bootstrap_syncs_isolated_agy_account_slots_and_detects_duplicates(self):
        self.run_cli("hub", "isymcp", "--name", "ISyMCP", "--desc", "MCP hub")
        root_gem = self.home / ".gemini" / "GEMINI.md"
        root_gem.parent.mkdir(parents=True)
        root_gem.write_text("<!-- isymem:setup begin -->\nold\n<!-- isymem:setup end -->\n", encoding="utf-8")
        slot_a = self.home / ".gemini" / "antigravity-cli" / "accounts" / "danny" / "home" / ".gemini" / "GEMINI.md"
        slot_a.parent.mkdir(parents=True)
        slot_a.write_text("<!-- isymem:setup begin -->\nold\n<!-- isymem:setup end -->\n", encoding="utf-8")
        slot_dup = self.home / ".gemini" / "antigravity-cli" / "accounts" / "bad" / "home" / ".gemini" / "GEMINI.md"
        slot_dup.parent.mkdir(parents=True)
        slot_dup.write_text(
            "<!-- rtk:setup begin -->\na\n<!-- rtk:setup end -->\n"
            "<!-- rtk:setup begin -->\nb\n<!-- rtk:setup end -->\n"
            "<!-- isymem:setup begin -->\nold\n<!-- isymem:setup end -->\n",
            encoding="utf-8",
        )
        res = self.run_cli("bootstrap", "--check", "--json", ok=False)
        data = json.loads(res.stdout)
        labels = [t["label"] for t in data["targets"]]
        self.assertIn("agy:danny", labels)
        bad = next(t for t in data["targets"] if t["label"] == "agy:bad")
        self.assertIn("rtk:setup", bad["duplicates"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
