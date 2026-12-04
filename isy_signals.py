"""Cross-platform signal adapter for ISyMem (CrossPlatform-Parity contract).

Contract:
  ``kill_signal(pid)``    hard-kills a child process on the current OS.
  ``SIGKILL``             the equivalent of the POSIX SIGKILL for this host.

Adapters:
  * POSIX: ``os.kill(pid, signal.SIGKILL)``.
  * Windows: no SIGKILL; ``taskkill /F`` uses ``TerminateProcess`` semantics,
    preserving the guarantee ("dies without cleanup").

Kept as its own module so the product keeps one behaviour and the system
specifics stay isolated, with no duplicated product logic.
"""
from __future__ import annotations

import os
import signal
import sys

if sys.platform == "win32":
    SIGKILL = getattr(signal, "SIGTERM", signal.SIGBREAK)
else:
    SIGKILL = signal.SIGKILL


def kill_signal(pid: int) -> None:
    """Hard-kill ``pid``: SIGKILL on POSIX, equivalent termination on Windows."""
    if sys.platform != "win32":
        os.kill(pid, SIGKILL)
        return
    # CTRL_BREAK_EVENT is cooperative and can run cleanup handlers; it is not
    # equivalent to SIGKILL. taskkill /F uses TerminateProcess semantics.
    import subprocess

    result = subprocess.run(
        ["taskkill", "/PID", str(pid), "/T", "/F"],
        capture_output=True,
        text=True,
        check=False,
    )
    if result.returncode:
        raise OSError(result.stderr.strip() or f"taskkill failed for pid {pid}")


def send_kill(proc) -> None:
    """Send the platform kill signal to a ``subprocess`` object."""
    import subprocess

    if isinstance(proc, subprocess.Popen):
        if sys.platform == "win32":
            proc.kill()
            return
    proc.send_signal(SIGKILL)
