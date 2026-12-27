"""Interfaz de línea de comandos: menú interactivo y subcomandos."""

from __future__ import annotations

import argparse
import contextlib
import json
import sys
from pathlib import Path

from . import __version__, converter, diagnostics, downloader
from .config import DOWNLOADS_DIR, Settings
from .cookies import resolve_cookie_arg
from .models import SubtitleChoice, SubtitleOptions, normalize_subtitle_tracks
from .site_setup import build_site_registry
from .util import FFmpegError, ToolError


def _split_languages(value: str | None) -> list[str]:
    """Divide ``es,en`` en idiomas limpios."""
    return [part.strip() for part in (value or "").split(",") if part.strip()]


class _SubLangsAction(argparse.Action):
    """Asocia cada ``--sub-langs`` con la última bandera de modo."""

    def __call__(
        self,
        parser: argparse.ArgumentParser,
        namespace: argparse.Namespace,
        values: object,
        option_string: str | None = None,
    ) -> None:
        del parser, option_string
        if not isinstance(values, str):
            return
        mode = getattr(namespace, "subtitle_mode", None) or "manual"
        specs = getattr(namespace, "subtitle_specs", None)
        if specs is None:
            specs = []
            namespace.subtitle_specs = specs
        for language in _split_languages(values):
            specs.append((language, mode == "automatic"))


