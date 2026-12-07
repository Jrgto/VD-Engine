# Video Downloader (VD)

Descargador de video/audio (YouTube, X/Twitter, sitios genéricos y tecnologías de streaming complejas) y conversor de medios con `yt-dlp` + `ffmpeg`.

## Características

- Descarga de video + audio o solo audio (MP3 192 kbps)
- Selección de calidad y varios subtítulos (manuales y automáticos), con formato e incrustación opcional
- Arquitectura hexagonal: puertos, repositorios SQLite y proveedores de tecnología desacoplados
- Cookies opcionales para contenido restringido: se detectan YouTube y X/Twitter y se usan sus cookies automáticamente si existen
- Detección automática por tecnología: embeds Base64 o iframes ofuscados que apuntan a HLS, sin depender del dominio
- Detección de páginas protegidas por Cloudflare que exponen playlists `.m3u8` o segmentos `.jpeg`
- Soporte de servidores que envuelven cada segmento MPEG-TS detrás de una cabecera PNG falsa (se detecta, se quita la envoltura y se remultiplexa a MP4)
- Soporte de segmentos `.jpeg` que en realidad son MPEG-TS puros (se concatenan y se convierten a MP4)
- Descargas HLS reanudables: los segmentos se cachean en `.vd-cache/` junto a la carpeta de salida y solo se bajan los que faltan
- Duración, tamaño máximo estimado y espacio libre antes de descargar; progreso con velocidad y ETA
- Reintentos por segmento y refresco automático del token del CDN si caduca a mitad de descarga
- Conversor: resolución, formato, extracción de audio, compresión, recorte e información
- Nombres de archivo seguros en Windows y sin sobrescrituras accidentales: los títulos largos se recortan según la ruta de descargas y, si el nombre ya existe, se añade `(1)`, `(2)`… y se descarga el vídeo igualmente
- Diagnóstico de dependencias y de YouTube (`check`: Node, `yt-dlp-ejs` y versión mínima de `yt-dlp`)
- Sondeo rápido de resoluciones sin descargar (`probe`)
- Interfaz web local (`vd web`) con cola persistente con posición y espera estimada, progreso real en descargas y conversiones, registro en vivo, cancelación que detiene también a `ffmpeg`, conversión, diagnóstico y programación de descargas
- Frontend modular sin frameworks: CSS dividido en `base`, `layout`, `components` y `features`, y módulos ES organizados en `core/`, `features/` y `app/`
- Programaciones recurrentes de descargas y conversiones (intervalo, diaria o semanal) con pausa, ejecución inmediata, edición completa, duplicado, próximas ejecuciones e historial de ejecuciones
- Descargas incrementales con **Solo nuevos**: un archivo `.vd-archive.txt` por carpeta de salida omite lo que ya se descargó antes (también en el CLI con `--only-new` o `--download-archive`)
- Presets de descarga y conversión, conversión por lotes y comprobación de espacio antes de convertir
- Etiquetas múltiples y género opcional por descarga, con filtros, orden y etiquetado masivo en el historial
- Clasificación de 0 a 99 guardada en el historial, con estrellas, filtro por clasificación mínima y orden
- Listas de reproducción: descarga solo el vídeo o la lista completa, con selección de entradas; cada elemento se registra en el historial
- Incrustación opcional de etiquetas y género dentro de MP4/M4A/M4V: Windows las muestra en las propiedades del archivo; en MKV/MP3 quedan solo en el historial
- Vista previa de conversión con tamaño, resolución y audio aproximados, además de metadatos editables antes de convertir
- Historial con repetición de descargas, apertura de archivos y carpetas, reintento de trabajos fallidos, filtros por fecha y tamaño, exportación a CSV/JSON e historial de conversiones
- Aviso de actualización de `yt-dlp` consultando PyPI con una caché corta

## Requisitos

