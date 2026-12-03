# Fuentes HLS grabadas

En Workspace, elige **Enlace HTTPS directo** y **Streaming · guardar solo evidencias**. Usa la URL autorizada de una lista multimedia HLS terminada. CodeHunter reconoce la extensión `.m3u8` y los tipos MIME HLS. Admite segmentos MPEG-TS y MP4 fragmentado con una inicialización. Conserva los PTS del decodificador y registra los segmentos leídos, bytes y reintentos en el JSON del análisis.

Cada segmento se valida en memoria antes de entregarlo a FFmpeg. Hay un máximo de 1 MiB para la lista, 4 MiB para la inicialización, 32 MiB para un segmento y 8 GiB para la suma de partes válidas. Las conexiones interrumpidas y respuestas HTTP transitorias pueden reintentarse dos veces antes de fallar. Un trabajo cancelado o fallido descarta sus evidencias incompletas.

El lector admite listas multimedia del mismo origen HTTPS, incluidos rangos de bytes en segmentos e inicialización fMP4. Para esos rangos exige una respuesta HTTP 206 que coincida con los límites solicitados y comprueba los validadores que devuelve el origen si reutiliza el mismo archivo. Las listas maestras, las discontinuidades, el cifrado y los segmentos de otros orígenes muestran un diagnóstico explícito. Para una lista maestra, selecciona una URL autorizada de una de sus listas multimedia. Las marcas temporales ausentes, repetidas o que retroceden producen un error. El lector conserva los intervalos entre fotogramas de frecuencia variable.

