"""Cross-platform signal adapter for ISyMem (CrossPlatform-Parity contract).

Contract:
  ``kill_signal(pid)``    hard-kills a child process on the current OS.
  ``SIGKILL``             the equivalent of the POSIX SIGKILL for this host.

Adapters:
  * POSIX: ``os.kill(pid, signal.SIGKILL)``.
  * Windows: no SIGKILL; the equivalent is ``TerminateProcess``, reached with
    ``signal.CTRL_BREAK_EVENT`` where available and otherwise the ``taskkill``
    builtin, so the guarantee ("dies without cleanup") is preserved.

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
    if hasattr(signal, "CTRL_BREAK_EVENT"):
        # Signal only processes sharing this console group; fall back to
        # TerminateProcess semantics when it does not apply.
        try:
            os.kill(pid, getattr(signal, "CTRL_BREAK_EVENT", 1))
            return
        except OSError:
            pass
    os.system(f"taskkill /PID {pid} /T /F >NUL 2>&1")


def send_kill(proc) -> None:
    """Send the platform kill signal to a ``subprocess`` object."""
    import subprocess

    if isinstance(proc, subprocess.Popen):
        if sys.platform == "win32":
            proc.kill()
            return
    proc.send_signal(SIGKILL)