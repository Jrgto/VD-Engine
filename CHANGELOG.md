# Changelog

## [3.1.1] - 2026-12-27

### Corregido

- Los proveedores HLS (`wrapped-hls` y `jpeg-hls`) ahora emiten
  `Archivo guardado: <ruta>` al completar la descarga, de modo que
  `result_path` se registra y "Trabajos recientes" muestra "Abrir archivo"
  y "Abrir carpeta" también para esas descargas. Cubre las dos rutas de
  éxito: descarga directa por HTTP y fuente recuperada vía navegador.
- El formato MP4 ya está disponible en la pestaña Convertir de la interfaz
  web y en la CLI (`-f mp4`), en paridad con lo que ffmpeg ya soportaba.
  Se recodifica a H.264/AAC con `-movflags +faststart`, con estimación de
  tamaño coherente. Afecta a la whitelist de formatos en `converter.py`,
  `commands.py` y `cli.py`, al menú interactivo y al selector del frontend
  (`vd/web_static/js/state.js`, constante `CONVERT_OPTIONS.format`).

### Mantenimiento

- Dependencias actualizadas vía Dependabot: `playwright>=1.65.3`,
  `ruff>=0.17.7`, `mypy>=2.4.1`, `pre-commit>=4.7.0` y `bandit>=1.9.4`.
- `requirements.lock` regenerado para Playwright 1.66.0.

## [3.1.0] - 2026-12-14

### Añadido

- **Opciones avanzadas colapsables** en el formulario de descarga, con un
  resumen de la configuración activa en la cabecera del desplegable.
- **Probe integrado en Opciones avanzadas**: al abrir el desplegable se analiza
  la URL automáticamente y el botón **Re-analizar** repite el análisis. El botón
  **Analizar** principal desaparece del formulario.
- **Botón Descargar junto a la URL**, además del botón inferior.
- **Abrir archivo y Abrir carpeta** en Trabajos recientes para trabajos
  completados. El trabajo guarda la ruta del resultado (`result_path`) y la API
  expone `POST /api/jobs/{id}/open`.
- **Mensaje final amigable** en las tarjetas de trabajo, con el detalle técnico
  dentro de «Ver detalles técnicos».
- **Etiquetas del MP4 en el historial**: se persiste `embed_tags` y se restaura
  al usar **Repetir**; los presets y las programaciones también lo conservan.

### Cambiado

- Al escribir manualmente una URL nueva se restablecen las opciones de la
  descarga anterior, pero **Repetir**, los presets y la edición de
  programaciones siguen cargando su configuración.
- El log en vivo se oculta en las tarjetas activas; al terminar se muestra solo
  el mensaje amigable y el log técnico queda colapsado.
- Los mensajes y heurísticas de error se extraen a `job_messages.js`, un módulo
  puro sin DOM para poder probarlo de forma aislada.

### Corregido

- **Heurísticas de error de los trabajos**: «Unsupported URL» ya no se confunde
  con falta de cookies por ver `login` en una URL redirigida; las cookies solo
  se sugieren ante señales explícitas (cookies, login required, Sign in to
  confirm, HTTP 403). Se añaden categorías para 404, 5xx, conexión, formato no
  disponible y contenido no disponible.
- **Repetir** restaura la casilla «Guardar etiquetas en el MP4» con el valor
  real usado en la descarga original.
- El mensaje de error crudo ya no aparece fuera de «Ver detalles técnicos».

## [3.0.0] - 2026-12-07

### Añadido

- Soporte para múltiples subtítulos (pistas manuales y automáticas).
- Incrustación de subtítulos en MP4.
- Abstracción de proveedores por tecnología (sin nombres de sitios).
- Reproductor de UI con tema oscuro y cache-busting.

### Cambiado

- Refactorización masiva a Arquitectura Hexagonal (puertos, adaptadores, inyección de dependencias).
- Migración de bases de datos SQLite a Repositorios.
- Frontend dividido en módulos ES (Vanilla JS).
- Documentación pública saneada, sin referencias a sitios concretos.

## 2.13.4 - 2026-12-05

### Corregido

- **Presets de descarga y conversión**: se aplican automáticamente al
  seleccionarlos en el desplegable, sin necesidad de pulsar **Aplicar**. Antes
  era fácil elegir un preset y descargar sin que se hubieran cargado sus
  etiquetas, género y la casilla de incrustar, por lo que el archivo se
  descargaba sin metadatos. El botón **Aplicar** sigue disponible para volver a
  cargar el preset seleccionado.

