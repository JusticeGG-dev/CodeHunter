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

La consulta `watch()` entrega cambios del estado actual. `list_events(job, after=cursor)` repite las transiciones guardadas, también tras reiniciar Workspace. Conserva el `next_after` recibido para continuar desde ese punto. Los trabajos anteriores aportan los eventos que se hayan registrado desde la actualización. El estado temporal `cancelling` se consulta en el estado actual. La cancelación confirmada se registra como `cancelled`. Las suscripciones y los monitores persistentes de fuentes siguen pendientes.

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
