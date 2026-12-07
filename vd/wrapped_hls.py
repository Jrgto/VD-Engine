"""HLS con segmentos MPEG-TS escondidos tras una cabecera PNG falsa.

Algunos hosts (los servidores de segmentos envueltos, por ejemplo) sirven cada
segmento de vídeo como un PNG de 70 bytes seguido del MPEG-TS real. Así los
descargadores genéricos (yt-dlp/ffmpeg) ven "imágenes" y no pueden descargar
el vídeo. Aquí se detecta el patrón, se quita la envoltura y se concatenan
los segmentos en orden antes de remultiplexar a MP4.

Todo el acceso a red es inyectable (`get_text`, `fetch_bytes`) para poder
probar el flujo sin salir a Internet.
"""

from __future__ import annotations

import contextlib
import hashlib
import json
import random
import re
import shutil
import threading
import time
from collections import deque
from collections.abc import Callable, Iterable
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin

import requests
from requests.adapters import HTTPAdapter

from .util import (
    FFmpegError,
    format_duration,
    format_size,
    probe,
    run_ffmpeg,
)

PNG_SIGNATURE = b"\x89PNG\r\n\x1a\n"
_TS_SYNC = b"\x47"
_CACHE_ROOTNAME = ".vd-cache"
_USER_AGENT = (
    "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 "
    "(KHTML, like Gecko) Chrome/149.0.0.0 Safari/537.36"
)
DEFAULT_HEADERS = {
    "User-Agent": _USER_AGENT,
    "Accept": "*/*",
    "Accept-Language": "en-US,en;q=0.9",
}

_local = threading.local()


def _session() -> requests.Session:
    session = getattr(_local, "session", None)
    if session is None:
        session = requests.Session()
        adapter = HTTPAdapter(pool_connections=8, pool_maxsize=8)
        session.mount("https://", adapter)
        session.mount("http://", adapter)
        _local.session = session
    return session


def _retry_delay(attempt: int, response: requests.Response | None = None) -> float:
    """Espera exponencial con jitter; respeta `Retry-After` si lo hay."""
    if response is not None:
        retry_after = (response.headers.get("Retry-After") or "").strip()
        if retry_after:
            try:
                return max(0.0, min(30.0, float(retry_after)))
            except ValueError:
                pass
    jitter = random.uniform(0.0, 0.25)  # nosec B311 - jitter de reintentos, no criptográfico
    return min(8.0, 0.5 * (2**attempt)) + jitter


def _default_fetch(
    url: str,
    *,
    headers: dict[str, str],
    timeout: float,
    retries: int,
    first_bytes: int | None = None,
) -> bytes | None:
    """GET con reintentos; `first_bytes` usa Range para sondear barato."""
    extra = {"Range": f"bytes=0-{first_bytes - 1}"} if first_bytes else {}
    for attempt in range(retries):
        response: requests.Response | None = None
        try:
            response = _session().get(url, headers={**headers, **extra}, timeout=timeout)
            if response.status_code in (200, 206) and response.content:
                return response.content
            if response.status_code in (401, 403):
                # Token/permiso caducado: reintentar con la misma URL no ayuda.
                break
        except requests.RequestException:
            pass
        finally:
            if response is not None:
                response.close()
        if attempt + 1 < retries:
            time.sleep(_retry_delay(attempt, response))
    return None


def strip_png_wrapper(data: bytes) -> bytes:
    """Devuelve el TS que va después de la cabecera PNG falsa."""
    if not data.startswith(PNG_SIGNATURE):
        return data
    end = data.find(b"IEND")
    if end < 0:
        return data
    start = end + 8  # "IEND" (4) + CRC (4); el siguiente byte ya es MPEG-TS
    return data[start:] if start < len(data) else b""


def is_wrapped_ts_segment(data: bytes) -> bool:
    """¿Es un MPEG-TS real envuelto en una cabecera PNG?"""
    return data.startswith(PNG_SIGNATURE) and strip_png_wrapper(data)[:1] == _TS_SYNC


def is_ts_segment(data: bytes) -> bool:
    """¿El segmento es MPEG-TS, con o sin la cabecera PNG falsa?

    El proveedor de segmentos envueltos mete el TS detrás de un PNG de 70
    bytes; el proveedor HLS con segmentos JPEG sirve el TS tal cual con
    extensión `.jpeg`. En ambos casos hay que concatenar.
    """
    return bool(data) and strip_png_wrapper(data)[:1] == _TS_SYNC