## 2.13.3 - 2026-12-05

### Cambiado

- **HLS envuelto: modo automático limitado a los servidores proxy**: el resto de
  servidores (Dood, Lulustream, Streamtape, Upnshare…) se ignoran por completo
  en modo automático, sin comprobaciones HTTP ni aperturas de Chromium. Solo se
  usan si se solicita uno concreto con `--server`. Si una página no tiene
  servidores proxy, la descarga termina con un mensaje claro y la lista de
  servidores disponibles.

## 2.13.2 - 2026-12-05

### Corregido

- **HLS envuelto: extracción sin esperas innecesarias**: ya no se abre Chromium
  para servidores secundarios como Dood, Lulustream o Streamtape si los
  servidores proxy ofrecen una URL directa. El navegador solo se usa cuando
  ninguna fuente la tiene o cuando se elige ese servidor expresamente. En un
  enlace con cinco servidores la extracción pasó de más de tres minutos a unos
  diez segundos.
- **Registro en vivo de los trabajos**: los subprocesos de la web se ejecutan
  con `PYTHONUNBUFFERED=1`. Antes la salida se quedaba en el búfer y un trabajo
  podía parecer que no hacía nada, con el log vacío, hasta que terminaba o se
  cancelaba.

## 2.13.1 - 2026-12-05

### Corregido

- **HLS envuelto: cambio de servidor sin esperas**: cuando una fuente directa
  falla (por ejemplo, un proxy devuelve 403), ya no se abre Chromium para
  refrescarla antes de probar las demás. Primero se intentan todas por HTTP
  directo y solo después se refrescan con el navegador las que fallaron, así el
  siguiente servidor se prueba sin quedarse esperando al navegador del proxy.
- **Metadatos en MP4 de HLS**: al incrustar etiquetas se copian solo vídeo, audio
  y subtítulos, y se descartan flujos de datos como `timed_id3`, que hacían
  fallar el remux de `ffmpeg` en archivos de HLS envuelto. El archivo original
  solo se sustituye si el remux termina correctamente.

## 2.13.0 - 2026-12-04

### Añadido

- **Solo nuevos**: casilla en el formulario de descarga y opciones `--only-new`
  y `--download-archive` en el CLI. Usa el archivo de descargas de yt-dlp en
  `<carpeta de salida>/.vd-archive.txt`, de modo que cada carpeta conserva su
  propio historial y las listas o canales solo bajan lo que aún no estaba. Las
  descargas omitidas no se registran en el historial.
- **Edición completa de programaciones**: el botón **Editar** carga la
  configuración original en el formulario y permite cambiar nombre, URL,
  calidad, etiquetas, recurrencia, política de ejecuciones perdidas y estado.
  `PATCH /api/schedules/{id}` acepta ahora la configuración y la regla completas.
- **Duplicar programaciones**: `POST /api/schedules/{id}/duplicate` crea una
  copia editable que conserva el estado de la original y recalcula su próxima
  ejecución.
- **Historial de programaciones**: `GET /api/schedules/{id}` y
  `GET /api/schedules/{id}/runs` devuelven las próximas ejecuciones y las
  últimas 100 ejecuciones de cada programación, visibles desde el botón
  **Historial**.

### Corregido

- Las descargas de un solo vídeo solo se registran en el historial cuando el
  archivo final existe realmente, para no anotar trabajos omitidos.

## 2.12.1 - 2026-12-05

### Corregido

- **Botones Examinar**: los diálogos nativos de archivo y carpeta volvían a
  fallar con `SyntaxError: unterminated string literal` porque el script que
  abre `tkinter` se ejecuta con `python -c` y un salto de línea interno rompía
  la cadena. Ahora el separador de archivos múltiples se construye con
  `chr(10)` y el script se valida al compilarlo en las pruebas.

## 2.12.0 - 2026-12-04

### Añadido

- **Programaciones recurrentes**: nueva pestaña **Programaciones** para crear
  descargas o conversiones que se repiten cada cierto intervalo, una vez al día
  o en días concretos de la semana. Cada programación guarda su regla, su
  próxima ejecución, el último trabajo y su estado, y se puede pausar, reanudar,
  ejecutar al instante o borrar sin tocar los archivos. Se persiste en
  `data/programaciones.db`.
