"""Tests de los presets de descarga y conversión."""

from __future__ import annotations

import sqlite3
from pathlib import Path

from vd import presets


def test_save_list_update_and_delete(tmp_path: Path) -> None:
    db = tmp_path / "presets.db"
    saved = presets.save_preset(
        name="  1080p con etiquetas  ",
        kind="download",
        settings={"quality": 1080, "tags": ["demo"], "embed_tags": True},
        db_path=db,
    )

    assert saved is not None
    assert saved["name"] == "1080p con etiquetas"
    assert saved["settings"] == {"quality": 1080, "tags": ["demo"], "embed_tags": True}
    assert [item["id"] for item in presets.list_presets(kind="download", db_path=db)] == [
        saved["id"]
    ]
    assert presets.list_presets(kind="convert", db_path=db) == []

    updated = presets.save_preset(
        name="1080p con etiquetas",
        kind="download",
        settings={"quality": 720},
        db_path=db,
    )
    assert updated is not None and updated["id"] == saved["id"]
    rows = presets.list_presets(db_path=db)
    assert len(rows) == 1
    assert rows[0]["settings"] == {"quality": 720}
    assert presets.get_preset(saved["id"], db_path=db)["name"] == "1080p con etiquetas"  # type: ignore[index]

    assert presets.delete_preset(saved["id"], db_path=db) is True
    assert presets.delete_preset(saved["id"], db_path=db) is False
    presets.save_preset(name="MKV", kind="convert", settings={}, db_path=db)
    assert presets.clear_presets(db_path=db) == 1


def test_invalid_presets_never_raise(tmp_path: Path) -> None:
    db = tmp_path / "presets.db"

    assert presets.save_preset(name="   ", kind="download", settings={}, db_path=db) is None
    assert presets.save_preset(name="x", kind="otro", settings={}, db_path=db) is None
    assert presets.save_preset(name="x", kind="download", settings={"a": {1}}, db_path=db) is None  # type: ignore[dict-item]
    assert presets.list_presets(db_path=db) == []
    assert presets.get_preset(99, db_path=db) is None


def test_bad_database_never_raises(tmp_path: Path) -> None:
    bad = tmp_path / "no-es-una-base.db"
    bad.write_text("no soy sqlite", encoding="utf-8")

    assert presets.save_preset(name="x", kind="download", settings={}, db_path=bad) is None
    assert presets.list_presets(db_path=bad) == []
    assert presets.get_preset(1, db_path=bad) is None
    assert presets.delete_preset(1, db_path=bad) is False
    assert presets.clear_presets(db_path=bad) == 0


def test_helpers_ignore_non_dict_and_corrupt_settings(tmp_path: Path) -> None:
    assert presets._clean_settings("no es un dict") == {}

    db = tmp_path / "presets.db"
    assert presets.save_preset(name="Roto", kind="download", settings={}, db_path=db)
    connection = sqlite3.connect(db)
    try:
        connection.execute("UPDATE presets SET settings = 'no-json'")
        connection.commit()
    finally:
        connection.close()

    rows = presets.list_presets(db_path=db)

    assert rows[0]["settings"] == {}
