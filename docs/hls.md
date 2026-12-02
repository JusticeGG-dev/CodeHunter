# Fuentes HLS grabadas

En Workspace, elige **Enlace HTTPS directo** y **Streaming · guardar solo evidencias**. Usa la URL autorizada de una lista multimedia HLS terminada. CodeHunter reconoce la extensión `.m3u8` y los tipos MIME HLS. Admite segmentos MPEG-TS y MP4 fragmentado con una inicialización. Conserva los PTS del decodificador y registra los segmentos leídos, bytes y reintentos en el JSON del análisis.

Cada segmento se valida en memoria antes de entregarlo a FFmpeg. Hay un máximo de 1 MiB para la lista, 4 MiB para la inicialización, 32 MiB para un segmento y 8 GiB para la suma de partes válidas. Las conexiones interrumpidas y respuestas HTTP transitorias pueden reintentarse dos veces antes de fallar. Un trabajo cancelado o fallido descarta sus evidencias incompletas.

La primera versión admite listas multimedia del mismo origen HTTPS, sin cifrado, rangos de bytes ni discontinuidades declaradas. Las listas maestras, los directos abiertos y los segmentos de otros orígenes muestran un diagnóstico explícito. Para una lista maestra, selecciona una URL autorizada de una de sus listas multimedia. Las marcas temporales ausentes, repetidas o que retroceden producen un error. El lector conserva los intervalos entre fotogramas de frecuencia variable.

Las pruebas generan sus propias listas y segmentos, comparan PTS y píxeles con FFmpeg local y comprueban recuperación, cancelación y ausencia de vídeo guardado. La prueba HLS constituye un caso independiente del [incidente #10](https://github.com/JusticeGG-dev/CodeHunter/issues/10).

## Control acotado de un directo autorizado

```sh
python -m codehunter.hls_live 'https://fuente-autorizada.example/media.m3u8' --authorized --segments 20
```

Este control abre una lista multimedia del mismo origen, empieza por su primer segmento disponible y consulta nuevas versiones según el ritmo de la lista. Deduplica por secuencia, reintenta consultas transitorias y termina si la ventana se desplaza más allá de un segmento esperado. El JSON informa fotogramas, PTS, tiempo al primer fotograma y reintentos. El control limita el número de segmentos, bytes y espera sin datos. El lector conserva los límites de formatos y cifrado descritos arriba.

Las pruebas usan una fuente HTTPS propia con una lista deslizante. Este control de adquisición se ejecuta por CLI. La monitorización persistente, los eventos, los chats y la vista de directos se validan en etapas posteriores.