- **Política de ejecuciones perdidas**: si `vd web` estaba cerrado o el equipo
  suspendido, la programación puede **ejecutarse una vez al reabrir** (por
  defecto) o **saltar** la ejecución perdida y esperar a la siguiente. Si el
  trabajo anterior sigue en curso, la nueva ejecución se omite para no solapar.
- **API de programaciones**: `GET/POST /api/schedules`,
  `PATCH/DELETE /api/schedules/{id}` y `POST /api/schedules/{id}/run`. El hilo
  de programaciones se inicia con `vd web` y se detiene al cerrarla; las reglas
  se calculan en la zona horaria local del equipo.

## 2.11.0 - 2026-12-04

### Añadido

- **Clasificación persistente en el historial**: la clasificación (0–99) se
  guarda en `data/historial.db`, se puede editar con estrellas en cada entrada,
  se muestra junto a los demás metadatos y se puede filtrar con
  **Clasificación mínima** o el parámetro `min_rating`, además de ordenar por
  ella. Al incrustar metadatos se conserva la clasificación guardada o se
  actualiza si se indica otra.
- **Listas de reproducción**: al analizar una URL que es una lista, la web
  pregunta si descargar **Solo este vídeo** o **Toda la lista**, permite marcar
  entradas concretas y registra cada elemento completado en el historial. El CLI
  añade `--playlist`, `--no-playlist` y `--playlist-items`. En modo no
  interactivo el valor seguro por defecto es solo el vídeo (`--no-playlist`).
- **Código modular**: `vd/jobs.py` concentra la cola de trabajos,
  `vd/web_models.py` los modelos de la API y `vd/routes_*.py` los routers de
  descargas, trabajos, historial, presets y conversión. En la interfaz,
  `web_static/utils.js` agrupa las utilidades de formato y etiquetas. No cambia
  la experiencia ni la API pública.

## 2.10.0 - 2026-12-03

### Añadido

- **Reanudar trabajos interrumpidos**: si la web se reinicia con descargas o
  conversiones en curso, los trabajos quedan como `interrupted` y ahora se
  pueden relanzar todos a la vez con **Reanudar interrumpidos** o `POST
  /api/jobs/resume`. Se conserva el mismo id y el registro, y la caché HLS
  permite continuar sin volver a descargar los segmentos que ya estaban.
  Los trabajos duplicados o sin comando se omiten sin romper el lote.
- **Limpieza de caché y restos**: nuevo comando `vd clean` para borrar las
  carpetas `.vd-cache/` y los restos temporales (`*.part`, `*.ytdl`, `*.temp`
  y `.{nombre}.vdmeta.*`) de la carpeta de descargas o de las carpetas que se
  indiquen. Admite `--older-than 7d`, `--dry-run` y `--cache` (solo caché), y
  nunca toca los archivos finales. La pestaña **Diagnóstico** de la web incluye
  **Simular** y **Limpiar ahora**, con confirmación y resumen del espacio
  liberado; si hay trabajos activos, la limpieza se rechaza para no borrar una
  caché en uso.

## 2.9.0 - 2026-12-03

### Añadido

- **Carpeta y nombre de salida al convertir**: `vd convert` acepta `-o/--output`
  y `--name`, y la web añade los campos equivalentes. Si el nombre incluye una
  extensión conocida se descarta para no duplicarla, y el resultado nunca
  sobrescribe: si ya existe, se añade ` (1)`. La comprobación de espacio libre
  usa la carpeta de salida cuando se indica.
- **Avisos al terminar**: la interfaz web puede mostrar una notificación del
  navegador y reproducir un sonido opcional cuando una descarga o conversión
  termina o falla. El permiso solo se pide al activar la opción, la pestaña
  muestra `(N)` mientras hay trabajos pendientes y las cancelaciones no avisan.
- El nombre de salida solo se aplica a conversiones individuales: el lote lo
  rechaza con un error claro.

## 2.8.0 - 2026-12-03

### Añadido

- **Limpieza de la cola**: los trabajos terminados se pueden quitar uno a uno
  con **Quitar** o vaciar en bloque con **Vaciar terminados** (`DELETE
  /api/jobs` y `DELETE /api/jobs/{id}`). La base conserva solo los últimos 20
  terminados para que `data/cola.db` no crezca sin control.
