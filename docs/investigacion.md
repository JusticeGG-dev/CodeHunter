# Investigación técnica de v0.1

## Find-That-Text

Se revisaron el decodificador, el motor OCR y la documentación del commit `dde8a147e8b74604afff6278a94388ca1b6d2a0e`. El proyecto usa PyAV para recorrer fotogramas con sus timestamps, ofrece un modo por fotograma y usa PaddleOCR. Su flujo también contempla subtítulos, muestreo adaptativo, agrupación de texto y reutilización de OCR sobre imágenes parecidas. Esta última se desactiva en su modo de todos los fotogramas. CodeHunter adopta la misma combinación de decodificación en memoria y muestreo por tiempo, con un procesamiento nuevo orientado a códigos literales. [Decodificador](https://github.com/MichaelBrandonFalk/Find-That-Text/blob/dde8a147e8b74604afff6278a94388ca1b6d2a0e/src/find_that_text/video/decoder.py) · [README](https://github.com/MichaelBrandonFalk/Find-That-Text/blob/dde8a147e8b74604afff6278a94388ca1b6d2a0e/README.md)

## video-text-extractor

Se revisaron el extractor y el módulo Apple Vision del commit `f23c362970b513b681462ff1b9aceda903c5e55a`. El repositorio usa FFmpeg con el filtro `fps` para escribir PNG intermedios y reconoce regiones con Vision mediante PyObjC. Eso confirma que Vision se puede invocar desde Python en el equipo objetivo. El filtro `fps` forma una rejilla de salida, mientras que aquí se recorren los PTS de FFmpeg y se seleccionan fotogramas sin crear imágenes intermedias. CodeHunter usa una sola pasada de reconocimiento de Vision por fotograma, con un recorte adicional solo ante el caso de mezcla de alfabetos que se describe en el README. [Extracción FFmpeg](https://github.com/maxbourke/video-text-extractor/blob/f23c362970b513b681462ff1b9aceda903c5e55a/modules/frame_extractor.py) · [OCR de Apple](https://github.com/maxbourke/video-text-extractor/blob/f23c362970b513b681462ff1b9aceda903c5e55a/modules/apple_vision_ocr.py) · [Filtros FFmpeg](https://ffmpeg.org/ffmpeg-filters.html#fps)

## PaddleOCR en este Mac

Se instaló y ejecutó en un entorno aislado de comparación. La prueba usa PaddleOCR 3.3.2 y PaddlePaddle 3.2.2 sobre CPU, con modelos `PP-OCRv5_mobile_det` y `en_PP-OCRv5_mobile_rec`, dos hilos y módulos de orientación o corrección de documentos desactivados. Los modelos se descargaron desde el alojamiento oficial como preparación. La inferencia de la comparación usó la caché de modelos local. Apple Vision es el motor de la aplicación por su rendimiento medido y porque ya está disponible en macOS. PaddleOCR queda como experimento reproducible en las pruebas y no es dependencia de la aplicación. [Guía del motor PaddleOCR](https://www.paddleocr.ai/latest/en/version3.x/pipeline_usage/OCR.html) · [Resultados](validacion.md)

Ejecuta los siguientes comandos desde CodeHunter para reproducir el experimento en un entorno separado.

```sh
python3.12 -m venv /tmp/codehunter-paddle
/tmp/codehunter-paddle/bin/python -m pip install -r requirements.txt \
  paddleocr==3.3.2 paddlepaddle==3.2.2 paddlex==3.3.13
PADDLE_PDX_CACHE_HOME=/tmp/codehunter-modelos PADDLE_PDX_MODEL_SOURCE=BOS \
  PADDLE_PDX_DISABLE_MODEL_SOURCE_CHECK=True \
  /tmp/codehunter-paddle/bin/python -m tests.benchmark all /tmp/codehunter-comparacion --paddle
```
