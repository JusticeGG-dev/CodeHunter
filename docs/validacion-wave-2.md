# Rendimiento exhaustivo en 1080p

Estos ensayos usaron Apple Vision en un M5 con macOS y analizaron todos los fotogramas. El caudal incorpora lectura, OCR y creación de evidencias. La coincidencia de detecciones, PTS y PNG se evalúa por separado. Los 60–120 FPS sostenidos son un objetivo de investigación permanente.

| Vídeo sintético | Fotogramas analizados | Apariciones reconocidas | Caudal |
| --- | ---: | ---: | ---: |
| 30 minutos, 1080p30 | 54.000 de 54.000 | 60 de 60 | 40,63 FPS |
| 30 minutos, 1080p60 | 108.000 de 108.000 | 58 de 60 | 51,77 FPS |
| Seis segundos, 1080p60 con 12 rótulos simultáneos | 360 de 360 | 72 de 72 | 19,08 FPS con dos trabajadores |

El caso denso conserva las mismas detecciones, PTS y ocho PNG con dos, tres y cuatro trabajadores. Un fragmento adicional y otra detección quedaron sin emparejar. Los caudales fueron 19,08, 18,74 y 19,00 FPS, con un ensayo por variante. La sonda de 24 fotogramas registró el 96,9 % del tiempo en el adaptador Vision entre tres etapas medidas. Una cantidad de trabajadores mayor no mejoró ese caso y elevó el pico de RAM. Véase [mediciones del texto denso](mediciones/wave-2-texto-denso-1080p.json).

El informe identifica el commit de la campaña con el campo `head`. La reproducción usa FFmpeg, Pillow, Vision y la versión de Python del proyecto. Ejecuta las pruebas desde la raíz, en macOS, con rutas de salida nuevas.

```sh
python -m tests.dense_motion_probe fixture ./dense-fixture
python -m tests.dense_motion_probe profile ./dense-fixture/dense-1080p60.mp4
python -m tests.benchmark all ./dense-run --video ./dense-fixture/dense-1080p60.mp4 --truth ./dense-fixture/truth.json --workers 2
```

Variar los trabajadores, el motor o el dispositivo requiere repetir la medición y comparar cobertura, PTS, PNG, latencia y memoria. La caché exacta reutiliza lecturas cuando coinciden todos los píxeles. La concurrencia aumenta el caudal de varios trabajos. Las mediciones por etapa sirven para distinguir estos efectos del tiempo de inferencia. Las elecciones predeterminadas se mantienen.

## Concurrencia en la aplicación

Se enviaron dos copias del mismo vídeo de prueba de 192 fotogramas por la API local. La mediana del tiempo total del par pasó de 20,97 a 17,35 s con la cola experimental de dos trabajos. Los tres pares por ajuste conservaron las mismas 25 detecciones por trabajo, PTS y PNG. La mediana del pico de RSS muestreado del servidor pasó de 192,4 a 251,3 MiB. El JSON conserva el consumo de CPU del proceso completo, el primer resultado y la espera dentro de la cola por trabajo. [Mediciones de la cola](mediciones/wave-2-cola-aplicacion.json)

```sh
python -m tests.benchmark_application_queue ./queue-run tests/media/flashes-1080p.mp4 tests/media/flashes-1080p.mp4
```

Ejecuta este control en macOS con Vision y FFmpeg y una carpeta de salida nueva. Usa vídeos suficientemente largos para que ambos trabajos coincidan durante el análisis. El ensayo comprueba ese solapamiento y compara el hash de resultados y evidencias entre corridas.

## Cobertura de los motores con texto denso

En seis fotogramas centrales de la muestra densa de 1080p60, PaddleOCR reconoció los 72 rótulos esperados tanto con lotes de una imagen como de dos. Las dos ejecuciones usaron los mismos PTS y hashes RGB, y devolvieron los mismos textos y puntuaciones. El caudal de inferencia fue de 0,452 y 0,453 FPS. La latencia hasta el primer lote pasó de 2,35 a 4,45 s y el pico de RAM de 1.424,7 a 1.546,8 MiB. La prueba usa los modelos móviles, dos hilos CPU y una ejecución por tamaño de lote. El resultado conserva la configuración estable. [Datos por fotograma](mediciones/wave-2-paddle-lotes-densos.json)

