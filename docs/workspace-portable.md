# Workspace portátil con PaddleOCR

El servidor local usa el bloqueo nativo de la carpeta de trabajos en POSIX y Windows. Conserva el nombre `.lock` y el comportamiento de exclusión de las versiones anteriores. El arranque necesita FFmpeg en `PATH`.

```sh
python -m pip install '.[paddle]'
python -m codehunter.web
```

En Ubuntu o Windows, selecciona **PaddleOCR** en Motores. Apple Vision depende de las bibliotecas de macOS. El ensayo `Portable Workspace OCR` instala las dependencias opcionales, inicia el servidor local con su comando normal, carga un MP4, revisa las dos detecciones y compara sus PTS y PNG con el análisis directo. Usa una muestra corta y los modelos móviles en CPU.

El ensayo cubre archivos locales, recursos HTTP de la interfaz y la API de resultados. La interacción del navegador, las plataformas de vídeo externas, la recuperación de directos y la aceleración GPU requieren pruebas propias en cada sistema.
