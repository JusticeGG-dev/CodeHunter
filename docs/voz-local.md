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