def media_entries(text: str, base_url: str) -> list[str]:
    """URLs de segmentos (o variantes) de una playlist HLS."""
    return [
        urljoin(base_url, line.strip())
        for line in text.splitlines()
        if line.strip() and not line.startswith("#")
    ]


_EXTINF_RE = re.compile(r"#EXTINF:\s*([0-9.]+)")


def duration_from_playlist(text: str) -> float:
    """Duración total sumando los `#EXTINF` de una playlist de segmentos."""
    return sum(float(value) for value in _EXTINF_RE.findall(text or ""))


def estimate_size(bandwidth: int, duration: float) -> int:
    """Estimación en bytes a partir del `BANDWIDTH` declarado.

    Suele ser el bitrate máximo, así que el tamaño real puede ser menor.
    """
    if bandwidth <= 0 or duration <= 0:
        return 0
    return int(bandwidth / 8 * duration)


def variant_url(text: str, base_url: str, *, max_height: int | None = None) -> str | None:
    """Mejor variante de una playlist maestra (o la primera si no hay datos).

    Sin `max_height` se elige la de mayor resolución; con `max_height`, la más
    alta que no supere esa altura (y si ninguna cabe, la más baja).
    """
    best = pick_variant(parse_variants(text, base_url), max_height=max_height)
    return best.url if best else None


@dataclass(frozen=True)
class Variant:
    """Una variante de una playlist maestra HLS."""

    url: str
    width: int | None = None
    height: int | None = None
    bandwidth: int = 0
    fps: str | None = None
    codecs: str | None = None

    @property
    def resolution(self) -> str:
        if self.width and self.height:
            return f"{self.width}x{self.height}"
        return "?"

    @property
    def label(self) -> str:
        kbps = f"{self.bandwidth // 1000} kbps" if self.bandwidth else "bitrate ?"
        fps = f"{self.fps} fps" if self.fps else "fps ?"
        codecs = f" [{self.codecs}]" if self.codecs else ""
        return f"{self.resolution:>9}  {kbps:>10}  {fps}{codecs}"


_ATTR_RE = re.compile(r'([A-Z0-9-]+)=("[^"]*"|[^,]*)')


def _parse_attributes(line: str) -> dict[str, str]:
    attrs: dict[str, str] = {}
    for key, value in _ATTR_RE.findall(line):
        if value.startswith('"') and value.endswith('"'):
            value = value[1:-1]
        attrs[key] = value
    return attrs


def parse_variants(text: str, base_url: str) -> list[Variant]:
    """Variantes (`#EXT-X-STREAM-INF`) de una playlist maestra."""
    lines = text.splitlines()
    variants: list[Variant] = []
    for index, line in enumerate(lines):
        if not line.startswith("#EXT-X-STREAM-INF"):
            continue
        attrs = _parse_attributes(line)
        uri = next(
            (
                item.strip()
                for item in lines[index + 1 :]
                if item.strip() and not item.startswith("#")
            ),
            "",
        )
        if not uri:
            continue
        width = height = None
        resolution = attrs.get("RESOLUTION", "")
        if "x" in resolution:
            raw_w, _, raw_h = resolution.partition("x")
            width = int(raw_w) if raw_w.isdigit() else None
            height = int(raw_h) if raw_h.isdigit() else None
        try:
            bandwidth = int(attrs.get("BANDWIDTH", "0"))
        except ValueError:
            bandwidth = 0
        variants.append(
            Variant(
                url=urljoin(base_url, uri),
                width=width,
                height=height,
                bandwidth=bandwidth,
                fps=attrs.get("FRAME-RATE"),
                codecs=attrs.get("CODECS"),
            )
        )
    return variants


def pick_variant(variants: list[Variant], *, max_height: int | None = None) -> Variant | None:
    """Variante de mayor resolución, respetando `max_height` si se indica."""
    if not variants:
        return None
    if max_height:
        fitting = [v for v in variants if v.height and v.height <= max_height]
        if fitting:
            return max(fitting, key=lambda v: (v.height or 0, v.bandwidth))
        # Ninguna cabe: la más baja disponible (evita bajar de golpe a la peor).
        return min(variants, key=lambda v: (v.height or 0, v.bandwidth))
    return max(variants, key=lambda v: (v.height or 0, v.bandwidth))


