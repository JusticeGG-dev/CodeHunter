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

Al iniciar el servidor con un motor local, Motores muestra **Transcribir audio local (hasta una hora)** para archivo o descarga completa. Puedes activarlo por trabajo. La decodificación de voz recorre el audio una vez, en ventanas de 30 segundos con dos segundos de solapamiento. El JSON identifica la ventana de cada hipótesis y señala si la primera hora deja audio pendiente. Una frase puede aparecer dos veces cerca de una frontera. Se conserva cada estimación del motor para que el resultado sea auditable. Las pistas discontinuas y los resultados que exceden 10.000 segmentos o 1 MiB de texto generan un error de voz y conservan la evidencia OCR.

Workspace muestra el texto, su relevancia cuando la búsqueda tiene perfil y las coincidencias temporales con OCR y subtítulos activados. Esos vínculos usan intervalos estimados y límites de cálculo y almacenamiento. El JSON conserva las estimaciones originales y los IDs de las evidencias coincidentes. Los trabajos anteriores mantienen sus resultados y la cola da un turno exclusivo a los trabajos con voz.

En un único control MP4/AAC propio de 66 segundos, los tres motores procesaron 1.056.000 muestras en tres ventanas. La misma frase comienza en 0,5 s, 28,3 s y 60 s del vídeo. Se recuperó en las tres posiciones con whisper.cpp en CPU (5,84 s), whisper.cpp con Metal (2,89 s) y Vosk en CPU (4,03 s). Los tiempos incluyen la preparación del WAV y la carga del motor por ventana. Ambos ensayos de whisper.cpp devolvieron también un fragmento incorrecto al final de la primera ventana y Vosk devolvió una palabra parcial repetida. La última frase empieza a los 60 s. El intervalo de whisper.cpp empieza a los 56 s y el de Vosk a los 61,22 s. El [JSON de este ensayo](mediciones/wave-5-voz-grabacion.json) conserva cada marca.
