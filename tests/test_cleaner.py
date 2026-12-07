"""Tests de la limpieza de caché y restos temporales."""

from __future__ import annotations

import os
from pathlib import Path

import pytest

from vd import cleaner

NOW = 1_700_000_000.0
WEEK = 7 * 24 * 60 * 60


def touch(path: Path, *, when: float = NOW, content: bytes = b"x") -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    os.utime(path, (when, when))
    return path


def make_cache(root: Path, name: str, *, when: float = NOW, size: int = 10) -> Path:
    cache = root / "sub" / ".vd-cache" / name
    touch(cache / "000000.ts", when=when, content=b"x" * size)
    touch(cache / "manifest.json", when=when, content=b"{}")
    return cache


def test_parse_age_accepts_units_and_aliases() -> None:
    assert cleaner.parse_age(None) == 0
    assert cleaner.parse_age(0) == 0
    assert cleaner.parse_age("0") == 0
    assert cleaner.parse_age("todo") == 0
    assert cleaner.parse_age("45s") == 45
    assert cleaner.parse_age("30m") == 1800
    assert cleaner.parse_age("12h") == 43200
    assert cleaner.parse_age("7d") == WEEK
    assert cleaner.parse_age("2w") == 2 * WEEK
    assert cleaner.parse_age("1.5d") == 1.5 * 24 * 60 * 60
    assert cleaner.parse_age(90) == 90


def test_parse_age_rejects_invalid_values() -> None:
    with pytest.raises(ValueError, match="número"):
        cleaner.parse_age("semana")
    with pytest.raises(ValueError, match="s, m, h, d o w"):
        cleaner.parse_age("7 dias")
    with pytest.raises(ValueError, match="negativa"):
        cleaner.parse_age(-1)
    with pytest.raises(ValueError, match="negativa"):
        cleaner.parse_age("-7d")


def test_format_age_labels() -> None:
    assert cleaner.format_age(0) == "sin límite"
    assert cleaner.format_age(2 * WEEK) == "2 semana(s)"
    assert cleaner.format_age(3 * 24 * 60 * 60) == "3 día(s)"
    assert cleaner.format_age(5 * 60 * 60) == "5 hora(s)"
    assert cleaner.format_age(90 * 60) == "1.5 hora(s)"
    assert cleaner.format_age(45 * 60) == "45 minuto(s)"
    assert cleaner.format_age(30) == "30 segundo(s)"


def test_is_rest_name_detects_known_temporary_files() -> None:
    assert cleaner.is_rest_name(".video.vdmeta.mp4") is True
    assert cleaner.is_rest_name("video.mp4.part") is True
    assert cleaner.is_rest_name("video.mp4.part-Frag12") is True
    assert cleaner.is_rest_name("video.ytdl") is True
    assert cleaner.is_rest_name("video.temp") is True
    assert cleaner.is_rest_name("video.mp4") is False
    assert cleaner.is_rest_name("notas.txt") is False


def test_find_candidates_respects_age_without_deleting(tmp_path: Path) -> None:
    old_cache = make_cache(tmp_path, "old", when=NOW - 10 * 24 * 60 * 60)
    new_cache = make_cache(tmp_path, "new", when=NOW)
    old_rest = touch(tmp_path / "old.mp4.part", when=NOW - 10 * 24 * 60 * 60)
    new_rest = touch(tmp_path / "new.mp4.part", when=NOW)
    final = touch(tmp_path / "video.mp4", when=NOW - 10 * 24 * 60 * 60)

    items, errors = cleaner.find_candidates([tmp_path], older_than="7d", now=NOW)

    assert errors == []
    paths = {item.path for item in items}
    assert old_cache in paths
    assert old_rest in paths
    assert new_cache not in paths
    assert new_rest not in paths
    assert final not in paths
    assert all(item.kind in {"cache", "rest"} for item in items)


