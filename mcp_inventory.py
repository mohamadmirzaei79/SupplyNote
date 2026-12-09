"""Run the SupplyNote inventory tool over MCP stdio."""
import os

import httpx
from mcp.server.fastmcp import FastMCP
from pydantic import BaseModel

server = FastMCP("SupplyNote inventory")


class InventoryAnswer(BaseModel):
    text: str
    context: str | None
    sources: list[str]


@server.tool()
async def ask_inventory(question: str, context: str | None = None) -> InventoryAnswer:
    """Ask about ERP stock, demand or receipts. Pass the previous result's SKU for a follow-up."""
    endpoint = os.getenv("SUPPLYNOTE_URL", "http://127.0.0.1:8080").rstrip("/")
    async with httpx.AsyncClient(timeout=12, trust_env=False) as client:
        response = await client.post(endpoint + "/api/ask", json={"question": question, "context": context})
        response.raise_for_status()
        result = response.json()
    return InventoryAnswer.model_validate(result)


if __name__ == "__main__":
    server.run(transport="stdio")
