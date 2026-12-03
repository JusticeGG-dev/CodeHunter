# API local, SDK y MCP

Inicia Workspace con `python -m codehunter.web`. Su API HTTP local usa `http://127.0.0.1:8879` por defecto. El SDK Python permite cargar un archivo, solicitar una fuente HTTPS autorizada, consultar el estado, obtener resultados y recuperar el PNG original.

```python
from codehunter.sdk import Client

workspace = Client()
job = workspace.upload("video.mp4", kind="intelligent", profile={"description": "Busca café"})
for status in workspace.watch(job):
    print(status["state"])
result = workspace.get_results(job)
if result["detections"]:
    original_png = workspace.get_evidence(job, result["detections"][0]["image"])
```

La consulta `watch()` entrega cambios del estado actual. `list_events(job, after=cursor)` repite las transiciones guardadas, también tras reiniciar Workspace. Conserva el `next_after` recibido para continuar desde ese punto. Los trabajos anteriores aportan los eventos que se hayan registrado desde la actualización. El estado temporal `cancelling` se consulta en el estado actual. La cancelación confirmada se registra como `cancelled`. Las suscripciones remotas para trabajos quedan pendientes. Los monitores HLS locales tienen sus propios recursos.

| Método y ruta | Función |
| --- | --- |
| `GET /jobs` | Listar trabajos |
| `GET /jobs/{id}` | Consultar estado y configuración |
| `GET /jobs/{id}/events?after=0` | Repetir transiciones de estado a partir de un cursor |
| `GET /live` | Ver estado guardado de los monitores configurados en Workspace |
| `GET /live/{id}/events?after=0` | Repetir lotes de adquisición retenidos |
| `GET /jobs/{id}/results` | Obtener resultados y observaciones |
| `GET /jobs/{id}/frames/{name}` | Leer el PNG de evidencia |
| `POST /jobs/file` | Importar los bytes de un archivo |
| `POST /jobs/url` | Solicitar una fuente HTTPS con `authorized: true` |
| `POST /jobs/{id}/cancel` | Cancelar un trabajo |

El SDK obtiene el token local para las peticiones `POST` y limita las respuestas a 32 MiB. `import_url()` exige confirmar el permiso antes de enviar la petición.

## Servidor MCP local

```sh
python -m pip install '.[mcp]'
python -m codehunter.mcp --origin http://127.0.0.1:8879
```

Configura un cliente MCP compatible con stdio para ejecutar ese comando con su Python y el servidor de Workspace ya iniciado. MCP expone `list_jobs`, `get_job`, `get_job_events`, `get_results` y `get_evidence`. Las listas de trabajos y detecciones usan `limit` y `offset`, y devuelven el total. `get_job_events` usa el cursor `after`. La evidencia es el PNG original de hasta 8 MiB. Usa el SDK Python para crear trabajos o importar fuentes y para recuperar PNG más grandes. [SDK oficial de MCP](https://github.com/modelcontextprotocol/python-sdk)

Para monitores inscritos con `--monitor`, el SDK ofrece `list_live_sources()` y `list_live_events(source_id, after=cursor)`. Sus equivalentes MCP son `list_live_sources` y `get_live_events`. Conserva el `next_after` recibido para la siguiente consulta. Los dos leen eventos del registro local sin iniciar adquisición. [Configuración de Directos](hls.md)

La lectura de directos entrega 32 eventos por defecto y admite `limit` de 1 a 64. `wait_ms` permite esperar hasta 10.000 ms por el siguiente lote confirmado y devuelve `closed` cuando indicas una espera. Si el primer evento disponible es posterior a `after + 1`, la respuesta incluye `history_gap`. Hasta ocho consultas locales pueden esperar simultáneamente. Una consulta adicional recibe HTTP 429 y puede repetirse. Esta entrega local mide la espera desde que el monitor guarda el lote. El tiempo de adquisición y análisis del medio se mide aparte.

En un control loopback de seis lotes, la espera entre confirmación de SQLite y recepción del SDK tuvo una mediana de 95,4 ms y un máximo de 103,5 ms. Incluye la consulta local del servidor y la respuesta HTTP. [Datos del control](mediciones/wave-6-eventos-locales.json)

### Gestión optativa de análisis por MCP

MCP expone herramientas de consulta por defecto. Para conceder acceso adicional, quien ejecuta CodeHunter puede preparar un JSON local con hasta 16 alias y sus URLs directas HTTPS autorizadas. Cada alias identifica una fuente exacta y la lista de MCP devuelve los alias. Elige un archivo de configuración acorde con los permisos de la máquina y conserva allí cualquier URL firmada.

```json
{"grabacion-propia":"https://example.invalid/media.m3u8"}
```

```sh
python -m codehunter.mcp --origin http://127.0.0.1:8879 --allowed-sources fuentes.json --max-submissions 4
```

`submit_analysis` exige un alias y `authorized: true` en cada llamada. Crea un trabajo en streaming limitado al origen HTTPS del alias y requiere Workspace con soporte para esta ruta. Acepta `vision`, `paddle` o `hybrid` como motor. Usa `get_job_events` para seguirlo y `get_results` para recuperar las detecciones. El límite cuenta los intentos de envío en la sesión, incluidos los casos en que se pierde la respuesta de Workspace. Con `--allow-cancel`, `cancel_analysis` se limita a trabajos creados por la misma sesión y exige su propia confirmación. Las anotaciones MCP identifican qué herramientas consultan, crean o cancelan trabajos.