- **Selector de servidor para HLS envuelto**: el formulario de descarga y los
  presets permiten elegir un servidor de segmentos concreto o dejarlo en
  automático. El servidor usado se guarda en el historial.
- **«Repetir» más fiel**: al repetir una descarga desde el historial se
  recuperan la calidad, el subtítulo (manual o automático) y el servidor cuando
  se conocen; solo se rellena el formulario, no se lanza la descarga.
- `vd/sqlite_utils.py`: apertura común de las bases SQLite con WAL,
  `busy_timeout`, `foreign_keys` y reintentos ante bloqueos.

### Corregido

- El historial, los presets y la cola comparten la conexión SQLite robusta, de
  modo que varias descargas o conversiones simultáneas ya no pierden escrituras
  con `database is locked`.
- El CSV del historial incluye las columnas **Subtítulo** y **Servidor**.

### Calidad

- Las pruebas incorporan `pytest-timeout` para que ningún test de red o de
  subproceso se quede colgado indefinidamente.
- Se refuerza la cobertura de metadatos, conversión, historial y web, incluida la
  persistencia de la clasificación en el bloque `Xtra` y la escritura concurrente
  en SQLite.

## 2.7.0 - 2026-12-03

### Añadido

- **Cola persistente**: los trabajos pendientes y programados se guardan en
  `data/cola.db` (SQLite en modo WAL) y sobreviven a un reinicio de la web. Al
  arrancar, los que quedaron en ejecución se marcan como **interrumpidos** y los
  pendientes se vuelven a encolar; los interrumpidos se pueden reintentar.
- **Presets de descarga y conversión**: guarda la configuración actual con un
  nombre y recupérala con un clic. Los presets se guardan en `data/presets.db`
  (SQLite) y se pueden crear, aplicar y borrar desde la propia interfaz.
- **Programación de descargas**: el formulario de descarga acepta una fecha y
  hora; el trabajo queda como **programado** y solo se ejecuta cuando llega el
  momento, mostrando cuándo se iniciará. Se puede cancelar mientras espera.
- **Conversión por lotes**: la pestaña **Convertir** permite seleccionar varios
  archivos y aplicarles la misma acción. Cada archivo se encola como un trabajo
  independiente y el resumen indica cuántos se encolaron y cuáles fallaron.
- **Comprobación de espacio** antes de convertir: si la estimación del resultado
  no cabe en el disco, la web lo avisa y no lanza la conversión. Si no se puede
  estimar el tamaño, la conversión sigue adelante.
- **Detección reforzada de «ya descargado»**: además de la URL exacta, se avisa
  cuando coinciden el título y un tamaño aproximado (tolerancia del 5 % con un
  mínimo de 2 MB), explicando el motivo de la coincidencia.
- **Aviso de actualización de `yt-dlp`**: la pestaña **Diagnóstico** consulta
  PyPI con una caché de 6 horas y avisa si hay una versión nueva, sin bloquearse
  si no hay red.

### Mejorado

- La interfaz distingue los estados pendientes (`queued`, `running`,
  `scheduled`) de los activos y conserva el aviso de cierre mientras haya
  trabajos en cola o programados.
- Los trabajos programados muestran la fecha de inicio y los interrumpidos se
  pueden reintentar como los fallidos o cancelados.
- La detección de duplicados exactos tiene en cuenta también los trabajos
  programados, sin bloquear repeticiones legítimas ya completadas.

### Corregido

- Los trabajos que quedaron en ejecución tras cerrar la web ya no se pierden ni
  se quedan bloqueados: se marcan como interrumpidos al arrancar.

## 2.6.0 - 2026-12-02

### Añadido

- El historial de descargas permite **repetir** una descarga (carga la URL, la
  carpeta, el tipo, el género y las etiquetas en el formulario), **abrir** el
  archivo o su carpeta y **reintentar** los trabajos fallidos o cancelados.
- Los filtros del historial incluyen fecha inicial, fecha final, tamaño mínimo y
  tamaño máximo, y los resultados se pueden exportar a CSV (compatible con
  Excel) o JSON respetando la búsqueda, el orden y las etiquetas activas.
