"""Interfaz web local para descargar y convertir medios.

La web es una capa fina sobre el CLI: cada descarga o conversión se ejecuta
como un subproceso de ``python -m vd`` para aislar la salida y poder
cancelarla. El servidor escucha solo en 127.0.0.1 y exige un token de sesión.
"""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
import threading
import webbrowser
from pathlib import Path
from typing import Any, cast

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import HTMLResponse, Response
from fastapi.staticfiles import StaticFiles

from . import __version__, cleaner, diagnostics, updates
from .commands import normalize_url
from .config import DOWNLOADS_DIR, Settings
from .cookies import cookie_choices
from .infrastructure.sqlite.history_repository import SQLiteHistoryRepository
from .infrastructure.sqlite.job_repository import SQLiteJobRepository
from .infrastructure.sqlite.preset_repository import SQLitePresetRepository
from .infrastructure.sqlite.schedule_repository import SQLiteScheduleRepository
from .jobs import JobManager
from .ports.repositories import (
    HistoryRepository,
    JobRepository,
    PresetRepository,
    ScheduleRepository,
)
from .routes_convert import create_convert_router
from .routes_downloads import create_downloads_router
from .routes_history import create_history_router
from .routes_jobs import create_jobs_router
from .routes_presets import create_presets_router
from .routes_schedules import create_schedules_router
from .schedules import ScheduleRunner
from .site_setup import build_site_registry
from .sites.registry import SiteRegistry
from .util import (
    CREATE_NO_WINDOW,
    free_port,
    parse_scheduled_at,
    subprocess_env,
)
from .web_mappers import (
    build_convert_command,
    build_download_command,
    build_schedule_command,
    resolve_cookie_path,
)
from .web_models import BrowseRequest, CleanRequest

STATIC_DIR = Path(__file__).with_name("web_static")


class NoCacheStaticFiles(StaticFiles):
    """Sirve JS y CSS con revalidación para evitar versiones antiguas en caché."""

    def file_response(
        self,
        full_path: str | os.PathLike[str],
        stat_result: os.stat_result,
        scope: Any,
        status_code: int = 200,
    ) -> Response:
        response = super().file_response(full_path, stat_result, scope, status_code)
        if str(full_path).lower().endswith((".css", ".js")):
            response.headers["Cache-Control"] = "no-cache, max-age=0, must-revalidate"
            response.headers["Pragma"] = "no-cache"
            response.headers["Expires"] = "0"
        return response


def _index_response() -> HTMLResponse:
    """Lee el índice y sustituye la versión usada para invalidar estáticos."""
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return HTMLResponse(html.replace("{{ version }}", __version__))


def get_job_manager(request: Request) -> JobManager:
    """Dependencia de FastAPI para el gestor de trabajos de la aplicación."""
    return cast(JobManager, request.app.state.manager)


_UNAUTHORIZED_HTML = """<!doctype html>
<html lang="es">
<head><meta charset="utf-8"><title>vd</title></head>
<body style="font-family: system-ui; padding: 2rem; max-width: 40rem; margin: auto">
<h1>Interfaz no autorizada</h1>
<p>Abre la URL que muestra la terminal al ejecutar <code>vd web</code>.</p>
</body>
</html>
"""

_DIALOG_SCRIPT = """
import sys
import tkinter as tk
from tkinter import filedialog

kind = sys.argv[1]
root = tk.Tk()
root.withdraw()
root.attributes("-topmost", True)
if kind == "folder":
    selected = filedialog.askdirectory()
elif kind == "files":
    selected = chr(10).join(filedialog.askopenfilenames())
else:
    selected = filedialog.askopenfilename()
print(selected or "")
root.destroy()
"""


def choose_path(kind: str) -> str:
    """Abre un diálogo nativo en el equipo donde corre el servidor."""
    if kind not in {"file", "folder", "files"}:
        raise ValueError("Tipo de diálogo no válido.")
    creationflags = CREATE_NO_WINDOW
    try:
        result = subprocess.run(  # nosec B603 - script fijo, sin shell
            [sys.executable, "-c", _DIALOG_SCRIPT, kind],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="replace",
            timeout=300,
            check=False,
            creationflags=creationflags,
            env=subprocess_env(),
        )
    except (OSError, subprocess.SubprocessError) as exc:
        raise RuntimeError(f"No se pudo abrir el diálogo: {exc}") from exc
    if result.returncode != 0:
        detail = (result.stderr or "").strip()
        raise RuntimeError(detail or "El diálogo se cerró con error.")
    return result.stdout.strip()


