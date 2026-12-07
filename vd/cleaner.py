"""Limpieza segura de la caché HLS y de restos temporales.

La caché de :mod:`vd.wrapped_hls` vive en ``<carpeta de salida>/.vd-cache/<hash>/``.
Este módulo borra únicamente esas carpetas y archivos claramente temporales
(``*.part``, ``*.ytdl``, ``*.temp`` y ``.{nombre}.vdmeta.*``). Nunca toca los
archivos finales de ``downloads/``: cualquier ruta que no encaje en esos
patrones se ignora.
"""

from __future__ import annotations

import contextlib
import os
import re
import shutil
import time
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from .util import format_size

CACHE_DIRNAME = ".vd-cache"
CleanKind = Literal["cache", "rest"]

_TEMP_MARKERS = (".part", ".ytdl", ".temp")
_AGE_UNITS = {
    "s": 1.0,
    "m": 60.0,
    "h": 60.0 * 60.0,
    "d": 24.0 * 60.0 * 60.0,
    "w": 7.0 * 24.0 * 60.0 * 60.0,
}


def parse_age(value: str | float | None) -> float:
    """Convierte ``7d``, ``12h``, ``30m``, ``45s`` o ``2w`` en segundos.

    ``0``, ``todo`` y ``None`` desactivan el límite de antigüedad.
    """
    if value is None:
        return 0.0
    if isinstance(value, (int, float)):
        seconds = float(value)
        if seconds < 0:
            raise ValueError("La antigüedad no puede ser negativa.")
        return seconds

    text = str(value).strip().lower()
    if not text or text in {"0", "all", "todo", "todos"}:
        return 0.0

    match = re.fullmatch(r"(-?\d+(?:[.,]\d+)?)\s*([a-z]+)", text)
    if match is None:
        raise ValueError("La antigüedad debe empezar por un número (por ejemplo, 7d).")
    amount = float(match.group(1).replace(",", "."))
    unit = match.group(2)
    if unit not in _AGE_UNITS:
        raise ValueError("Usa un número seguido de s, m, h, d o w (por ejemplo, 7d).")
    if amount < 0:
        raise ValueError("La antigüedad no puede ser negativa.")
    return amount * _AGE_UNITS[unit]


def format_age(seconds: float) -> str:
    """Etiqueta legible de una antigüedad en segundos."""
    if seconds <= 0:
        return "sin límite"
    for unit, label in (("w", "semana(s)"), ("d", "día(s)"), ("h", "hora(s)"), ("m", "minuto(s)")):
        size = _AGE_UNITS[unit]
        if seconds >= size:
            amount = seconds / size
            rounded = int(amount) if amount.is_integer() else round(amount, 1)
            return f"{rounded} {label}"
    return f"{int(seconds)} segundo(s)"


@dataclass(frozen=True)
class CleanItem:
    """Elemento candidato a limpiar."""

    path: Path
    kind: CleanKind
    size_bytes: int
    modified_at: float

    def as_dict(self) -> dict[str, Any]:
        return {
            "path": str(self.path),
            "kind": self.kind,
            "size_bytes": self.size_bytes,
            "modified_at": self.modified_at,
        }


@dataclass
class CleanResult:
    """Resumen de una limpieza, real o simulada."""

    roots: list[Path]
    older_than: float
    dry_run: bool
    candidates: list[CleanItem] = field(default_factory=list)
    deleted: list[CleanItem] = field(default_factory=list)
    errors: list[dict[str, str]] = field(default_factory=list)

    @property
    def candidate_bytes(self) -> int:
        return sum(item.size_bytes for item in self.candidates)

    @property
    def deleted_bytes(self) -> int:
        return sum(item.size_bytes for item in self.deleted)

    def as_dict(self) -> dict[str, Any]:
        return {
            "dry_run": self.dry_run,
            "older_than_seconds": self.older_than,
            "roots": [str(root) for root in self.roots],
            "candidates": [item.as_dict() for item in self.candidates],
            "candidate_bytes": self.candidate_bytes,
            "deleted": len(self.deleted),
            "deleted_bytes": self.deleted_bytes,
            "errors": list(self.errors),
        }


