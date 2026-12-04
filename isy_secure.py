"""Cross-platform private-path hardening for ISyMem (CrossPlatform-Parity).

Contract:
  ``harden_dir(path)``   private directory: only the current account may access it.
  ``harden_file(path)``  private file: only the current account may access it.
  ``private_file_mode``  the mode bits a newly created file must keep on POSIX.

Adapters:
  * POSIX: ``os.chmod`` with 0o700/0o600 (unchanged guarantee).
  * Windows: no POSIX bits exist in ``st_mode``; the same guarantee is delivered
    with an explicit DACL that grants only the current user (and SYSTEM for the
    file owner) full control, via ``icacls``. Applied after the file/dir exists,
    because the mode bits are only meaningful at creation time.

The security guarantee never degrades: if the ACL cannot be applied, the caller
gets an exception instead of a silently world-readable file.
"""
from __future__ import annotations

import subprocess
import sys

if sys.platform == "win32":
    def _current_user() -> str:
        """DOMAIN\\user of the running account, or the bare user name."""
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command",
                 "$env:USERDOMAIN + '\\' + $env:USERNAME"],
                capture_output=True,
                text=True,
                timeout=15,
            ).stdout.strip()
            if out:
                return out
        except (OSError, subprocess.SubprocessError):
            pass
        import getpass

        return getpass.getuser()

    def _icacls(path: str, *, inherit: bool) -> None:
        # /inheritance:r drops the often-too-permissive inherited rights; the
        # explicit grant keeps only the current account. Raises on failure: a
        # silently world-readable state is never acceptable here.
        user = _current_user()
        rights = f"{user}:(OI)(CI)F" if inherit else f"{user}:F"
        subprocess.run(
            ["icacls", path, "/inheritance:r", "/grant:r", rights],
            capture_output=True,
            text=True,
            timeout=30,
            check=True,
        )

    def harden_file(path) -> None:
        _icacls(str(path), inherit=False)

    def harden_dir(path) -> None:
        _icacls(str(path), inherit=True)

    def private_file_mode() -> int:
        # No POSIX bits on Windows; the ACL is the guarantee.
        return 0
else:
    def harden_file(path) -> None:
        import os

        os.chmod(path, 0o600)

    def harden_dir(path) -> None:
        import os

        os.chmod(path, 0o700)

    def private_file_mode() -> int:
        return 0o600