def _resolve_playlist(
    master_url: str,
    get_text: Callable[[str], str | None],
    *,
    max_height: int | None = None,
) -> tuple[list[str], str, Variant | None, float] | None:
    """Devuelve (segmentos, url_playlist, variante_elegida, duración)."""
    text = get_text(master_url)
    if not text:
        return None
    base = master_url
    chosen = pick_variant(parse_variants(text, base), max_height=max_height)
    if chosen:
        text = get_text(chosen.url)
        if not text:
            return None
        base = chosen.url
    segments = media_entries(text, base)
    if not segments:
        return None
    return (segments, base, chosen, duration_from_playlist(text))


def resolve_segments(
    master_url: str,
    get_text: Callable[[str], str | None],
    *,
    max_height: int | None = None,
) -> list[str] | None:
    """URLs absolutas de los segmentos de la variante elegida.

    Pensado para refrescar playlists caducadas (tokens del CDN): el llamador
    puede volver a resolver y pasar el resultado a `refresh_segments`.
    """
    resolved = _resolve_playlist(master_url, get_text, max_height=max_height)
    return list(resolved[0]) if resolved else None


def looks_wrapped(
    master_url: str,
    *,
    get_text: Callable[[str], str | None],
    headers: dict[str, str] | None = None,
    fetch_bytes: Callable[[str], bytes | None] | None = None,
    timeout: float = 20,
) -> bool:
    """Comprueba si el primer segmento es un MPEG-TS (con o sin cabecera PNG)."""
    resolved = _resolve_playlist(master_url, get_text)
    if not resolved:
        return False
    segments, _base, _variant, _duration = resolved
    merged = {**DEFAULT_HEADERS, **(headers or {})}
    if fetch_bytes is not None:
        probe_bytes = fetch_bytes(segments[0])
    else:
        probe_bytes = _default_fetch(
            segments[0], headers=merged, timeout=timeout, retries=2, first_bytes=1024
        )
    return probe_bytes is not None and is_ts_segment(probe_bytes)


def _default_remux(ts_path: Path, output: Path) -> None:
    run_ffmpeg(
        [
            "ffmpeg",
            "-y",
            "-v",
            "error",
            "-i",
            str(ts_path),
            "-map",
            "0:v:0?",
            "-map",
            "0:a:0?",
            "-c",
            "copy",
            "-bsf:a",
            "aac_adtstoasc",
            "-movflags",
            "+faststart",
            str(output),
        ]
    )


def _cache_key(output: Path, chosen: Variant | None, max_height: int | None, total: int) -> str:
    variant = f"{chosen.height or ''}:{chosen.bandwidth}" if chosen else ""
    parts = [
        Path(output).name,
        f"h={max_height or ''}",
        variant,
        f"n={total}",
    ]
    return hashlib.sha256("|".join(parts).encode("utf-8")).hexdigest()[:16]


def _segment_path(directory: Path, index: int) -> Path:
    return directory / f"{index:06d}.ts"


def _segment_ok(path: Path) -> bool:
    try:
        with path.open("rb") as fh:
            return fh.read(1) == _TS_SYNC
    except OSError:
        return False


def _prepare_cache(cache_dir: Path, variant: str, total: int, *, resume: bool) -> None:
    """Crea la caché, o la vacía si pertenece a otra descarga.

    Se identifica por nombre de salida + variante + número de segmentos, no
    por la URL: los proxies de segmentos caducan y cambian entre ejecuciones.
    """
    if not resume:
        shutil.rmtree(cache_dir, ignore_errors=True)
    manifest_path = cache_dir / "manifest.json"
    reusable = False
    if manifest_path.exists():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
            reusable = manifest.get("variant") == variant and int(manifest.get("total", 0)) == total
        except (OSError, ValueError, TypeError):
            reusable = False
    if not reusable:
        shutil.rmtree(cache_dir, ignore_errors=True)
        cache_dir.mkdir(parents=True, exist_ok=True)
        manifest_path.write_text(
            json.dumps({"variant": variant, "total": total}),
            encoding="utf-8",
        )
    else:
        cache_dir.mkdir(parents=True, exist_ok=True)


def _store_segment(path: Path, data: bytes) -> bool:
    payload = strip_png_wrapper(data)
    if payload[:1] != _TS_SYNC:
        return False
    temp = path.with_suffix(".part")
    try:
        temp.write_bytes(payload)
        temp.replace(path)
    except OSError:
        temp.unlink(missing_ok=True)
        return False
    return True


