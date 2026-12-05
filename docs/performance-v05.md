# Rendimiento de CodeHunter v0.5

El análisis exhaustivo es la referencia. Las comparaciones conservan cada fotograma procesado, sus PTS originales y las imágenes de evidencia. Cualquier futuro perfil automático debe igualar ese contrato sobre corpus idénticos y repetir las mediciones en el hardware al que se destina.

| Fase | Entrega y dependencia |
| --- | --- |
| Inteligencia de hardware | Inventario y prueba local de cada motor. Presupuesto de admisión por aplicación o por dispositivo. Véase [diagnóstico de hardware](hardware.md). |
| Procesamiento adaptativo | Medir decodificación, conversión RGB, OCR y extremo a extremo. Comparar caché exacta, concurrencia, lotes y regiones con la referencia exhaustiva antes de activar cualquier selección automática. |
| Precisión | Ampliar el corpus anotado con escenas difíciles y negativos del mismo formato, medir pérdidas y alarmas falsas sobre los originales y evaluar acuerdos entre motores. |
| Laboratorio | Consultar informes locales del mismo corpus. Las métricas se identifican como individuales o agregadas e indican el entorno donde se midieron. |

## Reproducción del control de texto difícil

El corpus generado localmente contiene 96 originales a 1080p60 y CRF 30, texto pequeño y borroso en movimiento, positivos de un solo fotograma y negativos del mismo formato. Uno de los códigos positivos vuelve a aparecer en un lote negativo. Conserva el MP4 y `truth.json`: el manifiesto registra el SHA-256, la versión del codificador y cada etiqueta. Usa los mismos bytes de entrada para cada motor y una carpeta de salida nueva para cada repetición.

```sh
python -m tests.benchmark_v05 ./corpus-v05 --generate
python -m tests.benchmark_v05 ./corpus-v05
python -m tests.benchmark_v05 ./corpus-v05 --name vision-accurate-w2 --workers 2
python -m tests.benchmark_v05 ./corpus-v05 --name vision-fast --level fast
python -m tests.benchmark_v05 ./corpus-v05 --name vision-exact-cache --cache-mib 64
python -m tests.benchmark_v05 ./corpus-v05 --name vision-detail --detail
python -m tests.benchmark_v05 ./corpus-v05 --name paddle-cpu --engine paddle
python -m tests.benchmark_v05 ./corpus-v05 --compare-engines
python -m tests.benchmark_v05 ./corpus-v05 --queue
```

Vision requiere macOS. PaddleOCR necesita sus dependencias y pesos locales. La medición de cola necesita Vision, OpenSSL y `ps`. Cada ejecución individual incluye análisis exhaustivo, escritura de evidencia y validación posterior de los PTS y de los píxeles de los PNG retenidos. El tiempo de OCR por llamada usa la suma de las duraciones de las llamadas y puede solaparse con el de otros trabajadores. El tiempo extremo a extremo individual incluye la inicialización, la decodificación, OCR y el registro de evidencias. La cola mide desde la entrega de los dos trabajos por HTTP hasta que ambos se han completado. Los informes indican el pico de RAM del proceso en la ejecución individual y el máximo muestreado en la cola. El corpus local no mide adquisición remota ni ocupación de GPU.

La unidad de precisión y recall es el par **código + número de fotograma**. La comparación entre motores calcula unión e intersección fuera de línea. La clasificación de Intelligent Search compara el orden de los positivos y negativos observados con y sin frases de contexto negativo, tomando la mejor lectura registrada por aparición. Las lecturas, la lista de PTS y las evidencias del modo exhaustivo siguen su recorrido habitual. En Workspace, el orden por relevancia abre la aparición disponible con mejor contexto cuando se selecciona un código. La vista cronológica y los marcadores permiten revisar las demás apariciones, incluso las que contienen contexto negativo.

## Laboratorio en Workspace

```sh
python -m codehunter.web --data ./trabajos \
  --benchmark-report ./corpus-v05/vision-accurate/workspace.json \
  --benchmark-report ./corpus-v05/queue/workspace.json
```

Selecciona **Laboratorio**. Se pueden cargar hasta 16 informes locales explícitos. Workspace muestra sólo los resúmenes validados y marca las métricas ausentes como «Sin medir». `detail.json` conserva la configuración y las observaciones para revisión independiente. Adjunta el hash, las versiones de motor y los parámetros del equipo cuando compartas resultados.

## Criterios para el siguiente incremento

- Repetir las mediciones con y sin cambios sobre las mismas fuentes anotadas. Informar por separado 30 y 60 FPS de origen, escenas densas y escenarios con repeticiones exactas.
- Para un cambio de acelerador, comprobar las capacidades de la compilación, ejecución real por proveedor, posibles retornos a CPU y paridad de PTS, RGB y evidencias.
- Cualquier recorte o región prioritaria debe comprobarse con detecciones de un solo fotograma fuera de la región y con cambios de escena. Medir juntos el coste de comprobación y el ahorro real.
- Los objetivos de 60, 120 y 300–1.000 FPS son experimentales. El control de 1,6 s estudia precisión y comportamiento inicial. Para declarar velocidad sostenida se necesitan repeticiones de al menos 30 minutos, precisión y cobertura equivalentes y mediciones de recursos por motor.

