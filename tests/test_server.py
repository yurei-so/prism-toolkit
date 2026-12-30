import json
import sys
import tempfile
import unittest
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ServerTest(unittest.IsolatedAsyncioTestCase):
    async def test_scoped_stdio_file_operations(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            instances = root / "instances"
            for name in ("Dev", "OtherDev", "Survival"):
                directory = instances / name
                directory.mkdir(parents=True)
                (directory / "instance.cfg").touch()

            (instances / "instgroups.json").write_text(
                json.dumps({"groups": {"Development": {"instances": ["Dev", "OtherDev"]}}}),
                encoding="utf-8",
            )
            args = [
                "-c", "from prism_toolkit.server import main; main()",
                "--prism-root", str(root), "--group", "Development", "--instance", "Dev",
            ]
            parameters = StdioServerParameters(command=sys.executable, args=args)
            async with stdio_client(parameters) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    result = await client.call_tool("list_instances", {})
                    self.assertEqual(result.structuredContent, {"result": [{"id": "Dev"}]})
                    file = {"instance_id": "Dev", "path": "notes.txt"}
                    for excluded in ("OtherDev", "Survival"):
                        denied = await client.call_tool("list_files", {"instance_id": excluded})
                        self.assertTrue(denied.isError)
                    denied = await client.call_tool(
                        "write_text", {**file, "path": "../outside.txt", "content": "outside"}
                    )
                    self.assertTrue(denied.isError)
                    created = await client.call_tool("write_text", {**file, "content": "first"})
                    self.assertFalse(created.isError, created.content)
                    duplicate = await client.call_tool("write_text", {**file, "content": "second"})
                    self.assertTrue(duplicate.isError)
                    replaced = await client.call_tool(
                        "write_text", {**file, "content": "updated\r\n", "overwrite": True}
                    )
                    self.assertFalse(replaced.isError, replaced.content)
                    read = await client.call_tool("read_text", file)
                    self.assertEqual(read.structuredContent, {"result": "updated\r\n"})
                    listing = await client.call_tool("list_files", {"instance_id": "Dev"})
                    self.assertIn(
                        {"name": "notes.txt", "type": "file"}, listing.structuredContent["result"]
                    )
                    (instances / "instgroups.json").write_text(
                        '{"groups":{"Development":{"instances":["OtherDev"]}}}', encoding="utf-8"
                    )
                    revoked = await client.call_tool("read_text", file)
                    self.assertTrue(revoked.isError)
