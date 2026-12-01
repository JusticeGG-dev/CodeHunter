# Validación de Wave 1 · Intelligent Search

Wave 1 mejoró los primeros resultados en ambos vídeos de validación. En el vídeo de tres minutos, el primer bloque de 20 pasó de **1 a 12 códigos únicos correctos** con el mismo recall total. La lista completa incorporó más candidatos y conservó más evidencia.

## Método reproducible

Los vídeos son originales y sintéticos. `tests/search_fixtures.py` genera los MP4 y una anotación por aparición con texto, fotograma inicial, duración, posición, tamaño, contraste y desenfoque. Los vídeos contienen texto irrelevante abundante, identificadores con el mismo formato que los objetivos, fondos complejos, compresión H.264, destellos de un fotograma y reapariciones del mismo código.

| Conjunto | Duración | Fotogramas | Códigos únicos | Apariciones | CRF |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ajuste | 8 s | 64 a 8 FPS | 5 | 6 | 25 |
| Validación corta | 6 s | 72 a 12 FPS | 7 | 8 | 33 |
| Validación larga | 180 s | 720 a 4 FPS | 14 | 15 | 29 |

Cada conjunto tiene su propia semilla, códigos, distractores, tiempos y posiciones. Las reglas usan el perfil fijo `Reward code` con dos ejemplos escritos ajenos a los tres clips. El modelo experimental se ajusta con el conjunto de ajuste y se evalúa con los dos vídeos de validación.

La comparación usa el tag público `v0.3.0-alpha` (`506b7ec4f4a39ded61bcfface2af1c299a8fc64d`) en modo **Códigos de formato desconocido** y Wave 1 en modo **Búsqueda inteligente**. Ambos usan los mismos archivos, Apple Vision preciso, un trabajador, confianza mínima de 0%, todos los fotogramas, reutilización desactivada y mejora de detalle desactivada. El pase adicional con detalle solo se mide en el vídeo corto. Cada escaneo se ejecuta en un proceso nuevo. El primer bloque de la Alpha se mide sobre el orden original de sus filas y también tras agrupar por texto para usar la misma unidad de revisión que Wave 1.

Ejecuta estos comandos desde el checkout de Wave 1 en Apple Silicon con FFmpeg en el `PATH`.

```sh
git worktree add --detach ../codehunter-v03 v0.3.0-alpha
python3.12 -m venv .venv
.venv/bin/python -m pip install .
.venv/bin/python -m tests.search_benchmark --alpha ../codehunter-v03 --output ../wave1-benchmark
```

El directorio de salida debe estar vacío. Contendrá vídeos, anotaciones, PNG, resultados de cada versión y `comparison.json`. La [medición registrada](mediciones/wave-1.json) incluye SHA-256 de los vídeos, versiones, tiempos, memoria pico, bytes de evidencia, posiciones de los aciertos y apariciones omitidas. Los valores publicados corresponden a una ejecución en Mac Apple M5, macOS 27.0, Python 3.12.13, FFmpeg 9.1, PyAV 19.0.2, Pillow 13.0.0 y PyObjC Vision 13.1. La versión de Vision y las fuentes del sistema pueden afectar al resultado en otros equipos.

Cada acierto de aparición exige texto literal y un fotograma de evidencia que caiga dentro de la anotación. Cada anotación se empareja una sola vez. Un resultado único cuenta como acierto si tiene al menos una aparición emparejada. Se informa precisión (`VP / (VP + FP)`) y recall (`VP / (VP + FN)`) con sus denominadores. Revisar un resultado agrupado permite inspeccionar todas sus apariciones.

## Resultados

### Primeros resultados únicos

| Conjunto y límite | Versión | VP | FP | FN | Precisión | Recall |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| Corto, 10 | Alpha | 3 | 7 | 4 | 30% | 42,86% |
| Corto, 10 | Wave 1 | 6 | 4 | 1 | 60% | 85,71% |
| Largo, 20 | Alpha | 1 | 19 | 13 | 5% | 7,14% |
| Largo, 20 | Wave 1 | 12 | 8 | 2 | 60% | 85,71% |

La Alpha obtuvo los mismos aciertos únicos en estos primeros bloques con el orden original de apariciones. Al ordenar cronológicamente la lista de Wave 1, hubo cero aciertos únicos en los dos bloques. El orden de relevancia fue decisivo con ese presupuesto de revisión.

