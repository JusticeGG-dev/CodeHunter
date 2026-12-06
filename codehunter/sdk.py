"""Python client for CodeHunter's local workspace API."""
import http.client
import json
import os
import re
import time
from pathlib import Path
from urllib.parse import quote, urlencode, urlsplit

from .acquisition import MAX_SOURCE


MAX_RESPONSE = 32 * 1024**2
TERMINAL_STATES = {"done", "failed", "cancelled", "paused"}


class WorkspaceError(RuntimeError):
    def __init__(self, status, message):
        super().__init__(message)
        self.status = status


class Client:
    def __init__(self, origin="http://127.0.0.1:8879", *, timeout=30):
        endpoint = urlsplit(origin)
        if (endpoint.scheme != "http" or endpoint.hostname != "127.0.0.1" or
                endpoint.username is not None or endpoint.path not in ("", "/") or endpoint.query or endpoint.fragment):
            raise ValueError("El SDK se conecta al servidor local en http://127.0.0.1:puerto.")
        self.port = endpoint.port if endpoint.port is not None else 80
        if not self.port or not 0 < timeout <= 600:
            raise ValueError("Selecciona un puerto y un plazo de conexión válidos.")
        self.timeout = timeout

    def _request(self, method, path, *, body=None, headers=None, raw=False):
        headers = {} if headers is None else headers.copy()
        if method == "POST":
            headers["X-CodeHunter-Token"] = self._request("GET", "/session")["token"]
        connection = http.client.HTTPConnection("127.0.0.1", self.port, timeout=self.timeout)
        try:
            connection.request(method, path, body=body, headers=headers)
            response = connection.getresponse()
            payload = response.read(MAX_RESPONSE + 1)
            if len(payload) > MAX_RESPONSE:
                raise WorkspaceError(response.status, "La respuesta supera el límite de 32 MiB del cliente.")
            if not 200 <= response.status < 300:
                try:
                    message = json.loads(payload).get("error", response.reason)
                except (ValueError, AttributeError):
                    message = response.reason
                raise WorkspaceError(response.status, message)
            return payload if raw else json.loads(payload)
        finally:
            connection.close()

    @staticmethod
    def _job_path(job_id):
        if not isinstance(job_id, str) or not re.fullmatch(r"[a-f0-9]{32}", job_id):
            raise ValueError("Selecciona un ID de trabajo de CodeHunter válido.")
        return f"/jobs/{job_id}"

    def list_jobs(self):
        return self._request("GET", "/jobs")

    def get_job(self, job_id):
        return self._request("GET", self._job_path(job_id))

    def get_results(self, job_id):
        return self._request("GET", self._job_path(job_id) + "/results")

    def list_events(self, job_id, *, after=0):
        """Replay persisted job state transitions after the last received cursor."""
        if type(after) is not int or not 0 <= after < 10**14:
            raise ValueError("El cursor de eventos debe ser un entero no negativo.")
        return self._request("GET", self._job_path(job_id) + f"/events?after={after}")

    def list_live_sources(self):
        return self._request("GET", "/live")

    def list_live_events(self, source_id, *, after=0, limit=32, wait_ms=0):
        if not isinstance(source_id, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", source_id):
            raise ValueError("Selecciona un identificador de directo configurado en Workspace.")
        if type(after) is not int or not 0 <= after < 10**14:
            raise ValueError("El cursor de eventos debe ser un entero no negativo.")
        if type(limit) is not int or not 1 <= limit <= 64 or type(wait_ms) is not int or not 0 <= wait_ms <= 10_000:
            raise ValueError("Elige de 1 a 64 eventos y un máximo de 10.000 ms de espera.")
        return self._request("GET", f"/live/{source_id}/events?after={after}&limit={limit}&wait_ms={wait_ms}")

    def get_evidence(self, job_id, image):
        if not isinstance(image, str) or not re.fullmatch(r"[0-9]+\.png", image):
            raise ValueError("Usa el nombre PNG que figura en el resultado del trabajo.")
        return self._request("GET", self._job_path(job_id) + f"/frames/{image}", raw=True)

    def upload(self, path, *, profile=None, **options):
        source = Path(path)
        if isinstance(options.get("modalities"), (list, tuple)):
            options["modalities"] = ",".join(options["modalities"])
        options = {name: str(value).lower() if isinstance(value, bool) else value for name, value in options.items()}
        query = urlencode({**options, "name": source.name})
        with source.open("rb") as video:
            size = os.fstat(video.fileno()).st_size
            if not 0 < size <= MAX_SOURCE:
                raise ValueError("Selecciona un archivo de vídeo de hasta 8 GiB.")
            headers = {"Content-Length": str(size), "Content-Type": "application/octet-stream"}
            if profile is not None:
                headers["X-CodeHunter-Search-Profile"] = quote(json.dumps(profile, ensure_ascii=False))
            return self._request("POST", f"/jobs/file?{query}", body=video, headers=headers)["id"]

    def import_url(self, url, *, authorized, acquisition="stream", source_type="direct", same_origin=False, **options):
        if authorized is not True:
            raise ValueError("Confirma el permiso para acceder a la fuente y analizarla.")
        body = json.dumps({**options, "url": url, "authorized": True,
                           "acquisition": acquisition, "source_type": source_type}).encode()
        path = "/jobs/url/same-origin" if same_origin else "/jobs/url"
        return self._request("POST", path, body=body, headers={"Content-Type": "application/json"})["id"]

    def cancel(self, job_id):
        return self._request("POST", self._job_path(job_id) + "/cancel", body=b"{}")

    def watch(self, job_id, *, interval=0.5, deadline_seconds=300):
        """Yield changed job snapshots until completion or the polling deadline."""
        if not 0.1 <= interval <= 30 or not 0 < deadline_seconds:
            raise ValueError("Selecciona un intervalo de consulta de 0,1 a 30 segundos y un plazo positivo.")
        deadline = time.monotonic() + deadline_seconds
        previous = None
        while time.monotonic() < deadline:
            job = self.get_job(job_id)
            if job != previous:
                yield job
                previous = job
            if job["state"] in TERMINAL_STATES:
                return
            time.sleep(max(0, min(interval, deadline - time.monotonic())))
        raise TimeoutError("El trabajo sigue en curso al finalizar el plazo de consulta.")