def _fetch_round(
    indices: Iterable[int],
    *,
    segments: list[str],
    fetch: Callable[[str], bytes | None],
    cache_dir: Path,
    total: int,
    completed: int,
    concurrency: int,
    progress: bool = True,
) -> list[int]:
    """Descarga `indices` en paralelo y guarda cada segmento en su archivo."""
    pending: deque = deque()
    stream = iter(indices)
    failures: list[int] = []
    downloaded = 0
    started = time.monotonic()

    def fill(pool: ThreadPoolExecutor) -> None:
        while len(pending) < max(2, concurrency * 2):
            try:
                index = next(stream)
            except StopIteration:
                return
            pending.append((index, pool.submit(fetch, segments[index])))

    with ThreadPoolExecutor(max_workers=max(1, concurrency)) as pool:
        fill(pool)
        done = completed
        while pending:
            index, future = pending.popleft()
            try:
                data = future.result()
            except Exception:  # noqa: BLE001 - un fallo no debe romper el lote
                data = None
            stored = data is not None and _store_segment(_segment_path(cache_dir, index), data)
            if stored:
                downloaded += len(data)
            else:
                failures.append(index)
            done += 1
            if progress and total and (done % 25 == 0 or done == total):
                elapsed = max(0.001, time.monotonic() - started)
                processed = max(1, done - completed)
                speed = downloaded / elapsed
                remaining = max(0, total - done)
                eta = remaining * elapsed / processed
                pct = done * 100 // total
                speed_label = f"{format_size(speed)}/s" if speed else "0 B/s"
                eta_label = format_duration(eta) if remaining else "0s"
                print(
                    f"\r  Progreso: {done}/{total} ({pct}%) · {speed_label} · ETA {eta_label}",
                    end="",
                    flush=True,
                )
            fill(pool)
    return failures


def _concat_segments(cache_dir: Path, total: int, ts_path: Path) -> None:
    with ts_path.open("wb") as output:
        for index in range(total):
            with _segment_path(cache_dir, index).open("rb") as source:
                shutil.copyfileobj(source, output)