- Nueva sección de **historial de conversiones** con título, acción, valor,
  tamaño, fecha, archivo de origen y resultado. Las conversiones completadas se
  registran solas, también desde el CLI, y se pueden abrir o borrar.
- Si se intenta descargar una URL que ya está en el historial, la web pide
  confirmación antes de repetirla; si se cancela, no se envía nada.
- Cuando un trabajo idéntico ya está activo, el aviso incluye **Ver trabajo** y
  muestra el progreso del trabajo existente en lugar de dejar al usuario sin
  contexto.

### Mejorado

- Los estados de descarga y conversión usan `aria-live` para anunciar cambios a
  los lectores de pantalla.
- La web avisa antes de cerrar o recargar la pestaña si hay trabajos en cola o en
  curso.
- Los trabajos recientes muestran también la posición y la espera estimada en la
  cola, además de la tarjeta de progreso.

## 2.5.3 - 2026-12-02

### Mejorado

- La detección de duplicados de la web compara las etiquetas sin importar su
  orden ni las mayúsculas y canoniza las rutas de la carpeta de descarga y del
  archivo de conversión, así que dos peticiones equivalentes escritas de forma
  distinta se siguen reconociendo como el mismo trabajo.
- La cola muestra la posición de cada trabajo y una espera estimada calculada
  con la duración media de los trabajos ya completados. El orden de ejecución
  no cambia: sigue habiendo un único worker para no competir por CPU y disco.
- El historial SQLite activa el modo WAL y un `busy_timeout` de 5 segundos, de
  modo que las lecturas de la web no bloquean las escrituras del CLI.
- El guardado de cada conversión reutiliza un único helper interno, sin repetir
  el aviso y la aplicación de metadatos en cada acción.

## 2.5.2 - 2026-12-02

### Corregido

- Cancelar una descarga o una conversión termina también sus procesos hijos
  (por ejemplo, `ffmpeg`), de modo que dejan de consumir CPU y no siguen
  escribiendo el archivo de salida.
- La barra de **Convertir** muestra el progreso real de `ffmpeg`, calculado con
  la duración del archivo, en lugar de quedarse en 0 % hasta el final.
- Los subprocesos de la web se ejecutan siempre en UTF-8, así que los logs y las
  rutas con acentos ya no aparecen con caracteres rotos al arrancar desde una
  consola con otra codificación.

## 2.5.1 - 2026-12-01

### Mejorado

- La web rechaza los trabajos idénticos que ya están en cola o en curso, tanto
  en **Descargar** como en **Convertir**, y muestra un aviso en lugar de crear
  otra entrada. La comparación incluye la URL, la calidad, los subtítulos, las
  cookies, la carpeta, las etiquetas y el género en descargas, y el archivo, la
  acción, el recorte y los metadatos en conversiones. Si cambia cualquier
  opción, el trabajo se añade a la cola con normalidad.

## 2.5.0 - 2026-12-01

### Añadido

- La pestaña **Convertir** muestra una vista previa del archivo de origen con
  tamaño, duración, resolución, códecs y contenedor reales.
- Estimación aproximada del resultado para cada acción: tamaño, resolución,
  audio y formato de salida, con un aviso de que el valor final puede variar.
- Editor de metadatos en **Convertir**: título, género, etiquetas y
  clasificación. Se rellenan desde el historial cuando el archivo ya está
  registrado y se pueden cambiar antes de convertir.
- Nuevas opciones en `vd convert`: `--title`, `--genre`, `--tag` (repetible) y
  `--rating`, aplicadas al archivo resultante.
- Los metadatos se incrustan con el bloque `Xtra` en MP4/M4A/M4V y, en MKV,
  WebM, AVI, MP3, OGG y WAV, se escriben como metadatos nativos (título, género
  y etiquetas en `comment`). La clasificación sigue siendo exclusiva de MP4.

### Mejorado

- El historial permite localizar la entrada asociada a un archivo concreto para
  reutilizar sus metadatos en la vista previa de conversión.

## 2.4.0 - 2026-12-01

### Añadido

- Etiquetas múltiples y un género opcional por descarga. Se guardan en el
  historial SQLite y se pueden editar después.
- La interfaz web muestra un enlace **Añadir etiquetas y género** bajo la URL:
  despliega un editor de etiquetas con sugerencias de las ya usadas, un campo de
  género y la casilla **Guardar etiquetas en el MP4**.
