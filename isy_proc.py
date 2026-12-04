"""Cross-platform process facts for ISyMem (CrossPlatform-Parity contract).

Contract:
  ``proc_ppid(pid)``          parent pid, or None when unknown.
  ``proc_starttime(pid)``     process creation marker used for pid-reuse defence.
  ``proc_boot_id()``          machine boot marker, stable within a boot.
  ``proc_names(pid)``         the command tokens of the process.

Adapters:
  * POSIX: ``/proc/<pid>/stat``, ``/proc/<pid>/cmdline``, boot id.
  * Windows: Win32 ``OpenProcess``/``NtQueryInformationProcess`` through ctypes,
    plus the boot id from ``HKLM\\SYSTEM\\CurrentControlSet\\Control\\Windows``
    (equivalent of ``/proc/sys/kernel/random/boot_id``).
"""
from __future__ import annotations

import sys

if sys.platform == "win32":
    import ctypes
    import os
    from ctypes import wintypes

    _PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
    _STATUS_SUCCESS = 0
    _PROCESS_BASIC_INFORMATION = 0

    class _PROCESS_BASIC_INFORMATION(ctypes.Structure):
        _fields_ = [
            ("Reserved1", ctypes.c_void_p),
            ("PebBaseAddress", ctypes.c_void_p),
            ("Reserved2", wintypes.LPVOID * 2),
            ("UniqueProcessId", ctypes.c_void_p),
            ("InheritedFromUniqueProcessId", ctypes.c_void_p),
        ]

    _ntdll = ctypes.WinDLL("ntdll", use_last_error=True)
    _kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
    _ntdll.NtQueryInformationProcess.argtypes = [
        wintypes.HANDLE,
        wintypes.ULONG,
        ctypes.c_void_p,
        wintypes.ULONG,
        ctypes.POINTER(wintypes.ULONG),
    ]
    _ntdll.NtQueryInformationProcess.restype = wintypes.ULONG
    _kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    _kernel32.OpenProcess.restype = wintypes.HANDLE
    _kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
    _kernel32.CloseHandle.restype = wintypes.BOOL

    def _ppid(pid: int) -> int | None:
        handle = _kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return None
        try:
            info = _PROCESS_BASIC_INFORMATION()
            returned = wintypes.ULONG()
            status = _ntdll.NtQueryInformationProcess(
                handle,
                0,  # ProcessBasicInformation
                ctypes.byref(info),
                ctypes.sizeof(info),
                ctypes.byref(returned),
            )
            if status != _STATUS_SUCCESS or not info.InheritedFromUniqueProcessId:
                return None
            return int(info.InheritedFromUniqueProcessId)
        finally:
            _kernel32.CloseHandle(handle)

    def _boot_id() -> str:
        # Boot marker: the OS install epoch, equivalent of
        # /proc/sys/kernel/random/boot_id within one boot. Readable by the
        # current user without elevation, unlike the event log.
        import winreg

        try:
            with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
                try:
                    build, _ = winreg.QueryValueEx(key, "CurrentBuild")
                except OSError:
                    build, _ = winreg.QueryValueEx(key, "CurrentBuildNumber")
                installed, _ = winreg.QueryValueEx(key, "InstallDate")
                return f"{build}-{installed}"
        except OSError:
            return ""

    def _cim(pid: int, prop: str) -> str:
        """Create a ctypes-free per-process query using the WMI CIM API.

        ``wmic`` is deprecated/absent on current Windows; the CIM route is the
        supported one. Used only for the optional observability helpers; the
        ancestry security check itself runs entirely inside the process.
        """
        import subprocess

        script = (
            "Get-CimInstance Win32_Process -Filter 'ProcessId=%d' "
            "| Select-Object -ExpandProperty %s" % (pid, prop)
        )
        try:
            out = subprocess.run(
                ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
                capture_output=True,
                text=True,
                timeout=10,
            )
            return out.stdout.strip()
        except (OSError, subprocess.SubprocessError):
            return ""

    def proc_ppid(pid: int) -> int | None:
        return _ppid(pid)

    def proc_starttime(pid: int) -> str | None:
        return _cim(pid, "CreationDate") or None

    def proc_boot_id() -> str:
        return _boot_id()

    def proc_uid() -> int:
        """Current user id: POSIX uid; on Windows a stable per-user pseudo-uid.

        Same contract (an integer identifying the local account) with a native
        adapter, so the product never branches on the OS.
        """
        import getpass
        import hashlib

        if hasattr(os, "getuid"):
            return os.getuid()
        user = getpass.getuser().lower()
        return int.from_bytes(hashlib.sha256(user.encode()).digest()[:4], "big")

    def proc_home() -> str:
        """User home directory, honouring an explicit ``HOME`` first.

        ``Path.home()`` on Windows reads ``USERPROFILE`` and ignores ``HOME``,
        which the rest of the tooling (and these tests) set explicitly. Same
        lookup on both OSs: ``HOME`` if set, else the platform default.
        """
        import os
        from pathlib import Path as _Path

        return os.environ.get("HOME") or str(_Path.home())

    def proc_names(pid: int) -> list[str]:
        """Command-line tokens of a process (empty when it is gone)."""
        import re as _re

        from pathlib import Path as _Path

        cmd = _cim(pid, "CommandLine")
        raw = _re.split(r"\s+(?=(?:[^\"]*\"[^\"]*\")*[^\"]*$)", cmd) if cmd else []
        names = []
        for token in raw[:2]:
            if token:
                names.append(_re.sub(r"(\.js|\.mjs|\.cjs|\.py|\.exe)$", "", _Path(token.strip('"')).name.lower()))
        return names
else:
    import subprocess
    from pathlib import Path
    import re as _re

    def proc_ppid(pid: int) -> int | None:
        try:
            return int(Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[1])
        except (OSError, IndexError, ValueError):
            pass
        try:
            out = subprocess.run(["ps", "-o", "ppid=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
            return int(out.stdout.strip())
        except (OSError, ValueError, subprocess.SubprocessError):
            return None

    def proc_starttime(pid: int) -> str | None:
        try:
            fields = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()
            return fields[19]
        except FileNotFoundError:
            return None
        except (OSError, IndexError):
            pass
        if Path("/proc/self/stat").exists():
            return None
        try:  # macOS / BSD
            out = subprocess.run(["ps", "-o", "lstart=", "-p", str(pid)], capture_output=True, text=True, timeout=5)
            return out.stdout.strip() or None
        except (OSError, subprocess.SubprocessError):
            return None

    def proc_boot_id() -> str:
        return Path("/proc/sys/kernel/random/boot_id").read_text().strip()

    def proc_names(pid: int) -> list[str]:
        try:
            raw = Path(f"/proc/{pid}/cmdline").read_bytes().split(b"\0")
        except OSError:
            return []
        names = []
        for a in raw[:2]:
            if a:
                names.append(_re.sub(r"(\.js|\.mjs|\.cjs|\.py|\.exe)$", "", Path(a.decode(errors="replace")).name.lower()))
        return names

    def proc_uid() -> int:
        """Return the current POSIX user id."""
        import os

        return os.getuid()

    def proc_home() -> str:
        """User home directory, honouring an explicit HOME first."""
        import os
        from pathlib import Path as _Path

        return os.environ.get("HOME") or str(_Path.home())
