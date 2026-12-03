# Workspace portátil con PaddleOCR

Instala Python 3.12 y FFmpeg. Comprueba que `ffmpeg -version` funciona en la misma terminal en la que vas a iniciar Workspace. Ejecuta las instrucciones desde una copia del código en el SHA que quieras instalar.

**macOS**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install .
.venv/bin/python -m codehunter.web
```

**Linux**

```sh
python3.12 -m venv .venv
.venv/bin/python -m pip install --upgrade pip
.venv/bin/python -m pip install '.[paddle]'
.venv/bin/python -m codehunter.web
```

**Windows PowerShell**

```powershell
py -3.12 -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install ".[paddle]"
.venv\Scripts\python.exe -m codehunter.web
```

Abre la dirección local que muestra la terminal. Instala el extra `paddle` también en macOS si necesitas PaddleOCR. La primera ejecución de ese motor requiere disponer de sus modelos locales. Si aún no están en la caché, la biblioteca puede intentar obtenerlos desde su origen configurado. El OCR de Vision usa las bibliotecas de macOS.

En Motores, **Automático** selecciona Apple Vision cuando están instaladas sus bibliotecas de macOS. En Ubuntu y Windows selecciona PaddleOCR cuando el extra está instalado. Puedes elegir otro motor de forma explícita. Workspace guarda el motor efectivo en cada trabajo. La detección comprueba los módulos instalados. Los modelos y el recorrido real del OCR se validan al ejecutar un trabajo. El ensayo `Portable Workspace OCR` instala las dependencias opcionales, inicia el servidor local con su comando normal, carga un MP4, revisa las dos detecciones y compara sus PTS y PNG con el análisis directo. Usa una muestra corta y los modelos móviles en CPU.

El ensayo abre el resultado real desde Historial en Chrome, activa un marcador con el teclado, comprueba el salto en el reproductor y compara los bytes del PNG mostrado. Verifica la disposición lateral a 1.360 px y la disposición apilada a 390 px. Este control cubre la ruta de archivo local. Las plataformas de vídeo externas, la aceleración GPU y los directos en Workspace requieren pruebas propias en cada sistema. [Control de Chrome mediante Playwright](https://playwright.dev/python/docs/browsers)

La misma matriz ejecuta los comandos de ayuda de Workspace, el monitor HLS y MCP con `python -I`. El modo aislado evita cargar módulos del directorio del repositorio. También comprueba que el paquete instalado contiene HTML, CSS y JavaScript.

## Diagnóstico y actualización

Ejecuta estos comandos con el Python del entorno. Usa `.venv/bin/python` en macOS o Linux y `.venv\Scripts\python.exe` en PowerShell.

| Comprobación | Argumentos de Python | Cómo leer el resultado |
| --- | --- | --- |
| Dependencias instaladas | `-m pip check` | Debe indicar que las dependencias son coherentes. |
| Hardware y bibliotecas de decodificación | `-m codehunter.hardware` | Informa del inventario y los dispositivos anunciados por la biblioteca. |
| Motor recomendado | `-c "from codehunter.engines import recommended_ocr; print(recommended_ocr())"` | Muestra `vision`, `paddle` o `None`. |
| Prueba funcional | `-m codehunter.web --port 0 --data ruta-nueva-de-prueba` | Importa un clip corto y revisa el motor, la reproducción y el PNG desde Historial. |

Para actualizar, cierra Workspace y conserva el entorno Python anterior y una copia de la carpeta de trabajos con el servidor detenido. Instala el SHA nuevo en otro entorno virtual. Ensaya primero con una carpeta de prueba y usa después la ruta de datos habitual. Para volver atrás, detén la instancia nueva y abre el entorno anterior con la copia de datos que guardaste. Ejecuta solo una instancia por carpeta de trabajos.

## Instalar el paquete del candidato

Si tienes el wheel del candidato y su archivo de hashes, comprueba el SHA-256 antes de instalarlo. Crea un entorno nuevo como en los ejemplos anteriores. Ejecuta los comandos con el Python de ese entorno.

```sh
python -m pip install bythron_codehunter-0.4.0a1-py3-none-any.whl
python -m pip check
python -m codehunter.web
```

En Ubuntu o Windows, instala el extra con `python -m pip install "bythron_codehunter-0.4.0a1-py3-none-any.whl[paddle]"`. Para usar MCP, añade el extra `mcp`. Importa un clip corto y confirma en Historial el motor efectivo y la evidencia original antes de migrar tus datos.

Los subtítulos sincronizados están disponibles en el reproductor para vídeos compatibles que se analizaron con **Leer subtítulos de texto**. Usa el selector de subtítulos del reproductor o la preferencia en Ajustes. En archivos sin subtítulos de texto compatibles y trabajos en streaming sin copia local, consulta las evidencias del análisis.
