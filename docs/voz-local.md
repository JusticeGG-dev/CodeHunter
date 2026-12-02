# Reconocimiento de voz local experimental

`SpeechEngine` es una interfaz Python para motores de transcripción locales. El adaptador de whisper.cpp usa un ejecutable `whisper-cli` y un modelo suministrados por quien ejecuta CodeHunter. Utiliza CPU por defecto y detiene el proceso al cancelar o exceder 120 segundos. `--accelerator` permite usar hardware adicional cuando la compilación lo admite. Vosk usa el paquete Python opcional `vosk`, CPU y el idioma del modelo instalado. El módulo prepara y elimina una ventana WAV temporal de hasta 30 segundos.

```sh
python -m codehunter.speech video.mkv --binary /ruta/whisper-cli --model /ruta/ggml-base.bin \
  --language es --start-ms 0 --duration-ms 12000
python -m codehunter.speech video.mkv --engine vosk --model /ruta/vosk-model-small-es-0.42
```

La salida conserva el tiempo de la primera muestra del WAV respecto al vídeo. Las marcas de voz son estimaciones, incluyen los valores devueltos por el motor y se identifican cuando exceden el audio real. Los segmentos completamente fuera de la ventana conservan su texto con marcas vacías. La extracción requiere una pista continua con marcas. La API y CLI constituyen el primer control local de voz. El análisis de un vídeo completo por ventanas solapadas, la fusión de hipótesis y la activación en Workspace requieren validación aparte.

La comparación utilizó tres clips propios de voz sintética en español y tres repeticiones por motor en un Apple M5. El error de palabra usa una transcripción de referencia que conserva las sílabas del código deletreado. Todos los motores omitieron el código literal. Se conserva el OCR como fuente de evidencia de códigos visibles.

| Motor | Frase limpia | Frase con ruido | Código deletreado | Mediana de la frase limpia |
| --- | ---: | ---: | ---: | ---: |
| whisper.cpp `base` CPU | 0 % | 0 % | 63,6 % | 0,64 s |
| whisper.cpp `base` Metal | 0 % | 0 % | 63,6 % | 0,32 s |
| Vosk `small-es-0.42` CPU | 0 % | 0 % | 27,3 % | 0,36 s |
| Whisper Python `base` CPU | 0 % | 12,5 % | 63,6 % | 0,42 s |

La medición de Whisper Python excluye la carga inicial registrada por separado. Los otros motores incluyen la carga de pesos por llamada. El control de Metal verificó la inicialización de GPU. Los tres clips no representan tráfico real ni ofrecen un ranking general de precisión. [Datos de la comparación](mediciones/wave-5-voz-motores.json) · [whisper.cpp](https://github.com/ggml-org/whisper.cpp) · [Whisper](https://github.com/openai/whisper) · [Vosk](https://github.com/alphacep/vosk-api)

## Activación en Workspace

```sh
python -m codehunter.web --speech-engine whisper.cpp --speech-binary /ruta/whisper-cli \
  --speech-model /ruta/ggml-base.bin --speech-language es
```

Al iniciar el servidor con un motor local, Motores muestra **Transcribir los primeros 30 segundos** para archivo o descarga completa. Puedes activar o desactivar la transcripción por trabajo. La aplicación muestra el texto, su relevancia cuando la búsqueda tiene perfil y las coincidencias temporales con OCR y subtítulos activados. Las coincidencias de voz usan intervalos estimados. El JSON conserva sus estimaciones originales y los IDs de las evidencias coincidentes. Los trabajos anteriores mantienen sus resultados y la cola da un turno exclusivo a los trabajos con voz.
