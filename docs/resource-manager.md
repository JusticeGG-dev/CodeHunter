# Recursos y recuperación en Workspace

Workspace mide cada segundo la memoria residente, la memoria virtual y el tiempo de CPU de su proceso y de los hijos visibles. La suma de RSS incluye páginas compartidas y puede contarlas más de una vez. La memoria virtual incluye reservas de direcciones. El intercambio y la memoria disponible corresponden a todo el equipo. Los servicios externos al árbol de procesos se reflejan en la presión del sistema. [Métricas de psutil](https://psutil.readthedocs.io/stable/)

La vista Cola y Ajustes muestran el perfil, la memoria residente del árbol, la memoria disponible y el intercambio. También muestran CPU, GPU y temperatura cuando hay una lectura disponible. En macOS se consulta el nivel de presión y se muestran como indisponibles la GPU y la temperatura si no hay una lectura sin privilegios. En Linux se consultan PSI y los sensores que expone el equipo. En Windows se usa la memoria física disponible como señal de presión.

## Perfiles

| Perfil | Trabajadores OCR | Caché exacta total | Límite residente de referencia |
| --- | ---: | ---: | ---: |
| Eco | 1 | 0 MiB | 1.536 MiB |
| Balanced | 2 | 64 MiB | 2.560 MiB |
| Performance | 4 | 256 MiB | 4.096 MiB |
| Custom | Configurable | Configurable | Configurable |

El límite residente de cada perfil se reduce en equipos con menos RAM. Workspace conserva las opciones históricas `default`, `conservative` y `auto`. Todos los perfiles mantienen el motor y la cobertura solicitados. Los presupuestos de preparación y caché se aplican sin cambiar el nivel de OCR.

```sh
python -m codehunter.web --resource-profile eco
python -m codehunter.web --resource-profile custom --ocr-worker-budget 1 --ocr-cache-budget-mib 0 \
  --max-resident-mib 1200 --min-available-mib 3072 --max-swap-growth-mib 128
```

Con poco margen, el análisis vacía la caché exacta y limita la preparación a un fotograma. Los sistemas de escritorio pueden avisar de presión con memoria todavía disponible. Con ese primer aviso, el perfil `default` sigue trabajando con la preparación limitada, y los demás perfiles pausan. Con presión alta, falta de memoria disponible, crecimiento de intercambio o un exceso de RSS, Workspace deja los trabajos en cola y solicita una pausa a los activos. Una lectura de telemetría tardía bloquea nuevas admisiones. El límite se comprueba por muestreo y en puntos de control. Una llamada nativa en curso puede terminar después de que se solicite la pausa.

## Pausa y recuperación

Desde la cola se puede pausar un vídeo conservado localmente. Los PNG, PTS y observaciones de un intento pausado se guardan en un archivo separado. Se puede consultar el manifiesto desde la cola. Para reanudar, elige el trabajo pausado cuando se recupere el margen de memoria. El nuevo intento analiza el archivo local desde el primer original y conserva las evidencias del intento anterior. El estado pausado se restaura al abrir Workspace. Un streaming puede guardar evidencias parciales al pausarse y requiere crear una nueva adquisición para analizar otra vez.

Los controles de rendimiento usan un supervisor de procesos separado, con una muestra cada 200 ms y un plazo de parada. Registra el pico residente del árbol y diferencia una salida normal de un corte por presión. En POSIX intenta detener el grupo del experimento y usa los PID que controla si la señal de grupo se rechaza. Empieza con un trabajador y un extracto pequeño. Las mediciones por encima del límite quedan interrumpidas y se registran como parciales.

```sh
python -m tests.resource_guard --max-resident-mib 1024 --min-available-mib 3072 \
  --max-swap-growth-mib 64 --timeout-seconds 45 --telemetry ./micro-telemetry.jsonl -- \
  python -m tests.benchmark_v05_vision_bridge --native ./native-build --corpus ./micro \
    --output ./micro-result --mode rgba --workers 1
```

## Corpus verificable

El generador dinámico compone cada tarjeta por índice de fotograma, reserva margen para todos los glifos y verifica cada símbolo tras la compresión. Conserva el testigo de la forma y el fondo de cada glifo para comparar el original decodificado con el raster generado. El verificador cuenta todos los originales, coteja el literal con el manifiesto y registra el PTS y su resultado por tarjeta. Una tarjeta ausente, una caja fuera del vídeo o una transcripción de manifiesto que difiere del testigo invalidan la generación. El corpus histórico conserva su hash.

```sh
python -m tests.benchmark_v05_dynamic ./dynamic30 --verify-cards
```
