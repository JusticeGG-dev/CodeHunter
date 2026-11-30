# Resultados medidos

Pruebas del 29 de noviembre de 2026 en un Apple M5 (Mac17,3) con 16 GiB, macOS 27.0, FFmpeg 9.0.1 para generar los vídeos y clips, PyAV 19.0.2 con libavcodec 63.1.102 para decodificar, y Python 3.12.13. Ambas fuentes de vídeo son sintéticas y se generaron localmente.

## Apariciones de uno, dos y ocho fotogramas

La muestra principal dura 6,4 s a 1920 × 1080, 30 FPS y 192 fotogramas. Contiene 25 apariciones de 24 códigos distintos. Un código aparece al comienzo y al final. Un acierto requiere coincidencia literal y que el fotograma de evidencia pertenezca al intervalo real de esa aparición.

| Modo Apple Vision preciso | Fotogramas OCR | 1 fotograma | 2 fotogramas | 8 fotogramas | Total correcto | Omitidos | Tiempo | RAM máxima | PNG |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| 2 FPS | 13 | 6/13 | 1/6 | 4/6 | 11/25 | 14 | 1,02 s | 192 MiB | 1,13 MiB |
| 4 FPS | 26 | 9/13 | 1/6 | 6/6 | 16/25 | 9 | 1,67 s | 192 MiB | 1,65 MiB |
| 10 FPS | 64 | 7/13 | 5/6 | 6/6 | 18/25 | 7 | 4,18 s | 188 MiB | 1,86 MiB |
| Todos | 192 | **13/13** | **6/6** | **6/6** | **25/25** | **0** | **12,24 s** | **187 MiB** | **2,57 MiB** |

Se observaron cero detecciones sobrantes con la expresión regular de prueba. Los modos de muestreo omitieron apariciones que no coincidieron con ningún fotograma seleccionado. Las rejillas de 4 y 10 FPS no contienen los mismos instantes, de modo que en este vídeo 4 FPS coincidió con más apariciones de un único fotograma. El modo completo llegó a 15,68 fotogramas OCR por segundo en esta muestra.

Se midió el tiempo de pared del escáner, desde la creación del motor hasta la escritura de evidencias. La RAM es el pico RSS del proceso Python, que incluye PyAV y las llamadas de Vision dentro del proceso. El navegador y otros procesos del sistema quedan fuera de esa cifra. Los PNG se contabilizaron por tamaño de archivo. La fuente comprimida de la muestra principal ocupa 298 KiB y se suma una vez por análisis. Un clip generado a demanda y los pequeños archivos de metadatos también se almacenan en la carpeta del análisis.

## Apariciones difíciles

La segunda muestra dura 1,2 s a 1280 × 720 y 60 FPS. Contiene 12 apariciones de un fotograma de unos 16,7 ms. Varía el tamaño de fuente entre 36 y 9 px e incorpora bajo contraste, compresión y, en cuatro casos, desenfoque.

Vision analizó los 72 fotogramas con la red bloqueada a nivel de proceso. Hubo **7 aciertos, 5 omisiones y 0 detecciones sobrantes**. Tardó **2,40 s**, con **157 MiB** de RSS y **0,66 MiB** en siete evidencias PNG. En esta muestra se omitió un código de 14 px y bajo contraste y los cuatro códigos que combinaban fuente de 9–12 px, bajo contraste y desenfoque.

## Comparación con PaddleOCR

En la muestra principal PaddleOCR acertó **25 de 25 apariciones** sin detecciones sobrantes, en **187,82 s** con **1.439 MiB** de pico RSS. Vision obtuvo el mismo recuento con un tiempo unas 15 veces menor en esta configuración. El entorno de comparación ocupó unos 820 MiB y la caché de modelos unos 12 MiB. El entorno Python instalado de CodeHunter ocupó unos 66 MiB, aparte de FFmpeg y Vision.

En la muestra difícil, también con la red bloqueada, PaddleOCR acertó **8 de 12** en **28,97 s** y usó **877 MiB** de RSS. Recuperó el código de 14 px que omitió Vision. Además emitió una transcripción incorrecta que pasó la expresión regular. Los cuatro casos con desenfoque quedaron sin una lectura correcta en ambos motores.

## Verificación funcional

- FFprobe confirmó los PTS y sus conversiones a milisegundos en una prueba con tasa variable y origen distinto de cero.
- La suite de integración importó un MP4 local y el mismo vídeo desde un servidor HTTPS de prueba en el Mac, con certificado validado. La petición sin confirmación de autorización fue rechazada.
- Se verificaron el PNG original, los fragmentos MP4 con rangos HTTP y audio AAC cuando hay pista de audio, la persistencia de revisiones y las exportaciones.
- En Chrome 158 se importó el vídeo 1080p desde la interfaz, se observó el progreso, se filtraron las 25 detecciones, se abrió la evidencia de 6.300 ms y se reprodujo su clip. La revisión corregida persistió tras recargar la página y apareció en JSON y CSV. El clip de esa aparición ocupó 69 KiB y una segunda lectura verificó que conservaba el código visible.
- Los dos vídeos se regeneraron y sus SHA-256 coincidieron con los incluidos. Los datos por aparición, incluidas las omisiones, están en [las mediciones JSON](mediciones/).