def open_local_path(path: str | Path, kind: str = "file") -> Path:
    """Abre un archivo o su carpeta con la aplicación del sistema."""
    if kind not in {"file", "folder"}:
        raise ValueError("Tipo de apertura no válido.")
    target = Path(path).expanduser()
    if kind == "folder":
        target = target if target.is_dir() else target.parent
    elif not target.is_file():
        raise FileNotFoundError(f"No existe el archivo: {target}")
    if not target.exists():
        raise FileNotFoundError(f"No existe la ruta: {target}")

    try:
        if sys.platform == "win32":
            opener = getattr(os, "startfile", None)
            if opener is None:
                raise OSError("Windows no ofrece startfile.")
            opener(str(target))
        elif sys.platform == "darwin":
            subprocess.Popen(  # nosec B603 B607 - ruta local, sin shell
                ["open", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
        else:
            subprocess.Popen(  # nosec B603 B607 - ruta local, sin shell
                ["xdg-open", str(target)],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
            )
    except OSError as exc:
        raise RuntimeError(f"No se pudo abrir la ruta: {exc}") from exc
    return target


def create_app(
    *,
    token: str | None = None,
    settings: Settings | None = None,
    manager: JobManager | None = None,
    schedule_runner: ScheduleRunner | None = None,
    preset_repository: PresetRepository | None = None,
    job_repository: JobRepository | None = None,
    schedule_repository: ScheduleRepository | None = None,
    history_repository: HistoryRepository | None = None,
    site_registry: SiteRegistry | None = None,
) -> FastAPI:
    """Crea la aplicación. Las dependencias se pueden inyectar en tests."""
    downloads_dir = settings.downloads_dir if settings is not None else DOWNLOADS_DIR
    cookie_presets = settings.cookie_presets if settings is not None else None
    app = FastAPI(title="vd", version=__version__, docs_url=None, redoc_url=None)
    app.state.token = token or secrets.token_urlsafe(24)
    if manager is None:
        manager = JobManager(repository=job_repository or SQLiteJobRepository(settings=settings))
    app.state.manager = manager
    if schedule_runner is None:
        schedule_repo: ScheduleRepository = schedule_repository or SQLiteScheduleRepository(
            settings=settings
        )
        schedule_runner = ScheduleRunner(
            cast(JobManager, app.state.manager),
            repository=schedule_repo,
        )
    else:
        schedule_repo = schedule_repository or schedule_runner.repository
    app.state.schedule_runner = schedule_runner

    def require_token(
        request: Request,
        x_vd_token: str | None = Header(default=None, alias="X-VD-Token"),
    ) -> None:
        expected = cast(str, request.app.state.token)
        supplied = x_vd_token or request.cookies.get("vd_token")
        if not supplied or not secrets.compare_digest(supplied, expected):
            raise HTTPException(status_code=403, detail="Token no válido.")

    @app.get("/", include_in_schema=False, response_model=None)
    def index(request: Request, token: str | None = None) -> HTMLResponse:
        expected = cast(str, request.app.state.token)
        if token and secrets.compare_digest(token, expected):
            response = _index_response()
            response.set_cookie("vd_token", expected, httponly=True, samesite="strict")
            return response
        cookie = request.cookies.get("vd_token")
        if cookie and secrets.compare_digest(cookie, expected):
            return _index_response()
        return HTMLResponse(_UNAUTHORIZED_HTML, status_code=403)

    app.mount("/static", NoCacheStaticFiles(directory=STATIC_DIR), name="static")

    def open_history_path(path: str, kind: str = "file") -> Path:
        return open_local_path(path, kind)

    history_repo: HistoryRepository = history_repository or SQLiteHistoryRepository(
        settings=settings
    )
    app.include_router(
        create_history_router(
            require_token=require_token,
            normalize_url=normalize_url,
            open_local_path=open_history_path,
            repository=history_repo,
        )
    )
    preset_repo: PresetRepository = preset_repository or SQLitePresetRepository(settings=settings)
    app.include_router(create_presets_router(require_token=require_token, repository=preset_repo))
    app.include_router(
        create_jobs_router(
            require_token=require_token,
            manager_dependency=get_job_manager,
            open_local_path=open_history_path,
        )
    )

    def build_scheduled_command(kind: str, settings: dict[str, Any]) -> list[str]:
        return build_schedule_command(
            kind,
            settings,
            downloads_dir=downloads_dir,
            cookie_presets=cookie_presets,
        )

    app.include_router(
        create_schedules_router(
            require_token=require_token,
            build_command=build_scheduled_command,
            runner=cast(ScheduleRunner, app.state.schedule_runner),
            repository=schedule_repo,
        )
    )

    registry = site_registry or build_site_registry()
    app.include_router(
        create_downloads_router(
            require_token=require_token,
            normalize_url=normalize_url,
            resolve_cookie_path=lambda value: resolve_cookie_path(value, presets=cookie_presets),
            build_download_command=lambda request: build_download_command(
                request,
                downloads_dir=downloads_dir,
                cookie_presets=cookie_presets,
            ),
            parse_scheduled_at=parse_scheduled_at,
            site_registry=registry,
            manager_dependency=get_job_manager,
        )
    )
    app.include_router(
        create_convert_router(
            require_token=require_token,
            build_convert_command=build_convert_command,
            history_repository=history_repo,
            manager_dependency=get_job_manager,
        )
    )

    @app.get("/api/config", dependencies=[Depends(require_token)])
    def api_config() -> dict[str, Any]:
        return {
            "version": __version__,
            "downloads": str(downloads_dir),
            "cookies": cookie_choices(presets=cookie_presets),
        }

    @app.get("/api/update-check", dependencies=[Depends(require_token)])
    def api_update_check(force: bool = False) -> dict[str, Any]:
        return updates.check_update(force=force)

    @app.post("/api/clean", dependencies=[Depends(require_token)])
    def api_clean(
        payload: CleanRequest,
        manager: JobManager = Depends(get_job_manager),
    ) -> Any:
        active = [
            job
            for job in manager.list_jobs()
            if job.get("status") in {"queued", "running", "scheduled"}
        ]
        if active:
            raise HTTPException(
                status_code=409,
                detail="Hay trabajos activos. Espera a que terminen antes de limpiar la caché.",
            )
        try:
            result = cleaner.clean(
                [downloads_dir],
                older_than=payload.older_than,
                dry_run=payload.dry_run,
                include_rests=not payload.cache_only,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        return result.as_dict()

    @app.get("/api/check", dependencies=[Depends(require_token)])
    def api_check() -> dict[str, Any]:
        return diagnostics.run_diagnostics(settings)

    @app.post("/api/browse", dependencies=[Depends(require_token)])
    def api_browse(payload: BrowseRequest) -> dict[str, Any]:
        try:
            path = choose_path(payload.kind)
        except RuntimeError as exc:
            raise HTTPException(status_code=501, detail=str(exc)) from exc
        if payload.kind == "files":
            paths = [line for line in path.splitlines() if line.strip()]
            return {"paths": paths, "cancelled": not paths}
        return {"path": path, "cancelled": not path}

    return app


def run(
    *,
    port: int = 0,
    open_browser: bool = True,
    settings: Settings | None = None,
) -> int:
    """Arranca el servidor local y, opcionalmente, abre el navegador."""
    import uvicorn

    token = secrets.token_urlsafe(24)
    app = create_app(token=token, settings=settings)
    if port <= 0:
        port = free_port()
    url = f"http://127.0.0.1:{port}/?token={token}"
    print(f"\nInterfaz web: {url}")
    print("Pulsa Ctrl+C para detenerla.\n")
    if open_browser:
        threading.Timer(1.0, webbrowser.open, args=(url,)).start()
    runner = cast(ScheduleRunner, app.state.schedule_runner)
    runner.start()
    try:
        uvicorn.run(app, host="127.0.0.1", port=port, log_level="warning")
    except KeyboardInterrupt:
        pass
    finally:
        runner.stop()
        manager = cast(JobManager, app.state.manager)
        manager.shutdown()
    return 0
