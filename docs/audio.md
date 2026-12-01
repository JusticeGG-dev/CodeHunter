# Bloques de audio locales

El módulo `codehunter.audio` abre una pista de audio de un archivo local y entrega bloques decodificados en su formato y frecuencia originales. La CLI emite una descripción JSON por bloque.

```sh
python -m codehunter.audio video.mkv --stream 1
```

La API `decode_audio()` entrega también el `AudioFrame` para el motor que consuma las muestras. Cada bloque conserva PTS, base temporal, frecuencia, disposición y número de muestras por canal. El intervalo normalizado usa el origen de presentación del contenedor compartido con vídeo y subtítulos, y su duración se obtiene de las muestras y la frecuencia. Si falta la marca original, el intervalo queda vacío.

`correlate_audio_subtitles(blocks, observations)` devuelve cada subtítulo con los bloques originales de la misma fuente y el intervalo de índices donde empiezan las muestras durante el subtítulo. La prueba usa PCM a 48 kHz con un desfase de 125 ms respecto al vídeo. El reconocimiento de voz y el tratamiento de discontinuidades se validan en etapas posteriores.
