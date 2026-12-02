# Workspace portátil con PaddleOCR

El servidor local usa el bloqueo nativo de la carpeta de trabajos en POSIX y Windows. Conserva el nombre `.lock` y el comportamiento de exclusión de las versiones anteriores. El arranque necesita FFmpeg en `PATH`.

```sh
python -m pip install '.[paddle]'
python -m codehunter.web
```

En Ubuntu o Windows, selecciona **PaddleOCR** en Motores. Apple Vision depende de las bibliotecas de macOS. El ensayo `Portable Workspace OCR` instala las dependencias opcionales, inicia el servidor local con su comando normal, carga un MP4, revisa las dos detecciones y compara sus PTS y PNG con el análisis directo. Usa una muestra corta y los modelos móviles en CPU.

El ensayo abre el resultado real desde Historial en Chrome, activa un marcador con el teclado, comprueba el salto en el reproductor y compara los bytes del PNG mostrado. Verifica la disposición lateral a 1.360 px y la disposición apilada a 390 px. Este control cubre la ruta de archivo local. Las plataformas de vídeo externas, la aceleración GPU y los directos en Workspace requieren pruebas propias en cada sistema. [Control de Chrome mediante Playwright](https://playwright.dev/python/docs/browsers)

La misma matriz ejecuta los comandos de ayuda de Workspace, el monitor HLS y MCP con `python -I`. El modo aislado evita cargar módulos del directorio del repositorio. También comprueba que el paquete instalado contiene HTML, CSS y JavaScript.
