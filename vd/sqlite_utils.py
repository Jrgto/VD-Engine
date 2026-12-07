"""Apertura robusta de las bases SQLite de VD.

Todas las bases usan WAL y un ``busy_timeout`` amplio. Si otra conexión está
escribiendo en ese instante, la apertura reintenta con una espera creciente en
lugar de fallar con ``database is locked``. La inicialización del esquema se
serializa para que dos hilos recién llegados no choquen al crear la base.
"""

from __future__ import annotations

import sqlite3
import threading
import time
from collections.abc import Callable
from pathlib import Path

_INIT_LOCK = threading.Lock()
_ATTEMPTS = 6
_INITIAL_DELAY = 0.05


def connect_database(
    path: Path,
    schema: str,
    *,
    migrate: Callable[[sqlite3.Connection], None] | None = None,
) -> sqlite3.Connection:
    """Abre la base, prepara el esquema y reintenta si está bloqueada."""
    delay = _INITIAL_DELAY
    for attempt in range(_ATTEMPTS):
        connection: sqlite3.Connection | None = None
        try:
            connection = sqlite3.connect(str(path), timeout=5)
            connection.row_factory = sqlite3.Row
            connection.execute("PRAGMA foreign_keys = ON")
            with _INIT_LOCK:
                connection.execute("PRAGMA journal_mode = WAL")
                connection.execute("PRAGMA busy_timeout = 5000")
                connection.executescript(schema)
                if migrate is not None:
                    migrate(connection)
            return connection
        except sqlite3.Error as exc:
            if connection is not None:
                connection.close()
            message = str(exc).lower()
            retryable = isinstance(exc, sqlite3.OperationalError) and (
                "locked" in message or "busy" in message
            )
            if attempt == _ATTEMPTS - 1 or not retryable:
                raise
            time.sleep(delay)
            delay *= 2
    raise sqlite3.OperationalError("no se pudo abrir la base de datos")