- Python 3.11+
- [ffmpeg](https://ffmpeg.org/) en el `PATH` (incluye `ffprobe`)
- Node.js 20+ (necesario para YouTube con cookies; yt-dlp resuelve los retos de JavaScript con `yt-dlp-ejs`)
- Chromium de Playwright (solo para páginas que requieran capturar el reproductor)
- `curl_cffi` (para saltar Cloudflare en proveedores protegidos; se instala con `requirements.txt`)

## Instalación

```bash
python -m venv venv
venv\Scripts\pip install -r requirements.txt
venv\Scripts\playwright install chromium
venv\Scripts\python -m vd check
```

En Linux/macOS usa `venv/bin/...`. Para desarrollo instala también `requirements-dev.txt`.

## Uso

### Menú interactivo

```bash
descargador.bat                  # Windows: menú completo
descargador.bat "URL"            # descarga directa (o arrastra el enlace)
venv\Scripts\python -m vd        # equivalente
```

En el menú, la opción **5** muestra las resoluciones disponibles, la **6** las muestra en JSON, la **7** abre la interfaz web y la **1** permite elegirlas (0 = la mejor).

### Interfaz web local

Para no depender de la terminal, `vd` incluye una interfaz en el navegador:

```bash
descargador-ui.bat              # Windows: arranca y abre el navegador
python -m vd web                # equivalente multiplataforma
python -m vd web --port 8765    # puerto fijo
python -m vd web --no-browser   # sin abrir el navegador
```

La primera vez abre una URL con un token de sesión, guarda una cookie `HttpOnly` y limpia el token de la barra de direcciones. A partir de ahí puedes usar:

- **Descargar**: pega la URL (o usa el botón **Pegar** para tomarla del portapapeles), analiza calidades y subtítulos (opcional), elige carpeta, servidor de segmentos (opcional) y cookies, y sigue el progreso con el registro en vivo. Los trabajos se pueden cancelar y la cancelación detiene también a `ffmpeg`. Si el proveedor detecta varias fuentes, prioriza el proxy del propio host y después prueba el resto; puedes forzar una concreta con `--server`. Si el archivo ya existe, se guarda con `(1)` sin sobrescribirlo. En YouTube y X/Twitter se usan las cookies del preset automáticamente si existen. Marca **Solo nuevos** para omitir los vídeos que ya estén en el archivo de descargas de la carpeta de salida (`.vd-archive.txt`), útil para canales y listas que se repiten. Si la URL es una lista de reproducción, elige **Solo este vídeo** o **Toda la lista** y, en este último caso, marca las entradas que quieras descargar; cada elemento completado se guarda en el historial. Puedes **programar** la descarga con una fecha y hora, o guardar y aplicar un **preset** con la configuración actual (se aplica al seleccionarlo). El botón de tema de la cabecera alterna entre modo claro y oscuro y recuerda tu elección. El enlace **Añadir etiquetas y género** despliega un editor de etiquetas (con sugerencias de las ya usadas) y un género opcional; la casilla **Guardar etiquetas en el MP4** las escribe dentro del archivo cuando el formato lo permite.
- **Convertir**: elige el archivo con el diálogo nativo de Windows y aplica resolución, formato, audio, compresión o recorte. Puedes convertir **varios archivos a la vez** con la misma acción y guardar la configuración como **preset**. Antes de convertir se comprueba que quepa el resultado estimado y, si no cabe, se avisa sin lanzar el trabajo. Al seleccionar el archivo aparece una vista previa con sus datos reales y una estimación del resultado (tamaño, resolución y audio); los campos de título, género, etiquetas y clasificación se rellenan desde el historial y se pueden editar antes de convertir. También puedes elegir una **carpeta de salida** y un **nombre para el resultado** (solo en conversiones individuales); si el archivo ya existe se añade ` (1)`. El resultado conserva esos metadatos: en MP4/M4A/M4V se usa el bloque `Xtra` de Windows y en el resto de contenedores compatibles se escriben como metadatos nativos.
- **Diagnóstico**: ejecuta la misma comprobación que `vd check` y consulta si hay una versión nueva de `yt-dlp` en PyPI (con caché de 6 horas, sin bloquearse si no hay red).
- **Historial**: guarda cada descarga completada en `data/historial.db` (SQLite en modo WAL) con título, tamaño real, sitio, URL de origen, calidad, fecha, etiquetas, género y clasificación. Puedes buscar, ordenar por fecha, título, tamaño, duración, género, etiqueta o clasificación, filtrar por etiquetas (cualquiera o todas), género, fecha, tamaño y clasificación mínima, editar las etiquetas y la clasificación en línea, seleccionar varias entradas para etiquetarlas en lote e incrustar los metadatos en el archivo. Cada entrada permite **repetir** la descarga en el formulario (recuperando la calidad, el subtítulo y el servidor cuando se conocen), **abrir** el archivo o su carpeta y **exportar** los resultados a CSV o JSON. Borrar entradas o vaciar el historial nunca toca los archivos descargados. Debajo aparece el **historial de conversiones**, que se registra solo al terminar y permite abrir el resultado, su carpeta o borrar la entrada.
- **Trabajos recientes**: muestra los últimos 20 trabajos de esta sesión con su registro en vivo, la posición y espera estimada en la cola, la fecha de los programados y un botón **Reintentar** para los que fallaron, se cancelaron o quedaron interrumpidos. Cuando hay trabajos interrumpidos tras reiniciar la web aparece **Reanudar interrumpidos**: los vuelve a poner en cola conservando su id y su registro, y la caché HLS continúa desde los segmentos ya descargados. Los terminados se pueden quitar uno a uno o vaciar en bloque con **Vaciar terminados**; la base conserva solo los últimos 20 para que no crezca sin control. La cola se conserva en `data/cola.db`, así que los pendientes y programados sobreviven a un reinicio de la web. En la cabecera puedes activar **Avisar al terminar** (notificación del navegador, con permiso que solo se pide al activarlo) y **Sonido**; la pestaña muestra `(N)` mientras hay trabajos pendientes y las cancelaciones no generan aviso.
- **Programaciones**: la pestaña **Programaciones** reúne las descargas y conversiones recurrentes. Se crean con **Programar recurrente** desde los formularios de Descargar o Convertir, eligiendo un intervalo (cada N minutos), una hora diaria o días concretos de la semana. Cada programación muestra su próxima ejecución, la última, el estado del trabajo y permite **Ejecutar ahora**, **Editar**, **Duplicar**, **Historial**, **Pausar/Reanudar** y **Borrar** sin tocar los archivos. **Editar** abre la configuración original en su formulario y permite cambiar nombre, URL, calidad, etiquetas, regla, política de ejecuciones perdidas y estado; **Duplicar** crea una copia con la misma configuración y recalcula su próxima ejecución; **Historial** muestra las próximas ejecuciones y las últimas 100 ejecuciones registradas con su estado y trabajo asociado. Si `vd web` estaba cerrado o el equipo suspendido, la política elegida decide entre ejecutar una vez al reabrir o saltar la ejecución perdida; si el trabajo anterior sigue activo, se omite para no solapar. Se guarda en `data/programaciones.db` y solo se ejecuta mientras `vd web` está abierto.
- **Limpieza**: la pestaña **Diagnóstico** permite simular o ejecutar la limpieza de cachés HLS (`.vd-cache/`) y restos temporales de la carpeta de descargas, con antigüedad mínima de 7 o 30 días o sin límite. Muestra cuántos elementos y cuánto espacio se liberarían o se liberaron. Nunca borra archivos finales y se rechaza mientras haya trabajos activos.

La web no duplica trabajos: si intentas descargar o convertir exactamente lo mismo que ya está en cola, en curso o programado, muestra un aviso con **Ver trabajo** y no crea otro trabajo. La comparación ordena las etiquetas sin distinguir mayúsculas y canoniza las rutas de la carpeta de descarga y del archivo de conversión, así que el mismo trabajo escrito de otra forma también se detecta. Si cambia la calidad, el recorte, las etiquetas u otra opción, sí se añade a la cola con normalidad. Cada trabajo en cola muestra su posición y una espera estimada; las conversiones muestran el porcentaje real de `ffmpeg` y los subprocesos se ejecutan en UTF-8, de modo que los logs y las rutas con acentos no se corrompen. Si repites una URL o un título con un tamaño muy parecido al de una descarga del historial, la web pide confirmación antes de descargarla otra vez. Los estados usan `aria-live` y la pestaña avisa antes de cerrarse si hay trabajos en cola, en curso o programados.

El servidor escucha **solo en `127.0.0.1`** y no se expone a la red local. Cada descarga o conversión se ejecuta como un subproceso de `python -m vd`, así que el CLI sigue funcionando igual y la web no duplica la lógica. No abras la URL con token en otro equipo ni la compartas: da acceso a la interfaz y a tus cookies locales.

### Línea de comandos

```bash
# Descarga interactiva
python -m vd download "https://www.youtube.com/watch?v=..."

# Sin preguntas; las cookies de YouTube se usan solas si existen
python -m vd download "https://youtu.be/..." -y -q 720

# Forzar un preset o desactivar las cookies automáticas
python -m vd download "URL" -y -c youtube
python -m vd download "URL" -y --cookies none

# Solo audio
python -m vd download "URL" -y --audio

# Subtítulo concreto (manual o automático)
python -m vd download "URL" -y -s es
python -m vd download "URL" -y -s en --auto-subs

# Proveedor de HLS envuelto: prioriza el proxy del propio host
python -m vd download "https://ejemplo.com/video/123" -y

# Forzar un servidor de segmentos concreto (opcional)
python -m vd download "https://ejemplo.com/video/123" -y --server segment-server

# Ver resoluciones disponibles sin descargar (cualquier URL soportada)
python -m vd probe "https://ejemplo.com/video/123"
python -m vd probe "https://www.youtube.com/watch?v=..."

# Salida JSON para scripts (genérico y proveedores de tecnología)
python -m vd probe "https://www.youtube.com/watch?v=..." --json

# Sondear un servidor concreto (opcional)
python -m vd probe "https://ejemplo.com/video/123" --server segment-server --json

# Equivalente con el subcomando download
python -m vd download "https://ejemplo.com/video/123" --list-formats

# Limitar la resolución (elige la mejor variante <= 720p)
python -m vd download "https://ejemplo.com/video/123" -y -q 720

# Proveedor HLS con segmentos JPEG protegido por Cloudflare
python -m vd download "https://ejemplo.com/watch/123" --list-formats
python -m vd download "https://ejemplo.com/watch/123" -y
python -m vd download "https://ejemplo.com/watch/123" -y -q 480

# Listas de reproducción
python -m vd download "URL_DE_LISTA" -y --no-playlist          # solo el vídeo (seguro)
python -m vd download "URL_DE_LISTA" -y --playlist             # toda la lista
python -m vd download "URL_DE_LISTA" -y --playlist-items 1,3-5 # entradas concretas

# Solo lo nuevo: omite lo que ya está en <salida>/.vd-archive.txt
python -m vd download "URL_DE_CANAL" -y --playlist --only-new
# Usar un archivo de descargas concreto
python -m vd download "URL_DE_CANAL" -y --playlist --download-archive data/archivo.txt

# Etiquetas y género en el historial
python -m vd download "URL" -y --tag meme --tag tutorial --genre Comedia

# Incrustarlas también dentro del MP4/M4A (Windows las muestra en Propiedades)
python -m vd download "URL" -y --tag meme --genre Comedia --embed-tags

# Conversión
python -m vd convert video.mp4 --info
python -m vd convert video.mp4 -r 720
python -m vd convert video.mp4 -f mkv
python -m vd convert video.mp4 -a mp3
python -m vd convert video.mp4 --compress 28
python -m vd convert video.mp4 --trim 10 35

# Carpeta y nombre de salida (sin extension; si ya existe se anade " (1)")
python -m vd convert video.mp4 -f mkv -o salida --name "corto"

# Metadatos del archivo resultante (título, género, etiquetas y clasificación)
python -m vd convert video.mp4 -r 720 --title "Demo" --genre Comedia --tag meme --rating 80

# Diagnóstico
python -m vd check

# Limpieza de caché HLS y restos temporales (por defecto, 7 días)
python -m vd clean
python -m vd clean --dry-run            # solo muestra lo que borraría
python -m vd clean --older-than 30d     # cachés/restos de más de 30 días
python -m vd clean --cache              # solo .vd-cache, sin restos
python -m vd clean "D:\videos" --dry-run
```

`vd clean` nunca toca los archivos finales: solo elimina carpetas `.vd-cache/`
y archivos con marcas temporales conocidas (`*.part`, `*.ytdl`, `*.temp` y
`.{nombre}.vdmeta.*`).

### Salida JSON de `probe`

`python -m vd probe URL --json` escribe un solo objeto JSON en la salida estándar,
pensado para scripts. La forma depende del flujo:

```jsonc
// URL genérica (yt-dlp)
{
  "url": "...", "title": "...", "uploader": "...", "duration": 123.0,
  "formats": [{"height": 1080, "codec": "avc1", "fps": 30.0, "filesize": 123, "label": "1080p"}],
  "subtitles": ["es"], "automatic_captions": ["en"]
}

// HLS con segmentos JPEG (proveedor con evasión de Cloudflare)
{"site": "jpeg-hls", "url": "...", "title": "...", "source": "https://cdn.example.com/...",
 "duration": 123.0, "formats": [{"width": 1280, "height": 720, "bandwidth": 1, "fps": null,
 "codecs": "avc1", "url": "..."}]}

// HLS envuelto (una entrada por servidor/fuente detectada)
{"site": "wrapped-hls", "url": "...", "title": "...", "sources": [{"server": "Proxy",
 "embed_url": "...", "media_url": "...", "duration": 123.0, "formats": []}]}
```

Si hay un error, imprime `{"url": "...", "error": "..."}` y termina con código 1.
Cuando el fallo es conocido (bot check, EJS, SABR, cookies caducadas), se añade
un campo opcional `"hint"` con una sugerencia en español. La salida normal (sin
`--json`) no cambia. En los proveedores con varias fuentes, `--server` limita el
sondeo a las que coincidan por nombre o host. Para enlaces directos sin
resoluciones declaradas, `formats` incluye una entrada de respaldo con los
metadatos disponibles (puede tener `height` o `codec` a `null`).

Los accesos clásicos siguen funcionando como envoltorios:

| Comando | Equivale a |
|---|---|
| `python main.py` | `python -m vd download` |
| `python main2.py` | `python -m vd download` (detecta la tecnología automáticamente) |
| `python ds.py` | `python -m vd download -y` |
| `python converter.py` | `python -m vd convert` |

## Estructura

```
vd/
  __main__.py     # punto de entrada de `python -m vd`
  cli.py          # argparse, subcomandos y menú interactivo
  commands.py     # núcleo de comandos y normalización de URLs
  models.py       # modelos de dominio: calidades, subtítulos y opciones
  config.py       # rutas, variables de entorno y presets
  downloader.py   # motor genérico yt-dlp y flujo de descarga
  converter.py    # comandos ffmpeg (puros) y menú de conversión
  metadata.py     # incrustación de metadatos en contenedores
  cookies.py      # selección y conversión de cookies Netscape
  diagnostics.py  # comprobación de dependencias y entorno
  cleaner.py      # limpieza de cachés y restos temporales
  updates.py      # comprobación de la última versión de yt-dlp
  wrapped_hls.py  # motor HLS con segmentos MPEG-TS envueltos
  util.py         # nombres seguros, ejecución de ffmpeg y errores

  # Servicios de aplicación
  history.py      # fachada del historial de descargas y conversiones
  jobs.py         # ejecución y programación de trabajos en segundo plano
  jobstore.py     # cola persistente de trabajos en SQLite
  schedules.py    # programaciones recurrentes y su ejecución
  presets.py      # presets de descarga y conversión
  sqlite_utils.py # apertura robusta de SQLite (WAL, busy_timeout, reintentos)

  # Puertos (interfaces)
  ports/
    downloader.py   # Protocol DownloadProvider y SiteServices
    repositories.py # Protocols de historial, trabajos, presets y programaciones

  # Infraestructura (adaptadores)
  infrastructure/
    sqlite/
      history_repository.py  # repositorio SQLite del historial
      job_repository.py      # repositorio SQLite de la cola de trabajos
      preset_repository.py   # repositorio SQLite de presets
      schedule_repository.py # repositorio SQLite de programaciones

  # Proveedores genéricos de tecnología
  sites/
    registry.py              # SiteRegistry: detección por contenido y prioridad
    wrapped_hls_provider.py  # embeds ofuscados y HLS envuelto en imágenes
    jpeg_hls_provider.py     # HLS con segmentos JPEG/PNG y evasión de Cloudflare
    common.py                # utilidades compartidas: origen, variantes y JS empaquetado

  # Composición
  site_setup.py   # conecta descargador, historial, metadatos y proveedores

  # API web
  web.py          # app FastAPI y rutas de configuración/diagnóstico
  web_models.py   # modelos Pydantic de la API
  web_mappers.py  # conversión entre opciones del CLI y la API
  routes_*.py     # routers HTTP de descargas, trabajos, historial, presets, conversión y programaciones

  # Frontend modular
  web_static/
    index.html    # interfaz web
    css/
      base.css        # variables, tema claro/oscuro, reset y foco visible
      layout.css      # estructura general, pestañas y responsive
      components.css  # tarjetas, formularios, botones, diálogos y toasts
      features.css    # estilos de descarga, historial, conversión y programaciones
    js/
      main.js         # punto de entrada de la interfaz
      api.js          # cliente HTTP
      state.js        # estado global de la aplicación
      utils.js        # utilidades compartidas
      ui.js           # fachada de primitivas de interfaz
      app/            # navegación entre pestañas
      core/           # DOM, eventos, modales, toasts, tema y notificaciones
      features/       # descarga, probe, presets, etiquetas e historiales

  py.typed        # marca de tipado para consumidores del paquete
tests/            # pytest (sin red)
```

Los módulos de `history.py`, `jobs.py`, `schedules.py` y `jobstore.py` actúan como servicios de aplicación; su persistencia concreta vive en `infrastructure/sqlite/`. Los proveedores de `sites/` detectan tecnologías de streaming, no dominios concretos.

Los archivos van a la carpeta de descargas (por defecto `%LOCALAPPDATA%\VD\downloads` en Windows y `~/.local/share/vd/downloads` en el resto) con el patrón `Título - Autor.ext`.

## Cookies

Coloca tus archivos en la carpeta de cookies (por defecto `%LOCALAPPDATA%\VD\cookies` en Windows y `~/.local/share/vd/cookies` en el resto):

- `x_cookies.txt` — para X/Twitter
- `youtube_cookies.txt` — para YouTube

También puedes pasar una ruta con `--cookies`. Si la URL es de YouTube (`youtube.com`, `youtu.be`, `youtube-nocookie.com`…) o de X/Twitter (`x.com`, `twitter.com`, `t.co`…), se usa automáticamente el preset correspondiente cuando el archivo existe. Si no existe, se intenta sin cookies; si el fallo es por falta de sesión, el programa lo indica y muestra dónde guardar el archivo. Usa `--cookies none` para desactivar esa detección. **Las cookies son credenciales de sesión**: no las compartas ni las subas a un repositorio; `.gitignore` ya las excluye.

## Datos locales

Por defecto todo vive bajo `%LOCALAPPDATA%\VD` en Windows o `~/.local/share/vd` en el resto de sistemas:

- `downloads/`: archivos descargados.
- `cookies/`: cookies de sesión (no se versionan).
- `data/historial.db`: historial de descargas y conversiones en SQLite, incluidas las etiquetas, el género y la clasificación.
- `data/cola.db`: cola persistente de trabajos pendientes y programados.
- `data/presets.db`: presets de descarga y conversión.
- `data/programaciones.db`: programaciones recurrentes, su próxima ejecución, el último trabajo lanzado y las últimas 100 ejecuciones de cada una.
- `<carpeta de salida>/.vd-archive.txt`: archivo de descargas de yt-dlp con los identificadores ya bajados; lo usa **Solo nuevos** y `--only-new` (cada carpeta de salida tiene el suyo).

Puedes cambiar la carpeta base de datos con `VD_DATA_DIR` y las carpetas de descargas y cookies con `VD_DOWNLOADS` y `VD_COOKIES`; para usar archivos concretos, define `VD_HISTORY_DB`, `VD_QUEUE_DB`, `VD_PRESETS_DB` y `VD_SCHEDULES_DB`.

Las etiquetas y el género se guardan siempre en SQLite. En las descargas, la incrustación en el archivo es opcional y solo está disponible para MP4, M4A y M4V: en Windows se leen desde las propiedades («Etiquetas» y «Clasificación»). Las conversiones también pueden escribir título, género y etiquetas en otros contenedores compatibles (MKV, WebM, AVI, MP3, OGG o WAV) como metadatos nativos; la clasificación sigue siendo exclusiva de MP4/M4A/M4V. Si la incrustación falla o el formato no la admite, la descarga o conversión no se interrumpe y los metadatos siguen en el historial.

## Nombres de archivo

`vd` elimina los caracteres no válidos y recorta los títulos largos según la ruta de `downloads/`, reservando espacio para los sufijos que añade `yt-dlp` (`.part`, `.fhls-audio-...`, `-Frag...`) y para los ` (1)`, ` (2)` de las descargas repetidas. Así se evitan los errores de «nombre o ruta demasiado largos» de Windows incluso con títulos de cientos de caracteres. Si usas una carpeta muy profunda con `VD_DOWNLOADS`, los nombres se acortan automáticamente.

## Solución de problemas

| Síntoma | Causa habitual |
|---|---|
| `No se encontraron en PATH: ffmpeg` | Falta ffmpeg o no está en el PATH |
| YouTube solo ofrece 360p | Faltan cookies, o Node.js/`yt-dlp-ejs` para resolver los retos de JavaScript |
| `Este enlace de YouTube/X necesita cookies...` | El vídeo exige sesión: guarda `cookies/youtube_cookies.txt` o `cookies/x_cookies.txt`, o pasa `--cookies youtube` / `--cookies x` |
| El proveedor HLS muestra `https://.cdn...` o `La fuente no parece un HLS` | Actualiza a la última versión: se corrigió el desempaquetado del JS que perdía el subdominio del CDN |
| El historial muestra `Not Found` o «servidor desactualizado» | La ventana de `vd web` se abrió antes de actualizar: ciérrala y vuelve a abrirla para cargar las rutas nuevas |
| YouTube falla con `The page needs to be reloaded` o `Requested format is not available` | Actualiza `yt-dlp` y `yt-dlp-ejs` (`pip install -U yt-dlp yt-dlp-ejs`) e instala Node.js 20+ |
| YouTube devuelve `HTTP Error 503: Service Unavailable` en fragmentos | El CDN limita o falla temporalmente; `vd` reintenta con espera creciente y menos fragmentos en paralelo. Si persiste, vuelve a intentarlo más tarde |
| `Playwright no está instalado` | `pip install playwright` y `playwright install chromium` |
| `HTTP Error 403` en un servidor de segmentos | El CDN bloquea tu IP/red; el programa prioriza el proxy del propio host y prueba el resto automáticamente. Puedes forzar otro con `--server` |
| Solo se detectan imágenes en el HLS | Es un servidor que oculta los TS tras una cabecera PNG; se descodifican automáticamente |
| `Falta curl_cffi` en el proveedor HLS | `pip install curl-cffi` (necesario para pasar Cloudflare) |
| Error 403 al leer segmentos del CDN | Falta el `Referer` de la página; el programa lo añade solo, revisa que la página cargó bien |
| Descarga cortada a medias | Vuelve a ejecutar el mismo comando: reanuda desde `downloads/.vd-cache/` y solo baja lo que falta |
| `Unsupported URL` en un proveedor | La página cambió; revisa `vd/sites/wrapped_hls_provider.py` o `vd/sites/jpeg_hls_provider.py` |
| Vídeo sin audio tras convertir | El origen no tenía pista de audio (consulta `--info`) |

En el proveedor de HLS envuelto, el orden automático es **proxy del propio host → MP4 directo → resto**: si una fuente falla, se prueba la siguiente. También puedes forzar una concreta con `--server NOMBRE` o con el campo **Servidor de segmentos** de la interfaz web.

El proxy del propio host suele ser la opción más fiable: no depende de CDNs externos bloqueados. Sus m3u8 pueden listar archivos `.image`, pero en realidad cada uno es un MPEG-TS precedido de 70 bytes de PNG falso; el programa lo detecta (`vd/wrapped_hls.py`), descarga los segmentos en paralelo, quita la envoltura, los une en orden y remultiplexa con ffmpeg a MP4.

Si la playlist maestra ofrece varias calidades (480p/720p/1080p), se elige **la mejor** por defecto. Usa `--list-formats` para verlas y `-q ALTURA` para poner un límite (por ejemplo `-q 720`).

En el proveedor HLS con segmentos JPEG la página exige impersonación TLS de navegador (Cloudflare); por eso usa `curl_cffi`. El reproductor apunta a un CDN que también lista `.jpeg` pero sirve MPEG-TS puro; se descargan en orden con el `Referer` de la página y se convierten a MP4 con el mismo motor. Ahí las calidades habituales son 360p/480p/720p y también se elige la mejor por defecto (`--list-formats` y `-q` funcionan igual).

Las descargas HLS (segmentos envueltos y segmentos JPEG) guardan cada segmento en `downloads/.vd-cache/<hash>/`. Si se interrumpe la conexión, vuelve a ejecutar el mismo comando: se reutilizan los segmentos ya descargados, se reintentan solo los que fallaron y, en el proveedor JPEG, se refresca el token si había caducado. Al completarse el MP4, la caché se borra sola.

Para depurar, ejecuta `python -m vd check`: muestra las versiones de `yt-dlp` y
`yt-dlp-ejs`, la versión de Node.js y si YouTube está listo. Los errores
reconocidos de YouTube (bot check, EJS, SABR, cookies caducadas) incluyen una
sugerencia con el siguiente paso.

## Desarrollo

```bash
venv\Scripts\pip install -r requirements-dev.txt
venv\Scripts\python -m pytest
venv\Scripts\python -m pytest --cov=vd --cov-report=term-missing
venv\Scripts\ruff check vd tests
venv\Scripts\ruff format vd tests
venv\Scripts\python -m mypy
venv\Scripts\pip-audit -r requirements.lock
venv\Scripts\bandit -c pyproject.toml -r vd
```

También puedes instalarlo como paquete (`pip install -e ".[dev]"`) para tener el comando `vd` en el `PATH`.

### Pre-commit

Los hooks se instalan una vez por clon:

```bash
venv\Scripts\pre-commit install
venv\Scripts\pre-commit run --all-files
```

Antes de cada commit ejecutan `ruff` con arreglo automático, `ruff format`, y comprueban YAML, TOML, espacios finales, fin de archivo y secretos. Son ligeros a propósito: `mypy` y la suite completa se quedan en CI. Si un hook modifica archivos, revísalos y vuelve a hacer el commit; para saltarlos puntualmente, usa `git commit --no-verify`.

Para reproducir las dependencias de producción con versiones fijas, usa `pip install -r requirements.lock`. Tras cambiar `requirements.txt`, regenera el lockfile con `pip-compile requirements.txt --output-file=requirements.lock --strip-extras`. El CI comprueba que el lockfile sigue sincronizado y que se puede instalar en Python 3.11, 3.12 y 3.13.

### Escaneo de secretos

El hook `detect-secrets` compara los archivos con `.secrets.baseline`, que guarda huellas de los hallazgos ya revisados, nunca los secretos. Si detecta algo nuevo, el commit se bloquea. Para un falso positivo justificado (por ejemplo, una cabecera binaria en un test), añade `# pragma: allowlist secret` en esa línea y regenera la base:

```bash
detect-secrets scan > .secrets.baseline
detect-secrets-hook --baseline .secrets.baseline <archivos>
```

Nunca añadas cookies o tokens reales al repositorio, ni siquiera a la base.

### Auditoría de dependencias

`pip-audit -r requirements.lock` compara las versiones fijadas con las bases de vulnerabilidades conocidas. El workflow `Auditoría` lo ejecuta cada lunes, al cambiar dependencias y de forma manual. Si aparece una vulnerabilidad sin parche, actualiza la dependencia o documenta la excepción antes de mezclar el cambio.

### Análisis estático

Bandit revisa el código Python en busca de patrones peligrosos (`subprocess`, `eval`, secretos embebidos, aleatoriedad no criptográfica…). La configuración vive en `[tool.bandit]` de `pyproject.toml`; las llamadas justificadas llevan `# nosec` con el motivo. El job `Bandit` de CI ejecuta:

```bash
bandit -c pyproject.toml -r vd
```

Si añades una llamada a `subprocess` o un uso que Bandit marque, revisa el aviso y anótalo con `# nosec BXXX` solo cuando el riesgo esté descartado.

### Dependabot y releases

Dependabot revisa cada lunes las dependencias Python y las GitHub Actions. Agrupa las actualizaciones menores de Python y las de YouTube (`yt-dlp` y `yt-dlp-ejs`) para revisarlas por separado. Si un PR cambia `requirements.txt`, regenera `requirements.lock` antes de mezclarlo.

Para publicar una versión:

1. Actualiza `version` en `pyproject.toml` y `__version__` en `vd/__init__.py`.
2. Añade la sección `## X.Y.Z` con sus notas en `CHANGELOG.md`.
3. Crea y sube el tag:

```bash
git tag vX.Y.Z
git push origin vX.Y.Z
```

El workflow `Release` comprueba que el tag coincide con la versión, ejecuta ruff, mypy y las pruebas, construye sdist y wheel, genera `SHA256SUMS` y publica una GitHub Release con esos archivos y las notas del CHANGELOG. No publica en PyPI.

Los tests normales no usan red: las opciones de yt-dlp y los comandos de ffmpeg se prueban como funciones puras. Algunos tests de conversión generan clips con ffmpeg y se omiten si no está instalado.

Las pruebas de integración reales están marcadas como `network` y se excluyen por defecto. Para ejecutarlas:

```bash
venv\Scripts\python -m pytest -m network -v
```

- YouTube usa `YOUTUBE_COOKIES` (contenido o ruta del archivo) o `cookies/youtube_cookies.txt`; si no hay cookies o falta Node.js, se omite.
- Si YouTube responde con un bot check a la IP del runner (habitual en GitHub Actions), el test se omite; ejecútalo en local para comprobarlo de verdad.
- El enlace directo también descarga un MP4 pequeño y verifica que el archivo resultante existe y no está vacío.
- El proveedor HLS con segmentos JPEG es opt-in: define `VD_NETWORK_JPEG_HLS=1` y `VD_NETWORK_JPEG_HLS_URL` con una URL válida.
- El workflow `Integración` las ejecuta manualmente o cada lunes con el secreto `YOUTUBE_COOKIES`.

## Aviso

Este proyecto incluye detección de tecnologías de streaming y no fomenta el acceso a contenido protegido. Descargar material puede incumplir los términos de uso de un sitio o derechos de autor; usa la herramienta solo con contenido que tengas derecho a descargar.
