import hashlib
import io
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

# Serve a synthetic JAR through a controlled transport in the MCP subprocess.
MOCK_SERVER = """
import io
import sys
from pathlib import Path
from unittest.mock import patch
from prism_toolkit.server import main

payload = Path(sys.argv.pop(1)).read_bytes()

class JarResponse(io.BytesIO):
    status = 200
    headers = {"Content-Length": str(len(payload))}

with patch("prism_toolkit.downloads.build_opener") as opener:
    opener.return_value.open.side_effect = lambda *args, **kwargs: JarResponse(payload)
    main()
"""


class DownloadTest(unittest.IsolatedAsyncioTestCase):
    async def test_opt_in_scoped_download(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            for instance in ("Dev", "Excluded"):
                directory = root / "instances" / instance
                (directory / "minecraft" / "mods").mkdir(parents=True)
                (directory / "instance.cfg").touch()
            archive = io.BytesIO()
            with ZipFile(archive, "w") as jar:
                jar.writestr("fabric.mod.json", '{"id":"smoke","version":"1"}')
            payload = archive.getvalue()
            fixture = root / "fixture.jar"
            fixture.write_bytes(payload)
            args = [
                "-c", MOCK_SERVER, str(fixture), "--prism-root", temporary, "--instance", "Dev",
            ]
            request = {
                "instance_id": "Dev", "url": "https://cdn.modrinth.com/data/sample.jar",
                "filename": "smoke.jar", "sha256": hashlib.sha256(payload).hexdigest(),
            }
            disabled = StdioServerParameters(command=sys.executable, args=args)
            async with stdio_client(disabled) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    tools = await client.list_tools()
                    self.assertNotIn("download_mod", [tool.name for tool in tools.tools])
                    result = await client.call_tool("download_mod", request)
                    self.assertTrue(result.isError)

            enabled = StdioServerParameters(command=sys.executable, args=[*args, "--allow-downloads"])
            mods = root / "instances" / "Dev" / "minecraft" / "mods"
            async with stdio_client(enabled) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    tools = await client.list_tools()
                    self.assertIn("download_mod", [tool.name for tool in tools.tools])
                    for invalid in (
                        {"instance_id": "Excluded"},
                        {"filename": "../outside.jar"},
                        {"url": "https://cdn.modrinth.com@localhost/sample.jar"},
                        {"sha256": "0" * 64},
                    ):
                        with self.subTest(invalid=invalid):
                            result = await client.call_tool("download_mod", {**request, **invalid})
                            self.assertTrue(result.isError)
                            self.assertEqual(list(mods.iterdir()), [])
                    result = await client.call_tool("download_mod", request)
                    self.assertFalse(result.isError, result.content)
                    self.assertEqual(result.structuredContent, {"result": "minecraft/mods/smoke.jar"})
                    again = await client.call_tool("download_mod", request)
                    self.assertTrue(again.isError)
                    self.assertEqual((mods / "smoke.jar").read_bytes(), payload)
                    self.assertEqual(list(mods.iterdir()), [mods / "smoke.jar"])
                    listed = await client.call_tool("browse_mods", {"instance_id": "Dev"})
                    self.assertEqual(listed.structuredContent["result"][0]["mods"][0]["id"], "smoke")
