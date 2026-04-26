"""File-based lock to prevent concurrent studio runs.

Uses PID tracking with stale lock detection for crash recovery.
"""

from __future__ import annotations

import logging
import os
from pathlib import Path

logger = logging.getLogger(__name__)


class StudioLock:
    """Simple PID-based file lock."""

    def __init__(self, lock_path: Path) -> None:
        self.lock_path = lock_path

    def acquire(self) -> bool:
        """Try to acquire the lock. Returns False if already locked."""
        if self.lock_path.exists():
            if self._is_stale():
                logger.warning("Breaking stale lock (dead PID)")
                self.release()
            else:
                pid = self._read_pid()
                logger.info("Lock held by PID %s, skipping this run", pid)
                return False

        self.lock_path.parent.mkdir(parents=True, exist_ok=True)
        self.lock_path.write_text(str(os.getpid()))
        return True

    def release(self) -> None:
        """Release the lock."""
        try:
            self.lock_path.unlink(missing_ok=True)
        except OSError as e:
            logger.warning("Failed to release lock: %s", e)

    def _is_stale(self) -> bool:
        """Check if the lock file's PID is no longer running."""
        pid = self._read_pid()
        if pid is None:
            return True
        try:
            os.kill(pid, 0)  # Signal 0 = check existence only
            return False
        except ProcessNotFoundError:
            return True
        except PermissionError:
            return False  # Process exists but we can't signal it

    def _read_pid(self) -> int | None:
        """Read the PID from the lock file."""
        try:
            return int(self.lock_path.read_text().strip())
        except (ValueError, OSError):
            return None