def build_parser(settings: Settings | None = None) -> argparse.ArgumentParser:
    downloads_dir = settings.downloads_dir if settings is not None else DOWNLOADS_DIR
    parser = argparse.ArgumentParser(
        prog="vd",
        description="Descargador de video/audio y conversor de medios.",
    )
    parser.add_argument("--version", action="version", version=f"vd {__version__}")
    sub = parser.add_subparsers(dest="command")

    dl = sub.add_parser("download", help="descargar video o audio")
    dl.add_argument("url", nargs="?", help="URL del video (se pregunta si falta)")
    dl.add_argument("-a", "--audio", action="store_true", help="solo audio (MP3 192k)")
    dl.add_argument(
        "-q", "--quality", type=int, metavar="ALTURA", help="altura máxima (p. ej. 720)"
    )
    dl.add_argument(
        "-s",
        "--subs",
        metavar="IDIOMA[,IDIOMA...]",
        help="subtítulos manuales a descargar (p. ej. es,en)",
    )
    dl.add_argument(
        "--auto-subs",
        nargs="?",
        const="",
        metavar="IDIOMA[,IDIOMA...]",
        help="subtítulos automáticos; sin idiomas marca --subs como automático",
    )
    dl.add_argument(
        "--write-subs",
        dest="subtitle_mode",
        action="store_const",
        const="manual",
        help="los idiomas de --sub-langs son manuales",
    )
    dl.add_argument(
        "--write-auto-subs",
        dest="subtitle_mode",
        action="store_const",
        const="automatic",
        help="los idiomas de --sub-langs son automáticos",
    )
    dl.add_argument(
        "--sub-langs",
        action=_SubLangsAction,
        metavar="IDIOMA[,IDIOMA...]",
        help="idiomas de subtítulos; se combina con --write-subs/--write-auto-subs",
    )
    dl.add_argument(
        "--sub-format",
        choices=["vtt", "srt", "best"],
        default="best",
        help="formato de los subtítulos (por defecto, best)",
    )
    dl.add_argument(
        "--embed-subs",
        action="store_true",
        help="incrustar los subtítulos en el contenedor de vídeo",
    )
    dl.add_argument("-c", "--cookies", metavar="x|youtube|RUTA", help="archivo de cookies")
    dl.add_argument("--server", metavar="NOMBRE", help="servidor de segmentos preferido (opcional)")
    dl.add_argument(
        "-F",
        "--list-formats",
        action="store_true",
        help="mostrar resoluciones disponibles sin descargar",
    )
    dl.add_argument(
        "--tag",
        action="append",
        metavar="ETIQUETA",
        help="etiqueta para el historial (repetible)",
    )
    playlist_group = dl.add_mutually_exclusive_group()
    playlist_group.add_argument(
        "--playlist",
        dest="playlist",
        action="store_const",
        const="all",
        help="descargar toda la lista de reproducción",
    )
    playlist_group.add_argument(
        "--no-playlist",
        dest="playlist",
        action="store_const",
        const="single",
        help="descargar solo el vídeo indicado (opción por defecto)",
    )
    dl.set_defaults(playlist="ask")
    dl.add_argument(
        "--playlist-items",
        metavar="ELEMENTOS",
        help="entradas concretas de la lista, p. ej. 1,3-5 (implica toda la lista)",
    )
    dl.add_argument("--genre", metavar="GÉNERO", help="género opcional para el historial")
    dl.add_argument(
        "--embed-tags",
        action="store_true",
        help="escribir etiquetas y género dentro del MP4/M4A",
    )
    dl.add_argument("-y", "--yes", action="store_true", help="sin preguntas: mejor calidad")
    dl.add_argument("-o", "--output", type=Path, default=downloads_dir, help="carpeta de salida")
    dl.add_argument(
        "--only-new",
        action="store_true",
        help="omitir lo que ya está en el archivo de descargas de la carpeta de salida",
    )
    dl.add_argument(
        "--download-archive",
        type=Path,
        metavar="ARCHIVO",
        help="archivo de descargas de yt-dlp (por defecto, <salida>/.vd-archive.txt con --only-new)",
    )

    cv = sub.add_parser("convert", help="convertir un archivo multimedia")
    cv.add_argument("path", nargs="?", help="ruta del archivo")
    cv.add_argument("-r", "--resolution", type=int, choices=[1080, 720, 480, 360])
    cv.add_argument("-f", "--format", dest="fmt", choices=["avi", "mkv", "webm", "gif", "mp4"])
    cv.add_argument("-a", "--audio", choices=["mp3", "ogg", "wav", "m4a"])
    cv.add_argument("--compress", type=int, choices=[23, 28, 33], metavar="CRF")
    cv.add_argument("--trim", nargs=2, type=float, metavar=("INICIO", "FIN"))
    cv.add_argument("--info", action="store_true", help="solo mostrar información")
    cv.add_argument("-o", "--output", type=Path, metavar="CARPETA", help="carpeta de salida")
    cv.add_argument("--name", metavar="NOMBRE", help="nombre del resultado, sin extensión")
    cv.add_argument("--title", metavar="TEXTO", help="título para el archivo resultante")
    cv.add_argument("--genre", metavar="GENERO", help="género para el archivo resultante")
    cv.add_argument(
        "--tag",
        action="append",
        dest="tags",
        default=[],
        metavar="ETIQUETA",
        help="etiqueta para el archivo resultante (repetible)",
    )
    cv.add_argument(
        "--rating",
        type=int,
        metavar="0-99",
        help="clasificación de Windows para el archivo resultante",
    )

    sub.add_parser("check", help="comprobar dependencias y carpetas")

    clean = sub.add_parser("clean", help="limpiar caché HLS y restos temporales")
    clean.add_argument(
        "paths",
        nargs="*",
        type=Path,
        metavar="CARPETA",
        help="carpetas a revisar (por defecto, la de descargas)",
    )
    clean.add_argument(
        "--older-than",
        default="7d",
        metavar="EDAD",
        help="antigüedad mínima: 30m, 12h, 7d, 2w o 0 para todo (por defecto 7d)",
    )
    clean.add_argument(
        "--dry-run",
        action="store_true",
        help="solo mostrar lo que se borraría, sin tocar nada",
    )
    clean.add_argument(
        "--cache",
        action="store_true",
        help="limpiar solo la caché HLS, sin restos temporales",
    )

    sub.add_parser("menu", help="menú interactivo (por defecto)")

    web = sub.add_parser("web", help="abrir la interfaz web local")
    web.add_argument("--port", type=int, default=0, help="puerto local (0 = automático)")
    web.add_argument(
        "--no-browser",
        action="store_true",
        help="no abrir el navegador automáticamente",
    )

    probe = sub.add_parser("probe", help="mostrar resoluciones sin descargar")
    probe.add_argument("url", help="URL del video")
    probe.add_argument("-c", "--cookies", metavar="x|youtube|RUTA", help="archivo de cookies")
    probe.add_argument(
        "--server", metavar="NOMBRE", help="servidor de segmentos preferido (opcional)"
    )
    probe.add_argument(
        "--json",
        action="store_true",
        dest="json_output",
        help="salida JSON para scripts",
    )

    return parser


def _menu() -> int:
    while True:
        print("\n====================================")
        print("  DESCARGADOR DE VIDEOS")
        print("====================================")
        print("  1. Descargar video/audio")
        print("  2. Descarga rápida (mejor calidad)")
        print("  3. Convertir video")
        print("  4. Comprobar herramientas")
        print("  5. Abrir interfaz web")
        print("  0. Salir")
        try:
            option = input("\nSeleccione una opción: ").strip()
        except EOFError:
            return 0

        if option == "0":
            return 0
        if option == "1":
            downloader.prompt_download()
        elif option == "2":
            downloader.quick_download()
        elif option == "3":
            converter.convert()
        elif option == "4":
            _check()
        elif option == "5":
            from . import web

            web.run()
        else:
            print("Opción inválida.")


def _check(settings: Settings | None = None) -> int:
    """Delegación al servicio de diagnóstico, conservada para el CLI y los tests."""
    return diagnostics.check_diagnostics(settings)


