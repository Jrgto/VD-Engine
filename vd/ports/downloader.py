"""Puertos para los proveedores de tecnología de descarga."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Protocol


@dataclass(frozen=True, slots=True)
class SiteServices:
    """Dependencias compartidas que necesita un proveedor de tecnología.

    Los proveedores no importan ``vd.downloader``, ``vd.history`` ni
    ``vd.metadata``: reciben estas funciones desde el composition root.
    """

    build_download_config: Callable[..., dict[str, Any]]
    download_media: Callable[..., bool]
    output_template: Callable[[str], str]
    record_download: Callable[..., int | None]
    embed_if_supported: Callable[..., bool]


class DownloadProvider(Protocol):
    """Contrato de un proveedor de tecnología de streaming."""

    name: str

    def can_handle(self, url: str, html_content: str | None) -> bool:
        """Indica si este proveedor reconoce la tecnología de la página."""
        ...

    def probe(
        self,
        url: str,
        *,
        cookiefile: Path | str | None = None,
        server: str | None = None,
    ) -> dict[str, Any]:
        """Obtiene metadatos y calidades sin descargar."""
        ...

    def download(
        self,
        url: str,
        *,
        cookiefile: Path | str | None = None,
        downloads_dir: Path | None = None,
        interactive: bool = True,
        server: str | None = None,
        height: int | None = None,
        list_formats: bool = False,
        tags: Sequence[str] | None = None,
        genre: str | None = None,
        embed_tags: bool = False,
    ) -> int:
        """Descarga la URL y devuelve un código de salida."""
        ...
