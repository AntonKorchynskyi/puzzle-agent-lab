from uuid import UUID
from typing import Any

from mcp.server.fastmcp import FastMCP
from mcp.server.transport_security import TransportSecuritySettings

from app.settings import ROOT, setting
from app.tools import retrieval
from app.workflow.workspace import solve_frozen


def transport_security() -> TransportSecuritySettings:
    """Reject DNS-rebinding requests. LAB_MCP_ALLOWED_HOSTS adds hosts such as "mcp:*" in Compose."""
    extra = [host.strip() for host in (setting("LAB_MCP_ALLOWED_HOSTS") or "").split(",") if host.strip()]
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=["127.0.0.1:*", "localhost:*", "[::1]:*", *extra],
        allowed_origins=["http://127.0.0.1:*", "http://localhost:*", "http://[::1]:*"],
    )


mcp = FastMCP("Puzzle lab tools", stateless_http=True, json_response=True, transport_security=transport_security())


@mcp.tool(structured_output=True)
def search_rules(query: str) -> dict[str, list[dict]]:
    """Retrieve ranked game rules for a design request, with the billed embedding call."""
    return retrieval.search_rules(query)


@mcp.tool(structured_output=True)
def solve_level(run_id: str, version: str, sha256: str) -> dict[str, Any]:
    """Verify the frozen draft digest and solve that exact grid."""
    return solve_frozen(ROOT / "workspaces" / UUID(run_id).hex, version, sha256)


app = mcp.streamable_http_app()
