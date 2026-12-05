# Rendimiento dinámico y verificación regional

Vision preciso exhaustivo sigue siendo la referencia en producción. Las políticas regionales, los formatos de transferencia y la profundidad de preparación se prueban mediante entradas explícitas del laboratorio. El procesamiento exhaustivo compara pares código/fotograma, conserva los PTS del original y comprueba el contenido de cada PNG retenido. Las cifras del detector, de OCR y del recorrido completo se registran por separado.

## Material dinámico de 30 minutos

El generador combina 60 s del metraje de la ISS y 60 s de IceBridge y repite la combinación con un recorte que varía en el tiempo. Añade tarjetas anotadas de varios tamaños, textos borrosos, negativos y apariciones de un solo fotograma. La salida contiene 54.000 originales a 720p30 y CRF 29. Las pruebas largas ejecutan OCR en cada original y desactivan la caché. Los resultados describen esta carga dinámica y su mezcla de escenas. [NASA SVS ISS](https://science.nasa.gov/svs/ultra-high-definition-video-from-the-international-space-station/) · [NASA SVS IceBridge](https://science.nasa.gov/svs/operation-icebridge-western-greenland-sea-ice/)

El generador actual compone cada tarjeta por índice de fotograma y dimensiona la tarjeta a partir de la caja real de la línea. Registra `annotation_rendering: original_frame_index_v2` y la geometría efectiva en el manifiesto. El corpus histórico con SHA-256 `033f987a4e803ceae40591e662bf89c9f0908d461994e11b35e752fc590a4782` se conserva para repetir la comparación de transferencias y requiere su propia lectura de los errores de etiquetado. [Auditoría de precisión](performance-v05-precision.md)

```sh
python -m tests.benchmark_v05_dynamic ./dynamic30 --background ./iss.mp4 ./icebridge.webm
python -m tests.benchmark_v05_dynamic ./dynamic30 --output ./dynamic30/reference --workers 2
python -m tests.benchmark_v05_dynamic ./dynamic30 --output ./dynamic30/verify --workers 2 --pending-frames 4
```

En Workspace, los informes pueden declarar por separado `ocr_frames` y `reused_frames`. Los dos recuentos completan el total analizado. Laboratorio deriva los FPS de OCR real sobre el tiempo de proceso total y conserva los FPS completos.

Conserva el MP4 y su manifiesto. El informe separa tiempo completo, tiempo acumulado de las llamadas al motor, conversiones, evidencia, primera detección, pico del proceso y ventanas de 1.800 originales. Con dos trabajadores, las duraciones de las llamadas pueden solaparse. La reserva de preparación cuenta fotogramas RGB y su resultado pendiente, con un máximo de dos por trabajador. Se mantienen el orden de evidencia y las comprobaciones de cancelación. La opción sólo se utiliza donde se solicita explícitamente.

## Control regional e IceBridge

En el caso `F5J`, lee el mismo fotograma como imagen completa, como vista derecha solapada y como tarjeta anotada de control. Registra las cajas y la transcripción sin alterar los píxeles de la evidencia. La tarjeta anotada sirve para el diagnóstico. Los modos de evaluación usan localización calculada sobre la imagen.

```sh
python -m tests.benchmark_v05_regions ./holdout-a --source ./iss.mp4 --variant estuary
python -m tests.benchmark_v05_regions ./holdout-a --output ./r1-precise --mode precise
python -m tests.benchmark_v05_regions ./holdout-a --output ./r1-detail --mode detail
python -m tests.benchmark_v05_regions ./holdout-a --output ./r1-tile --mode tiled
python -m tests.benchmark_v05_regions ./holdout-a --output ./r1-trace --mode tracked
python -m tests.benchmark_v05_regions ./holdout-a --output ./r1-cache --mode cached
python -m tests.benchmark_v05_regions ./holdout-a --output ./r1-packed --mode rgbx
python -m tests.benchmark_v05_regions ./holdout-b --source ./icebridge.webm --variant coast
```

Las escenas de evaluación surgen de posiciones y recortes distintos del control que expuso el fallo. Las tarjetas simultáneas permiten detectar casos en los que encontrar un código no implica encontrar los demás. Repite sobre los mismos bytes y compara con Vision preciso y con la configuración que más positivos encuentre en cada corpus. Verifica los pares perdidos frente a ambas referencias aunque la tasa de aciertos total sea igual o superior.

El modo regional sólo lee píxeles del fotograma actual. El seguimiento conserva coordenadas durante una transición. La caché se indexa por las dimensiones y los bytes RGB exactos del recorte actual y puede evitar el reescalado y la segunda lectura. Una variación de un píxel dentro de la región obliga a recomputar. Los cambios fuera de la región conservan su propio PNG del original. Se informa el número de llamadas reales y aciertos de caché por separado.

## Proveedores y detectores ligeros

El laboratorio admite pesos locales ONNX de PP-OCRv6 para comparar localización sobre los mismos originales. El control de `tiny` usa la normalización y los umbrales de la configuración publicada por PaddlePaddle. Recoge números de cajas, localización de tarjetas anotadas, preparación, llamada de inferencia, posproceso y transferencia del vídeo al proceso separado. La traza identifica los proveedores que ejecutaron operaciones. Las cifras de localización no incluyen reconocimiento ni creación de evidencias. [PaddleOCR](https://www.paddleocr.ai/latest/en/version3.x/module_usage/text_detection.html) · [Pesos oficiales tiny en ONNX](https://huggingface.co/PaddlePaddle/PP-OCRv6_tiny_det_onnx) · [Proveedores de ONNX Runtime](https://onnxruntime.ai/docs/execution-providers/)

Instala ONNX Runtime y RapidOCR en un entorno de laboratorio con su proveedor compatible. El control Tiny de este protocolo utiliza `PaddlePaddle/PP-OCRv6_tiny_det_onnx`, revisión `2ba1506c0380b8f0b03dd142459aac66d4421f6c`, SHA-256 `193bab7a04fca699a6c82e6abb5b81bdb28177f0abd4062552b04908dafb19f8`. Conserva la revisión y los hashes del archivo concreto que se mida. Para comparar NVIDIA, AMD e Intel, exporta un tensor desde la referencia CPU con los mismos pesos y evalúa cada proveedor con ese tensor en el equipo correspondiente.

```sh
python -m tests.benchmark_v05_detectors ./holdout-a ./detector.onnx --vendor cpu --side 736 --capture-input ./fixture.npz
python -m tests.benchmark_v05_provider nvidia --model ./detector.onnx --inputs ./fixture.npz
python -m tests.benchmark_v05_provider amd --model ./detector.onnx --inputs ./fixture.npz
python -m tests.benchmark_v05_provider intel --model ./detector.onnx --inputs ./fixture.npz
python -m tests.benchmark_v05_detectors ./holdout-a ./detector.onnx --vendor apple --side 736 --reuse-buffer
```

NVIDIA usa CUDA, AMD usa MIGraphX e Intel usa OpenVINO. Registra sistema operativo, GPU, controlador, versión de ONNX Runtime, opciones del proveedor y sus eventos efectivos. La selección de OpenVINO por sí sola no identifica el dispositivo físico. Comprueba el dispositivo del proveedor antes de atribuir un resultado a GPU. Un proveedor ausente se registra como no disponible. Repite la localización sobre todos los fotogramas antes de medir una integración OCR.

Un detector propio puede evaluarse como localizador si un conjunto anotado de distintas fuentes demuestra pérdidas sistemáticas en texto pequeño con los detectores existentes. La comparación debe exigir cajas que recuperen múltiples tarjetas simultáneas, medir el coste de los falsos positivos antes de entrenar y usar clips diferentes para entrenamiento y validación. Los localizadores son intercambiables con el OCR existente.

Para medir contención, `tests.benchmark_v05_overlap` ejecuta la misma pasada Vision y el mismo localizador ONNX en serie y en paralelo. Informa el tiempo de ambos trabajos, la estabilidad de las lecturas, la traza de ONNX y la paridad de PTS y PNG. El dispositivo físico de Vision queda a elección del sistema. El tiempo agregado de estos dos trabajos corresponde a cargas diferentes y se conserva separado de la velocidad de un análisis completo.

```sh
python -m tests.benchmark_v05_overlap ./holdout-a ./overlap ./detector.onnx \
    --vision-python ./vision/bin/python --onnx-python ./onnx/bin/python --vendor apple
```