Las pruebas generan sus propias listas y segmentos, comparan PTS y píxeles con FFmpeg local y comprueban recuperación, cancelación y ausencia de vídeo guardado. La prueba HLS constituye un caso independiente del [incidente #10](https://github.com/JusticeGG-dev/CodeHunter/issues/10).

La muestra de desarrollo Bip Bop de Apple se comprobó también por HTTPS. La variante AVC de 480×270 produjo 360 fotogramas en dos segmentos fMP4 con rangos, leyendo 555.371 bytes incluidos los 719 de inicialización. La variante MPEG-TS produjo 180 fotogramas en un segmento. Son muestras grabadas. La variante fMP4 de vídeo no incluye en esa lista sus rendiciones separadas de audio y subtítulos ni publica etiquetas UTC. [Ejemplos HLS de Apple](https://developer.apple.com/streaming/examples/)

## Control acotado de un directo autorizado

```sh
python -m codehunter.hls_live 'https://fuente-autorizada.example/media.m3u8' --authorized --segments 20
```

Este control abre una lista multimedia, empieza por su primer segmento disponible y consulta nuevas versiones según el ritmo de la lista. Deduplica por secuencia, reintenta consultas transitorias y termina si la ventana se desplaza más allá de un segmento esperado. El JSON informa fotogramas, PTS, tiempo al primer fotograma y reintentos. El control limita el número de segmentos, bytes y espera sin datos. El lector mantiene los límites de formatos y cifrado descritos arriba. El origen de medios predeterminado es el de la lista.

En la CLI, `--media-origin https://medios.example` autoriza un origen de medios exacto para listas que usan un CDN separado. El origen se configura sin ruta ni consulta y puede repetirse. Cada petición restringe redirecciones al mismo origen del recurso seleccionado. En una lista LL-HLS se leen los segmentos completos `EXTINF`. Las partes incompletas, las pistas de descarga anticipada y las sugerencias de recarga sirven como metadatos de la lista. El modo conserva el sondeo acotado y rechaza saltos delta, discontinuidades y cifrado. [Ejemplo público de directo de Mux](https://www.mux.com/docs/guides/player-core-functionality)

El lector de producción procesó 96 fotogramas y dos etiquetas UTC en dos segmentos completos del directo público de Mux. En un control acotado adicional de tres segmentos se midió un residuo de 0 µs en los dos intervalos entre la hora declarada y el PTS candidato. Esa medición comprueba la coherencia de la variante de vídeo en el intervalo observado. La hora de captura absoluta, las rendiciones de audio independientes y los subtítulos separados requieren controles propios.

Las pruebas usan una fuente HTTPS propia con una lista deslizante. El control de adquisición se ejecuta por CLI.

## Monitor de adquisición recuperable

```sh
python -m codehunter.hls_monitor 'https://fuente-autorizada.example/media.m3u8' ./monitor.sqlite3 \
  --authorized --batch-segments 3
```

El monitor optativo requiere MP4 fragmentado con `#EXT-X-INDEPENDENT-SEGMENTS`. Sigue la lista por lotes hasta el final, una cancelación o un fallo. El parámetro `--batches` permite acotar una sesión. SQLite conserva el siguiente número de secuencia y hasta 1.024 eventos de lotes verificados. El cursor inicial se fija antes de decodificar. Una interrupción del proceso puede obligar a decodificar de nuevo el lote en curso. Cada lote se notifica después de guardar su evento y su cursor en una misma transacción. `list_events(path, after=cursor)` permite recuperar los eventos retenidos. El archivo guarda una huella de la URL y exige iniciar la reanudación con la misma fuente. Guarda el estado en una carpeta privada. En POSIX, el monitor restringe al usuario propietario el acceso a la base que crea o vuelve a abrir. En Windows, usa una carpeta con permisos de acceso adecuados.

El monitor reintenta errores transitorios de conexión y tiempos de espera. Si la lista perdió el segmento esperado, cambió de inicialización o repitió PTS, el monitor se detiene y conserva el último cursor. Los datos de prueba distinguen el tiempo de adquisición de listas, cabecera y segmentos, la espera entre consultas, la decodificación con su sobrecarga y el tiempo para guardar y entregar el evento a un proceso local. Los eventos registran la adquisición y, con el modo multipista, las observaciones nativas descritas abajo. Los [avisos HTTPS](#avisos-https-opcionales) se pueden habilitar con un destino autorizado. El chat sigue en validación experimental.

En el control de dos procesos separados y cuatro segmentos locales, el primer lote quedó listo en 0,026 s y el segundo en 0,566 s tras un HTTP 503 y un reintento. Guardar y entregar cada evento local tardó 0,4 y 1,3 ms. El segundo proceso empezó en la secuencia 102. Los cuatro segmentos se solicitaron una vez y los dos lotes decodificaron 60 fotogramas cada uno. Los tiempos dependen de la fuente y el hardware. [Datos del control](mediciones/wave-6-hls-monitor.json)

Los eventos conservan `EXT-X-PROGRAM-DATE-TIME` explícito del primer y último segmento de un lote cuando la lista lo proporciona con zona horaria. El monitor normaliza la fecha a UTC e indica fechas inválidas, retrocesos y cambios de una etiqueta ya anunciada. Admite desfases con dos puntos, como `+01:00`, y el formato compacto `+0100` que emite FFmpeg. El PTS del decodificador sigue almacenado por separado. Estas etiquetas identifican segmentos. Correlacionar un mensaje de chat con un fotograma requiere validar cómo el origen establece la relación entre ambos relojes. [Especificación HLS](https://www.rfc-editor.org/rfc/rfc8216#section-4.3.2.6)

El modo optativo `--multitrack` del monitor decodifica vídeo, audio y subtítulos de texto integrados del mismo fMP4. Usa una descarga por segmento y conserva los PTS nativos, los límites observados de cada pista y los subtítulos con sus pistas de vídeo y audio temporalmente solapadas. El archivo SQLite incluye los textos de los subtítulos seleccionados y el cursor por pista. La fuente original se procesa en memoria. El modo admite hasta 16 segmentos por lote, 16 pistas y 128 subtítulos con hasta 16 KiB de texto total. Si el origen excede un límite o retrocede una pista, el monitor conserva el último cursor confirmado y se detiene. Usa un registro nuevo para cambiar entre vídeo y multipista.

Las `clock_candidates` comparan el menor PTS observado en cada segmento con la fecha UTC declarada. `delta_residual_us` mide la diferencia entre el intervalo declarado de dos etiquetas y el intervalo entre sus PTS candidatos. El campo describe la coherencia del origen. Aún requiere comparar con un reloj independiente antes de sincronizar chat o notificaciones por fotograma. La lectura multipista cubre las pistas integradas en la misma lista fMP4. El monitor admite rendiciones separadas con sus propias opciones. Si la lista de vídeo anuncia una discontinuidad dentro del lote de rendiciones, el monitor puede confirmar los segmentos de vídeo anteriores con cobertura de audio y subtítulos comprobada. Guarda la frontera con el lote y se detiene allí al reanudar, aunque desaparezca la etiqueta de la lista. El monitor de rendiciones separadas puede cruzar a la siguiente época cuando las tres listas anuncian el mismo número de discontinuidad, los cursores apuntan al comienzo de la nueva época y las marcas UTC confirman la frontera con una tolerancia de 250 ms. Espera de forma acotada si una pista se retrasa. Al cruzar se guardan la nueva época y sus cursores con el lote, junto a los PTS nativos del nuevo reloj. Los casos con huecos, épocas saltadas o relojes incompatibles conservan el lote anterior. La prueba HTTPS controlada incluye reinicio de PTS y de proceso, ventana deslizante, demora de WebVTT, un reloj incompatible y un fallo a mitad de lote. El cruce en un directo externo de tres rendiciones sigue pendiente de validación. [Secuencia de discontinuidad en HLS](https://www.rfc-editor.org/rfc/rfc8216#section-6.2.1) El modo multiplexado registra observaciones de adquisición y subtítulos de texto.

## Directos en Workspace

```sh
python -m codehunter.web --monitor camara=./monitor.sqlite3
```

Configura un identificador local por registro y abre **Directos**. Workspace lee la base del monitor y muestra el último lote y el próximo segmento registrado. El proceso de adquisición se inicia con `codehunter.hls_monitor`. Una fila con lotes registrados indica la última observación guardada. Puedes repetir eventos desde la API local, el SDK Python o MCP. [SDK y MCP](sdk-mcp.md)

Cuando el monitor usa `--multitrack`, la fila muestra las pistas y los subtítulos guardados en el último lote. Los clientes locales pueden esperar nuevos lotes por cursor mediante `wait_ms`. [Entrega de eventos](sdk-mcp.md)

## Control externo de rendiciones separadas

```sh
python -m tests.benchmark_apple_hls_renditions
```

El control selecciona explícitamente las listas de vídeo AVC, audio AAC en inglés y subtítulos WebVTT en inglés de la muestra pública Bip Bop fMP4. Lee dos segmentos por lista y genera un informe JSON. CodeHunter valida los rangos fMP4. PyAV decodifica por separado el vídeo y el audio y lee las marcas locales WebVTT. El arnés aplica el `X-TIMESTAMP-MAP` explícito de esta muestra. [Ejemplos HLS de Apple](https://developer.apple.com/streaming/examples/) · [WebVTT en HLS](https://www.rfc-editor.org/rfc/rfc8216#section-3.5)

Se observaron 360 fotogramas, 575.488 muestras por canal y 12 subtítulos. Las secuencias de vídeo y audio eran 1 y 2, y las de subtítulos eran 0 y 1 para los mismos periodos observados. El audio empezaba unos 77 y 83 ms antes del primer fotograma de cada segmento. El primer subtítulo de cada segmento empezaba unos 25 y 33 ms antes del primer fotograma según el mapa. El control muestra por qué la integración debe conservar el origen de cada pista y alinear intervalos sin emparejar listas por número de secuencia. La muestra es grabada y carece de etiquetas UTC. [Datos del control](mediciones/wave-6-hls-rendiciones-apple.json)

## Comprobación local de UTC de captura

```sh
python -m tests.benchmark_hls_capture_clock
```

El ensayo genera un directo propio a 15 FPS servido por HTTPS local. Inserta el reloj UTC del productor en los píxeles antes de codificar cada fotograma. FFmpeg genera sus etiquetas de programa por separado. El lector compara el UTC de cada fotograma recuperado con la hora de su segmento y el intervalo de PTS desde el primer fotograma de ese segmento. El origen abre la lista durante la captura, antes del cierre, y la actualiza al anunciar cada segmento completo.

Se recuperaron las 180 marcas de los 180 fotogramas de tres ensayos, cuatro segmentos por ensayo. La diferencia entre la hora calculada y la grabada en píxeles estuvo entre −6,401 y +0,265 ms en el M5. La referencia de este control separa la hora grabada de los PTS y de las etiquetas HLS. El productor y el lector comparten el equipo y las cifras corresponden a su configuración de captura y multiplexado. Una fuente externa necesita su propia referencia de captura. [Datos del control](mediciones/wave-6-hls-reloj-captura.json) · [Generación de etiquetas de FFmpeg](https://ffmpeg.org/doxygen/trunk/hlsplaylist_8c_source.html)

## Monitor de vídeo, audio y WebVTT en listas separadas

```sh
python -m codehunter.hls_monitor 'https://fuente-autorizada.example/video.m3u8' ./monitor.sqlite3 \
  --audio-url 'https://fuente-autorizada.example/audio.m3u8' \
  --subtitles-url 'https://fuente-autorizada.example/subtitulos.m3u8' \
  --authorized --batch-segments 1
```

Selecciona las tres listas multimedia de la misma presentación. El vídeo y el audio requieren fMP4 con segmentos independientes. Los segmentos WebVTT llevan cabecera propia y un mapa explícito `X-TIMESTAMP-MAP`. El monitor guarda los PTS nativos de vídeo y audio, el PTS local del subtítulo y su intervalo correlacionado con el reloj de medios. El resultado conserva la época de 33 bits que se usó al cruzar el reinicio del contador MPEGTS. El reproductor de un trabajo guardado mantiene su recorrido habitual.

Para una fuente en directo, la primera entrada seleccionada de cada lista debe declarar una fecha UTC válida y pertenecer a la misma línea continua. En una fuente terminada, las listas seleccionadas deben empezar en el mismo periodo de la presentación y los PTS de audio y vídeo compartir reloj. Las duraciones de las listas delimitan cuánto avanzar por pista. Los PTS nativos y el mapa WebVTT validan la alineación con una tolerancia de hasta 250 ms para diferencias de frontera. Cada lista conserva su propia secuencia y puede avanzar con una cadencia distinta. [Rendiciones y marcas WebVTT en HLS](https://www.rfc-editor.org/rfc/rfc8216#section-3.5)

Cada lote actualiza en una sola transacción el evento y los tres cursores. Una interrupción previa a la confirmación vuelve a solicitar los segmentos pendientes. Tras confirmar, la misma base evita descargar de nuevo esos segmentos y conserva los subtítulos que cruzan el límite. El monitor limita cada lote a 16 segmentos de vídeo y 32 por rendición auxiliar. Una discontinuidad anunciada o un hueco fuera de la ventana detiene el modo conservando el último lote confirmado. Usa el archivo de estado original para reintentar la misma presentación continua.

El control grabado de Apple usó dos ejecuciones, 360 fotogramas, 575.488 muestras de audio por canal y 12 subtítulos alineados. La prueba local usó listas con secuencias 100, 700 y 3 y duraciones diferentes. Tras detener el proceso durante la adquisición de audio, reabrió los tres cursores del lote incompleto y confirmó un único evento. No se ha medido este modo con un directo externo que ofrezca las tres rendiciones elegibles. [Muestras públicas de Apple](https://developer.apple.com/streaming/examples/)

En **Directos**, abre **Pistas del último lote** para revisar el próximo segmento de cada rendición. Cuando el registro contiene resultados de reconocimiento experimental, la vista muestra el recuento del último lote y algunas lecturas OCR e hipótesis de voz. El evento completo, con sus marcas de tiempo originales y sus límites, sigue disponible desde el SDK y MCP.

### OCR y voz incrementales de forma experimental

En el monitor de listas separadas puedes añadir `--ocr-engine vision` en macOS o `--ocr-engine paddle` con los modelos locales disponibles. Para voz, añade `--speech-engine whisper.cpp --speech-binary ./whisper-cli --speech-model ./modelo.bin --speech-language es`. Si tienes Vosk, usa `--speech-engine vosk --speech-model ./modelo-vosk`. Puedes activar los dos motores a la vez. El monitor guarda sus resultados opcionales en `recognition` en los mismos eventos locales del SDK y de MCP.

El OCR recorre cada fotograma original adquirido y guarda texto, confianza y PTS. La voz usa ventanas monofónicas de 1 a 30 segundos, cinco por defecto, con la posición PTS original del primer sample. Las hipótesis de voz están marcadas como estimadas, recortadas o fuera del audio según sus intervalos. Cada lote se confirma después de completar las observaciones presentes. Si supera 4.096 filas o 256 KiB de texto, se detiene en el cursor anterior. Un lote más pequeño reduce la presión de memoria y almacenamiento. Los trabajos guardados siguen ofreciendo PNG de evidencia. Las observaciones de este monitor conservan el PTS y el texto.

Los modelos se midieron en una muestra propia de 5 s servida por HTTPS local. PaddleOCR recuperó el código esperado en los 20 fotogramas. Whisper.cpp transcribió la frase esperada, estimó siete segundos para una ventana de cinco y generó un rótulo extra en la cola de 120 ms. La muestra comprueba el recorrido local de ambos motores. Las marcas de voz por palabra, la calidad entre ventanas, el tiempo real sostenido y la precisión en fuentes externas requieren una campaña anotada. Las ventanas se cierran dentro del lote y no conservan PCM entre confirmaciones.

## Avisos HTTPS opcionales

```sh
python -m codehunter.live_notify ./monitor.sqlite3 ./avisos.sqlite3 \
  'https://destino-autorizado.example/avisos' --authorized
```

El lector de avisos es un proceso local opcional. Envía al destino HTTPS configurado un identificador de evento, el recuento de segmentos y fotogramas, el próximo cursor de vídeo y el estado de cierre. Usa un registro de entrega separado y transmite por orden. En POSIX, limita el acceso al usuario propietario al crear o reabrir el registro y sus archivos auxiliares SQLite existentes. Guarda los registros en una carpeta privada. Si el destino requiere autenticación, configura `CODEHUNTER_WEBHOOK_TOKEN` en el entorno local. El lector rechaza redirecciones y no transmite URLs de medios, texto reconocido ni evidencias.

El destino debe deduplicar usando `Idempotency-Key`. Si acepta el evento y se pierde la respuesta, el próximo intento conserva la clave. Solo un HTTP 2xx permite avanzar el cursor. Una respuesta temporal o un corte se reintenta hasta tres veces por ejecución. Un fallo sin resolver conserva el cursor para la próxima ejecución. Una pérdida de historial detiene la entrega. `--limit` permite acotar un control.

La salida local registra la latencia desde el inicio del lote hasta el HTTP 2xx y desde que el lote quedó listo hasta el mismo acuse. Si la lista trae una fecha UTC válida, también informa el tiempo según ese reloj declarado. Ese valor depende de la calibración de la fuente. Las medidas corresponden al acuse HTTP. El tiempo de ejecución de una acción en el receptor requiere una medición en ese destino.