### Lista completa y recursos

| Conjunto | Versión | Únicos VP / FP / FN | Apariciones VP / FP / FN | Precisión / recall de apariciones | Tiempo | RAM pico | Evidencia |
| --- | --- | --- | --- | --- | ---: | ---: | ---: |
| Corto | Alpha | 6 / 10 / 1 | 6 / 10 / 2 | 37,50% / 75,00% | 2,93 s | 129,92 MiB | 0,71 MiB |
| Corto | Wave 1 | 6 / 35 / 1 | 6 / 50 / 2 | 10,71% / 75,00% | 2,99 s | 127,17 MiB | 0,92 MiB |
| Largo | Alpha | 12 / 243 / 2 | 13 / 246 / 2 | 5,02% / 86,67% | 25,21 s | 128,05 MiB | 5,57 MiB |
| Largo | Wave 1 | 12 / 507 / 2 | 13 / 652 / 2 | 1,95% / 86,67% | 25,93 s | 132,23 MiB | 9,33 MiB |

La precisión única de la lista completa pasó del 37,50% al 14,63% en el vídeo corto y del 4,71% al 2,31% en el largo. El recall único total fue 85,71% en ambos clips y versiones. Wave 1 conserva líneas completas y segmentos, incluidos los que tienen relevancia cero. La agrupación compactó las 665 apariciones del vídeo largo en 519 resultados únicos.

### OCR difícil

El pase de detalle de Vision recuperó una aparición repetida de 13 px con desenfoque de 1 px en el vídeo corto. Pasó de 6/8 a 7/8 apariciones correctas. Aún se perdió el código de un solo fotograma de 13 px que tenía bajo contraste, desenfoque y compresión. El tiempo subió de 2,99 s a 13,82 s, y la lista completa pasó de 35 a 75 falsos positivos únicos. La opción de detalle se mantiene voluntaria. Los errores restantes de los escaneos base se produjeron en fotogramas analizados y se contabilizan como fallos de reconocimiento literal.

### Clasificador local experimental

El prototipo Naive Bayes de `tests/search_model.py` implementa el mismo contrato `Classifier` que las reglas. Estima la relevancia con rasgos de forma, longitud y palabras del contexto. Se entrenó con 4 candidatos positivos y 40 negativos distintos del clip de ajuste, usando anotaciones por fotograma. El prototipo y las reglas se compararon sobre las mismas filas de aparición, con sus líneas representativas.

| Conjunto | Aciertos únicos en el primer bloque, reglas / modelo | Apariciones falsas en el primer bloque, reglas / modelo |
| --- | --- | --- |
| Corto, 10 | 6 / 6 | 10 / 4 |
| Largo, 20 | 12 / 12 | 21 / 8 |

El modelo redujo la carga de revisar apariciones en estos clips. La muestra de entrenamiento es pequeña, con un solo formato y la misma familia de rótulos en ajuste y validación. Las reglas quedan como mecanismo integrado. El prototipo es reproducible y queda disponible para ampliar la evaluación a otros formatos, idiomas y escenarios.

## Alcance de la evidencia

- Los resultados cubren vídeos sintéticos de 640×360 en Apple Vision. Quedan por medir los vídeos originales de las observaciones, fuentes autorizadas de otros estilos, frecuencias altas en vídeos largos, PaddleOCR y el modo híbrido.
- La puntuación ordena transcripciones observadas. Recuperar códigos ilegibles requiere OCR capaz de producir la transcripción. La agrupación literal conserva errores y variaciones de OCR en resultados distintos para revisión.
- La incidencia de importación URL se sigue por separado. Su causa está pendiente de reproducción. [Issue #10](https://github.com/JusticeGG-dev/CodeHunter/issues/10)
- La PR #9 amplió el plazo de la prueba de paridad 1080p y esa prueba terminó en las tres rutas. La misma ejecución tuvo dos fallos por plazo en otras pruebas de integración de macOS. El registro de CI de Wave 1 distingue los nuevos tests de búsqueda de esa suite anterior. [PR #9](https://github.com/JusticeGG-dev/CodeHunter/pull/9) · [CI de la PR #9](https://github.com/JusticeGG-dev/CodeHunter/actions/runs/46477066301)
