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
