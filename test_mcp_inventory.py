"""Exercise an MCP client and the real inventory API with the bundled snapshot."""
import os
from pathlib import Path
import socket
import subprocess
import sys
import time
import unittest

import httpx
from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).parent.resolve()


class InventoryToolTest(unittest.IsolatedAsyncioTestCase):
    async def test_followup_cites_receipt(self):
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
        url = f"http://127.0.0.1:{port}"
        env = {**os.environ, "PORT": str(port), "HOST": "127.0.0.1",
               "ERP_SNAPSHOT": str(ROOT / "erp.json"), "SUPPLYNOTE_PIPELINE_URL": ""}
        api = subprocess.Popen(["node", str(ROOT / "server.mjs")], env=env)
        try:
            with httpx.Client(trust_env=False) as http:
                for _ in range(50):
                    try:
                        http.get(url + "/api/snapshot").raise_for_status()
                        break
                    except httpx.ConnectError:
                        time.sleep(.1)
            params = StdioServerParameters(command=sys.executable, args=[str(ROOT / "mcp_inventory.py")],
                                           env={"SUPPLYNOTE_URL": url})
            async with stdio_client(params) as streams, ClientSession(*streams) as client:
                await client.initialize()
                first = await client.call_tool("ask_inventory", {"question": "Which items will run short?"})
                self.assertFalse(first.isError, first.content)
                followup = await client.call_tool("ask_inventory", {
                    "question": "When does it arrive?", "context": first.structuredContent["context"]})
                self.assertFalse(followup.isError, followup.content)
                self.assertEqual(followup.structuredContent["sources"], ["PO-1083"])
        finally:
            api.terminate()
            api.wait(timeout=10)
