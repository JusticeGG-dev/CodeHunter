# Subtítulos de texto locales

CodeHunter puede extraer pistas embebidas de texto desde un vídeo local. La validación cubre SubRip y ASS en Matroska y texto temporizado en MP4. La salida contiene una observación JSON por línea. Se puede seleccionar una pista por su índice original.

```sh
python -m codehunter.subtitles video.mkv --stream 1
python -m codehunter.subtitles video.mkv --description "busca una referencia de café" --example "Café verde"
```

La descripción y los ejemplos opcionales aplican la clasificación local existente. Cada observación conserva idioma, pista, texto, PTS, duración de paquete, base temporal y origen del contenedor. Los milisegundos para la interfaz se calculan sobre ese origen compartido con el análisis de vídeo. Las observaciones con tiempo desconocido conservan los campos explícitos vacíos. La clasificación añade relevancia y motivos y conserva también las observaciones con relevancia cero.

En Python, `correlate_subtitles(result, observations)` devuelve pares de ID de detección y subtítulo a partir de un análisis y los subtítulos de la misma fuente. Compara los tiempos originales sin redondear. Incluye una coincidencia cuando el fotograma de evidencia cae desde el inicio del subtítulo hasta justo antes de su fin. Los datos originales se conservan y los elementos sin tiempo suficiente quedan sin emparejar.