## Control adaptativo experimental

Los ensayos usan un trabajador. Siempre se ejecuta una lectura rápida por original. Un segundo motor puede verificar la imagen completa o una región. La variante visual decide a partir de cambios de bordes con independencia de que la lectura rápida encuentre un candidato. Mantiene una ventana de dos fotogramas para volver a leer la última región que cambió y audita la imagen completa cada 30 originales. El seguimiento dirige llamadas al OCR y sólo se producen detecciones a partir de lo que se lee en ese fotograma. La región es la celda con mayor cambio, ampliada para incluir su contorno. Estos controles permiten medir el coste y la pérdida potencial en bordes, fondos con textura y apariciones de un solo fotograma.

`confidence` sólo revalida candidatos de baja confianza. `visual` añade verificación de imagen completa por cambio de bordes. `regions` usa una región para los cambios y conserva las auditorías completas. `full` ejecuta rápido y preciso sobre cada original. Las políticas conservan todas las observaciones iniciales y añaden las nuevas. La búsqueda estable sigue siendo la referencia.

### Corpus independiente y repeticiones

Usa el control anterior de texto difícil como corpus de calibración. El control independiente añade anotaciones propias a un fragmento del vídeo 1080p de la ISS de NASA SVS #30623, a partir de 62 s. Descarga el archivo original de la página de NASA y verifica el SHA-256 `ff702bb4c184b93cf69ed8ec5ec4ff0d6b4bcb717be0c72675775d78e84d5965`. El clip de evaluación es de 4,8 s a 30 FPS, contiene texto breve, movimiento, desenfoque y negativos etiquetados. El metraje de fondo es obra de NASA. Las tarjetas y sus etiquetas pertenecen al control. [Vídeo original](https://science.nasa.gov/svs/ultra-high-definition-video-from-the-international-space-station/) · [Condiciones de uso de NASA SVS](https://science.nasa.gov/svs/svs-help/)

```sh
python -m tests.benchmark_v05_adaptive ./holdout --nasa-background ./iss_red_camera_2015_1080p.mp4
python -m tests.benchmark_v05_adaptive ./holdout --mode precise --output ./r1-precise
python -m tests.benchmark_v05_adaptive ./holdout --mode visual --output ./r1-visual
python -m tests.benchmark_v05_adaptive ./holdout --mode regions --output ./r1-regions
python -m tests.benchmark_v05_adaptive ./holdout --mode paddle --output ./r1-paddle --paddle-model-root ./official_models
python -m tests.benchmark_v05_rapid ./holdout ./r1-rapid-cpu cpu
python -m tests.benchmark_v05_rapid ./holdout ./r1-rapid-coreml coreml
```

Repite los modos sobre los mismos bytes del clip en carpetas separadas. RapidOCR requiere un entorno opcional aislado con los pesos locales PP-OCRv6 de detección y reconocimiento. Sus medidas incluyen la transferencia al proceso y la obtención de evidencia. La traza del proveedor se obtiene fuera del tramo cronometrado. El control de relevancia compara los primeros diez pares código/fotograma, ordenados por confianza o por contexto. Conserva todas las observaciones y cuantifica el efecto sobre los resultados que se revisan primero.

### Duración y aceleradores

```sh
python -m tests.benchmark_v05_long ./control-largo --generate
python -m tests.benchmark_v05_long ./control-largo --repeat 1
python -m tests.benchmark_v05_long ./control-largo --repeat 2
python -m tests.benchmark_v05_provider nvidia
python -m tests.benchmark_v05_provider apple --model ./detector.onnx --inputs ./inputs.npz
```

El control largo usa 30 minutos de material que repite un ciclo exacto de dos segundos y compara con una pasada OCR del ciclo sin caché. Comprueba los PTS y PNG de todas las apariciones de un solo fotograma. Registra por separado originales analizados y llamadas reales de OCR. Este control mide la reutilización exacta en una fuente altamente repetitiva. La aceptación de velocidad sostenida en escenas dinámicas requiere controles largos e independientes en esas escenas.

El programa de proveedores usa tensores idénticos y pesos explícitos con CPU como control. Reconoce Core ML, CUDA, AMD MIGraphX, Intel OpenVINO y DirectML. La disponibilidad que anuncia la instalación se informa por separado de las operaciones observadas en una traza y de la posible ejecución en CPU. El modelo aislado deja fuera adquisición, decodificación, OCR completo y evidencias. [Proveedores de ONNX Runtime](https://onnxruntime.ai/docs/execution-providers/)

El [protocolo de cargas dinámicas y verificación regional](performance-v05-dynamic.md) amplía estos controles con una fuente de 30 minutos, detectores locales y reservas de preparación explícitas.