def test_clean_removes_cache_and_rests_but_keeps_finals(tmp_path: Path) -> None:
    old_cache = make_cache(tmp_path, "old", when=NOW - 10 * 24 * 60 * 60, size=32)
    new_cache = make_cache(tmp_path, "new", when=NOW)
    old_rest = touch(tmp_path / "video.mp4.part", when=NOW - 10 * 24 * 60 * 60)
    new_rest = touch(tmp_path / "reciente.mp4.part", when=NOW)
    final = touch(tmp_path / "video.mp4", when=NOW - 10 * 24 * 60 * 60, content=b"final")

    result = cleaner.clean([tmp_path], older_than="7d", now=NOW)

    assert not old_cache.exists()
    assert not old_rest.exists()
    assert new_cache.exists()
    assert new_rest.exists()
    assert final.exists() and final.read_bytes() == b"final"
    assert len(result.deleted) == len(result.candidates) == 2
    assert result.deleted_bytes >= 32
    assert result.errors == []


def test_clean_dry_run_changes_nothing(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, "old", when=NOW - 10 * 24 * 60 * 60, size=16)
    rest = touch(tmp_path / ".video.vdmeta.mp4", when=NOW - 10 * 24 * 60 * 60)

    result = cleaner.clean([tmp_path], older_than="7d", dry_run=True, now=NOW)

    assert cache.exists()
    assert rest.exists()
    assert result.dry_run is True
    assert result.deleted == []
    assert result.deleted_bytes == 0
    assert len(result.candidates) == 2
    assert result.candidate_bytes >= 16
    payload = result.as_dict()
    assert payload["deleted"] == 0
    assert payload["candidate_bytes"] == result.candidate_bytes
    assert payload["roots"] == [str(tmp_path)]


def test_clean_removes_empty_cache_root(tmp_path: Path) -> None:
    cache_root = tmp_path / ".vd-cache"
    cache_root.mkdir()
    os.utime(cache_root, (NOW - 10 * 24 * 60 * 60,) * 2)

    result = cleaner.clean([tmp_path], older_than="7d", now=NOW)

    assert not cache_root.exists()
    assert len(result.deleted) == 1


def test_clean_ignores_empty_cache_root_recent(tmp_path: Path) -> None:
    cache_root = tmp_path / ".vd-cache"
    cache_root.mkdir()

    result = cleaner.clean([tmp_path], older_than="7d", now=NOW)

    assert cache_root.exists()
    assert result.candidates == []


def test_clean_without_age_limit_removes_everything(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, "fresh", when=NOW)

    result = cleaner.clean([tmp_path], older_than="0", now=NOW)

    assert not cache.exists()
    assert len(result.deleted) == 1


def test_clean_cache_only_keeps_rests(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, "old", when=NOW - 10 * 24 * 60 * 60)
    rest = touch(tmp_path / "video.mp4.part", when=NOW - 10 * 24 * 60 * 60)

    result = cleaner.clean([tmp_path], older_than="7d", include_rests=False, now=NOW)

    assert not cache.exists()
    assert rest.exists()
    assert [item.path for item in result.deleted] == [cache]


def test_clean_missing_and_file_roots(tmp_path: Path) -> None:
    file_root = touch(tmp_path / "archivo.txt")

    result = cleaner.clean(
        [tmp_path / "no-existe", file_root],
        older_than="7d",
        now=NOW,
    )

    assert result.candidates == []
    assert result.errors == [{"path": str(file_root), "error": "No es una carpeta."}]


def test_clean_reports_and_skips_unsafe_items(tmp_path: Path) -> None:
    final = touch(tmp_path / "video.mp4")
    item = cleaner.CleanItem(path=final, kind="rest", size_bytes=5, modified_at=NOW)

    assert cleaner._remove(item) is not None
    assert final.exists()

    cache_item = cleaner.CleanItem(
        path=tmp_path / "otra" / "carpeta",
        kind="cache",
        size_bytes=0,
        modified_at=NOW,
    )
    assert cleaner._remove(cache_item) is not None

    assert (
        cleaner._remove(
            cleaner.CleanItem(path=final, kind="otro", size_bytes=0, modified_at=NOW)  # type: ignore[arg-type]
        )
        is not None
    )


def test_clean_collects_errors_from_unreadable_cache(tmp_path: Path, monkeypatch) -> None:
    make_cache(tmp_path, "old", when=NOW - 10 * 24 * 60 * 60)
    cache_root = tmp_path / "sub" / ".vd-cache"
    real_iterdir = Path.iterdir

    def broken_iterdir(self: Path):
        if self == cache_root:
            raise OSError("sin permiso")
        return real_iterdir(self)

    monkeypatch.setattr(Path, "iterdir", broken_iterdir)

    result = cleaner.clean([tmp_path], older_than="7d", now=NOW)

    assert result.candidates == []
    assert result.errors and result.errors[0]["path"] == str(cache_root)
    assert "sin permiso" in result.errors[0]["error"]


