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
