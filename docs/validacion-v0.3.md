# Validación de CodeHunter v0.3

Pruebas del 29 de noviembre de 2026 en un Mac17,3 con Apple M5 y 16 GiB de RAM, macOS 27.0 (26A428), Python 3.12.13, PyAV 19.0.2 y FFmpeg 9.0.1. PaddleOCR 3.3.2 usó PaddlePaddle 3.2.2, PaddleX 3.3.13 y los modelos móviles PP-OCRv5 en CPU, con los modelos ya en caché.

## Comparación con v0.1 y v0.2

Se ejecutó el código de las tres versiones sobre los mismos MP4 y las mismas anotaciones de referencia. Cada fila es la mediana de tres procesos nuevos con Vision Preciso, todos los fotogramas y reutilización desactivada. Los FPS corresponden a fotogramas analizados por segundo. El cronómetro de cada versión cubre su llamada a `scan`, incluida la carga diferida de Vision en v0.3. Se midió el pico de RAM del proceso en MiB. El tamaño de evidencia es el de los PNG retenidos.

| Vídeo | Versión y trabajadores de OCR | Tiempo (s) | FPS | RAM pico (MiB) | Aciertos | Omisiones | Falsos positivos | Evidencia (bytes) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Destellos 1080p | v0.1, 1 | 15,37 | 12,49 | 190 | 25/25 | 0 | 0 | 2 692 178 |
| Destellos 1080p | v0.2, 1 | 11,26 | 17,05 | 194 | 25/25 | 0 | 0 | 2 692 178 |
| Destellos 1080p | v0.3, 1 | 11,73 | 16,37 | 195 | 25/25 | 0 | 0 | 2 692 178 |
| Destellos 1080p | v0.3, 2 | 9,93 | 19,34 | 231 | 25/25 | 0 | 0 | 2 692 178 |
| Destellos 1080p | v0.3, 3 | 10,19 | 18,84 | 269 | 25/25 | 0 | 0 | 2 692 178 |
| Destellos 1080p | v0.3, 4 | 13,08 | 14,67 | 280 | 25/25 | 0 | 0 | 2 692 178 |
| Difícil 720p | v0.1, 1 | 2,36 | 30,47 | 158 | 7/12 | 5 | 0 | 687 649 |
| Difícil 720p | v0.2, 1 | 2,27 | 31,76 | 157 | 7/12 | 5 | 0 | 687 649 |
| Difícil 720p | v0.3, 1 | 3,14 | 22,90 | 166 | 7/12 | 5 | 0 | 687 649 |
| Difícil 720p | v0.3, 2 | 2,66 | 27,10 | 177 | 7/12 | 5 | 0 | 687 649 |
| Difícil 720p | v0.3, 3 | 2,42 | 29,71 | 190 | 7/12 | 5 | 0 | 687 649 |
| Difícil 720p | v0.3, 4 | 2,61 | 27,56 | 203 | 7/12 | 5 | 0 | 687 649 |

En las 36 ejecuciones coincidieron las detecciones completas y el SHA-256 de cada PNG con la referencia de v0.2 para el mismo vídeo. Los originales pesan 305 113 bytes en 1080p y 55 935 bytes en 720p. Las mediciones individuales están en [comparacion.json](mediciones/v0.3/comparacion.json).

Dos trabajadores lograron un 13,4 % más de FPS y un 11,8 % menos de tiempo frente a v0.2 en 1080p. La mediana de RAM aumentó unos 37 MiB. En la muestra 720p la mediana de v0.3 quedó por debajo de v0.2 con todos los ajustes probados. Se conserva un trabajador en la configuración predeterminada y el paralelismo es seleccionable. La cola conserva el orden de los fotogramas y mantiene como máximo un fotograma pendiente por trabajador. La mejora medida corresponde al paralelismo de OCR con la misma configuración de decodificación de v0.2.

## Criterios de detección

Un acierto exige la cadena literal y un fotograma de evidencia dentro de la aparición anotada. Una aparición esperada sin coincidencia cuenta como omisión. Una detección sin correspondencia, incluida una transcripción errónea con formato válido, cuenta como falso positivo. En los modos de muestreo se indica si ningún fotograma de la aparición llegó al OCR. También se registran las apariciones cuyos límites observados salen de la ventana anotada.

## Texto difícil y motores

