#!/usr/bin/env python3
"""Destination contract for isymem save/add: visibility != persistence.

Run: python3 test_destination_contract.py
Every test uses throwaway banks under a temp dir (HOME, XDG_DATA_HOME and the
project root are all inside it). The real shared memory is never touched.
Persistent-root tests place banks under $HOME (not /tmp) on purpose: the test
harness itself lives in /tmp, so ephemeral checks must use the non-tmp layout.
"""
from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

TOOL = Path(__file__).resolve().parent / "agent_memory.py"


class DestinationContractTest(unittest.TestCase):
    def setUp(self):
        # Base under ~/.cache, NOT /tmp: otherwise every "persistent" bank would be ephemeral by construction.
        cache = Path.home() / ".cache"
        cache.mkdir(parents=True, exist_ok=True)
        self.tmp = tempfile.TemporaryDirectory(dir=cache, prefix="isymem-dest-test-")
        self.base = Path(os.path.realpath(self.tmp.name))
        self.home = self.base / "home"
        self.home.mkdir()
        self.xdg = self.base / "xdg"
        self.xdg.mkdir()
        self.state = self.base / "state"
        self.env = {
            **{k: v for k, v in os.environ.items() if not k.startswith("ISYMEM_")},
            "HOME": str(self.home),
            "XDG_DATA_HOME": str(self.xdg),
            "ISYMEM_CONFIG_DIR": str(self.base / "config"),
            "ISYMEM_STATE_DIR": str(self.state),
            "ISYMEM_AUTHOR": "test_agent",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        self.env.pop("ISYMEM_SYNC_TARGETS", None)

    def tearDown(self):
        self.tmp.cleanup()

    def cli(self, *args, env=None, ok=True):
        p = subprocess.run([sys.executable, str(TOOL), *args], capture_output=True, text=True,
                           env=env or self.env, timeout=60)
        if ok is True:
            self.assertEqual(p.returncode, 0, f"{args}\nstdout={p.stdout}\nstderr={p.stderr}")
        return p

    def agent_bank(self, agent="chatgpt"):
        bank = self.xdg / "isymem" / "agents" / agent / "bank"
        bank.mkdir(parents=True)
        return bank

    def shared_bank(self):
        """A project root whose docs/agent/memory is the shared bank (ISYMEM_PROJECT_ROOT)."""
        proj = self.base / "proj"
        (proj / "docs" / "agent").mkdir(parents=True)
        bank = self.base / "shared-bank"
        bank.mkdir()
        (proj / "docs" / "agent" / "memory").symlink_to(bank)
        self.env["ISYMEM_PROJECT_ROOT"] = str(proj)
        return bank

    def save_args(self, slug="intent-gus", *extra):
        return ("save", slug, "--name", "Intent GUS", "--desc", "hipótesis de prueba",
                "--project", "intent-gus", "--type", "project", "--body", "cuerpo", *extra)

    # 1. Incident reproduction: a project note in an agent bank is private, and the write says so.
    def test_project_note_in_agent_bank_warns_and_stays_private(self):
        bank = self.agent_bank()
        self.env["ISYMEM_DIR"] = str(bank)
        p = self.cli(*self.save_args(), ok=True)
        self.assertIn("WARN DESTINATION_NOT_SHARED", p.stderr)
        self.assertIn("visibility=agent_private", p.stdout)
        self.assertIn("discoverable_by_others=no", p.stdout)
        self.assertIn("persistence=persistent", p.stdout)
        self.assertTrue((bank / "intent-gus.md").is_file(), "backward compatible: the note is still written")

    # 2. Explicit contract: --destination shared refuses a private bank and writes nothing.
    def test_expect_shared_refuses_private_bank_and_writes_nothing(self):
        bank = self.agent_bank()
        self.env["ISYMEM_DIR"] = str(bank)
        p = self.cli(*self.save_args("intent-gus", "--destination", "shared"), ok=False)
        self.assertEqual(p.returncode, 3)
        self.assertIn("DESTINATION_MISMATCH expected=shared actual=agent_private", p.stderr)
        self.assertFalse((bank / "intent-gus.md").exists())
        self.assertFalse((bank / "MEMORY.md").exists())

    # 3. Shared bank: explicit shared writes and reports discoverability.
    def test_shared_bank_with_expect_shared_is_discoverable(self):
        shared = self.shared_bank()
        self.env["ISYMEM_DIR"] = str(shared)
        p = self.cli(*self.save_args("intent-gus", "--destination", "shared"))
        self.assertIn("visibility=shared", p.stdout)
        self.assertIn("discoverable_by_others=yes", p.stdout)
        self.assertNotIn("WARN DESTINATION_NOT_SHARED", p.stderr)
        self.assertIn("(intent-gus.md)", (shared / "MEMORY.md").read_text())

    # 4. --destination private refuses to write into the shared bank.
    def test_expect_private_refuses_shared_bank(self):
        shared = self.shared_bank()
        self.env["ISYMEM_DIR"] = str(shared)
        p = self.cli(*self.save_args("intent-gus", "--destination", "private"), ok=False)
        self.assertEqual(p.returncode, 3)
        self.assertIn("expected=private actual=shared", p.stderr)
        self.assertFalse((shared / "intent-gus.md").exists())

    # 5. Anchors (add) in a private bank also carry the warning.
    def test_anchor_in_agent_bank_warns(self):
        bank = self.agent_bank()
        self.env["ISYMEM_DIR"] = str(bank)
        p = self.cli("add", "intent-gus", "--todo", "revisar ISyInfer", ok=True)
        self.assertIn("WARN DESTINATION_NOT_SHARED", p.stderr)
        self.assertIn("visibility=agent_private", p.stdout)

    # 6. Ephemeral: a bank under a real temp root is flagged, even though the write succeeds.
    def test_temp_root_bank_is_ephemeral(self):
        bank = Path(tempfile.mkdtemp(prefix="isymem-eph-"))
        try:
            self.env["ISYMEM_DIR"] = str(bank)
            p = self.cli(*self.save_args("eph", "--type", "reference"), ok=True)
            self.assertIn("WARN DESTINATION_EPHEMERAL", p.stderr)
            self.assertIn("persistence=ephemeral", p.stdout)
        finally:
            shutil.rmtree(bank, ignore_errors=True)

    # 7. Symlink canonicalization: a persistent-looking path that points into a temp root is ephemeral.
    def test_symlink_into_temp_root_is_ephemeral(self):
        tmp_target = Path(tempfile.mkdtemp(prefix="isymem-link-"))
        link = self.base / "looks-persistent"
        link.symlink_to(tmp_target)
        try:
            self.env["ISYMEM_DIR"] = str(link)
            p = self.cli(*self.save_args("via-link", "--type", "reference"), ok=True)
            self.assertIn("persistence=ephemeral", p.stdout)
        finally:
            shutil.rmtree(tmp_target, ignore_errors=True)

    # 8. No substring matching: a persistent bank whose name contains "tmp" is NOT ephemeral.
    def test_tmp_substring_in_name_is_not_ephemeral(self):
        bank = self.base / "home" / ".local" / "share" / "tmp-notes-bank"
        bank.mkdir(parents=True)
        self.env["ISYMEM_DIR"] = str(bank)
        p = self.cli(*self.save_args("keep", "--type", "reference"), ok=True)
        self.assertIn("persistence=persistent", p.stdout)
        self.assertNotIn("DESTINATION_EPHEMERAL", p.stderr)

    # 9. Adversarial cross-visibility: a shared receipt never claims discoverability for a private bank,
    #    and a private note with the same slug does not overwrite or leak into the shared bank.
    def test_same_slug_in_private_and_shared_does_not_cross(self):
        shared = self.shared_bank()
        private = self.agent_bank()
        self.env["ISYMEM_DIR"] = str(private)
        self.cli(*self.save_args("intent-gus"))
        self.env["ISYMEM_DIR"] = str(shared)
        self.cli(*self.save_args("intent-gus", "--destination", "shared"))
        self.assertTrue((private / "intent-gus.md").is_file())
        self.assertTrue((shared / "intent-gus.md").is_file())
        self.assertNotEqual((private / "intent-gus.md").read_text(), (shared / "intent-gus.md").read_text())


if __name__ == "__main__":
    unittest.main()
