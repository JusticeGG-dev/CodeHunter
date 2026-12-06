# Rendimiento de Vision y auditoría de precisión

Estos controles son de laboratorio. Vision preciso exhaustivo sigue siendo la referencia en Workspace. Las pruebas conservan la huella de PTS, los PNG obtenidos del original y las observaciones literales de cada motor.

## RGB24 en un análisis largo

Usa el mismo MP4 y manifiesto de 30 minutos definidos en [Rendimiento dinámico](performance-v05-dynamic.md). Ejecuta cada modo en un proceso nuevo de la misma instalación y evita ejecutar otras cargas al mismo tiempo. Conserva los logs junto con el SHA exacto y los informes.

```sh
python -m tests.benchmark_v05_dynamic ./dynamic30 --output ./rgb24 --packing rgb24 --workers 2 --pending-frames 2
python -m tests.benchmark_v05_dynamic ./dynamic30 --output ./rgba --packing rgba --workers 2 --pending-frames 2
```

Antes de comparar tiempo y pico residente, exige igualdad de `observed`, `detections`, `pts_sha256` y `png_sha256`. Las dos ejecuciones deben registrar 54.000 originales con OCR, cero reutilizados y 30 ventanas. No atribuyas a la memoria transferida el pico de todo el proceso.

## Separar Vision de su puente

En macOS con las herramientas de compilación de Apple y las dependencias nativas de CodeHunter, prepara un ejecutable local y una biblioteca Swift. Usa un fragmento dinámico idéntico con aciertos y falsos positivos para comprobar también el camino de evidencia.

```sh
python -m tests.benchmark_v05_vision_bridge --native ./native-build --build
python -m tests.benchmark_v05_vision_bridge --native ./native-build --corpus ./short --output ./profile --mode rgba --workers 2
```

Repite con `rgb24`, `library` y `pipe`. Devuelve como máximo una respuesta por original y por trabajador, sin acumular solicitudes en el proceso separado. Toma tiempo de transferencia, construcción de imagen, llamada de Vision y recogida de observaciones. El tiempo acumulado de los trabajadores puede exceder el de pared. Las cifras del hijo y del padre se informan por separado porque sus picos pueden ocurrir en momentos distintos. El puente usa buffers copiados y JSON; no se supone transferencia sin copia. [Entradas de Vision en Apple](https://developer.apple.com/documentation/vision/vnimagerequesthandler)

## Diagnóstico de errores individuales

```sh
python -m tests.benchmark_v05_precision_errors ./dynamic30 ./rgba/report.json ./audit \
  --paddle-model-root ./official_models
```

El diagnóstico conserva un PNG original por fotograma erróneo y un registro separado por par código/fotograma. Los PTS y el hash permiten asociar cada registro con el original. Cada motor alternativo lee la imagen completa sin consultar las anotaciones. Sólo el experimento de diagnóstico recorta la zona conocida; cualquier recuperación de ese recorte se informa fuera del conjunto de variantes aplicables en producción. Una caja de Vision que cruza la tarjeta mide localización aproximada y no demuestra que la misma región se usara internamente en la transcripción.

## Validación independiente y revisión por contexto

Usa dos conjuntos de escenas distintos de los que motivaron el ajuste y un tercer conjunto con metraje diferente. El protocolo incluye NASA SVS #10451, copia Apple TV de la comparación de la placa de Apollo 11, SHA-256 `5cff508fe26252765844f88385edaf8bd52a83d21887586b04c838e4537d7fe6`. Congela la anotación antes de medir sus resultados. Se comparan tarjetas sintéticas rotuladas sobre el vídeo y se conserva la atribución original. [Metraje de NASA](https://svs.gsfc.nasa.gov/10451) · [Condiciones de SVS](https://science.nasa.gov/svs/svs-help/)

```sh
python -m tests.benchmark_v05_precision_matrix ./apollo --generate-from ./apollo-source.m4v
python -m tests.benchmark_v05_precision_matrix ./apollo --mode precise --output ./apollo-precise
python -m tests.benchmark_v05_precision_matrix ./apollo --mode contrast --output ./apollo-contrast
```

Repite los modos preciso, rápido, contraste, detalle y PaddleOCR por separado sobre cada conjunto. Evalúa aciertos, falsos positivos y pérdidas por código/fotograma. Una unión de resultados puede subir el recall y añadir falsos positivos. Mide la precisión media y los aciertos entre las diez primeras sugerencias con y sin contexto negativo y conserva cada par, incluidas las lecturas agrupadas al final de la revisión. Para la prioridad por acuerdo, todas las vistas de Vision cuentan como una sola familia. Un código de inventario que se transcribe bien es una lectura de OCR válida que puede tener baja relevancia para la intención de buscar un cupón.
