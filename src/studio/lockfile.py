"""File-based lock to prevent concurrent studio runs.

Stores ``hostname:pid`` so stale-lock detection works across containers
sharing the same volume — checking only the PID would otherwise treat
the new container's PID 1 as proof that the prior container's PID 1
is still alive.
"""

from __future__ import annotations

import logging
import os
import socket
from pathlib import Path
from typing import Callable, Optional

logger = logging.getLogger(__name__)


def _proc_start_time(pid: int) -> Optional[int]:
    """Start time of ``pid`` in clock ticks since boot (Linux /proc), or None."""
    try:
        stat = Path(f"/proc/{pid}/stat").read_text()
        # Field 22; split after the ")" closing the command name, which may hold spaces.
        return int(stat.rsplit(")", 1)[1].split()[19])
    except (OSError, IndexError, ValueError):
        return None


class StudioLock:
    """File lock keyed on hostname + PID + process start time.

    The start time matters after a container stop/start: the hostname is
    unchanged and the old owner's PID (usually 1) is reused by the new
    container's entrypoint, so "same host, PID alive" alone would keep the
    lock forever.
    """

    def __init__(
        self,
        lock_path: Path,
        start_time_of: Callable[[int], Optional[int]] = _proc_start_time,
    ) -> None:
        self.lock_path = lock_path
        self._start_time_of = start_time_of

    def acquire(self) -> bool:
        """Try to acquire the lock. Returns False if already locked."""
        if self.lock_path.exists():
            if self._is_stale():
                logger.warning("Breaking stale lock (dead PID or different host)")
                self.release()
            else:
                host, pid = self._read_owner()
                logger.info("Lock held by %s:%s, skipping this run", host, pid)
                return False

        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        pid = os.getpid()
        start = self._start_time_of(pid)
        owner = f"{socket.gethostname()}:{pid}"
        self.lock_path.write_text(owner if start is None else f"{owner}:{start}")
        return True

    def release(self) -> None:
        """Release the lock."""
        try:
            self.lock_path.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Failed to release lock: %s", e)

    def _is_stale(self) -> bool:
        """Lock is stale if owner is on a different host or has died here."""
        host, pid = self._read_owner()
        if host is None or pid is None:
            return True
        if host != socket.gethostname():
            # Lock from another container — we can't see its processes,
            # so we can't verify liveness. Treat as stale; if the other
            # container is genuinely active, its run will recover via
            # the calendar's stuck-detector.
            return True
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return True
        except PermissionError:
            pass
        # PID is alive, but it may be a different process reusing the number.
        recorded = self._read_start()
        current = self._start_time_of(pid)
        return recorded is not None and current is not None and recorded != current

    def _read_start(self) -> Optional[int]:
        """Owner's process start time from ``hostname:pid:start``, if recorded."""
        try:
            parts = self.lock_path.read_text().strip().split(":")
            return int(parts[2]) if len(parts) >= 3 else None
        except (OSError, ValueError):
            return None

    def _read_owner(self) -> tuple[str | None, int | None]:
        """Parse the lock file as ``hostname:pid[:start]``.

        Falls back gracefully on legacy lock files that contain only a PID.
        """
        try:
            raw = self.lock_path.read_text().strip()
        except OSError:
            return None, None
        if ":" in raw:
            host, pid_str = raw.split(":")[:2]
            try:
                return host, int(pid_str)
            except ValueError:
                return None, None
        # Legacy format: PID only — assume current host.
        try:
            return socket.gethostname(), int(raw)
        except ValueError:
            return None, None
