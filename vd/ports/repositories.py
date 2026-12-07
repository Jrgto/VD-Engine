"""Puertos de persistencia de la aplicación.

Los puertos describen lo que la capa de aplicación necesita sin acoplarse a
SQLite ni a FastAPI. Los adaptadores de ``vd.infrastructure`` implementan estos
protocolos.
"""

from __future__ import annotations

from typing import Any, Protocol

from ..models import (
    ConversionQuery,
    ConversionRecord,
    HistoryEntry,
    HistoryQuery,
    JobRecord,
    ScheduleRecord,
    ScheduleRunRecord,
    TagCount,
)


class PresetRepository(Protocol):
    """Contrato de persistencia para los presets de descarga y conversión."""

    def get_all(self, *, kind: str | None = None) -> list[dict[str, Any]]:
        """Devuelve los presets, opcionalmente filtrados por tipo."""
        ...

    def get_by_id(self, preset_id: int) -> dict[str, Any] | None:
        """Devuelve un preset concreto o ``None`` si no existe."""
        ...

    def save(self, *, name: str, kind: str, settings: dict[str, Any]) -> dict[str, Any] | None:
        """Crea o actualiza un preset con el mismo nombre y tipo."""
        ...

    def delete(self, preset_id: int) -> bool:
        """Borra un preset e indica si existía."""
        ...

    def clear(self) -> int:
        """Vacía los presets y devuelve cuántos había."""
        ...


class JobRepository(Protocol):
    """Contrato de persistencia para la cola de trabajos."""

    def save(self, job: JobRecord) -> bool:
        """Guarda o actualiza un trabajo. Nunca lanza."""
        ...

    def load(self, *, limit: int = 20) -> list[JobRecord]:
        """Carga los trabajos pendientes y los últimos terminados."""
        ...

    def delete(self, job_id: str) -> bool:
        """Borra un trabajo concreto; devuelve si existía."""
        ...

    def clear(self) -> int:
        """Vacía la cola y devuelve cuántos registros había."""
        ...

    def clear_terminal(self) -> int:
        """Borra solo los trabajos terminados y devuelve cuántos había."""
        ...

    def prune_terminal(self, *, keep: int = 20) -> int:
        """Conserva solo los últimos trabajos terminados y borra el resto."""
        ...


class ScheduleRepository(Protocol):
    """Contrato de persistencia para las programaciones recurrentes."""

    def get_all(self) -> list[ScheduleRecord]:
        """Devuelve todas las programaciones."""
        ...

    def get_by_id(self, schedule_id: int) -> ScheduleRecord | None:
        """Devuelve una programación o ``None`` si no existe."""
        ...

    def save(self, schedule: ScheduleRecord) -> ScheduleRecord:
        """Crea o actualiza una programación y devuelve su estado persistido."""
        ...

    def delete(self, schedule_id: int) -> bool:
        """Borra una programación; devuelve si existía."""
        ...

    def get_due(self, now: float) -> list[ScheduleRecord]:
        """Programaciones activas cuya próxima ejecución ya venció."""
        ...

    def get_active(self) -> list[ScheduleRecord]:
        """Programaciones con un trabajo lanzado que aún puede estar activo."""
        ...

    def mark_run(
        self,
        schedule_id: int,
        *,
        job_id: str,
        status: str,
        ran_at: float,
        next_run_at: float,
        action: str = "started",
        detail: str | None = None,
    ) -> None:
        """Registra una ejecución lanzada y avanza la próxima."""
        ...

    def mark_skipped(
        self,
        schedule_id: int,
        *,
        status: str,
        now: float,
        next_run_at: float,
        action: str = "",
        detail: str | None = None,
    ) -> None:
        """Registra una ejecución omitida o fallida y avanza la próxima."""
        ...

    def update_status(self, schedule_id: int, *, status: str, job_id: str | None = None) -> None:
        """Actualiza solo el estado visible del último trabajo."""
        ...

    def list_runs(self, schedule_id: int, *, limit: int = 20) -> list[ScheduleRunRecord]:
        """Historial de ejecuciones, de la más reciente atrás."""
        ...


class HistoryRepository(Protocol):
    """Contrato de persistencia para el historial de descargas y conversiones."""

    def record_download(self, entry: HistoryEntry) -> int | None:
        """Guarda una descarga y devuelve su identificador."""
        ...

    def record_conversion(self, record: ConversionRecord) -> int | None:
        """Guarda una conversión y devuelve su identificador."""
        ...

    def list_downloads(self, query: HistoryQuery) -> list[HistoryEntry]:
        """Devuelve descargas filtradas y ordenadas."""
        ...

    def count_downloads(self, query: HistoryQuery) -> int:
        """Cuenta las descargas que cumplen los filtros."""
        ...

    def get_download(self, download_id: int) -> HistoryEntry | None:
        """Devuelve una descarga concreta."""
        ...

    def find_by_path(self, path: str) -> HistoryEntry | None:
        """Busca la descarga más reciente asociada a un archivo."""
        ...

    def find_by_url(self, url: str) -> HistoryEntry | None:
        """Busca la descarga más reciente con la misma URL."""
        ...

    def find_by_title_size(
        self, title: str, size_bytes: int, tolerance: float = 0.05
    ) -> HistoryEntry | None:
        """Busca por título y tamaño aproximado."""
        ...

    def update_metadata(
        self,
        download_id: int,
        *,
        tags: tuple[str, ...] | None,
        genre: str | None,
        update_genre: bool,
        rating: int | None,
        update_rating: bool,
    ) -> bool:
        """Actualiza etiquetas, género y clasificación de una descarga."""
        ...

    def bulk_update_tags(
        self, ids: tuple[int, ...], tags: tuple[str, ...], mode: str = "add"
    ) -> int:
        """Aplica etiquetas a varias descargas."""
        ...

    def list_tags(self) -> list[TagCount]:
        """Etiquetas existentes con su número de descargas."""
        ...

    def list_genres(self) -> list[TagCount]:
        """Géneros existentes con su número de descargas."""
        ...

    def delete_download(self, download_id: int) -> bool:
        """Borra una descarga; devuelve si existía."""
        ...

    def clear_downloads(self) -> int:
        """Vacía el historial de descargas."""
        ...

    def list_conversions(self, query: ConversionQuery) -> list[ConversionRecord]:
        """Devuelve conversiones filtradas y ordenadas."""
        ...

    def count_conversions(self, query: ConversionQuery) -> int:
        """Cuenta las conversiones que cumplen la búsqueda."""
        ...

    def get_conversion(self, conversion_id: int) -> ConversionRecord | None:
        """Devuelve una conversión concreta."""
        ...

    def delete_conversion(self, conversion_id: int) -> bool:
        """Borra una conversión; devuelve si existía."""
        ...

    def clear_conversions(self) -> int:
        """Vacía el historial de conversiones."""
        ...