def _clean(args: argparse.Namespace, settings: Settings | None = None) -> int:
    """Limpia caché y restos; nunca toca los archivos finales."""
    from . import cleaner

    default_root = settings.downloads_dir if settings is not None else DOWNLOADS_DIR
    roots = list(args.paths) or [default_root]
    try:
        result = cleaner.clean(
            roots,
            older_than=args.older_than,
            dry_run=bool(args.dry_run),
            include_rests=not args.cache,
        )
    except ValueError as exc:
        print(f"Antigüedad no válida: {exc}", file=sys.stderr)
        return 2
    print(cleaner.format_report(result))
    return 1 if result.errors else 0


def _configure_stdio() -> None:
    """Evita UnicodeEncodeError con acentos en consolas Windows (cp1252/cp932)."""
    if sys.platform == "win32":
        with contextlib.suppress(Exception):
            import ctypes

            ctypes.windll.kernel32.SetConsoleOutputCP(65001)
            ctypes.windll.kernel32.SetConsoleCP(65001)
    for stream in (sys.stdout, sys.stderr):
        with contextlib.suppress(Exception):
            reconfigure = getattr(stream, "reconfigure", None)
            if reconfigure is not None:
                reconfigure(encoding="utf-8", errors="replace")


def main(argv: list[str] | None = None) -> int:
    _configure_stdio()
    settings = Settings.from_env()
    parser = build_parser(settings)
    args = parser.parse_args(argv)
    registry = build_site_registry() if args.command in {"download", "probe"} else None

    try:
        if args.command in (None, "menu"):
            return _menu()

        if args.command == "download":
            assume = bool(args.yes)
            if not args.url and not sys.stdin.isatty():
                parser.error("falta la URL y la entrada no es interactiva")
            output = Path(args.output)
            archive = args.download_archive
            if archive is None and args.only_new:
                archive = downloader.archive_path(output)
            legacy_auto = args.auto_subs == ""
            tracks: list[SubtitleChoice] = [
                SubtitleChoice(language=language, automatic=legacy_auto)
                for language in _split_languages(args.subs)
            ]
            tracks.extend(
                SubtitleChoice(language=language, automatic=True)
                for language in _split_languages(args.auto_subs)
            )
            tracks.extend(
                SubtitleChoice(language=language, automatic=automatic)
                for language, automatic in getattr(args, "subtitle_specs", [])
            )
            subtitles = SubtitleOptions(
                tracks=normalize_subtitle_tracks(tracks),
                format=args.sub_format,
                embed=args.embed_subs,
            )
            return downloader.prompt_download(
                args.url,
                cookiefile=resolve_cookie_arg(args.cookies),
                ask_cookies=not assume,
                assume_yes=assume,
                audio=args.audio,
                height=args.quality,
                subtitles=subtitles,
                best=assume,
                server=args.server,
                list_formats=args.list_formats,
                tags=args.tag,
                genre=args.genre,
                embed_tags=args.embed_tags,
                playlist=args.playlist,
                playlist_items=(
                    [part.strip() for part in args.playlist_items.split(",")]
                    if args.playlist_items
                    else None
                ),
                downloads_dir=output,
                auto_cookies=args.cookies is None,
                archive=archive,
                registry=registry,
            )

        if args.command == "convert":
            return converter.convert(
                args.path,
                resolution=args.resolution,
                fmt=args.fmt,
                audio=args.audio,
                compress_crf=args.compress,
                trim_range=tuple(args.trim) if args.trim else None,
                show_info=args.info,
                title=args.title,
                genre=args.genre,
                tags=args.tags,
                rating=args.rating,
                output_dir=args.output,
                output_name=args.name,
            )

        if args.command == "check":
            return _check(settings)

        if args.command == "clean":
            return _clean(args, settings)

        if args.command == "web":
            from . import web

            return web.run(port=args.port, open_browser=not args.no_browser, settings=settings)

        if args.command == "probe":
            if args.json_output:
                try:
                    data = downloader.probe_formats(
                        args.url,
                        cookiefile=resolve_cookie_arg(args.cookies),
                        server=args.server,
                        auto_cookies=args.cookies is None,
                        registry=registry,
                    )
                except RuntimeError as exc:
                    payload = {"url": args.url, "error": str(exc)}
                    hint = downloader.error_hint(str(exc))
                    if hint:
                        payload["hint"] = hint
                    print(json.dumps(payload, ensure_ascii=False))
                    return 1
                print(json.dumps(data, ensure_ascii=False, indent=2))
                return 0
            return downloader.prompt_download(
                args.url,
                cookiefile=resolve_cookie_arg(args.cookies),
                assume_yes=True,
                best=True,
                server=args.server,
                list_formats=True,
                auto_cookies=args.cookies is None,
                registry=registry,
            )

        parser.print_help()
        return 2
    except KeyboardInterrupt:
        print("\nCancelado.")
        return 130
    except ToolError as exc:
        print(f"\nFalta una herramienta:\n{exc}")
        return 1
    except FFmpegError as exc:
        print(f"\nError de ffmpeg:\n{exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
