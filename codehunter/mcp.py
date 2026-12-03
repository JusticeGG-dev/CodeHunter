"""Access CodeHunter jobs through a local MCP stdio server."""
import argparse
import json
import re
from pathlib import Path
from threading import Lock
from typing import Any

from .acquisition import https_url
from .sdk import Client


MAX_SOURCE_LIST_BYTES = 64 * 1024
MAX_AUTHORIZED_SOURCES = 16


def load_sources(path):
    with path.open("rb") as file:
        data = file.read(MAX_SOURCE_LIST_BYTES + 1)
    if len(data) > MAX_SOURCE_LIST_BYTES:
        raise ValueError("El archivo de fuentes supera 64 KiB.")
    def unique_object(items):
        value = dict(items)
        if len(value) != len(items):
            raise ValueError
        return value

    try:
        sources = json.loads(data, object_pairs_hook=unique_object)
        if not isinstance(sources, dict) or not 1 <= len(sources) <= MAX_AUTHORIZED_SOURCES:
            raise ValueError
        for alias, url in sources.items():
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}", alias) or not isinstance(url, str):
                raise ValueError
            https_url(url)
    except ValueError:
        raise ValueError("Configura entre 1 y 16 alias únicos con direcciones HTTPS válidas.") from None
    return sources


class AnalysisAccess:
    def __init__(self, client, sources, *, max_submissions, allow_cancel):
        self.client = client
        self.sources = dict(sources)
        self.remaining = max_submissions
        self.allow_cancel = allow_cancel
        self.jobs = set()
        self.lock = Lock()

    def list_sources(self):
        with self.lock:
            return {"source_ids": sorted(self.sources), "submissions_remaining": self.remaining,
                    "cancel_own_jobs": self.allow_cancel}

    def submit(self, source_id, authorized, engine):
        if authorized is not True or source_id not in self.sources:
            raise ValueError("Confirma el permiso de una fuente de la lista local.")
        if engine not in {"vision", "paddle", "hybrid"}:
            raise ValueError("Elige vision, paddle o hybrid.")
        with self.lock:
            if not self.remaining:
                raise ValueError("Se agotó el límite de envíos de esta sesión MCP.")
            # Retain this reservation if the transport fails after submission.
            self.remaining -= 1
        identifier = self.client.import_url(self.sources[source_id], authorized=True, acquisition="stream",
                                            source_type="direct", same_origin=True, engines=engine)
        with self.lock:
            self.jobs.add(identifier)
        return {"job_id": identifier}

    def cancel(self, job_id, authorized):
        with self.lock:
            if not (authorized is True and self.allow_cancel and job_id in self.jobs):
                raise ValueError("Solo puedes cancelar un trabajo creado por esta sesión y con confirmación explícita.")
        return self.client.cancel(job_id)


def build_server(client, access=None):
    from mcp.server.fastmcp import FastMCP, Image
    from mcp.types import ToolAnnotations
    from pydantic import StrictBool

    server = FastMCP("CodeHunter")
    readonly = ToolAnnotations(readOnlyHint=True, destructiveHint=False, openWorldHint=False)

    def page(records, limit, offset):
        if not 1 <= limit <= 100 or offset < 0:
            raise ValueError("El límite debe ser de 1 a 100 y el desplazamiento debe ser positivo o cero.")
        return {"total": len(records), "offset": offset, "items": records[offset:offset + limit]}

    @server.tool(annotations=readonly, structured_output=True)
    def list_jobs(limit: int = 20, offset: int = 0) -> dict[str, Any]:
        """List saved and active jobs in the local CodeHunter workspace."""
        return page(client.list_jobs(), limit, offset)

    @server.tool(annotations=readonly, structured_output=True)
    def get_job(job_id: str) -> dict[str, Any]:
        """Read the state and configuration of one local job."""
        return client.get_job(job_id)

    @server.tool(annotations=readonly, structured_output=True)
    def get_job_events(job_id: str, after: int = 0) -> dict[str, Any]:
        """Replay persisted Workspace state transitions after a known cursor."""
        return client.list_events(job_id, after=after)

    @server.tool(annotations=readonly, structured_output=True)
    def list_live_sources() -> dict[str, Any]:
        """List configured local HLS acquisition monitors and their latest persisted state."""
        return {"items": client.list_live_sources()}

    @server.tool(annotations=readonly, structured_output=True)
    def get_live_events(source_id: str, after: int = 0, limit: int = 32, wait_ms: int = 0) -> dict[str, Any]:
        """Replay retained batches or wait up to ten seconds for new events from a local monitor."""
        return client.list_live_events(source_id, after=after, limit=limit, wait_ms=wait_ms)

    @server.tool(annotations=readonly, structured_output=True)
    def get_results(job_id: str, limit: int = 30, offset: int = 0) -> dict[str, Any]:
        """Read a page of original OCR detections and summary counts."""
        result = client.get_results(job_id)
        return {"analyzed": result["analyzed"], "decoded": result["decoded"],
                "multimodal_states": {name: details["state"] for name, details in result.get("multimodal", {}).items()},
                "detections": page(result["detections"], limit, offset)}

    @server.tool(annotations=readonly)
    def get_evidence(job_id: str, image: str) -> Image:
        """Return the original PNG named in a local analysis result."""
        image_bytes = client.get_evidence(job_id, image)
        if len(image_bytes) > 8 * 1024**2:
            raise ValueError("El PNG supera 8 MiB. Usa el SDK Python para obtener esta evidencia.")
        return Image(data=image_bytes, format="png")

    if access is not None:
        @server.tool(annotations=readonly, structured_output=True)
        def list_authorized_sources() -> dict[str, Any]:
            """List configured source aliases and the remaining session budget."""
            return access.list_sources()

        mutation = ToolAnnotations(readOnlyHint=False, destructiveHint=False, idempotentHint=False, openWorldHint=True)

        @server.tool(annotations=mutation, structured_output=True)
        def submit_analysis(source_id: str, authorized: StrictBool, engine: str = "vision") -> dict[str, Any]:
            """Start streaming OCR for one authorized alias. Use get_job or get_job_events to follow it."""
            return access.submit(source_id, authorized, engine)

        if access.allow_cancel:
            cancellation = ToolAnnotations(readOnlyHint=False, destructiveHint=True, idempotentHint=True, openWorldHint=False)

            @server.tool(annotations=cancellation, structured_output=True)
            def cancel_analysis(job_id: str, authorized: StrictBool) -> dict[str, Any]:
                """Cancel an analysis explicitly authorized and submitted by this MCP session."""
                return access.cancel(job_id, authorized)

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:8879")
    parser.add_argument("--allowed-sources", type=Path, help="Archivo JSON local con alias y URLs autorizadas.")
    parser.add_argument("--max-submissions", type=int, choices=range(1, 17), default=4)
    parser.add_argument("--allow-cancel", action="store_true", help="Permite cancelar trabajos de esta sesión.")
    args = parser.parse_args()
    try:
        client = Client(args.origin)
        access = None
        if args.allowed_sources is not None:
            access = AnalysisAccess(client, load_sources(args.allowed_sources), max_submissions=args.max_submissions,
                                    allow_cancel=args.allow_cancel)
        elif args.allow_cancel:
            parser.error("Configura --allowed-sources para habilitar la cancelación.")
        server = build_server(client, access)
    except ImportError:
        parser.error("Instala la dependencia opcional con pip install '.[mcp]'.")
    except (ValueError, OSError) as error:
        parser.error(str(error))
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