def download_wrapped(
    master_url: str,
    output: Path,
    *,
    get_text: Callable[[str], str | None],
    headers: dict[str, str] | None = None,
    workdir: Path,
    concurrency: int = 12,
    timeout: float = 60,
    fetch_bytes: Callable[[str], bytes | None] | None = None,
    remux: Callable[[Path, Path], None] | None = None,
    probe_media: Callable[[Path], dict] | None = None,
    max_height: int | None = None,
    resume: bool = True,
    retry_rounds: int = 2,
    refresh_segments: Callable[[], list[str] | None] | None = None,
) -> bool:
    """Descarga una playlist de TS (envueltos o puros) y la convierte a MP4.

    Los segmentos se guardan en `downloads/.vd-cache/<hash>/` para reanudar
    una descarga interrumpida sin volver a bajar lo que ya estaba. Devuelve
    False (sin tocar `output`) si la playlist no usa este formato.
    """
    resolved = _resolve_playlist(master_url, get_text, max_height=max_height)
    if not resolved:
        return False
    segments, _base, chosen, duration = resolved
    total = len(segments)
    if chosen and chosen.height:
        print(f"  Calidad: {chosen.resolution} ({chosen.bandwidth // 1000} kbps)")
    if duration:
        print(f"  Duración: {format_duration(duration)} · {total} segmentos")
    estimated = estimate_size(chosen.bandwidth, duration) if chosen else 0
    try:
        free = shutil.disk_usage(Path(output).parent).free
    except OSError:
        free = None
    if estimated and free is not None:
        print(f"  Tamaño máximo estimado: ~{format_size(estimated)} · libre: {format_size(free)}")
        if estimated > free:
            print(
                "  Aviso: la estimación supera el espacio libre."
                " El tamaño real suele ser menor; si falla, libera disco y reanuda."
            )
    if free is not None and free < 256 * 1024**2:
        print("  No hay espacio libre suficiente (mínimo 256 MiB).")
        return False
    merged = {**DEFAULT_HEADERS, **(headers or {})}
    fetch = fetch_bytes or (
        lambda url: _default_fetch(url, headers=merged, timeout=timeout, retries=3)
    )

    cache_dir = (
        Path(output).parent / _CACHE_ROOTNAME / _cache_key(output, chosen, max_height, total)
    )
    variant = f"{chosen.height or ''}:{chosen.bandwidth}" if chosen else ""
    _prepare_cache(cache_dir, variant, total, resume=resume)

    missing = [i for i in range(total) if not _segment_ok(_segment_path(cache_dir, i))]
    cached = total - len(missing)

    if 0 in missing:
        first = fetch(segments[0])
        if not first or not is_ts_segment(first):
            if not cached:
                shutil.rmtree(cache_dir, ignore_errors=True)
            return False
        if not _store_segment(_segment_path(cache_dir, 0), first):
            return False
        missing.remove(0)

    if cached:
        print(f"  Reutilizando {cached}/{total} segmentos de la caché.")

    failures: list[int] = []
    if missing:
        print(f"\n  Descargando {len(missing)} segmentos TS...", flush=True)
        failures = _fetch_round(
            missing,
            segments=segments,
            fetch=fetch,
            cache_dir=cache_dir,
            total=total,
            completed=total - len(missing),
            concurrency=concurrency,
        )
        print(f"\r  Segmentos descargados: {total - len(failures)}/{total}", flush=True)

    # Un token caducado (403) afecta a todos los segmentos: se vuelve a
    # resolver la playlist antes de gastar reintentos con URLs viejas.
    if failures and refresh_segments is not None:
        try:
            fresh = refresh_segments()
        except Exception as exc:  # noqa: BLE001 - se mantienen las URLs actuales
            fresh = None
            print(f"  No se pudo refrescar la playlist: {exc}")
        if fresh:
            if len(fresh) == total:
                segments = list(fresh)
                print("  Playlist/token actualizados; reintentando los que faltan...")
            else:
                print(
                    "  La playlist actualizada cambió de tamaño; se mantienen las URLs anteriores."
                )

    for number in range(1, max(0, retry_rounds) + 1):
        if not failures:
            break
        pending = [index for index in failures if not _segment_ok(_segment_path(cache_dir, index))]
        if not pending:
            failures = []
            break
        print(f"  Reintento {number}/{retry_rounds}: {len(pending)} segmento(s)...")
        if number > 1:
            time.sleep(0.5 * (number - 1))
        failures = _fetch_round(
            pending,
            segments=segments,
            fetch=fetch,
            cache_dir=cache_dir,
            total=total,
            completed=total - len(pending),
            concurrency=concurrency,
            progress=False,
        )

    if failures:
        preview = ", ".join(str(i + 1) for i in failures[:8])
        extra = "" if len(failures) <= 8 else ", ..."
        print(
            f"  Fallaron {len(failures)} segmentos ({preview}{extra})."
            f"\n  Se guardaron {total - len(failures)}/{total} en la caché;"
            " vuelve a ejecutar para reanudar."
        )
        return False

    ts_path = Path(workdir) / "wrapped.ts"
    print("  Uniendo segmentos...", flush=True)
    try:
        _concat_segments(cache_dir, total, ts_path)
    except OSError as exc:
        print(f"  No se pudieron unir los segmentos: {exc}")
        return False

    final_remux = remux or _default_remux
    print("  Remultiplexando a MP4...", flush=True)
    try:
        final_remux(ts_path, Path(output))
    except FFmpegError as exc:
        print(f"  No se pudo convertir a MP4: {exc}")
        Path(output).unlink(missing_ok=True)
        ts_path.unlink(missing_ok=True)
        return False

    checker = probe_media or probe
    try:
        info = checker(Path(output))
    except Exception as exc:  # noqa: BLE001 - salida inválida
        print(f"  El MP4 resultante no es válido: {exc}")
        Path(output).unlink(missing_ok=True)
        ts_path.unlink(missing_ok=True)
        return False

    if not info.get("has_video") or not info.get("duration"):
        print("  El MP4 resultante no contiene vídeo utilizable.")
        Path(output).unlink(missing_ok=True)
        ts_path.unlink(missing_ok=True)
        return False

    size = info.get("size") or Path(output).stat().st_size
    summary = f"  MP4 listo: {format_size(size)}"
    if info.get("duration"):
        summary += f" · {format_duration(info['duration'])}"
    if info.get("width") and info.get("height"):
        summary += f" · {info['width']}x{info['height']}"
    print(summary, flush=True)
    ts_path.unlink(missing_ok=True)
    shutil.rmtree(cache_dir, ignore_errors=True)
    with contextlib.suppress(OSError):
        cache_dir.parent.rmdir()
    return True
