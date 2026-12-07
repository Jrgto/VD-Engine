"""Registro de proveedores de tecnología de streaming."""

from __future__ import annotations

from collections.abc import Callable, Iterable

from ..ports.downloader import DownloadProvider, SiteServices

PageLoader = Callable[[str], str | None]


class SiteRegistry:
    """Mantiene los proveedores disponibles y resuelve el adecuado por tecnología."""

    def __init__(
        self,
        providers: Iterable[DownloadProvider] = (),
        *,
        page_loader: PageLoader | None = None,
    ) -> None:
        self._providers = list(providers)
        self._page_loader = page_loader

    def register(self, provider: DownloadProvider) -> None:
        """Añade un proveedor al registro."""
        self._providers.append(provider)

    def get_provider(self, url: str, html_content: str | None = None) -> DownloadProvider | None:
        """Devuelve el primer proveedor que reconozca la tecnología."""
        if not self._providers:
            return None
        if html_content is None and self._page_loader is not None:
            html_content = self._page_loader(url)
        for provider in self._providers:
            if provider.can_handle(url, html_content):
                return provider
        return None

    @property
    def providers(self) -> tuple[DownloadProvider, ...]:
        """Proveedores registrados, en orden de prioridad."""
        return tuple(self._providers)


def build_default_registry(
    services: SiteServices, *, page_loader: PageLoader | None = None
) -> SiteRegistry:
    """Crea el registro con los proveedores de tecnología por defecto."""
    from .common import fetch_page_html
    from .jpeg_hls_provider import JpegHlsProvider
    from .wrapped_hls_provider import WrappedHlsProvider

    registry = SiteRegistry(page_loader=page_loader or fetch_page_html)
    registry.register(WrappedHlsProvider(services))
    registry.register(JpegHlsProvider(services))
    return registry