def is_rest_name(name: str) -> bool:
    """Indica si un nombre corresponde a un resto temporal conocido."""
    lower = name.lower()
    if lower.startswith(".") and ".vdmeta." in lower:
        return True
    return any(marker in lower for marker in _TEMP_MARKERS)


def _is_old(modified_at: float, cutoff: float | None) -> bool:
    return cutoff is None or modified_at <= cutoff


def _tree_usage(path: Path) -> tuple[int, float]:
    """Tamaño y fecha de modificación más reciente de los archivos del árbol.

    Se usan los archivos, no las carpetas: la fecha de un directorio puede
    cambiar al moverlo o al crear otro archivo y no refleja el uso real de la
    caché. Si no hay archivos, se usa la fecha del propio directorio.
    """
    total = 0
    newest = 0.0
    found = False
    for dirpath, _dirnames, filenames in os.walk(path, followlinks=False):
        base = Path(dirpath)
        for name in filenames:
            child = base / name
            try:
                stat = child.stat()
            except OSError:
                continue
            total += stat.st_size
            newest = max(newest, stat.st_mtime)
            found = True
    if not found:
        try:
            newest = path.stat().st_mtime
        except OSError:
            return total, 0.0
    return total, newest


def _collect_rests(
    directory: Path,
    filenames: Iterable[str],
    cutoff: float | None,
) -> list[CleanItem]:
    items: list[CleanItem] = []
    for name in filenames:
        if not is_rest_name(name):
            continue
        path = directory / name
        if path.is_symlink():
            continue
        try:
            stat = path.stat()
        except OSError:
            continue
        if not _is_old(stat.st_mtime, cutoff):
            continue
        items.append(
            CleanItem(path=path, kind="rest", size_bytes=stat.st_size, modified_at=stat.st_mtime)
        )
    return items


def _collect_cache(
    cache_root: Path,
    cutoff: float | None,
    errors: list[dict[str, str]],
) -> list[CleanItem]:
    items: list[CleanItem] = []
    try:
        children = list(cache_root.iterdir())
    except OSError as exc:
        errors.append({"path": str(cache_root), "error": str(exc)})
        return items

    if not children:
        try:
            stat = cache_root.stat()
        except OSError:
            return items
        if _is_old(stat.st_mtime, cutoff):
            items.append(
                CleanItem(
                    path=cache_root,
                    kind="cache",
                    size_bytes=0,
                    modified_at=stat.st_mtime,
                )
            )
        return items

    for child in children:
        if child.is_symlink():
            continue
        try:
            stat = child.stat()
        except OSError:
            continue
        if child.is_dir():
            size, newest = _tree_usage(child)
            if _is_old(newest, cutoff):
                items.append(
                    CleanItem(
                        path=child,
                        kind="cache",
                        size_bytes=size,
                        modified_at=newest,
                    )
                )
        elif _is_old(stat.st_mtime, cutoff):
            items.append(
                CleanItem(
                    path=child,
                    kind="cache",
                    size_bytes=stat.st_size,
                    modified_at=stat.st_mtime,
                )
            )
    return items


def find_candidates(
    roots: Iterable[Path | str],
    *,
    older_than: str | float = "7d",
    include_cache: bool = True,
    include_rests: bool = True,
    now: float | None = None,
) -> tuple[list[CleanItem], list[dict[str, str]]]:
    """Busca cachés y restos sin borrar nada."""
    seconds = parse_age(older_than)
    moment = time.time() if now is None else now
    cutoff = None if seconds <= 0 else moment - seconds
    items: list[CleanItem] = []
    errors: list[dict[str, str]] = []

    for raw_root in roots:
        root = Path(raw_root).expanduser()
        if not root.exists():
            continue
        if not root.is_dir():
            errors.append({"path": str(root), "error": "No es una carpeta."})
            continue
        try:
            walker = os.walk(root, followlinks=False)
            for dirpath, dirnames, filenames in walker:
                base = Path(dirpath)
                if CACHE_DIRNAME in dirnames:
                    cache_root = base / CACHE_DIRNAME
                    dirnames.remove(CACHE_DIRNAME)
                    if include_cache:
                        items.extend(_collect_cache(cache_root, cutoff, errors))
                dirnames[:] = [
                    name
                    for name in dirnames
                    if name != CACHE_DIRNAME
                    and not name.startswith(".")
                    and not (base / name).is_symlink()
                ]
                if include_rests:
                    items.extend(_collect_rests(base, filenames, cutoff))
        except OSError as exc:
            errors.append({"path": str(root), "error": str(exc)})

    items.sort(key=lambda item: str(item.path).casefold())
    return items, errors


