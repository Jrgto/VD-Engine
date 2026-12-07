"""Pruebas del registro de proveedores de tecnología."""

from __future__ import annotations

from typing import Any

import pytest

from vd.ports.downloader import SiteServices
from vd.sites import jpeg_hls_provider, wrapped_hls_provider
from vd.sites.registry import SiteRegistry, build_default_registry


class FakeProvider:
    name = "fake"

    def __init__(self, name: str, marker: str) -> None:
        self.name = name
        self.marker = marker

    def can_handle(self, url: str, html_content: str | None) -> bool:
        return self.marker in url or self.marker in (html_content or "")

    def probe(self, url: str, *, cookiefile=None, server=None) -> dict[str, Any]:
        return {"url": url}

    def download(self, url: str, **_kwargs: Any) -> int:
        return 0


def _services() -> SiteServices:
    return SiteServices(
        build_download_config=lambda *_args, **_kwargs: {},
        download_media=lambda *_args, **_kwargs: True,
        output_template=lambda stem: f"{stem}.%(ext)s",
        record_download=lambda **_kwargs: None,
        embed_if_supported=lambda *_args, **_kwargs: True,
    )


WRAPPED_HTML = (
    '<div data-embed="aHR0cHM6Ly9lbWJlZC5leGFtcGxlLmNvbS9lL2FiYw==" data-name="Servidor"></div>' # pragma: allowlist secret
)
JPEG_HTML = (
    "<html><script>var source='https://cdn.example.com/playlist.m3u8';"
    "var segment='video0.jpeg';</script>"
    "<div>cloudflare challenge-platform</div></html>"
)
GENERIC_HTML = "<html><h1>Una página cualquiera</h1></html>"
CLOUDFLARE_ONLY_HTML = (
    "<html><script>var source='https://cdn.example.com/playlist.m3u8';</script>"
    "<div>cloudflare challenge-platform</div><link rel='icon' href='/favicon.png'></html>"
)


def test_empty_registry_returns_none() -> None:
    assert SiteRegistry().get_provider("https://example.com") is None


def test_register_and_resolve_in_priority_order() -> None:
    registry = SiteRegistry()
    first = FakeProvider("first", "data-embed")
    second = FakeProvider("second", "source=")
    registry.register(first)
    registry.register(second)

    assert registry.get_provider("https://example.com/a", WRAPPED_HTML) is first
    assert registry.get_provider("https://example.com/b", JPEG_HTML) is second
    assert registry.get_provider("https://other.test", GENERIC_HTML) is None


def test_providers_property_is_a_snapshot() -> None:
    provider = FakeProvider("only", "example.com")
    registry = SiteRegistry([provider])

    snapshot = registry.providers
    registry.register(FakeProvider("extra", "other.test"))

    assert snapshot == (provider,)
    assert len(registry.providers) == 2


def test_page_loader_is_used_when_html_is_not_provided() -> None:
    loaded: list[str] = []

    def loader(url: str) -> str:
        loaded.append(url)
        return JPEG_HTML

    provider = FakeProvider("second", "source=")
    registry = SiteRegistry([provider], page_loader=loader)

    assert registry.get_provider("https://example.com/v") is provider
    assert loaded == ["https://example.com/v"]
    loaded.clear()
    assert registry.get_provider("https://example.com/v", GENERIC_HTML) is None
    assert loaded == []


def test_build_default_registry_resolves_by_technology() -> None:
    registry = build_default_registry(_services())

    assert [provider.name for provider in registry.providers] == [
        "wrapped-hls",
        "jpeg-hls",
    ]
    assert (
        registry.get_provider("https://video.example.com/watch/1", WRAPPED_HTML).name
        == "wrapped-hls"
    )
    assert registry.get_provider("https://video.example.com/watch/2", JPEG_HTML).name == "jpeg-hls"
    assert registry.get_provider("https://video.example.com/watch/3", GENERIC_HTML) is None
    assert registry.get_provider("https://video.example.com/watch/4", CLOUDFLARE_ONLY_HTML) is None


def test_build_default_registry_accepts_page_loader() -> None:
    registry = build_default_registry(_services(), page_loader=lambda _url: WRAPPED_HTML)

    provider = registry.get_provider("https://video.example.com/watch/1")

    assert provider is not None
    assert provider.name == "wrapped-hls"


def test_wrapped_hls_module_services_falla_si_falta_una_dependencia(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(wrapped_hls_provider, "download_media", None)

    with pytest.raises(RuntimeError, match="'download_media'"):
        wrapped_hls_provider._module_services()


def test_jpeg_hls_module_services_falla_si_falta_una_dependencia(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setattr(jpeg_hls_provider, "record_download", None)

    with pytest.raises(RuntimeError, match="'record_download'"):
        jpeg_hls_provider._module_services()
