"""Cross-platform advisory file lock for ISyMem (CrossPlatform-Parity contract).

Contract:
  ``exclusive_lock(fh)``    serialize writers (read-modify-write of MEMORY.md).
  ``release_lock(fh)``      release it. The lock is advisory and per-process.
  ``bank_directory_lock(path)``    serialize all writers to the same bank.

Adapters:
  * POSIX: ``fcntl.flock`` (LOCK_EX / LOCK_UN).
  * Windows: ``msvcrt.locking`` over byte 0 of the lock file, the closest
    advisory lock; ``OSError`` is mapped to the same failure mode a POSIX
    lock raises, so the product logic does not branch per OS.
"""
from __future__ import annotations

import os
import sys
from contextlib import contextmanager
from pathlib import Path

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

    @contextmanager
    def bank_directory_lock(path: Path):
        # Windows byte-range locks need a file. Keep it in the bank so that all
        # state directories share it, and leave it in place for waiting writers.
        with (path / ".isymem-bank.lock").open("a+b") as fh:
            exclusive_lock(fh)
            try:
                yield
            finally:
                release_lock(fh)
else:
    import fcntl

    def exclusive_lock(fh) -> None:
        fcntl.flock(fh, fcntl.LOCK_EX)

    def release_lock(fh) -> None:
        fcntl.flock(fh, fcntl.LOCK_UN)

    @contextmanager
    def bank_directory_lock(path: Path):
        # The directory inode is also locked by the POSIX bridge. It survives
        # atomic replacements of MEMORY.md and is the same through all aliases.
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            exclusive_lock(fd)
            yield
        finally:
            os.close(fd)
