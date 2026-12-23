# Changelog

## v0.4.0 Alpha 3 · candidato

### Workspace

- Cola y Ajustes muestran la memoria, la CPU y el perfil de recursos. Los perfiles Eco, Balanced, Performance y Custom limitan los trabajadores, la caché y la memoria.
- Un trabajo con vídeo local se puede pausar y reanudar. La reanudación analiza el vídeo desde el principio y conserva aparte las evidencias del intento pausado.
- Con falta de memoria, los trabajos esperan en cola o se pausan y conservan su evidencia. Ante el primer aviso de presión del sistema, el perfil predeterminado sigue trabajando con la preparación reducida. Los demás perfiles pausan.
- Laboratorio muestra informes locales de rendimiento cargados con `--benchmark-report`.
- Al ordenar por relevancia, cada código abre su aparición con mejor contexto. Las demás apariciones siguen disponibles.

### Análisis y herramientas

- Apple Vision reutiliza la memoria de los fotogramas. Antes crecía con cada uno hasta pausar los trabajos largos o seguidos.
- El diagnóstico de hardware informa de los motores OCR comprobados en el equipo.
- El repositorio incluye corpus y programas de medición para v0.5. Los modos adaptativos y por regiones son experimentos de laboratorio y Workspace no los usa.

### Limitaciones conocidas

- La pausa se comprueba entre fotogramas. Una llamada de OCR en curso termina antes de pausar. Un streaming pausado requiere una adquisición nueva.
- En macOS, el uso de GPU y la temperatura aparecen sin medición.
- El OCR puede perder texto difícil visible en un solo fotograma. Los 60–120 FPS sostenidos siguen en investigación.
- Siguen pendientes la validación de un directo externo con las tres rendiciones HLS, el chat de Twitch y la incidencia de importación URL #10.

## v0.4.0 Alpha 2 · candidato correctivo

- El reproductor sincroniza WebVTT y los saltos con la presentación del MP4, incluidos desplazamientos y listas de edición. Los trabajos anteriores se pueden abrir con sus PTS, resultados y PNG originales.
- En POSIX, el notificador restringe a su propietario el acceso a la base SQLite de entrega y a sus archivos auxiliares, también al reabrir una base existente.
- La guía HLS confirma la disponibilidad optativa de avisos HTTPS para destinos autorizados. El chat sigue en validación experimental.

## v0.4.0 Alpha 1 · candidato

### Workspace

- Ajustes guarda el tema y la preferencia de subtítulos en el navegador. Integraciones muestra la dirección local para el SDK, la disponibilidad de MCP y los monitores HLS configurados.
- El reproductor ofrece las pistas de subtítulos de texto extraídas de vídeos compatibles, sincronizadas con el vídeo. Se conservan las marcas originales y la evidencia del análisis.
- Inicio, Historial, Cola, Análisis, Perfiles, Motores y Directos mantienen la navegación por teclado. Perfiles usa colores con contraste comprobado en ambos temas.

### Análisis, fuentes y acceso

- Intelligent Search reduce la prioridad del texto en contextos explícitamente negativos y conserva las apariciones originales.
- En HLS con rendiciones separadas, el monitor conserva cursores por pista y puede pasar a la siguiente época si las tres listas y sus relojes la verifican. Guarda cada lote y la frontera en una única transacción.
- Los alias MCP se limitan a su origen HTTPS autorizado. El monitor restringe sus archivos nuevos o reabiertos a su propietario en POSIX.
- Los avisos HTTPS opcionales conservan el cursor de entrega y un identificador de deduplicación. Los perfiles y los motores principales siguen funcionando en local.

### Limitaciones conocidas

- El reconocimiento de objetos, las referencias visuales y la transcripción local siguen en evaluación. Twitch sigue en borrador y exige validación con un canal autorizado.
- El cruce de época HLS se verificó con un servidor HTTPS de prueba y rendiciones controladas. La validación en un directo externo autorizado con las tres rendiciones está pendiente. Las fronteras ambiguas detienen el monitor en el último lote confirmado.
- El rendimiento de 60–120 FPS sostenidos sigue en investigación. Para comparar motores o ajustes, usa el recorrido exhaustivo, el mismo corpus anotado y la evidencia original.
- Los subtítulos del reproductor requieren una ruta de vídeo reproducible por el navegador y una pista de texto extraída. Los formatos que conserva el motor de análisis pueden superar los formatos que reproduce el navegador.
- La incidencia original de importación URL #10 continúa abierta.

[Instalación, diagnóstico y actualización](docs/workspace-portable.md) · [Matriz de auditoría](docs/pre-release-audit.md)
