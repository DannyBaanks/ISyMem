"""Cross-platform advisory file lock for ISyMem (CrossPlatform-Parity contract).

Contract:
  ``exclusive_lock(fh)``    serialize writers (read-modify-write of MEMORY.md).
  ``release_lock(fh)``      release it. The lock is advisory and per-process.

Adapters:
  * POSIX: ``fcntl.flock`` (LOCK_EX / LOCK_UN).
  * Windows: ``msvcrt.locking`` over byte 0 of the lock file, the closest
    advisory lock; ``OSError`` is mapped to the same failure mode a POSIX
    lock raises, so the product logic does not branch per OS.
"""
from __future__ import annotations

import sys

if sys.platform == "win32":
    import msvcrt

    def exclusive_lock(fh) -> None:
        fh.seek(0)
        msvcrt.locking(fh.fileno(), msvcrt.LK_LOCK, 1)

    def release_lock(fh) -> None:
        try:
            fh.seek(0)
            msvcrt.locking(fh.fileno(), msvcrt.LK_UNLCK, 1)
        except OSError:
            pass
else:
    import fcntl

    def exclusive_lock(fh) -> None:
        fcntl.flock(fh, fcntl.LOCK_EX)

    def release_lock(fh) -> None:
        fcntl.flock(fh, fcntl.LOCK_UN)