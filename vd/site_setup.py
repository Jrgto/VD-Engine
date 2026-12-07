"""Composición de los proveedores de tecnología.

Este módulo es el único que conoce a la vez el motor de descarga, el historial,
los metadatos y los proveedores. ``vd.downloader`` recibe el registro ya
construido y no importa ``vd.sites``.
"""

from __future__ import annotations

from . import downloader, history, metadata
from .ports.downloader import SiteServices
from .sites import jpeg_hls_provider, wrapped_hls_provider
from .sites.registry import SiteRegistry, build_default_registry


def default_site_services() -> SiteServices:
    """Dependencias reales que usan los proveedores en producción."""
    return SiteServices(
        build_download_config=downloader.build_download_config,
        download_media=downloader.download_media,
        output_template=downloader.output_template,
        record_download=history.record_download,
        embed_if_supported=metadata.embed_if_supported,
    )


def build_site_registry(services: SiteServices | None = None) -> SiteRegistry:
    """Construye el registro por defecto y configura la compatibilidad."""
    resolved = services or default_site_services()
    wrapped_hls_provider.configure_services(resolved)
    jpeg_hls_provider.configure_services(resolved)
    return build_default_registry(resolved)
