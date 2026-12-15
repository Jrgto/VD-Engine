"""Tests del historial persistente de descargas."""

from __future__ import annotations

import sqlite3
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from vd import history
from vd.models import SubtitleChoice


def test_record_and_list(tmp_path: Path) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"x" * 12345)
    db = tmp_path / "historial.db"

    entry_id = history.record_download(
        url="https://example.com/video",
        title="Demo",
        path=media,
        kind="video",
        height=720,
        duration=12.5,
        db_path=db,
    )

    assert entry_id == 1
    rows = history.list_downloads(db_path=db)
    assert len(rows) == 1
    row = rows[0]
    assert row["title"] == "Demo"
    assert row["site"] == "example.com"
    assert row["source_url"] == "https://example.com/video"
    assert row["path"] == str(media)
    assert row["size_bytes"] == 12345
    assert row["kind"] == "video"
    assert row["height"] == 720
    assert row["duration"] == 12.5
    assert row["status"] == "done"
    assert row["created_at"]


def test_record_stores_embed_tags(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"

    history.record_download(
        url="https://example.com/con-etiquetas",
        title="Con etiquetas",
        tags=["meme"],
        embed_tags=True,
        db_path=db,
    )
    history.record_download(
        url="https://example.com/sin-etiquetas",
        title="Sin etiquetas",
        db_path=db,
    )

    rows = history.list_downloads(db_path=db)
    assert {row["title"]: row["embed_tags"] for row in rows} == {
        "Con etiquetas": True,
        "Sin etiquetas": False,
    }


def test_record_stores_subtitle_and_server(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"

    history.record_download(
        url="https://example.com/video",
        title="Demo",
        subtitle="es",
        automatic_subtitle=True,
        server="segment-server",
        db_path=db,
    )

    row = history.list_downloads(db_path=db)[0]
    assert row["subtitle"] == "es"
    assert row["subtitle_auto"] == 1
    assert row["server"] == "segment-server"
    assert history.normalize_option("  segment-server  ") == "segment-server"
    assert history.normalize_option("   ") is None
    assert history.normalize_option(None) is None


def test_record_stores_multiple_subtitle_tracks(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"

    history.record_download(
        url="https://example.com/video",
        title="Demo",
        subtitles=(
            SubtitleChoice(language="es"),
            SubtitleChoice(language="en", forced=True),
            SubtitleChoice(language="ja", automatic=True),
        ),
        db_path=db,
    )

    row = history.list_downloads(db_path=db)[0]
    assert row["subtitle"] == "es"
    assert row["subtitle_auto"] == 0
    assert row["subtitles"] == [
        {"language": "es", "automatic": False, "forced": False, "name": None},
        {"language": "en", "automatic": False, "forced": True, "name": None},
        {"language": "ja", "automatic": True, "forced": False, "name": None},
    ]


def test_migrates_subtitles_column_from_legacy_columns(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    connection = sqlite3.connect(str(db))
    connection.executescript(
        """
        CREATE TABLE downloads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            title TEXT NOT NULL,
            site TEXT,
            source_url TEXT NOT NULL,
            path TEXT,
            size_bytes INTEGER,
            kind TEXT NOT NULL DEFAULT 'video',
            height INTEGER,
            subtitle TEXT,
            subtitle_auto INTEGER NOT NULL DEFAULT 0,
            server TEXT,
            duration REAL,
            genre TEXT,
            rating INTEGER,
            status TEXT NOT NULL DEFAULT 'done',
            error TEXT
        );
        """
    )
    connection.execute(
        "INSERT INTO downloads (created_at, title, source_url, subtitle, subtitle_auto) "
        "VALUES (?, ?, ?, ?, ?)",
        ("2024-01-01T00:00:00", "Antigua", "https://example.com/v", "es", 1),
    )
    connection.commit()
    connection.close()

    row = history.list_downloads(db_path=db)[0]

    assert row["subtitle"] == "es"
    assert row["subtitle_auto"] == 1
    assert row["subtitles"] == [
        {"language": "es", "automatic": True, "forced": False, "name": None}
    ]


def test_session_enables_wal_and_busy_timeout(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"

    with history._session(db) as connection:
        journal = connection.execute("PRAGMA journal_mode").fetchone()[0]
        timeout = connection.execute("PRAGMA busy_timeout").fetchone()[0]

    assert journal.lower() == "wal"
    assert timeout == 5000


def test_open_connection_retries_when_locked(tmp_path: Path, monkeypatch) -> None:
    db = tmp_path / "historial.db"
    real_connect = sqlite3.connect
    attempts = 0

    def flaky(*args, **kwargs):
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise sqlite3.OperationalError("database is locked")
        return real_connect(*args, **kwargs)

    monkeypatch.setattr(sqlite3, "connect", flaky)

    with history._session(db) as connection:
        assert connection.execute("PRAGMA busy_timeout").fetchone()[0] == 5000

    assert attempts == 2


def test_record_resolves_media_extension(tmp_path: Path) -> None:
    actual = tmp_path / "Demo.mkv"
    actual.write_bytes(b"abc")
    db = tmp_path / "historial.db"

    history.record_download(
        url="https://example.com/video",
        title="Demo",
        path=tmp_path / "Demo.mp4",
        db_path=db,
    )

    row = history.list_downloads(db_path=db)[0]
    assert row["path"] == str(actual)
    assert row["size_bytes"] == 3


def test_record_without_file_stores_none_size(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"

    history.record_download(
        url="https://x.com/usuario/status/1",
        title="X",
        path=tmp_path / "no-existe.mp4",
        db_path=db,
    )

    row = history.list_downloads(db_path=db)[0]
    assert row["path"] == str(tmp_path / "no-existe.mp4")
    assert row["size_bytes"] is None
    assert row["site"] == "x.com"


def test_record_uses_explicit_site(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"

    history.record_download(
        url="https://www.youtube.com/watch?v=1",
        title="Vídeo",
        site="YouTube",
        db_path=db,
    )

    assert history.list_downloads(db_path=db)[0]["site"] == "YouTube"


def test_list_filters_and_order(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    for title, site in [
        ("Uno", "youtube.com"),
        ("Dos", "jpeg-hls"),
        ("Tres", "youtube.com"),
    ]:
        history.record_download(url=f"https://{site}/v", title=title, site=site, db_path=db)

    assert [row["title"] for row in history.list_downloads(db_path=db, site="youtube.com")] == [
        "Tres",
        "Uno",
    ]
    assert [row["title"] for row in history.list_downloads(db_path=db, query="Dos")] == ["Dos"]
    assert [row["title"] for row in history.list_downloads(db_path=db, limit=1)] == ["Tres"]


def test_delete_and_clear(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    first = history.record_download(url="https://a.example/v", title="Uno", db_path=db)
    history.record_download(url="https://b.example/v", title="Dos", db_path=db)

    assert first is not None
    assert history.delete_download(first, db_path=db) is True
    assert history.delete_download(first, db_path=db) is False
    assert history.clear_downloads(db_path=db) == 1
    assert history.list_downloads(db_path=db) == []


@pytest.mark.parametrize(
    ("url", "expected"),
    [
        ("https://www.youtube.com/watch?v=1", "youtube.com"),
        ("https://youtu.be/abc", "youtu.be"),
        ("youtube.com/watch?v=1", "youtube.com"),
        ("https://sub.example.com/x", "sub.example.com"),
    ],
)
def test_site_from_url(url: str, expected: str) -> None:
    assert history.site_from_url(url) == expected


def test_site_from_url_invalid() -> None:
    assert history.site_from_url("") is None
    assert history.site_from_url("http://[::1/x") is None


def test_resolve_media_file_missing_parent(tmp_path: Path) -> None:
    assert history.resolve_media_file(tmp_path / "no" / "existe.mp4") is None


def test_record_never_raises(tmp_path: Path, capsys) -> None:
    # Una base de datos inválida (un directorio) no debe romper la descarga.
    assert history.record_download(url="https://x.com/a", title="X", db_path=tmp_path) is None
    assert "Aviso" in capsys.readouterr().err


def test_list_returns_empty_on_invalid_db(tmp_path: Path, capsys) -> None:
    assert history.list_downloads(db_path=tmp_path) == []
    assert "Aviso" in capsys.readouterr().err


def test_delete_and_clear_never_raise(tmp_path: Path, capsys) -> None:
    assert history.delete_download(1, db_path=tmp_path) is False
    assert history.clear_downloads(db_path=tmp_path) == 0
    assert capsys.readouterr().err.count("Aviso") == 2


def test_record_with_tags_and_genre(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"

    entry_id = history.record_download(
        url="https://example.com/v",
        title="Con etiquetas",
        genre="Comedia",
        tags=["meme", "Gameplay", "meme"],
        db_path=db,
    )

    assert entry_id is not None
    row = history.get_download(entry_id, db_path=db)
    assert row is not None
    assert row["genre"] == "Comedia"
    # Se deduplica sin distinguir mayúsculas y se ordenan alfabéticamente.
    assert row["tags"] == ["Gameplay", "meme"]


def test_normalize_tags_and_genre() -> None:
    assert history.normalize_tags(["  meme  ", "MEME", "", "  ", "tutorial"]) == [
        "meme",
        "tutorial",
    ]
    assert history.normalize_tag("a" * 100) == "a" * history.MAX_TAG_LENGTH
    assert history.normalize_tags(None) == []
    assert history.normalize_genre("  ") is None
    assert history.normalize_genre("  Drama  ") == "Drama"
    assert len(history.normalize_genre("g" * 100) or "") == history.MAX_GENRE_LENGTH

    many = [f"tag{index}" for index in range(history.MAX_TAGS + 5)]
    assert history.normalize_tags(many) == many[: history.MAX_TAGS]


def test_existing_tag_ids_without_tags(tmp_path: Path) -> None:
    with history._session(tmp_path / "historial.db") as connection:
        assert history._existing_tag_ids(connection, []) == []


def test_tag_filter_any_and_all(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    history.record_download(url="https://a/v", title="Uno", tags=["meme"], db_path=db)
    history.record_download(url="https://b/v", title="Dos", tags=["meme", "tutorial"], db_path=db)
    history.record_download(url="https://c/v", title="Tres", tags=["tutorial"], db_path=db)
    history.record_download(url="https://d/v", title="Cuatro", db_path=db)

    any_rows = history.list_downloads(db_path=db, tags=["meme", "tutorial"])
    assert {row["title"] for row in any_rows} == {"Uno", "Dos", "Tres"}

    all_rows = history.list_downloads(db_path=db, tags=["meme", "tutorial"], tag_mode="all")
    assert [row["title"] for row in all_rows] == ["Dos"]


def test_genre_filter_and_count(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    history.record_download(url="https://a/v", title="Uno", genre="Drama", db_path=db)
    history.record_download(url="https://b/v", title="Dos", genre="drama", db_path=db)
    history.record_download(url="https://c/v", title="Tres", genre="Acción", db_path=db)

    assert history.count_downloads(db_path=db, genre="Drama") == 2
    titles = [row["title"] for row in history.list_downloads(db_path=db, genre="drama")]
    assert set(titles) == {"Uno", "Dos"}


def test_sort_orders(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    history.record_download(url="https://a/v", title="Beta", genre="Zeta", tags=["b"], db_path=db)
    media = tmp_path / "grande.mp4"
    media.write_bytes(b"x" * 500)
    history.record_download(
        url="https://b/v",
        title="Alfa",
        path=media,
        genre="Alfa",
        tags=["a"],
        db_path=db,
    )
    assert [row["title"] for row in history.list_downloads(db_path=db, sort="title")] == [
        "Alfa",
        "Beta",
    ]
    assert [row["title"] for row in history.list_downloads(db_path=db, sort="size")] == [
        "Alfa",
        "Beta",
    ]
    assert [row["title"] for row in history.list_downloads(db_path=db, sort="genre")] == [
        "Alfa",
        "Beta",
    ]
    assert [row["title"] for row in history.list_downloads(db_path=db, sort="tag")] == [
        "Alfa",
        "Beta",
    ]


def test_rating_filter_order_and_update(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    history.record_download(url="https://a/v", title="Sin valorar", db_path=db)
    history.record_download(url="https://b/v", title="Una", rating=20, db_path=db)
    history.record_download(url="https://c/v", title="Cinco", rating=99, db_path=db)

    assert history.normalize_rating(80) == 80
    assert history.normalize_rating(120) == 99
    assert history.normalize_rating(-3) == 0
    assert history.normalize_rating("40") == 40
    assert history.normalize_rating("no") is None
    assert history.normalize_rating("") is None
    assert history.normalize_rating(None) is None

    assert [row["title"] for row in history.list_downloads(db_path=db, sort="rating")] == [
        "Cinco",
        "Una",
        "Sin valorar",
    ]
    assert [row["title"] for row in history.list_downloads(db_path=db, min_rating=20)] == [
        "Cinco",
        "Una",
    ]
    assert history.count_downloads(db_path=db, min_rating=99) == 1
    assert history.count_downloads(db_path=db, min_rating=0) == 3

    entry = history.list_downloads(db_path=db, query="Una")[0]
    assert history.update_download_metadata(entry["id"], rating=60, db_path=db) is True
    assert history.get_download(entry["id"], db_path=db)["rating"] == 60  # type: ignore[index]
    assert history.update_download_metadata(entry["id"], rating=None, db_path=db) is True
    assert history.get_download(entry["id"], db_path=db)["rating"] is None  # type: ignore[index]
    assert history.update_download_metadata(entry["id"], db_path=db) is True
    assert history.get_download(entry["id"], db_path=db)["rating"] is None  # type: ignore[index]


def test_update_metadata_and_clear(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    entry_id = history.record_download(
        url="https://a/v", title="Uno", tags=["vieja"], genre="Drama", db_path=db
    )
    assert entry_id is not None

    assert (
        history.update_download_metadata(
            entry_id, tags=["nueva", "otra"], genre="Acción", db_path=db
        )
        is True
    )
    row = history.get_download(entry_id, db_path=db)
    assert row is not None
    assert row["tags"] == ["nueva", "otra"]
    assert row["genre"] == "Acción"

    # Una lista vacía borra las etiquetas y una cadena vacía borra el género.
    assert history.update_download_metadata(entry_id, tags=[], genre="", db_path=db) is True
    row = history.get_download(entry_id, db_path=db)
    assert row is not None
    assert row["tags"] == []
    assert row["genre"] is None

    # Sin argumentos no se toca nada.
    assert history.update_download_metadata(entry_id, db_path=db) is True
    assert history.update_download_metadata(999, tags=["x"], db_path=db) is False


def test_bulk_update_tags(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    first = history.record_download(url="https://a/v", title="Uno", db_path=db)
    second = history.record_download(url="https://b/v", title="Dos", tags=["meme"], db_path=db)
    assert first is not None and second is not None

    assert history.bulk_update_tags([first, second], ["meme", "tutorial"], db_path=db) == 2
    assert history.get_download(first, db_path=db)["tags"] == ["meme", "tutorial"]  # type: ignore[index]

    assert history.bulk_update_tags([first], ["meme"], mode="remove", db_path=db) == 1
    assert history.get_download(first, db_path=db)["tags"] == ["tutorial"]  # type: ignore[index]

    assert history.bulk_update_tags([first], ["única"], mode="replace", db_path=db) == 1
    assert history.get_download(first, db_path=db)["tags"] == ["única"]  # type: ignore[index]

    assert history.bulk_update_tags([], ["x"], db_path=db) == 0
    assert history.bulk_update_tags([first], [], db_path=db) == 0
    assert history.bulk_update_tags([999], ["x"], db_path=db) == 0


def test_list_tags_and_genres(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    history.record_download(
        url="https://a/v", title="Uno", tags=["meme", "tutorial"], genre="Drama", db_path=db
    )
    history.record_download(
        url="https://b/v", title="Dos", tags=["meme"], genre="Acción", db_path=db
    )

    tags = {item["name"]: item["count"] for item in history.list_tags(db_path=db)}
    assert tags == {"meme": 2, "tutorial": 1}

    genres = {item["name"]: item["count"] for item in history.list_genres(db_path=db)}
    assert genres == {"Drama": 1, "Acción": 1}


def test_delete_cascades_tags(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    entry_id = history.record_download(url="https://a/v", title="Uno", tags=["meme"], db_path=db)
    assert entry_id is not None

    assert history.delete_download(entry_id, db_path=db) is True
    # La etiqueta huérfana desaparece del listado de etiquetas.
    assert history.list_tags(db_path=db) == []


def test_filters_by_date_and_size(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    small = tmp_path / "pequeno.mp4"
    small.write_bytes(b"x" * 10)
    large = tmp_path / "grande.mp4"
    large.write_bytes(b"x" * 1000)
    old_id = history.record_download(url="https://a/v", title="Antigua", path=small, db_path=db)
    new_id = history.record_download(url="https://b/v", title="Reciente", path=large, db_path=db)
    assert old_id is not None and new_id is not None
    with history._session(db) as connection:
        connection.execute(
            "UPDATE downloads SET created_at = ? WHERE id = ?",
            ("2024-01-01T10:00:00+00:00", old_id),
        )
        connection.execute(
            "UPDATE downloads SET created_at = ? WHERE id = ?",
            ("2024-06-15T10:00:00+00:00", new_id),
        )

    old = history.list_downloads(db_path=db, date_from="2024-01-01", date_to="2024-01-31")
    assert [row["title"] for row in old] == ["Antigua"]
    recent = history.list_downloads(db_path=db, date_from="2024-06-01")
    assert [row["title"] for row in recent] == ["Reciente"]
    big = history.list_downloads(db_path=db, min_size=100)
    assert [row["title"] for row in big] == ["Reciente"]
    tiny = history.list_downloads(db_path=db, max_size=100)
    assert [row["title"] for row in tiny] == ["Antigua"]
    assert history.count_downloads(db_path=db, min_size=100) == 1


def test_find_download_by_url(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    history.record_download(url="https://a.example/v", title="Uno", db_path=db)
    latest = history.record_download(url="https://a.example/v", title="Dos", db_path=db)

    found = history.find_download_by_url("https://a.example/v", db_path=db)

    assert found is not None
    assert found["id"] == latest
    assert history.find_download_by_url("https://no.example/v", db_path=db) is None
    assert history.find_download_by_url("  ", db_path=db) is None


def test_record_and_list_conversions(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    output = tmp_path / "video_720.mp4"
    output.write_bytes(b"x" * 42)

    entry_id = history.record_conversion(
        source=tmp_path / "video.mp4",
        output=output,
        action="resolution",
        value="720",
        title="Demo",
        duration=12.5,
        db_path=db,
    )

    assert entry_id == 1
    rows = history.list_conversions(db_path=db)
    assert len(rows) == 1
    assert rows[0]["title"] == "Demo"
    assert rows[0]["action"] == "resolution"
    assert rows[0]["value"] == "720"
    assert rows[0]["size_bytes"] == 42
    assert rows[0]["duration"] == 12.5
    assert history.count_conversions(db_path=db) == 1
    assert history.count_conversions(query="Demo", db_path=db) == 1
    assert history.get_conversion(entry_id, db_path=db)["output_path"] == str(output)  # type: ignore[index]

    assert history.delete_conversion(entry_id, db_path=db) is True
    assert history.delete_conversion(entry_id, db_path=db) is False
    history.record_conversion(
        source=tmp_path / "otro.mp4", output=None, action="audio", value="mp3", db_path=db
    )
    assert history.clear_conversions(db_path=db) == 1


def test_find_download_match_by_url_and_title_size(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    media = tmp_path / "Demo.mp4"
    media.write_bytes(b"x" * 10_000)
    history.record_download(url="https://a.example/v", title="Demo", path=media, db_path=db)

    by_url = history.find_download_match(url="https://a.example/v", db_path=db)
    assert by_url is not None
    assert by_url["reason"] == "url"
    assert by_url["download"]["title"] == "Demo"

    by_title = history.find_download_match(
        url="https://otra.example/v", title="demo", size_bytes=10_400, db_path=db
    )
    assert by_title is not None
    assert by_title["reason"] == "title_size"

    assert (
        history.find_download_match(
            url="https://otra.example/v", title="Demo", size_bytes=5_000_000, db_path=db
        )
        is None
    )
    assert history.find_download_match(url="", title="", size_bytes=None, db_path=db) is None
    assert (
        history.find_download_match(
            url="https://otra.example/v",
            title="Demo",
            size_bytes="no-numero",  # type: ignore[arg-type]
            db_path=db,
        )
        is None
    )


def test_conversion_helpers_never_raise(tmp_path: Path, capsys) -> None:
    assert (
        history.record_conversion(
            source=tmp_path / "v.mp4", output=None, action="format", db_path=tmp_path
        )
        is None
    )
    assert history.list_conversions(db_path=tmp_path) == []
    assert history.count_conversions(db_path=tmp_path) == 0
    assert history.delete_conversion(1, db_path=tmp_path) is False
    assert history.clear_conversions(db_path=tmp_path) == 0
    assert capsys.readouterr().err.count("Aviso") >= 4


def test_read_and_update_helpers_never_raise(tmp_path: Path, capsys) -> None:
    media = tmp_path / "video.mp4"
    media.write_bytes(b"x")

    assert history.count_downloads(db_path=tmp_path) == 0
    assert history.get_download(1, db_path=tmp_path) is None
    assert history.find_download_by_path(media, db_path=tmp_path) is None
    assert history.find_download_by_url("https://x.com/v", db_path=tmp_path) is None
    assert history.find_download_match(title="Demo", size_bytes=10, db_path=tmp_path) is None
    assert history.update_download_metadata(1, tags=["x"], db_path=tmp_path) is False
    assert history.bulk_update_tags([1], ["x"], db_path=tmp_path) == 0
    assert history.list_tags(db_path=tmp_path) == []
    assert history.list_genres(db_path=tmp_path) == []
    assert history.get_conversion(1, db_path=tmp_path) is None
    assert capsys.readouterr().err.count("Aviso") >= 10


def test_find_download_by_path(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    media = tmp_path / "video.mp4"
    media.write_bytes(b"x")
    entry_id = history.record_download(
        url="https://example.com/v", title="Demo", path=media, tags=["meme"], db_path=db
    )

    assert history.find_download_by_path(tmp_path / "no-existe.mp4", db_path=db) is None
    another = tmp_path / "otro.mp4"
    another.write_bytes(b"x")
    assert history.find_download_by_path(another, db_path=db) is None
    found = history.find_download_by_path(media, db_path=db)
    assert found is not None
    assert found["id"] == entry_id
    assert found["tags"] == ["meme"]


def test_concurrent_writes_are_serialized(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"

    def write(index: int) -> int | None:
        return history.record_download(
            url=f"https://example.com/{index}",
            title=f"Demo {index}",
            tags=["meme", f"tag{index % 3}"],
            db_path=db,
        )

    with ThreadPoolExecutor(max_workers=8) as pool:
        ids = list(pool.map(write, range(24)))

    assert all(entry_id is not None for entry_id in ids)
    assert len(set(ids)) == 24
    assert history.count_downloads(db_path=db) == 24
    assert history.count_downloads(db_path=db, tags=["meme"]) == 24
    assert len(history.list_tags(db_path=db)) == 4


def test_migrates_old_database(tmp_path: Path) -> None:
    db = tmp_path / "historial.db"
    connection = sqlite3.connect(str(db))
    connection.executescript(
        """
        CREATE TABLE downloads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            created_at TEXT NOT NULL,
            title TEXT NOT NULL,
            site TEXT,
            source_url TEXT NOT NULL,
            path TEXT,
            size_bytes INTEGER,
            kind TEXT NOT NULL DEFAULT 'video',
            height INTEGER,
            duration REAL,
            status TEXT NOT NULL DEFAULT 'done',
            error TEXT
        );
        """
    )
    connection.execute(
        "INSERT INTO downloads (created_at, title, source_url) VALUES (?, ?, ?)",
        ("2024-01-01T00:00:00", "Antigua", "https://example.com/v"),
    )
    connection.commit()
    connection.close()

    rows = history.list_downloads(db_path=db)
    assert len(rows) == 1
    assert rows[0]["title"] == "Antigua"
    assert rows[0]["genre"] is None
    assert rows[0]["subtitle"] is None
    assert rows[0]["subtitle_auto"] == 0
    assert rows[0]["server"] is None
    assert rows[0]["rating"] is None
    assert rows[0]["embed_tags"] is False
    assert rows[0]["tags"] == []

    # El género ya se puede escribir tras la migración.
    assert history.update_download_metadata(rows[0]["id"], genre="Drama", db_path=db) is True
    assert history.get_download(rows[0]["id"], db_path=db)["genre"] == "Drama"  # type: ignore[index]