```sh
python -m tests.benchmark_dense_sample_batches ./dense-fixture --batch 1
python -m tests.benchmark_dense_sample_batches ./dense-fixture --batch 2
```

En los mismos 18 fotogramas, Vision en modo rápido reconoció 32 de 72 apariciones y PaddleOCR reconoció 72. La reconstrucción del análisis exhaustivo anterior con Vision preciso también reconoció las 72. Vision rápido produjo 48 lecturas adicionales en esta muestra. El reconocimiento aislado alcanzó 31,13 FPS en modo rápido y 0,21 FPS con los modelos móviles de PaddleOCR en CPU bajo carga de escritorio. Los tiempos se midieron en serie y excluyen decodificación, conversión RGB y escritura de evidencias. La configuración predeterminada sigue usando el modo preciso. [Mediciones y PTS de la muestra](mediciones/wave-2-motores-texto-denso.json)

```sh
python -m tests.benchmark_dense_engines vision-fast ./dense-fixture/dense-1080p60.mp4 ./dense-fixture/truth.json
python -m tests.benchmark_dense_engines paddle ./dense-fixture/dense-1080p60.mp4 ./dense-fixture/truth.json
```

## RapidOCR con ONNX Runtime en la muestra densa

En un entorno virtual aislado, instala `rapidocr==3.10.0` y `onnxruntime==1.32.0` junto con las dependencias de CodeHunter. Usa los mismos archivos `dense-1080p60.mp4` y `truth.json` del control de lotes. [Instalación oficial de RapidOCR](https://rapidai.github.io/RapidOCRDocs/main/en/install_usage/rapidocr/install/)

```sh
python -m tests.benchmark_rapidocr_dense ./muestra-densa --threads 4
```

En el M5 se leyó cada uno de los seis fotogramas centrales con uno, dos y cuatro hilos de inferencia. Las tres ejecuciones coincidieron con el control PaddleOCR en PTS y hash RGB de entrada y reconocieron los 72 códigos esperados, sin códigos adicionales que cumplieran el patrón. RapidOCR midió 0,92, 1,74 y 2,22 FPS de inferencia. Con cuatro hilos el RSS pico fue de aproximadamente 1.019 MiB. El control previo de PaddleOCR con un fotograma por lote midió 0,45 FPS y 1.425 MiB.

La comparación usa modelos distintos, PP-OCRv6 en RapidOCR y PP-OCRv5 en PaddleOCR. Cada configuración tuvo una ejecución y mide inferencia en los fotogramas seleccionados. Los resultados no establecen paridad en un escaneo exhaustivo largo, en otras fuentes ni en los PNG del motor. PyAV y OpenCV emitieron en macOS un aviso de clases Objective-C duplicadas en sus bibliotecas FFmpeg. Las tres ejecuciones terminaron. Antes de integrar un adaptador, conviene aislar la inferencia o verificar una combinación de bibliotecas que elimine el aviso. El candidato queda como experimento. Los 60–120 FPS siguen como objetivo de investigación. [Mediciones por fotograma](mediciones/wave-2-rapidocr-denso.json)

### Recorrido exhaustivo con procesos aislados

```sh
python -m tests.benchmark_rapidocr_exhaustivo ./dense-fixture
```

PyAV decodificó los 360 fotogramas originales del clip de seis segundos y pasó cada imagen RGB y su PTS a un proceso dedicado a RapidOCR. La tubería no guardó fotogramas en disco. En el M5, con cuatro hilos, el recorrido recuperó las 72 apariciones y los 4.320 pares de fotograma y código anotados, con cero omisiones y cero coincidencias adicionales del patrón. Los seis fotogramas de control conservaron PTS y hash RGB. Los procesos separados completaron el ensayo sin el aviso de clases Objective-C duplicadas.

Se midieron 1,71 FPS de inferencia y 1,67 FPS desde decodificación hasta fin de resultados, en 215,36 s. El RSS pico fue de aproximadamente 934 MiB para el proceso OCR y 87 MiB para el decodificador, medidos por separado. El resultado amplía la cobertura del mismo clip denso y deja pendiente un corpus mayor. El motor y la configuración estables se conservan. [Mediciones por fotograma](mediciones/wave-2-rapidocr-exhaustivo.json)