- El historial permite buscar, ordenar por fecha, título, tamaño, duración,
  género o etiqueta, filtrar por etiquetas (cualquiera o todas) y por género,
  editar las etiquetas en línea, seleccionar varias entradas para etiquetarlas
  en lote e incrustar los metadatos en el archivo.
- Incrustación opcional de etiquetas y género en MP4, M4A y M4V mediante el
  bloque `udta/Xtra` que lee Windows. Se escribe sin recodificar el vídeo y de
  forma atómica; en MKV/MP3 las etiquetas quedan solo en el historial.
- Nuevas opciones en `vd download`: `--tag` (repetible), `--genre` y
  `--embed-tags`.
- El historial se migra solo: las bases anteriores reciben la columna `genre` y
  las tablas de etiquetas sin perder ninguna entrada.

Esta versión incluye también las mejoras y correcciones de 2.3.1 y 2.3.2.

## 2.3.2 - 2026-12-01

### Corregido

- Las descargas de YouTube ya no se rinden al primer `503`: se reintentan con
  espera creciente (1, 2, 4, 8 y 10 s) y hasta 20 veces por fragmento.
- Se reducen los fragmentos descargados en paralelo de 4 a 2 para evitar
  limitaciones del servidor y errores con fragmentos temporales.

### Mejorado

- Los nombres se recortan según la ruta de descargas y el espacio que necesitan
  los sufijos de `yt-dlp`, evitando errores por rutas demasiado largas en
  Windows incluso con títulos de cientos de caracteres.

## 2.3.1 - 2026-12-01

### Añadido

- Botón «Pegar» junto a «Analizar» que rellena la URL desde el portapapeles.

### Corregido

- Si la ventana de `vd web` es anterior a la versión con historial, el panel
  avisa de que el servidor está desactualizado y hay que reiniciarlo, en lugar de
  mostrar un escueto `Not Found`.

## 2.3.0 - 2026-11-30

### Añadido

- Historial persistente de descargas en SQLite (`data/historial.db`) con título,
  tamaño real, sitio, URL de origen, calidad y fecha.
- El CLI registra automáticamente cada descarga completada, también en HLS con
  segmentos JPEG y HLS envuelto, para que el historial funcione igual desde la
  terminal y desde la web.
- Pestaña «Historial» en la interfaz web con actualización, borrado de entradas
  y vaciado. Los archivos descargados no se tocan.
- La ubicación se puede cambiar con `VD_DATA_DIR` o `VD_HISTORY_DB`; nunca se
  guardan cookies en el historial.

## 2.2.3 - 2026-11-30

### Añadido

- La interfaz web incluye un selector de tema claro/oscuro. Respeta la
  preferencia del sistema la primera vez, recuerda la elección en el navegador
  y actualiza el icono y la etiqueta accesible del botón.

## 2.2.2 - 2026-11-30

### Añadido

- Detección automática de enlaces de YouTube (`youtube.com`, `youtu.be`,
  `youtube-nocookie.com`…) y X/Twitter (`x.com`, `twitter.com`, `t.co`…): si
  existe el cookies.txt del preset, se usa sin preguntar; si no, se intenta sin
  cookies.
- Si la descarga falla por falta de sesión, se muestra un mensaje con la ruta
  donde guardar las cookies y el alias de `--cookies` que hay que usar.
- La web distingue entre cookies automáticas (según la URL) y «Sin cookies».

### Corregido

- HLS con segmentos JPEG: el desempaquetado del JavaScript ya no sustituye las
  entradas vacías del diccionario. Se conserva el subdominio literal y las URLs
  del CDN dejan de quedar como `https://.cdn`, por lo que vuelve a detectar el
  HLS de segmentos MPEG-TS.

## 2.2.1 - 2026-11-29

### Corregido

- Al volver a descargar un vídeo cuyo archivo ya existe (por ejemplo, en otra
  calidad), ahora se descarga también el vídeo y no solo el subtítulo. La nueva
  descarga se guarda como `nombre (1)` para no sobrescribir el archivo anterior.

### Cambiado

- En el proveedor de HLS envuelto se prioriza el proxy del propio host y, si
  falla, se prueba el resto de servidores.
- La interfaz web ya no ofrece elegir un servidor concreto: usa ese orden
  automático. El CLI conserva `--server` como opción manual.

