# Aceptación — completar en el repo destino

Proyecto: ISyMem (isymem / hive)
Commit de baseline: el clon local tras el autosync, antes de los cambios de paridad
Origen: Linux (POSIX) → Destino: Windows nativo (`win32`, CPython 3.12)
Procedencia de plantillas: `CrossPlatform-Parity/templates/PARITY_ACCEPTANCE.md`

## Adaptaciones (contrato + adaptador, sin duplicar el producto)

1. `isy_lock.py`. Contrato de bloqueo consultivo: `exclusive_lock(fh)` /
   `release_lock(fh)`. POSIX usa `fcntl.flock`; Windows usa `msvcrt.locking`
   sobre el byte 0 del fichero de lock, que es el bloqueo consultivo equivalente.
   Antes `agent_memory` importaba `fcntl` y no arrancaba en Windows.
2. `isy_signals.py`. Contrato `SIGKILL` / `kill_signal(pid)`: en Windows no existe
   SIGKILL, se usa `CTRL_BREAK_EVENT` y, si no procede, `TerminateProcess`
   (via `taskkill`), manteniendo la semántica "muere sin limpiar".
3. `isy_proc.py`. Contratos de hechos de proceso (`proc_ppid`, `proc_starttime`,
   `proc_names`, `proc_boot_id`, `proc_uid`, `proc_home`). POSIX lee `/proc`;
   Windows usa `NtQueryInformationProcess` (ctypes) para el ppid, CIM
   (`Get-CimInstance`) para hora de creación y línea de comandos, el registro de
   Windows para el boot id, y un uid estable por usuario. Sin esto, la comprobación
   de "el pid debe ser ancestro" y la defensa contra reutilización de pids no
   funcionaban en Windows.
4. `isy_secure.py`. Contrato de privacidad (`harden_dir`, `harden_file`): POSIX
   `chmod 0700/0600`; Windows aplica una DACL explícita que sólo concede al
   usuario actual (`icacls /inheritance:r /grant:r`). Es la misma garantía, no una
   degradación: si no se puede aplicar, el fichero queda inaccesible en vez de
   legible por otros.
5. `HOME` se resuelve con `isy_proc.proc_home()` en `agent_memory.py` e
   `isymem_hive.py`: `Path.home()` en Windows ignora la variable `HOME`, lo que
   hacía que los tests y los overrides escribieran en el perfil real del usuario.
6. `isymem_hive.py` usa los adaptadores de lock/señales/procesos en lugar de
   `fcntl`, `os.getuid`, `/proc` y `AF_UNIX` cuando el sistema lo requiere.
7. `test_isymem_hive.py`: las aserciones de privacidad comprueban la garantía
   nativa de cada sistema (bits POSIX o DACL sin grupos compartidos), y el
   payload del caso 14 recupera el carácter de control U+202E que había quedado
   corrupto (mojibake) en el historial, para que el saneador se ejerza de verdad.

## Resultados

`python -m pytest -q test_isymem_hive.py` → **16 passed, 3 skipped**.
Antes: 18 failed, 1 passed.

| Caso/contrato | Windows nativo | Evidencia |
| --- | --- | --- |
| Bloqueo consultivo entre procesos | DEMONSTRATED | `isy_lock.py` (msvcrt) |
| Matar proceso "sucio" sin limpiar | DEMONSTRATED | `isy_signals.py` |
| `--pid` ancestro / reutilización de pid | DEMONSTRATED | `isy_proc.py` (NtQueryInformationProcess) |
| Ficheros privados (ACL) | DEMONSTRATED | `isy_secure.py` + `_assert_private` |
| `HOME` respetado | DEMONSTRATED (corregido) | `proc_home()` |
| Cuerpo de mensaje inerte en terminal | DEMONSTRATED (corregido) | test 14, U+202E saneado |
| Transporte de notificación | **UNAVAILABLE** | ver abajo |

Restricciones de seguridad que no pueden degradarse: el transporte de
notificación usa `AF_UNIX` + `SO_PEERCRED` para demostrar que el peer es el mismo
usuario. Windows no tiene sockets Unix ni `SO_PEERCRED`. Los tres escenarios que
dependen del transporte quedan `skip` con motivo explícito (no se simula un
transporte sin comprobación de identidad, que sería una degradación).

Veredicto: **PARTIAL** — todas las capacidades de proceso, bloqueo, señales y
privacidad tienen adaptador Windows con la misma garantía; el transporte de
notificación requiere un adaptador que mantenga la verificación de peer.