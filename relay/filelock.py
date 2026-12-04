"""One-byte, non-blocking file lock that works on Windows (msvcrt) and macOS/Linux (fcntl).

Same semantics everywhere: try_lock(handle) raises OSError at once if another handle (this process or another)
holds the lock; unlock(handle) releases it. The OS frees the lock if the process dies. Python standard library only."""
from __future__ import annotations

import sys

if sys.platform == "win32":
    import msvcrt

    def try_lock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)

    def unlock(handle) -> None:
        handle.seek(0)
        msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
else:
    import fcntl

    def try_lock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)   # BlockingIOError (an OSError) if held

    def unlock(handle) -> None:
        fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
