# Rendimiento exhaustivo en 1080p

Estos ensayos usaron Apple Vision en un M5 con macOS y analizaron todos los fotogramas. El caudal incorpora lectura, OCR y creación de evidencias. La coincidencia de detecciones, PTS y PNG se evalúa por separado. Los 60–120 FPS sostenidos son un objetivo de investigación permanente.

| Vídeo sintético | Fotogramas analizados | Apariciones reconocidas | Caudal |
| --- | ---: | ---: | ---: |
| 30 minutos, 1080p30 | 54.000 de 54.000 | 60 de 60 | 40,63 FPS |
| 30 minutos, 1080p60 | 108.000 de 108.000 | 58 de 60 | 51,77 FPS |
| Seis segundos, 1080p60 con 12 rótulos simultáneos | 360 de 360 | 72 de 72 | 19,08 FPS con dos trabajadores |

El caso denso conserva las mismas detecciones, PTS y ocho PNG con dos, tres y cuatro trabajadores. Un fragmento adicional y otra detección quedaron sin emparejar. Los caudales fueron 19,08, 18,74 y 19,00 FPS, con un ensayo por variante. La sonda de 24 fotogramas registró el 96,9 % del tiempo en el adaptador Vision entre tres etapas medidas. Una cantidad de trabajadores mayor no mejoró ese caso y elevó el pico de RAM. Véase [mediciones del texto denso](mediciones/wave-2-texto-denso-1080p.json).

El informe identifica el commit de la campaña con el campo `head`. La reproducción usa FFmpeg, Pillow, Vision y la versión de Python del proyecto. Ejecuta las pruebas desde la raíz, en macOS, con rutas de salida nuevas.

```sh
python -m tests.dense_motion_probe fixture ./dense-fixture
python -m tests.dense_motion_probe profile ./dense-fixture/dense-1080p60.mp4
python -m tests.benchmark all ./dense-run --video ./dense-fixture/dense-1080p60.mp4 --truth ./dense-fixture/truth.json --workers 2
```

Variar los trabajadores, el motor o el dispositivo requiere repetir la medición y comparar cobertura, PTS, PNG, latencia y memoria. La caché exacta reutiliza lecturas cuando coinciden todos los píxeles. La concurrencia aumenta el caudal de varios trabajos. Las mediciones por etapa sirven para distinguir estos efectos del tiempo de inferencia. Las elecciones predeterminadas se mantienen.
