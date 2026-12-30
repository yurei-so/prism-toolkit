import json
import sys
import tempfile
import unittest
from pathlib import Path
from zipfile import ZipFile

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client


class ModBrowserTest(unittest.IsolatedAsyncioTestCase):
    async def test_scoped_mod_browser(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            instances = root / "instances"
            for name in ("Perf", "Excluded"):
                directory = instances / name
                directory.mkdir(parents=True)
                (directory / "instance.cfg").touch()
            (root / "instgroups.json").write_text(
                '{"groups":{"Smoke":{"instances":["Perf"]}}}', encoding="utf-8"
            )
            mods = instances / "Perf" / ".minecraft" / "mods"
            mods.mkdir(parents=True)
            with ZipFile(mods / "render.jar", "w") as archive:
                archive.writestr("fabric.mod.json", json.dumps({
                    "id": "sodium", "name": "Sodium", "version": "test",
                }))
            with ZipFile(mods / "utility.jar.disabled", "w") as archive:
                archive.writestr("META-INF/neoforge.mods.toml", '''
[[mods]]
modId = "utility"
displayName = "Utility"
version = "1"

[[mods]]
modId = "extra"
displayName = "Extra"
version = "2"
''')
            (mods / "broken.jar").write_bytes(b"incomplete")
            (mods / "notes.txt").touch()
            args = [
                "-c", "from prism_toolkit.server import main; main()",
                "--prism-root", str(root), "--group", "Smoke",
            ]
            parameters = StdioServerParameters(command=sys.executable, args=args)
            async with stdio_client(parameters) as (reader, writer):
                async with ClientSession(reader, writer) as client:
                    await client.initialize()
                    instance = await client.call_tool("browse_instances", {"query": "perf"})
                    instance_id = instance.structuredContent["result"][0]["id"]
                    result = await client.call_tool(
                        "browse_mods", {"instance_id": instance_id, "query": "SODIUM"}
                    )
                    self.assertEqual(result.structuredContent, {"result": [{
                        "filename": "render.jar",
                        "path": ".minecraft/mods/render.jar",
                        "enabled": True,
                        "mods": [{
                            "id": "sodium", "name": "Sodium", "version": "test", "loader": "Fabric",
                        }],
                    }]})
                    result = await client.call_tool("browse_mods", {"instance_id": instance_id})
                    records = result.structuredContent["result"]
                    self.assertEqual([record["filename"] for record in records], [
                        "broken.jar", "render.jar", "utility.jar.disabled",
                    ])
                    self.assertEqual(records[0]["mods"], [])
                    result = await client.call_tool(
                        "browse_mods", {"instance_id": instance_id, "enabled": False}
                    )
                    disabled, = result.structuredContent["result"]
                    self.assertFalse(disabled["enabled"])
                    self.assertEqual([mod["id"] for mod in disabled["mods"]], ["utility", "extra"])
                    denied = await client.call_tool("browse_mods", {"instance_id": "Excluded"})
                    self.assertTrue(denied.isError)
