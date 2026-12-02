"""Read CodeHunter jobs through a local MCP stdio server."""
import argparse
from typing import Any

from .sdk import Client


def build_server(client):
    from mcp.server.fastmcp import FastMCP, Image
    from mcp.types import ToolAnnotations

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
    def get_live_events(source_id: str, after: int = 0) -> dict[str, Any]:
        """Replay retained acquisition batches from a configured local HLS monitor."""
        return client.list_live_events(source_id, after=after)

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

    return server


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--origin", default="http://127.0.0.1:8879")
    args = parser.parse_args()
    try:
        server = build_server(Client(args.origin))
    except ImportError:
        parser.error("Instala la dependencia opcional con pip install '.[mcp]'.")
    except ValueError as error:
        parser.error(str(error))
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