def _is_safe(item: CleanItem) -> bool:
    """Solo se permite borrar caché y restos conocidos."""
    if item.kind == "rest":
        return is_rest_name(item.path.name) and not item.path.is_symlink()
    if item.kind != "cache":
        return False
    if item.path.name == CACHE_DIRNAME:
        return True
    return item.path.parent.name == CACHE_DIRNAME and not item.path.is_symlink()


def _remove(item: CleanItem) -> str | None:
    if not _is_safe(item):
        return "Ruta no permitida: solo se limpia caché y restos temporales."
    try:
        if item.path.is_dir() and not item.path.is_symlink():
            shutil.rmtree(item.path)
        else:
            item.path.unlink(missing_ok=True)
    except OSError as exc:
        return str(exc) or exc.__class__.__name__

    if item.kind == "cache" and item.path.parent.name == CACHE_DIRNAME:
        with contextlib.suppress(OSError):
            item.path.parent.rmdir()
    return None


def clean(
    roots: Iterable[Path | str] | None = None,
    *,
    older_than: str | float = "7d",
    dry_run: bool = False,
    include_cache: bool = True,
    include_rests: bool = True,
    now: float | None = None,
) -> CleanResult:
    """Limpia caché y restos. Con ``dry_run`` solo calcula lo que borraría."""
    root_list = [Path(root).expanduser() for root in roots or []]
    if not root_list:
        from .config import DOWNLOADS_DIR

        root_list = [DOWNLOADS_DIR]

    seconds = parse_age(older_than)
    result = CleanResult(roots=root_list, older_than=seconds, dry_run=dry_run)

    seen: set[str] = set()
    for root in root_list:
        items, errors = find_candidates(
            [root],
            older_than=seconds,
            include_cache=include_cache,
            include_rests=include_rests,
            now=now,
        )
        result.errors.extend(errors)
        for item in items:
            try:
                key = os.path.normcase(str(item.path.resolve()))
            except OSError:
                key = os.path.normcase(str(item.path.absolute()))
            if key in seen:
                continue
            seen.add(key)
            result.candidates.append(item)

    result.candidates.sort(key=lambda item: str(item.path).casefold())
    if dry_run:
        return result

    for item in result.candidates:
        error = _remove(item)
        if error is None:
            result.deleted.append(item)
        else:
            result.errors.append({"path": str(item.path), "error": error})
    return result


def format_report(result: CleanResult) -> str:
    """Resumen en español para la salida del CLI."""
    lines = ["Limpieza de caché y restos temporales"]
    lines.append(f"Carpetas: {', '.join(str(root) for root in result.roots)}")
    lines.append(f"Antigüedad mínima: {format_age(result.older_than)}")
    if result.dry_run:
        lines.append("Modo: simulación (no se ha borrado nada)")

    if not result.candidates:
        lines.append("No hay caché ni restos que limpiar.")
    else:
        for item in result.candidates:
            label = "caché" if item.kind == "cache" else "resto"
            lines.append(f"  - [{label}] {item.path} ({format_size(item.size_bytes)})")
        if result.dry_run:
            lines.append(
                f"Se eliminarían {len(result.candidates)} elemento(s); "
                f"se liberarían {format_size(result.candidate_bytes)}."
            )
        else:
            lines.append(
                f"Se eliminaron {len(result.deleted)} de {len(result.candidates)} elemento(s); "
                f"{format_size(result.deleted_bytes)} liberados."
            )

    for error in result.errors:
        lines.append(f"  Aviso: {error['path']}: {error['error']}")
    return "\n".join(lines)
