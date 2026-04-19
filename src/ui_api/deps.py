"""FastAPI dependencies — DB connections with proper lifecycle."""
from __future__ import annotations

import sqlite3
from typing import Generator

from src.studio import db
from src.studio._paths import DB_PATH


def get_conn() -> Generator[sqlite3.Connection, None, None]:
    conn = db.connect(DB_PATH)
    try:
        yield conn
    finally:
        conn.close()
