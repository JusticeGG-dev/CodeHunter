# Detección local de objetos experimental

La interfaz Python `VisualEngine` recibe un fotograma y devuelve etiquetas, puntuaciones y rectángulos. El adaptador de referencia usa OpenCV DNN en CPU y un modelo ONNX local de la familia YOLOX 640 para las 80 clases COCO. Descarga los pesos por separado y proporciona la ruta. CodeHunter usa OpenCV y NumPy instalados en el entorno de Python. El control de referencia usó OpenCV 4.10.0, ya presente en el entorno de PaddleOCR. [Modelo y licencia de OpenCV Zoo](https://github.com/opencv/opencv_zoo/tree/main/models/object_detection_yolox)

```sh
python -m codehunter.visual video.mp4 ./objetos --model ./object_detection_yolox_2022nov.onnx --frames 120
```

El control recorre consecutivamente hasta 300 fotogramas de un archivo propio, utiliza un directorio de resultados nuevo y declara si queda cobertura pendiente. `objects.json` guarda PTS original, base temporal, posición en milisegundos cuando se conoce y rectángulo normalizado `[x, y, ancho, alto]` con origen arriba a la izquierda. Los PNG se extraen del fotograma completo y conservan la rotación de presentación. Un trabajo cancelado retira el directorio temporal. La prueba limita las evidencias a 512 MiB. La puntuación del motor sirve para ordenar hipótesis y aún requiere calibración como probabilidad.

## Control reproducible

El vídeo sintético cambia posición y escala de dos fotos y contiene cuatro fotogramas de fondo liso. Cada modelo tuvo tres recorridos exhaustivos de los mismos 12 fotogramas, con ocho objetos esperados de dos clases. FP32 e INT8 tuvieron en cada recorrido ocho verdaderos positivos, cero falsos positivos y cero falsos negativos en clasificación por fotograma. Los PTS y los PNG detectados coincidieron con la decodificación de referencia. Los rectángulos cambiaron con la cuantización y el control no incluye anotaciones de posición. Los resultados cubren solo este vídeo. [Imágenes de control y licencias](https://scikit-image.org/docs/stable/api/skimage.data.html)

| Modelo en CPU del M5 | Mediana de caudal | RSS pico | Peso ONNX |
| --- | ---: | ---: | ---: |
| FP32 | 2,79 FPS | 347,6 MiB | 34,2 MiB |
| INT8 | 2,15 FPS | 177,8 MiB | 8,7 MiB |

```sh
python -m tests.benchmark_visual ./object_detection_yolox_2022nov.onnx ./astronaut.png ./chelsea.png
```

El registro conserva los hashes de los pesos, caudal, tiempo CPU y rectángulos por recorrido. El caudal incluye decodificación, inferencia y PNG. El control funciona por CLI y Python, fuera de Workspace. Las referencias visuales y su combinación con texto requieren una evaluación de recuperación con más vídeos anotados. [Mediciones](mediciones/wave-5-objetos.json)

## Referencia de imagen experimental

```sh
python -m codehunter.visual video.mp4 ./coincidencias --reference referencia.png --frames 300
```

Este control opcional puntúa el parecido de fotogramas completos mediante una representación pequeña de color y bordes, con un umbral de similitud inicial de 0,90. Usa la orientación EXIF de la referencia. Los resultados conservan el PTS y el PNG original del fotograma. La caja de una referencia representa todo el fotograma y su puntuación indica similitud, mientras la caja de YOLOX ubica un objeto. En un control simple coincidieron la referencia exacta y una versión redimensionada con brillo modificado. Aún requiere evaluar cambios de encuadre, escenas parecidas y falsos positivos antes de incorporarlo a Workspace.
