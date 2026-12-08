# VD-Engine

Descargador de vídeo/audio y conversor de medios con `yt-dlp` + `ffmpeg`.
Combina descarga genérica, detección automática de tecnologías de streaming y
una interfaz web local con cola persistente, historial y programaciones.

## Características principales

- Descarga de vídeo + audio o solo audio, con selección de calidad y varios subtítulos manuales o automáticos.
- Interfaz web local con cola persistente, progreso real, cancelación, historial, presets y programaciones recurrentes.
- Descarga genérica con `yt-dlp` y detección por tecnología (HLS envuelto, segmentos JPEG/PNG y embeds ofuscados) sin depender del dominio.
- Descargas HLS reanudables: caché por segmentos, reintentos y refresco automático del token del CDN.
- Conversor con resolución, formato, extracción de audio, compresión, recorte y metadatos.
- Cookies automáticas para YouTube y X/Twitter cuando los archivos existen.
- Historial SQLite con etiquetas, género, clasificación, filtros y exportación a CSV/JSON.
- Arquitectura hexagonal y frontend modular sin frameworks.

## Requisitos

- Python 3.11+
- [ffmpeg](https://ffmpeg.org/) en el `PATH` (incluye `ffprobe`)
- Node.js 20+ (necesario para YouTube con cookies)
- Chromium de Playwright (solo para páginas que requieran capturar el reproductor)
- `curl_cffi` (se instala con `requirements.txt`)

## Instalación rápida

```bash
python -m venv venv
venv\Scripts\pip install -r requirements.txt
venv\Scripts\playwright install chromium
venv\Scripts\python -m vd check
```

En Linux/macOS usa `venv/bin/...`.

## Uso básico

Abre la interfaz web local:

```bash
python -m vd web
```

O descarga directamente desde la terminal:

```bash
python -m vd download "https://www.youtube.com/watch?v=..." -y -q 720
python -m vd probe "https://www.youtube.com/watch?v=..."
python -m vd convert video.mp4 -r 720
```

Para el menú interactivo, ejecuta `python -m vd` o `descargador.bat` en Windows.

## Documentación

- Guía completa de uso, cookies, datos locales y solución de problemas: [docs/GUIDE.md](docs/GUIDE.md)
- Historial de cambios: [CHANGELOG.md](CHANGELOG.md)
- Para desarrollar y publicar versiones, consulta la sección [Desarrollo](docs/GUIDE.md#desarrollo).

## Aviso

Este proyecto incluye detección de tecnologías de streaming y no fomenta el acceso a contenido protegido. Descargar material puede incumplir los términos de uso de un sitio o derechos de autor; usa la herramienta solo con contenido que tengas derecho a descargar.

Para una guía detallada de uso, consulta [docs/GUIDE.md](docs/GUIDE.md).
