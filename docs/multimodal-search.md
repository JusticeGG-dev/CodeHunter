# Búsqueda local en OCR y subtítulos

`codehunter.multimodal.search_text_observations()` acepta un resultado de OCR, subtítulos del mismo vídeo y un `SearchProfile` con una descripción o ejemplos. Usa por defecto el clasificador local de CodeHunter. Acepta también cualquier clasificador Python que implemente `Classifier`.

```python
from pathlib import Path

from codehunter.core import SearchProfile, scan, settings
from codehunter.multimodal import search_text_observations
from codehunter.subtitles import extract_subtitles

profile = SearchProfile.from_mapping({"description": "Busca código cerca de café verde"})
result = scan("video.mkv", Path("evidence"), settings({"kind": "text"}))
matches = search_text_observations(result, extract_subtitles("video.mkv"), profile)
```

La relevancia refleja coincidencias con la descripción o los ejemplos. Cuando el texto de un subtítulo mejora la relevancia de una detección, el resultado incluye la referencia al subtítulo visible en su fotograma de evidencia. El OCR conserva su texto, confianza, PTS y PNG. La consulta conserva también las observaciones con relevancia cero o sin tiempo. Esta API está disponible para pruebas desde Python.

En Workspace puedes activar **Leer subtítulos de texto** y **Examinar la pista de audio** desde Motores para un archivo o descarga completa. Los subtítulos aparecen en el análisis y permiten saltar a su marca de tiempo cuando el navegador puede reproducir la fuente. Con Búsqueda inteligente, una aparición OCR también muestra el subtítulo que aportó contexto a su fotograma. La vista de audio muestra la frecuencia y el recuento de muestras por canal de la primera pista. El JSON conserva las marcas de sus bloques inicial y final y los datos de pista.

La lectura acepta hasta 12.000 entradas de subtítulo y 2 MiB de texto por trabajo. El cruce con OCR se omite si los pares posibles superan dos millones. En estos casos Workspace muestra el límite y conserva los resultados de OCR. El streaming conserva las evidencias del OCR. La lectura conjunta de las pistas de streaming queda pendiente de un demultiplexor común.
