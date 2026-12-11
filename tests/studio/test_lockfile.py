"""The studio lock must survive a container stop/start, where the old
owner's PID (often 1) is reused by the new container's own process."""
from __future__ import annotations

import os
import socket

from src.studio.lockfile import StudioLock


def test_lock_held_by_live_process_blocks(tmp_path):
    path = tmp_path / ".lock"
    starts = {os.getpid(): 1000}
    first = StudioLock(path, start_time_of=starts.get)
    assert first.acquire()

    second = StudioLock(path, start_time_of=starts.get)
    assert not second.acquire()


def test_reused_pid_after_restart_is_stale(tmp_path):
    path = tmp_path / ".lock"
    # Previous run: PID 1 in this same container, started at tick 500.
    path.write_text(f"{socket.gethostname()}:1:500")
    # After restart PID 1 is alive again, but it started at tick 900.
    lock = StudioLock(path, start_time_of={1: 900}.get)

    assert lock.acquire()
    assert path.read_text().startswith(f"{socket.gethostname()}:{os.getpid()}")


def test_lock_without_start_time_from_same_live_pid_still_blocks(tmp_path):
    # Legacy "host:pid" format: no way to tell, keep the old behaviour.
    path = tmp_path / ".lock"
    path.write_text(f"{socket.gethostname()}:{os.getpid()}")
    lock = StudioLock(path, start_time_of=lambda pid: 123)

    assert not lock.acquire()