La muestra 720p contiene 12 apariciones de un fotograma con fuentes de 9 a 36 px, contraste reducido, desenfoque a partir de 12 px y un fondo animado. Las cuatro configuraciones nuevas procesaron sus 72 fotogramas. Las mediciones nuevas de esta tabla corresponden a una ejecución por configuración.

| Configuración | Aciertos | Omisiones | Falsos positivos | Tiempo (s) | FPS | RAM pico (MiB) | Evidencia (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Vision estándar v0.3, 2 trabajadores, mediana | 7/12 | 5 | 0 | 2,66 | 27,10 | 177 | 687 649 |
| Vision con detalle, 2 trabajadores | 8/12 | 4 | 0 | 17,73 | 4,06 | 186 | 793 236 |
| PaddleOCR | 8/12 | 4 | 1 | 43,37 | 1,66 | 872 | 898 252 |
| Vision + PaddleOCR | 8/12 | 4 | 1 | 54,80 | 1,31 | 920 | 898 252 |
| Vision con detalle + PaddleOCR | 8/12 | 4 | 1 | 65,40 | 1,10 | 920 | 898 252 |

La mejora de detalle recuperó `Z7KH-83XD`, de 14 px y bajo contraste, sobre el PNG original del fotograma 37. PaddleOCR recuperó el mismo código y añadió la lectura incorrecta `1804-7378`. El híbrido conservó esa lectura entre sus candidatos y quedó en los mismos 8 aciertos. Las cuatro apariciones de entre 9 y 12 px con desenfoque de 1,2 px se omitieron con todas estas configuraciones. El valor del detalle depende del vídeo y tiene un coste claro de tiempo. [Mediciones y detecciones sin correspondencia](mediciones/v0.3/motores.json).

El perfil de detalle conserva la lectura completa y pasa una segunda solicitud de Vision sobre recortes RGB ampliados y solapados. El límite de altura se reduce en esa solicitud. Durante la investigación se descartó un preprocesado con contraste y enfoque agresivos que introducía errores sin recuperar ninguna aparición adicional en la muestra difícil. [Altura mínima de texto en Apple Vision](https://developer.apple.com/documentation/vision/vnrecognizetextrequest/minimumtextheight).

El híbrido ejecuta ambos motores en cada fotograma seleccionado. Para una misma cadena, selecciona la evidencia mediante el orden de motores y la confianza dentro del mismo motor. En JSON conserva las lecturas de los motores que coincidieron en el fotograma de evidencia. Las cadenas distintas quedan disponibles para revisión. [Configuración de PP-OCRv5](https://www.paddleocr.ai/latest/en/version3.x/algorithm/PP-OCRv5/PP-OCRv5.html).

## Vídeos de cinco y seis minutos

Cada vídeo sintético contiene 3 600 fotogramas y 24 apariciones anotadas, con códigos de uno, tres o varios fotogramas sobre un fondo de interfaz a 960 × 540. El estático dura 6 min a 10 FPS y su archivo pesa 361 909 bytes. El animado dura 5 min a 12 FPS y pesa 703 923 bytes. Hay tamaños entre 12 y 32 px, bajo contraste y desenfoque de hasta 1,2 px. Se usaron dos trabajadores de Vision en todos los ensayos de esta sección.

| Vídeo y configuración | Analizados | Evaluados por OCR | Reutilizados | Tiempo (s) | FPS analizados | RAM pico (MiB) | Aciertos | Omisiones | Falsos positivos | Evidencia (bytes) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | --- | ---: | ---: |
| Estático, exhaustivo | 3 600 | 3 600 | 0 | 221,75 | 16,23 | 156 | 14/24 | 10 OCR | 4 | 812 538 |
| Estático, reutilización exacta | 3 600 | 163 | 3 437 | 17,37 | 207,20 | 153 | 14/24 | 10 OCR | 4 | 812 538 |
| Animado, exhaustivo | 3 600 | 3 600 | 0 | 231,95 | 15,52 | 152 | 16/24 | 8 OCR | 4 | 999 116 |
| Animado, 2 FPS | 600 | 600 | 0 | 35,73 | 16,79 | 138 | 9/24 | 12 muestreo, 3 OCR | 1 | 519 115 |
| Animado, 2 FPS con detalle | 600 | 600 | 0 | 184,84 | 3,25 | 149 | 9/24 | 12 muestreo, 3 OCR | 2 | 519 115 |

El vídeo estático se procesó 12,8 veces más rápido con reutilización exacta. Coincidieron las 18 filas de detección y el SHA-256 de los 18 PNG. La tasa de 207,20 FPS incluye 3 437 fotogramas con resultados reutilizados. Vision evaluó 163 fotogramas a 9,38 FPS durante esa ejecución. En el vídeo animado, el detalle a 2 FPS conservó los aciertos y añadió una lectura incorrecta. Ninguna detección emparejada salió de su intervalo anotado en estos ensayos. [Mediciones, omisiones y falsos positivos](mediciones/v0.3/largos.json).

En una prueba dirigida se ejecutaron ambos perfiles sobre los 96 fotogramas originales de las 24 apariciones con desenfoque en los dos vídeos largos. Vision estándar reconoció 9 de esas apariciones y el detalle reconoció 14. El detalle recuperó tres apariciones en el vídeo estático y dos en el animado, con fuentes de 12 a 18 px, bajo contraste y desenfoque de 0,7 o 1,2 px. Se evaluaron ventanas anotadas para aislar el efecto del desenfoque. Las cifras de falsos positivos del vídeo completo y del muestreo están en la tabla anterior. [Fotogramas de coincidencia](mediciones/v0.3/desenfoque.json).

## Streaming y compatibilidad

Las 12 pruebas de la suite de v0.3 se ejecutaron con el motor opcional instalado. La copia archivada de v0.2 pasó por separado sus siete pruebas y los 32 archivos del ZIP se cotejaron byte a byte con la entrega original.

| Ruta comprobada en v0.3 | Fotogramas analizados | Resultado |
| --- | ---: | --- |
| MP4 1080p local, streaming de una página resuelta por yt-dlp y descarga completa | 192 por modo | Mismas 25 detecciones, PTS y PNG SHA-256. Hubo siete peticiones por rangos entre los trabajos remotos. |
| MP4 difícil en HTTPS secuencial | 72 | Mismas siete detecciones y mismos PNG que el archivo local. El OCR produjo avances antes de que el servidor enviara el resto del archivo. |
| MP4 con cadencia variable, PTS inicial 19 200 y rotación de −180°, dos trabajadores | 28 | Mismas cinco detecciones, PTS y PNG SHA-256 en local y por HTTPS. Los PTS se cotejaron con FFprobe. |
| Híbrido por HTTPS con rangos | 8 | Coincidieron las detecciones, los motores de procedencia y los PNG con el análisis local. |
| Estático de seis minutos por HTTPS con reutilización exacta | 3 600 | Mismas 18 detecciones y PNG que en local. Ocho peticiones por rangos y 0 bytes de fuente guardados. |
| MP4 público de 480p, en modo Todo el texto | 300 | Mismas 616 apariciones y 300 PNG en streaming y sobre el mismo archivo descargado. [Muestra CC0](https://toolpeasy.com/downloads/sample-video-files/). |

Se verificaron la importación local, los clips con audio, la revisión y las exportaciones JSON y CSV. Las pruebas también comprobaron la cancelación en cola, durante resolución y durante streaming, además de HTTP 404 y transferencias truncadas. En los ensayos de paridad por HTTPS, el streaming guardó los PNG y los registros de análisis. Se compararon píxel a píxel 35 PNG de los perfiles de detalle y PaddleOCR con los correspondientes fotogramas originales decodificados.

El recorrido en Chrome 158.0.8127.38 abrió un análisis de v0.2, analizó por streaming y descarga, guardó una revisión, exportó ambos formatos, reprodujo un fragmento, canceló un trabajo y analizó una carga local con el híbrido. El navegador registró cero errores de JavaScript. [Mediciones y comprobaciones de streaming](mediciones/v0.3/streaming.json).

## Uso como biblioteca

Se construyó e instaló el paquete `bythron-codehunter` 0.3.0. Un proceso en otro directorio importó `codehunter.core` y analizó un vídeo con Vision sin importar el servidor web. El paquete contiene los tres recursos estáticos de la web y declara el extra `paddle`. La instalación base funcionó con Vision y mostró un error explícito al seleccionar PaddleOCR sin sus dependencias. [Guía de instalación y API de Python](../README.md).