def test_format_report_dry_run_and_real(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, "old", when=NOW - 10 * 24 * 60 * 60, size=20)
    rest = touch(tmp_path / "video.mp4.part", when=NOW - 10 * 24 * 60 * 60)

    preview = cleaner.clean([tmp_path], older_than="7d", dry_run=True, now=NOW)
    text = cleaner.format_report(preview)
    assert "Modo: simulación" in text
    assert "Se eliminarían 2 elemento(s)" in text
    assert "caché" in text and "resto" in text

    real = cleaner.clean([tmp_path], older_than="7d", now=NOW)
    text = cleaner.format_report(real)
    assert "Se eliminaron 2 de 2 elemento(s)" in text
    assert "No hay caché ni restos" in cleaner.format_report(
        cleaner.clean([tmp_path], older_than="7d", now=NOW)
    )
    assert not cache.exists()
    assert not rest.exists()


def test_format_report_includes_errors(tmp_path: Path) -> None:
    result = cleaner.CleanResult(roots=[tmp_path], older_than=0, dry_run=False)
    result.errors.append({"path": "x", "error": "fallo"})

    assert "Aviso: x: fallo" in cleaner.format_report(result)


def test_find_candidates_skips_hidden_directories(tmp_path: Path) -> None:
    hidden = tmp_path / ".oculta" / ".vd-cache" / "hash"
    touch(hidden / "000000.ts", when=NOW - 10 * 24 * 60 * 60)

    items, errors = cleaner.find_candidates([tmp_path], older_than="7d", now=NOW)

    assert items == []
    assert errors == []


def test_find_candidates_duplicate_roots_are_merged(tmp_path: Path) -> None:
    cache = make_cache(tmp_path, "old", when=NOW - 10 * 24 * 60 * 60)

    result = cleaner.clean([tmp_path, tmp_path], older_than="7d", dry_run=True, now=NOW)

    assert [item.path for item in result.candidates] == [cache]


def test_clean_uses_downloads_by_default(tmp_path: Path, monkeypatch) -> None:
    cache = make_cache(tmp_path, "old", when=NOW - 10 * 24 * 60 * 60)
    monkeypatch.setattr("vd.config.DOWNLOADS_DIR", tmp_path)

    result = cleaner.clean([], older_than="7d", dry_run=True, now=NOW)

    assert result.roots == [tmp_path]
    assert [item.path for item in result.candidates] == [cache]


def test_clean_removes_file_inside_cache_root(tmp_path: Path) -> None:
    cache_root = tmp_path / ".vd-cache"
    cache_root.mkdir()
    orphan = touch(cache_root / "suelto.bin", when=NOW - 10 * 24 * 60 * 60)

    result = cleaner.clean([tmp_path], older_than="7d", now=NOW)

    assert not orphan.exists()
    assert not cache_root.exists()
    assert result.deleted[0].kind == "cache"


def test_clean_reports_remove_failure(tmp_path: Path, monkeypatch) -> None:
    cache = make_cache(tmp_path, "old", when=NOW - 10 * 24 * 60 * 60)

    def fail(*_args, **_kwargs):
        raise PermissionError("bloqueado")

    monkeypatch.setattr(cleaner.shutil, "rmtree", fail)

    result = cleaner.clean([tmp_path], older_than="7d", now=NOW)

    assert cache.exists()
    assert result.deleted == []
    assert result.errors == [{"path": str(cache), "error": "bloqueado"}]


def test_find_candidates_reports_walk_error(tmp_path: Path, monkeypatch) -> None:
    def broken_walk(*_args, **_kwargs):
        raise OSError("no se puede recorrer")

    monkeypatch.setattr(cleaner.os, "walk", broken_walk)

    items, errors = cleaner.find_candidates([tmp_path], older_than="7d", now=NOW)

    assert items == []
    assert errors == [{"path": str(tmp_path), "error": "no se puede recorrer"}]


def test_tree_usage_falls_back_to_directory(tmp_path: Path) -> None:
    empty = tmp_path / "vacia"
    empty.mkdir()
    os.utime(empty, (NOW, NOW))

    size, newest = cleaner._tree_usage(empty)

    assert size == 0
    assert newest == NOW
