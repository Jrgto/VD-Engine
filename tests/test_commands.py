"""Tests de los constructores de comandos no interactivos."""

from __future__ import annotations

from pathlib import Path

from vd.commands import build_download_command
from vd.models import (
    DownloadOptions,
    SubtitleChoice,
    SubtitleOptions,
    automatic_subtitle_languages,
    legacy_subtitle_fields,
    manual_subtitle_languages,
    normalize_subtitle_tracks,
    subtitle_options_from_legacy,
    subtitle_tracks_from_json,
    subtitle_tracks_to_json,
)


def _options(tmp_path: Path, **kwargs: object) -> DownloadOptions:
    return DownloadOptions(url="https://example.com/v", output_dir=tmp_path, **kwargs)


def test_download_command_without_subtitles_has_no_subtitle_flags(tmp_path: Path) -> None:
    command = build_download_command(_options(tmp_path))

    assert "--write-subs" not in command
    assert "--write-auto-subs" not in command
    assert "--sub-langs" not in command
    assert "--sub-format" not in command
    assert "--embed-subs" not in command


def test_download_command_with_several_manual_tracks(tmp_path: Path) -> None:
    options = _options(
        tmp_path,
        subtitles=SubtitleOptions(
            tracks=(
                SubtitleChoice(language="es"),
                SubtitleChoice(language="en"),
                SubtitleChoice(language="ES"),
            )
        ),
    )

    command = build_download_command(options)

    assert command[command.index("--write-subs") + 1] == "--sub-langs"
    assert command[command.index("--sub-langs") + 1] == "en,es"
    assert "--write-auto-subs" not in command


def test_download_command_with_automatic_tracks(tmp_path: Path) -> None:
    options = _options(
        tmp_path,
        subtitles=SubtitleOptions(
            tracks=(
                SubtitleChoice(language="ja", automatic=True),
                SubtitleChoice(language="en", automatic=True),
            )
        ),
    )

    command = build_download_command(options)

    assert command[command.index("--write-auto-subs") + 1] == "--sub-langs"
    assert command[command.index("--sub-langs") + 1] == "en,ja"
    assert "--write-subs" not in command


def test_download_command_mixes_manual_and_automatic_tracks(tmp_path: Path) -> None:
    options = _options(
        tmp_path,
        subtitles=SubtitleOptions(
            tracks=(
                SubtitleChoice(language="es"),
                SubtitleChoice(language="en"),
                SubtitleChoice(language="ja", automatic=True),
            ),
            format="srt",
            embed=True,
        ),
    )

    command = build_download_command(options)

    assert command.count("--sub-langs") == 2
    assert "--write-subs" not in command
    assert command[command.index("--sub-langs") + 1] == "en,es"
    assert command[command.index("--write-auto-subs") + 1] == "--sub-langs"
    assert command[command.index("--sub-langs", command.index("--sub-langs") + 1) + 1] == "ja"
    assert command[command.index("--sub-format") + 1] == "srt"
    assert "--embed-subs" in command


def test_download_command_embed_forces_srt_without_writing_separate_files(
    tmp_path: Path,
) -> None:
    options = _options(
        tmp_path,
        subtitles=SubtitleOptions(
            tracks=(SubtitleChoice(language="es"),),
            format="vtt",
            embed=True,
        ),
    )

    command = build_download_command(options)

    assert "--embed-subs" in command
    assert "--write-subs" not in command
    assert "--write-auto-subs" not in command
    assert command[command.index("--sub-langs") + 1] == "es"
    assert command[command.index("--sub-format") + 1] == "srt"


def test_download_command_embed_keeps_auto_subtitle_mode(tmp_path: Path) -> None:
    options = _options(
        tmp_path,
        subtitles=SubtitleOptions(
            tracks=(SubtitleChoice(language="ja", automatic=True),),
            embed=True,
        ),
    )

    command = build_download_command(options)

    assert "--write-subs" not in command
    assert command[command.index("--write-auto-subs") + 1] == "--sub-langs"
    assert command[command.index("--sub-langs") + 1] == "ja"
    assert "--embed-subs" in command


def test_download_command_accepts_legacy_single_subtitle(tmp_path: Path) -> None:
    command = build_download_command(_options(tmp_path, subtitle="en", automatic_subtitle=True))

    assert command[command.index("--write-auto-subs") + 1] == "--sub-langs"
    assert command[command.index("--sub-langs") + 1] == "en"


def test_subtitle_normalization_deduplicates_and_splits_modes() -> None:
    tracks = normalize_subtitle_tracks(
        (
            SubtitleChoice(language=" ES "),
            SubtitleChoice(language="es"),
            SubtitleChoice(language="ja", automatic=True),
            SubtitleChoice(language=""),
        )
    )

    assert tracks == (
        SubtitleChoice(language="es"),
        SubtitleChoice(language="ja", automatic=True),
    )
    assert manual_subtitle_languages(tracks) == ("es",)
    assert automatic_subtitle_languages(tracks) == ("ja",)
    assert legacy_subtitle_fields(tracks) == ("es", 0)


def test_subtitle_options_from_legacy_and_json_roundtrip() -> None:
    options = subtitle_options_from_legacy("en", automatic_subtitle=True, format="vtt", embed=True)

    assert options.tracks == (SubtitleChoice(language="en", automatic=True),)
    assert options.format == "vtt"
    assert options.embed is True
    assert subtitle_tracks_to_json(options.tracks) == (
        '[{"language":"en","automatic":true,"forced":false,"name":null}]'
    )
    assert subtitle_tracks_from_json(subtitle_tracks_to_json(options.tracks)) == options.tracks
    assert subtitle_tracks_from_json("no es json") == ()
    assert subtitle_tracks_to_json(()) is None


def test_download_command_does_not_embed_subtitles_in_audio(tmp_path: Path) -> None:
    options = _options(
        tmp_path,
        audio=True,
        subtitles=SubtitleOptions(
            tracks=(SubtitleChoice(language="es"),),
            embed=True,
        ),
    )

    command = build_download_command(options)

    assert "--embed-subs" not in command
