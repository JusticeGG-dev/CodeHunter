# CodeHunter en la rama `main`

Este manual describe **v0.4.0 Alpha 3** (`0.4.0a3` en Python). Las versiones publicadas están en [Releases](https://github.com/JusticeGG-dev/CodeHunter/releases). Consulta el [changelog](../CHANGELOG.md) y la [guía de instalación y actualización](workspace-portable.md). Ubuntu 24.04 y Windows Server 2025 ejecutan la prueba de Workspace con PaddleOCR y Chrome. macOS también permite Apple Vision. [Validación por plataforma](workspace-portable.md)

CodeHunter es un motor modular de percepción audiovisual. La primera versión Alpha implementa análisis de texto en vídeo autorizado y conserva fotogramas originales como evidencia. La validación funcional se realizó en macOS con Apple Silicon. FFmpeg decodifica los fotogramas a través de PyAV. El motor predeterminado es Apple Vision y también puedes usar PaddleOCR o combinar ambos. La aplicación web escucha en `127.0.0.1`. El modo streaming analiza la fuente HTTPS en memoria y guarda los fotogramas seleccionados como evidencia, las detecciones y las revisiones. El núcleo también se puede importar desde Python.

## Instalación

La versión comprobada usa un Mac Apple Silicon, Python 3.12 y FFmpeg en el `PATH`. Si ya tienes Homebrew, ejecuta estos comandos desde la carpeta de CodeHunter.

```sh
brew install python@3.12 ffmpeg
python3.12 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
```

La instalación incluye yt-dlp para resolver páginas de vídeo compatibles. Vision ya viene con macOS. Los análisis de archivos locales funcionan sin conexión.

Para habilitar PaddleOCR y el modo híbrido, instala el conjunto opcional en el mismo entorno.

```sh
.venv/bin/python -m pip install -r requirements-paddle.txt
```

PaddleOCR usa CPU y los modelos móviles PP-OCRv5 de detección y reconocimiento en inglés. El primer uso requiere acceso al alojamiento de modelos o una caché que ya los contenga. Con los modelos en caché, puedes iniciar la aplicación sin la comprobación de conectividad mediante `PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True .venv/bin/python -m codehunter.web`. Si falla la carga o la inferencia, el análisis indica el error.

## Uso

```sh
.venv/bin/python -m codehunter.web
```

Abre la dirección que imprime la terminal, por defecto `http://127.0.0.1:8879`. Si el puerto está ocupado, ejecuta el mismo comando con `--port 0`. Los análisis se guardan en `.codehunter/` dentro del directorio de inicio del comando. Puedes cambiarlo con `--data /ruta/para/analisis`. Detén el proceso con Ctrl+C. Para abrir análisis guardados de v0.2, inicia v0.3 con `--data` apuntando a su carpeta de datos.

1. Elige **Archivo local**, **Enlace HTTPS directo** o **Página de vídeo compatible con yt-dlp**. Para un enlace, confirma que tienes permiso para acceder al vídeo y analizarlo. Elige **Streaming** para guardar solo las evidencias o **Descarga completa** para guardar el archivo y poder revisar fragmentos. Se admiten contenedores como MP4, MOV, MKV, WebM y AVI cuando FFmpeg dispone del códec. El tamaño máximo de una fuente es 8 GiB.
2. Elige **Todos los originales** si el código podría durar un fotograma. Los modos **2, 4 o 10 FPS** analizan el primer fotograma original disponible de cada intervalo, contado desde el primer fotograma con PTS. Deja la reutilización desactivada para ejecutar OCR individualmente sobre cada fotograma seleccionado.
3. Selecciona el tipo de búsqueda.
   - **Búsqueda inteligente** prioriza candidatos con una descripción o ejemplos reutilizables, incluidos textos extraídos de una imagen. Consulta el [uso y los formatos de Wave 1](intelligent-search.md) y la [comparación con la Alpha](validacion-wave-1.md).
   - **Códigos de formato desconocido** propone tokens ASCII de 4 a 64 caracteres con letras y dígitos, o con separadores internos `-` o `_`. Sirve como punto de partida cuando se desconoce la estructura.
   - **Expresión regular** devuelve todas las coincidencias no vacías por línea OCR. Un ejemplo es `\b[A-Z0-9]{4}-[A-Z0-9]{4}\b`. Para buscar sin distinguir mayúsculas, usa `(?i)` al inicio. Para buscar números, palabras o texto con otros alfabetos, escribe el patrón correspondiente.
   - **Todo el texto** devuelve las líneas OCR y permite filtrarlas en la lista de resultados.
4. Elige **Apple Vision**, **PaddleOCR** o **Híbrido**. Los niveles **Preciso** y **Rápido** configuran Vision. La mejora de detalle añade lecturas sobre recortes ampliados con Vision. Desde **Trabajadores OCR** puedes ejecutar hasta cuatro instancias de Vision en paralelo. PaddleOCR y el híbrido usan un trabajador de CodeHunter.
5. Abre un resultado y selecciona una aparición para ver la confianza OCR y el fotograma original a tamaño completo. Marca la aparición como confirmada, descartada o pendiente y guarda una transcripción corregida si hace falta. Los análisis locales y con descarga completa también ofrecen **Cargar fragmento** cuando existe marca temporal. El clip dura hasta 2,5 s e incluye audio cuando la fuente lo trae.
6. Exporta JSON o CSV. Ambos incluyen la cadena del OCR, su confianza, la revisión, la transcripción corregida y las marcas temporales. JSON conserva los campos de texto íntegros, las métricas y los motores que leyeron el valor en el fotograma de evidencia de una detección híbrida. En CSV, las cadenas con prefijos de fórmula se protegen para abrir el archivo en una hoja de cálculo.

## Fotogramas, marcas temporales y espacio

- El análisis hace OCR sobre los píxeles decodificados en RAM. Una detección consecutiva de la misma cadena en fotogramas analizados se agrupa; si deja de verse en un fotograma analizado y reaparece, se registra otra aparición. Se conserva el PNG sin pérdida del fotograma completo con mayor confianza, con el primero como desempate. Varias detecciones pueden compartir ese PNG.
- `timestamp_ms` se obtiene del PTS original, relativo al inicio del contenedor. La exportación conserva también el PTS entero, su base de tiempo, el índice de fotograma desde cero y los tiempos inicial y final **observados** de cada aparición. Si el contenedor carece de origen, se toma el primer PTS disponible. En modo completo, las coincidencias de los fotogramas sin PTS conservan su índice y PNG original, con la marca de tiempo vacía. Los modos de muestreo contabilizan esos fotogramas entre los omitidos.
- La reutilización opcional exige igualdad exacta de todos los píxeles con el fotograma analizado anterior. Se mantienen el recuento, el orden, las marcas temporales y la evidencia. Los resultados distinguen fotogramas decodificados, analizados, evaluados por OCR, reutilizados y omitidos. También se contabilizan los fotogramas que FFmpeg entrega como dañados.
- El resultado mide los FPS analizados, el tiempo de análisis, la RAM pico del proceso y los bytes de evidencia. La web también informa de los bytes del vídeo guardado. En un servidor que lleva varios trabajos, el pico de RAM incluye el máximo alcanzado desde que se inició el proceso.
- El archivo original se copia en los análisis locales y de descarga completa, de modo que los clips siguen disponibles aunque muevas la fuente. Los PNG se guardan en `frames/` y los MP4 de revisión se generan bajo demanda. Los clips son H.264 con audio AAC cuando hay una pista disponible. Para liberar espacio, detén la aplicación y elimina la carpeta del análisis que quieras retirar de `.codehunter/`.
- La interfaz muestra los resultados al terminar. Indica resolución de enlace, descarga, análisis y cancelación. El progreso usa el tamaño o la duración disponibles y es indeterminado cuando faltan. Puedes cancelar un análisis en cola o en curso. Una cancelación o una conexión truncada descarta el análisis parcial. Si la fuente vuelve a estar disponible, vuelve a enviarla. La cola procesa un vídeo por vez de forma predeterminada. El arranque experimental con `--parallel-jobs 2` admite dos trabajos de Vision con un trabajador cada uno.
- En la vista de análisis, selecciona un resultado o un marcador para abrir su evidencia y saltar a ese punto cuando el navegador pueda reproducir el archivo original guardado. La reproducción integrada admite fuentes MP4 compatibles con el navegador. Los análisis en streaming conservan la navegación de marcadores y fotogramas de evidencia. Para formatos guardados que el navegador no puede abrir, la revisión por fragmentos sigue disponible.
- **Inicio** muestra los trabajos recientes y el motor elegido. **Historial** reúne los trabajos completados, cancelados y fallidos. **Cola** muestra los trabajos pendientes y en curso y permite cancelarlos. Selecciona un trabajo en cualquiera de las vistas para abrir su análisis. En **Perfiles**, guarda o carga ejemplos y descripciones y elige **Usar en un nuevo análisis** para aplicarlos. Los perfiles guardados permanecen en el navegador.
- En **Motores**, elige el lector de texto, la confianza mínima y cuántos trabajadores usar para el próximo análisis. La caché opcional reutiliza lecturas al reaparecer un fotograma exactamente igual y consume memoria adicional.
- Consulta las [mediciones de rendimiento exhaustivo](validacion-wave-2.md) para ver cómo cambian la velocidad y la memoria con la carga de texto.
- El streaming entrega a FFmpeg un flujo HTTPS con lectura por bloques en memoria. Usa rangos de bytes cuando el origen los admite. Si el servidor solo permite lectura secuencial, el contenedor debe poder decodificarse de principio a fin sin saltar hacia atrás, como un MP4 con metadatos al inicio. Como alternativa, puedes seleccionar **Descarga completa**.
- yt-dlp resuelve páginas que ofrecen una representación de vídeo como archivo HTTPS. Ambos modos usan el mismo criterio de selección y conservan la resolución, los fotogramas y el PTS de esa representación. Algunas páginas ofrecen el audio por separado. CodeHunter analiza el archivo seleccionado y el clip solo puede incluir el audio que traiga ese archivo.
- Al fallar el análisis de un enlace, el estado del trabajo conserva la fase en `failure_phase`. Si FFmpeg no puede leer una respuesta anunciada como HTML, el diagnóstico indica que puede tratarse de una página de vídeo. Si falla con una fuente que solo permite lectura secuencial, el mensaje sugiere **Descarga completa**. Al reportar una incidencia, incluye la fase, el mensaje y el modo de adquisición, y omite credenciales, cookies y enlaces firmados.
- Las listas multimedia HLS terminadas funcionan a través de HTTPS, con MPEG-TS o fMP4 y rangos compatibles. El monitor de directos se ejecuta por separado y Workspace muestra sus lotes en **Directos**. Los manifiestos maestros, DASH, el cifrado y el inicio de sesión interactivo quedan fuera de estas rutas. [Fuentes HLS](hls.md)

## Directos e integraciones locales

```sh
python -m codehunter.hls_monitor 'https://example.invalid/media-autorizada.m3u8' ./monitor.sqlite3 --authorized --multitrack
python -m codehunter.web --monitor camara=./monitor.sqlite3
```

Sustituye la URL de ejemplo por una lista multimedia propia o autorizada con fMP4 independiente. **Directos** muestra el último lote y las pistas recogidas. El modo multipista conserva los PTS nativos y las fechas UTC declaradas por la lista. La CLI de adquisición puede leer segmentos completos desde un CDN autorizado explícitamente. El monitor también guarda cursores independientes para listas explícitas de vídeo fMP4, audio fMP4 y WebVTT. Una muestra pública grabada verifica esa ruta. Una muestra pública en directo documenta la coherencia relativa entre UTC y PTS de vídeo. Quedan pendientes un directo externo con las tres rendiciones, la calibración absoluta del reloj y el chat oficial. En los archivos guardados, se puede activar [voz local](voz-local.md) y [subtítulos](subtitles.md) por trabajo.

El [SDK y MCP](sdk-mcp.md) consultan trabajos, evidencia y eventos por cursor. MCP habilita envíos solo si quien inicia el servidor configura una lista de alias autorizados. La detección local de objetos y la coincidencia de fotogramas completos mediante referencia están disponibles como [controles experimentales por CLI](objetos-locales.md).

## Precisión y límites

La confianza es la puntuación del motor para la línea reconocida. Una transcripción puede contener errores incluso con una puntuación alta. CodeHunter usa la salida literal del OCR y desactiva la corrección de palabras de Vision para favorecer códigos. En búsquedas de códigos, cuando una línea mezcla caracteres latinos con griegos o cirílicos en un token con dígitos y no coincide con la búsqueda, Vision vuelve a leer esa región y se comprueba la nueva transcripción.

La mejora de detalle ejecuta Vision sobre el fotograma completo y sobre recortes ampliados que se solapan. Los PNG se escriben desde el fotograma original. El híbrido ejecuta ambos motores en todos los fotogramas seleccionados. Conserva la unión de los valores literales y respeta el orden de los motores para resolver duplicados. Si Vision y PaddleOCR producen cadenas distintas, ambas pueden aparecer para revisión.

Los modos de muestreo pueden omitir un destello, y el modo completo puede omitir códigos pequeños, borrosos, comprimidos o con poco contraste. La regla de formato desconocido puede incluir identificadores corrientes y omitir códigos compuestos solo de letras, solo de números, con espacios o con otros alfabetos. En esos casos usa una expresión regular o revisa el modo de texto. El consumo en vídeos con muchas detecciones depende también del número de filas y PNG retenidos. El decodificador analiza la primera pista de vídeo que no sea una portada.

## Pruebas reproducibles

Los dos vídeos incluidos en `tests/media/` se generaron para este proyecto. Sus archivos JSON identifican los códigos y los fotogramas exactos donde aparecen. Ejecuta estas pruebas desde la carpeta del proyecto. La prueba HTTPS usa el comando `openssl` para generar un certificado local.

```sh
.venv/bin/python -m unittest -v
.venv/bin/python tests/fixtures.py tests/media
.venv/bin/python -m tests.benchmark all /tmp/codehunter-completo
.venv/bin/python -m tests.benchmark all /tmp/codehunter-dificil --stress
.venv/bin/python -m tests.benchmark all /tmp/codehunter-detalle --stress --workers 2 --detail
.venv/bin/python -m tests.benchmark all /tmp/codehunter-hibrido --stress --engines hybrid
.venv/bin/python -m tests.fixtures /tmp/codehunter-largos --long
.venv/bin/python -m tests.blur_diagnostic /tmp/codehunter-largos
.venv/bin/python -m tests.benchmark all /tmp/codehunter-largo-estatico \
  --video /tmp/codehunter-largos/long-static.mp4 --truth /tmp/codehunter-largos/long-static-truth.json \
  --workers 2 --reuse-identical
```

Usa una carpeta de salida nueva para cada medición. Para probar los otros modos, sustituye `all` por `2`, `4` o `10`. Los resultados y las condiciones de prueba están en los informes de [v0.3](validacion-v0.3.md), [v0.2](validacion-v0.2.md) y [v0.1](validacion.md).

## Uso desde Python

Ejecuta el código desde la raíz del proyecto, o instala CodeHunter en el entorno Python que lo vaya a utilizar. Desde la raíz, `.venv/bin/python -m pip install .` instala el paquete. Usa `'.[paddle]'` para instalarlo con el motor opcional.

```python
from codehunter.core import scan

result = scan("video.mp4", "analisis-01", {
    "mode": "all",
    "kind": "pattern",
    "pattern": r"\b[A-Z0-9]{4}-[A-Z0-9]{4}\b",
    "engines": "vision",
    "workers": 2,
})
print(result["metrics"], result["detections"])
```

`scan` acepta una ruta o un lector binario compatible con PyAV. Para un archivo HTTPS autorizado, usa `HTTPSMedia` desde el mismo módulo en un bloque `with`, con `streaming=True`. `scan` devuelve el dict del resultado y guarda los PNG en `salida/frames`. La persistencia del resultado, las revisiones y los clips pertenecen a la aplicación web. El argumento `checkpoint` permite cancelar lanzando una excepción. El argumento `progress` recibe los recuentos decodificado y analizado, la posición, la duración y el número de detecciones.

Para extender el núcleo, llama a `default_registry()` y registra una fábrica con `registry.register("nombre", factory)`. La fábrica recibe la configuración validada y una función que extrae coincidencias de una línea. Debe crear una instancia independiente por trabajador. El contrato `FrameEngine.analyze(image)` recibe un fotograma RGB de solo lectura y devuelve un mapeo de texto detectado a `(confianza, línea)`. Pasa `registry=registry` a `scan` y elige una lista de motores por orden de prioridad en `engines`. Un motor que produzca el mismo resultado a partir de los mismos píxeles puede declararse `reusable=True`. El orden de decodificación, los PTS, la agrupación y la escritura de evidencia los gestiona el núcleo.