## 2.2.0 - 2026-11-29

### Añadido

- Interfaz web local (`vd web`) para descargar, convertir y diagnosticar sin usar la terminal.
- Servidor FastAPI/uvicorn en `127.0.0.1` con token de sesión y cookie `HttpOnly`.
- Cola de trabajos con progreso, registro en vivo, cancelación e historial de los últimos 20.
- Análisis previo de la URL con calidades, subtítulos y servidores de HLS envuelto.
- Diálogo nativo para elegir archivos y carpetas desde la interfaz.
- `vd web --port` y `vd web --no-browser`.
- `descargador-ui.bat` y opción 7 en `descargador.bat`; opción 5 en el menú de `vd`.
- Opción `--auto-subs` para marcar un subtítulo como automático desde el CLI.
- Dependencias `fastapi` y `uvicorn`; `httpx` para las pruebas de la API.

### Herramientas

- Hooks de pre-commit con `ruff`, formato y validación de YAML/TOML, espacios
  finales y fin de archivo.
- Auditoría semanal de dependencias con `pip-audit` sobre `requirements.lock`.
- El CI comprueba que `requirements.lock` se instala en Python 3.11 y 3.13.
- `pre-commit` y `pip-audit` añadidos a las dependencias de desarrollo.
- Análisis estático con `bandit` en CI; los avisos descartados se anotan con
  `# nosec` y su justificación.
- Escaneo de secretos con `detect-secrets` en pre-commit y CI.
- Prueba de integración que descarga un MP4 pequeño y comprueba el archivo final.
- CI con Python 3.12, cancelación de ejecuciones obsoletas y tiempos límite por job.
- GitHub Actions actualizadas a versiones con Node 24.

## 2.1.0 - 2026-11-27

### Añadido

- Soporte de HLS con segmentos JPEG mediante `curl_cffi` y evasión de Cloudflare.
- Descargas HLS reanudables con caché de segmentos en `.vd-cache/`.
- Reintentos por segmento y refresco automático del token del CDN.
- Selección de resolución con `-q ALTURA`, listado con `-F/--list-formats`
  y menú de resoluciones en `descargador.bat`.
- Duración, tamaño máximo estimado y espacio libre antes de descargar.
- Progreso con velocidad, porcentaje y ETA.
- Subcomando `vd probe URL` para ver resoluciones sin descargar.
- `vd probe URL --json` con metadatos y calidades para scripts (genérico, HLS envuelto y HLS con segmentos JPEG).
- `vd probe --server` para limitar el sondeo de proveedores con varias fuentes y metadatos de respaldo para enlaces directos.
- Pruebas de integración opcionales (marcador `network`) para enlaces directos, YouTube y proveedores de tecnologia.
- Workflow `Integración` manual y semanal con cookies de YouTube.
- Dependencia `yt-dlp-ejs` y `yt-dlp>=2026.11.23` para resolver los retos de JavaScript de YouTube.
- `vd check` comprueba Node.js, `yt-dlp-ejs` y la versión mínima de `yt-dlp`, e indica si YouTube está listo.
- Diagnóstico de `curl_cffi` en `vd check`.
- Sugerencias en español para errores conocidos de YouTube (bot check, EJS, SABR y cookies caducadas), también en `probe --json`.

### Cambios

- Toda la lógica vive en el paquete `vd/`; los scripts clásicos
  (`main.py`, `main2.py`, `ds.py`, `converter.py`) son envoltorios finos.
- Helpers de presentación y selección de variantes unificados en
  `vd/sites/common.py`.
- Empaquetado con `pyproject.toml` (comando `vd`, extras de desarrollo).
- Cobertura con `pytest-cov` y configuración de `ruff` en `pyproject.toml`.
- Comprobación de tipos con `mypy` y paquete marcado como tipado (`py.typed`).
- Integración continua con `ruff`, `mypy`, cobertura y validación del wheel en
  Linux y Windows (Python 3.11 y 3.13).
- Lockfile de dependencias de producción (`requirements.lock`) generado con
  `pip-compile`.
- Requiere Python 3.11+ (lo exige `yt-dlp` desde la versión 2026.11.23).
- Releases automáticas al crear un tag `v*`, con wheel, sdist y checksums.
- Dependabot semanal para dependencias Python y GitHub Actions.
