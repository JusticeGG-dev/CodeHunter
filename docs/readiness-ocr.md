# Comparación de OCR y relevancia para la próxima Alpha

El corpus generado incluye 48 fotogramas de 640 × 360 a 30 FPS, siete apariciones de códigos de tres caracteres y tres negativos del mismo formato. Los positivos incluyen apariciones de un solo fotograma, desplazamiento y desenfoque. Las medidas se obtuvieron en Apple M5, macOS 27.0 y Python 3.12.13. Son observaciones de una muestra corta y se incluyen para comparar configuraciones.

| Motor y configuración | Procesamiento completo (FPS) | OCR (FPS equivalentes por tiempo de llamada) | Positivos por fotograma | Falsos positivos | Falsos negativos | Memoria pico (MiB) |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Vision preciso, un trabajador | 22,0 | 25,7 | 14/14 | 7 | 0 | 134 |
| Vision rápido, un trabajador | 90,6 | 140,6 | 12/14 | 7 | 2 | 120 |
| Vision preciso, reutilización exacta consecutiva | 25,4 | 27,2 | 14/14 | 7 | 0 | 131 |
| Vision preciso, dos trabajadores | 24,4 | 13,7 | 14/14 | 7 | 0 | 140 |
| PaddleOCR CPU, un trabajador | 4,4 | 5,3 | 14/14 | 7 | 0 | 811 |

Todos analizaron los 48 originales con sus PTS. La reutilización evitó 2 llamadas a OCR y conservó las mismas detecciones y PNG byte a byte que Vision preciso. Dos trabajadores conservaron la misma evidencia. Con trabajadores concurrentes, el tiempo de llamada incluye contención y puede solaparse con el de otra llamada. Vision rápido perdió 2 observaciones del código más desenfocado. Las siete coincidencias negativas eran códigos deliberadamente legibles en rótulos de lote. El patrón solo distingue sintaxis; la prueba por separado mide el efecto del contexto en la relevancia.

La decodificación se cronometra en un recorrido separado. También se mide decodificación más conversión a RGB. La entrada es un archivo local, por lo que la adquisición remota y la velocidad sostenida de un directo requieren otras mediciones. El script conserva PTS, resultados, hash de vídeo, hashes de evidencia, latencia al primer hallazgo, tiempo de CPU y RAM pico. Las cifras de decodificación de una muestra tan corta son sensibles a la caché y a la carga del equipo. No se recomienda cambiar los valores predeterminados con estos datos.

```sh
python -m tests.benchmark_release_ocr /ruta/vacia/ocr-alpha --engine vision
python -m tests.benchmark_release_ocr /ruta/vacia/ocr-alpha --engine vision --level fast
python -m tests.benchmark_release_ocr /ruta/vacia/ocr-alpha --engine vision --reuse
python -m tests.benchmark_release_ocr /ruta/vacia/ocr-alpha --engine vision --workers 2
python -m tests.benchmark_release_ocr /ruta/vacia/ocr-alpha --engine paddle
python -m tests.search_hard_negatives
```

Usa FFmpeg en PATH, Pillow y el motor elegido. PaddleOCR requiere los modelos oficiales indicados en la documentación de instalación. El script conserva el vídeo generado entre configuraciones y crea una carpeta de evidencia diferente para cada una. Compara el hash de entrada al contrastar resultados.

La prueba de relevancia usa 25 observaciones OCR anotadas, 12 relevantes para cuatro consultas. Con el contexto negativo activo, el cambio mejora la consulta de códigos breves de 1/3 a 3/3 entre sus tres primeros resultados. Las otras tres consultas conservan 3/3. Las 25 apariciones seguían disponibles. Un ejemplo exacto sigue recibiendo la prioridad máxima en contexto normal. Si aparece en un contexto que el perfil marca como negativo, baja su prioridad y conserva su evidencia.
