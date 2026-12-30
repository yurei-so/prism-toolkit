# Prism Toolkit

A local Minecraft Prism Launcher MCP server. It lists instances, lists files and
folders, reads UTF-8 text, and creates or replaces UTF-8 text files.

Install with Python 3.10 or later from this repository.

```sh
python -m pip install .
```

Configure your MCP client to launch the server over stdio. This example limits
access to instances in the Prism group named `Development`.

```json
{
  "mcpServers": {
    "prism": {
      "command": "prism-toolkit",
      "args": ["--prism-root", "/path/to/PrismLauncher", "--group", "Development"]
    }
  }
}
```

Use the launcher data directory that contains `instances`. You can omit
`--prism-root` for the standard per-user install or set it explicitly for a
portable or sandboxed install. Use the installed executable's absolute path if
your MCP client's PATH differs from your shell's.

Use `--instance MyPack` to restrict access to one instance by its exact folder ID.
When both flags are set, the instance must also belong to the specified group.
Omit both flags to access all instances under the configured launcher root.
Group names match exactly. The server uses `instgroups.json` in the launcher root,
with a fallback to `instances/instgroups.json` for older layouts.

| MCP tool | Arguments |
| --- | --- |
| `list_instances` | No arguments. Returns the allowed instance IDs. |
| `browse_instances` | Optional `query`. Search by display name or folder ID and see groups, Minecraft version, and mod loaders. |
| `browse_mods` | `instance_id`, optional `query` (filename, mod ID, or display name), optional `enabled` filter. |
| `list_files` | `instance_id`, optional `path` (defaults to the instance root). |
| `read_text` | `instance_id`, `path`. |
| `write_text` | `instance_id`, `path`, `content`, optional `overwrite` (defaults to false). |

Paths are relative to the instance folder and use forward slashes, for example
`minecraft/config/example.toml`. File operations reject linked paths and
traversal. Reads and writes are capped at 1 MiB. Parent directories must already
exist. Writes publish the complete file at once, and replacing an existing file
requires `overwrite: true`.

Run the integration test with `python -m unittest discover -s tests`.

The browser returns the folder `id` to pass to the file tools. If instance
metadata is missing or unreadable, the display name falls back to the folder ID,
the Minecraft version is null, and unavailable loader versions are omitted.


`browse_mods` lists installed `.jar` and `.jar.disabled` files under the
instance's game mods directory. It returns the instance-relative path, enabled
status, and any readable Fabric, Quilt, Forge, or NeoForge manifest records.
Each file can declare multiple mods. Files without readable supported manifests
still appear by filename. This tool reads metadata from archives without
extracting or running them.

## Mod downloads

Add `--allow-downloads` to the MCP server arguments to enable
`download_mod(instance_id, url, filename, sha256=None)`. The tool is unavailable
by default. It accepts direct HTTPS JAR URLs on `cdn.modrinth.com`,
`edge.forgecdn.net`, or `mediafilez.forgecdn.net`, with a 128 MiB limit.
Redirects are rejected. Downloads go into the selected in-scope instance's
existing mods directory, and an existing file is never replaced. Pass a trusted
SHA-256 digest when available. The server checks that the file is a ZIP-based
JAR before publishing it.
