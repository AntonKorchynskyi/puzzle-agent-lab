"""Client side of the lab's MCP tool server, shared by the designer and the reviewer."""

import asyncio
from contextlib import asynccontextmanager

from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client
from mcp.types import TextContent

from app.settings import setting


def first_cause(error: BaseException) -> BaseException:
    """Task groups wrap transport failures. Report the underlying one."""
    while isinstance(error, BaseExceptionGroup) and error.exceptions:
        error = error.exceptions[0]
    return error


def describe(error: BaseException) -> str:
    """A short reason for the run timeline. Callers sanitize provider errors before they get here."""
    error = first_cause(error)
    text = " ".join(str(error).split())
    return (text or type(error).__name__)[:300]


@asynccontextmanager
async def mcp_session():
    async with streamable_http_client(setting("LAB_MCP_URL", "http://127.0.0.1:8012/mcp")) as (reader, writer, _):
        async with ClientSession(reader, writer) as session:
            await session.initialize()
            yield session


async def call_tool(name: str, arguments: dict) -> dict:
    """Return a tool's structured result or raise with the server's error text."""
    try:
        async with asyncio.timeout(90):
            async with mcp_session() as session:
                result = await session.call_tool(name, arguments)
    except BaseExceptionGroup as group:
        raise first_cause(group) from group
    if result.isError:
        reason = " ".join(part.text for part in result.content if isinstance(part, TextContent))
        raise RuntimeError(f"MCP {name} returned an error: {reason or 'no details'}")
    if not isinstance(result.structuredContent, dict):
        raise RuntimeError(f"MCP {name} returned no structured evidence.")
    return result.structuredContent
