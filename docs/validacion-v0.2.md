# Validación de CodeHunter v0.2

Pruebas realizadas el 29 de noviembre de 2026 en Mac17,3 (Apple Silicon), macOS 27.0 (26A428), Python 3.12.13, Apple Vision, PyAV 19.0.2, FFmpeg 9.0.1 y yt-dlp 2026.11.23. La suite ejecutó las rutas reales de adquisición, decodificación, OCR y almacenamiento del servidor local.

## Paridad con el análisis local

Todos los casos de la tabla usaron **Todos los originales** y Vision en nivel **Preciso**. En cada comparación se verificó la igualdad de los resultados completos y del SHA-256 de cada PNG. Cada fila de resultado incluye la transcripción, la confianza, el índice de fotograma y las marcas temporales en PTS, base de tiempo y milisegundos.

| Caso | Fotogramas OCR | Aciertos con referencia | Comparación |
| --- | ---: | ---: | --- |
| Destellos 1080p a 30 FPS, MP4 con metadatos al final | 192/192 | 25/25 apariciones | Archivo local, streaming y descarga completa. La página HTML se resolvió con yt-dlp y el servidor TLS atendió siete peticiones por rangos durante el streaming. Coincidieron las 25 detecciones y evidencias. |
| Códigos pequeños, de bajo contraste y desenfocados, 720p a 60 FPS | 72/72 | 7/12 apariciones | Archivo local y HTTPS secuencial. Se observaron fotogramas ya analizados antes de que el servidor enviara el último cuarto del archivo. Se omitieron los mismos cinco códigos en los dos modos. |
| H.264 con cadencia variable, PTS inicial de 19 200 y rotación de −180° | 28/28 | 5 detecciones coincidentes | Archivo local y HTTPS por rangos. Se cotejó el número de fotogramas con FFprobe y el PTS de los hallazgos con el del fotograma correspondiente. |
| MP4 público CC0 de 480p, H.264 con AAC | 300/300 | Sin códigos de referencia | HTTPS por rangos frente al mismo archivo guardado. En **Todo el texto** coincidieron las 616 apariciones y los 300 PNG. La fuente pesa 911 797 bytes. [Muestra y licencia](https://toolpeasy.com/downloads/sample-video-files/) |

En estos cuatro casos el streaming no añadió omisiones. La prueba compara una misma representación codificada. Los resultados de detección pueden variar si el proveedor cambia la resolución o la compresión de la fuente.

| Muestra | Local | Streaming | Descarga completa | Bytes de la fuente guardados en streaming | Bytes de PNG en streaming |
| --- | ---: | ---: | ---: | ---: | ---: |
| Destellos 1080p | 12,209 s | 12,448 s | 13,087 s | 0 | 2 692 178 |
| Difícil 720p | 2,566 s | 2,395 s | — | 0 | 687 649 |

Los tiempos son observaciones de una ejecución desde el envío al servidor local hasta la lectura del resultado y la comprobación de evidencias. Los modos local y descarga completa guardaron 305 113 bytes de fuente para los destellos. Los PNG sin pérdida pueden ocupar más que un MP4 muy comprimido. El conjunto de evidencias depende de los hallazgos y del modo de búsqueda.

## Interrupciones y revisión

- **7 pruebas automatizadas aprobadas.** Incluyen una desconexión durante el streaming y otra durante la descarga, una respuesta HTTP 404 y cancelaciones en cola, durante la resolución de yt-dlp y durante una lectura HTTPS en curso. Los trabajos cancelados o truncados de la prueba quedaron únicamente con su registro de estado.
- Se comprobó la importación de un archivo local y de un enlace HTTPS directo, el rechazo de peticiones sin consentimiento o sin token, la revisión y exportación JSON/CSV y los fragmentos con pista AAC. También se verificó el rechazo de solicitudes de clips para un análisis por streaming.
- En Google Chrome 158.0.8127.38 se completaron ambos modos desde el formulario. Se abrió un PNG, se guardó una corrección, se descargaron los dos formatos de exportación, se cargó un fragmento y se canceló un trabajo durante el streaming. El navegador registró cero errores de ejecución de JavaScript.

## Reproducción

Tras instalar las dependencias, ejecuta desde la raíz del proyecto.

```sh
.venv/bin/python -m unittest -v
.venv/bin/python -m unittest -v tests.test_streaming
```

La suite levanta un origen HTTPS temporal con un certificado propio. Usa los vídeos y los recuentos de referencia de `tests/media/`, además de una variante de cadencia variable generada con FFmpeg. Imprime los tiempos, fotogramas y bytes de evidencia de las muestras de paridad.

Para repetir la prueba pública, abre la aplicación en dos trabajos con el [MP4 CC0 de 480p](https://toolpeasy.com/files/samples/sample-video-480p.mp4) como **Enlace HTTPS directo**. Elige **Todos los originales**, **Todo el texto** y **Preciso**, primero con **Streaming** y luego con **Descarga completa**. Los resultados permiten cotejar los recuentos, las detecciones y los PTS. Las carpetas de análisis permiten comprobar los PNG y la presencia de `source` en el trabajo con descarga.

## Arquitectura y alcance

- `acquisition.py` valida la URL, invoca yt-dlp para resolver una página, y ofrece un lector HTTPS por bloques. Cuando hay rangos, comprueba su coherencia, el tamaño y los validadores HTTP disponibles. El modo de descarga escribe una copia temporal y la convierte en la fuente del análisis al completarse.
- `decoding.py` comparte el mismo decodificador FFmpeg/PyAV entre rutas locales y lectores en memoria. Mantiene los PTS, el orden y la rotación de presentación de los fotogramas de la primera pista de vídeo reproducible.
- `scan.py` coordina decodificación, muestreo, análisis, progreso y cancelación. `engines.py` define el contrato `FrameEngine` y el adaptador Vision. Un motor visual puede implementarlo sin modificar adquisición o decodificación. Para audio, el punto de extensión es añadir una pista de muestras de audio al decodificador y su procesamiento al coordinador. El modo de búsqueda actual utiliza exclusivamente Vision.
- `results.py` agrupa las apariciones, conserva los PNG elegidos y persiste el resultado. `web.py` coordina la cola, la interfaz y las rutas de revisión y exportación.

La compatibilidad verificada cubre archivos HTTPS y una página HTML reproducible con una representación HTTPS directa. Los manifiestos HLS/DASH, las emisiones, la autenticación interactiva y los formatos protegidos quedan fuera del alcance. El streaming depende de que el mismo recurso siga disponible durante el análisis. Los clips bajo demanda usan el archivo disponible en los modos local y descarga completa.
