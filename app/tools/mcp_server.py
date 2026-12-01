from uuid import UUID
from typing import Any

from mcp.server.fastmcp import FastMCP

from app.settings import ROOT
from app.tools import retrieval
from app.workflow.workspace import solve_frozen

mcp = FastMCP("Puzzle lab tools", stateless_http=True, json_response=True)


@mcp.tool(structured_output=True)
def search_rules(query: str) -> dict[str, list[dict]]:
    """Retrieve ranked game rules for a design request."""
    return {"passages": retrieval.search_rules(query)}


@mcp.tool(structured_output=True)
def solve_level(run_id: str, version: str, sha256: str) -> dict[str, Any]:
    """Verify the frozen draft digest and solve that exact grid."""
    return solve_frozen(ROOT / "workspaces" / UUID(run_id).hex, version, sha256)


app = mcp.streamable_http_app()
