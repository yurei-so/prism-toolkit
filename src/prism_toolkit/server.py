import argparse
import configparser
import json
import os
import re
import stat
import tempfile
from pathlib import Path, PureWindowsPath
from typing import TypedDict

from mcp.server.fastmcp import FastMCP

from .downloads import download_mod as save_download
from .mods import ModFile, browse_mod_files

MAX_TEXT_BYTES = 1024 * 1024
MOD_LOADERS = {
    "net.fabricmc.fabric-loader": "Fabric",
    "net.minecraftforge": "Forge",
    "net.neoforged": "NeoForge",
    "org.quiltmc.quilt-loader": "Quilt",
    "com.mumfrey.liteloader": "LiteLoader",
}


class ModLoader(TypedDict):
    name: str
    version: str


class InstanceSummary(TypedDict):
    id: str
    name: str
    groups: list[str]
    minecraft_version: str | None
    mod_loaders: list[ModLoader]


def read_utf8(path: Path, encoding: str = "utf-8") -> str:
    if path.resolve() != path or not path.is_file():
        raise ValueError("Expected a local regular file")
    with path.open("rb") as stream:
        content = stream.read(MAX_TEXT_BYTES + 1)
    if len(content) > MAX_TEXT_BYTES:
        raise ValueError("Text file exceeds 1 MiB")
    return content.decode(encoding)


def instance_name(directory: Path) -> str:
    try:
        text = read_utf8(directory / "instance.cfg", "utf-8-sig")
        # Older instances can have top-level keys without a section.
        config = configparser.ConfigParser(interpolation=None, strict=False)
        config.read_string("[General]\n" + text)
        name = config.get("General", "name", fallback="").strip()
        if name.startswith('"') and name.endswith('"'):
            name = name[1:-1]
        return name or directory.name
    except (OSError, ValueError, configparser.Error):
        return directory.name


def component_versions(directory: Path) -> dict[str, str]:
    try:
        pack = json.loads(read_utf8(directory / "mmc-pack.json", "utf-8-sig"))
    except (OSError, ValueError):
        return {}
    components = pack.get("components") if isinstance(pack, dict) else None
    if not isinstance(components, list):
        return {}
    return {
        component["uid"]: component["version"]
        for component in components
        if isinstance(component, dict)
        and isinstance(component.get("uid"), str)
        and isinstance(component.get("version"), str)
    }



def default_root() -> Path:
    home = Path.home()
    if os.name == "nt":
        return Path(os.environ.get("APPDATA", home / "AppData/Roaming")) / "PrismLauncher"
    if os.sys.platform == "darwin":
        return home / "Library/Application Support/PrismLauncher"
    return Path(os.environ.get("XDG_DATA_HOME", home / ".local/share")) / "PrismLauncher"


def real_directory(path: Path) -> bool:
    return path.is_dir() and path.resolve() == path


def build_server(
    root: Path,
    group: str | None = None,
    instance: str | None = None,
    *,
    allow_downloads: bool = False,
) -> FastMCP:
    instances = root.expanduser().resolve() / "instances"
    if not real_directory(instances):
        raise ValueError("Prism root must contain a local instances directory")

    def groups() -> dict[str, list[str]]:
        metadata = instances.parent / "instgroups.json"
        if not metadata.exists() and not metadata.is_symlink():
            metadata = instances / "instgroups.json"
        if not metadata.exists() and not metadata.is_symlink():
            return {}
        data = json.loads(read_utf8(metadata, "utf-8-sig"))
        entries = data.get("groups") if isinstance(data, dict) else None
        if not isinstance(entries, dict):
            raise ValueError("Invalid Prism instance group metadata")
        result = {}
        for name, entry in entries.items():
            members = entry.get("instances") if isinstance(entry, dict) else None
            if not isinstance(members, list) or not all(isinstance(item, str) for item in members):
                raise ValueError(f"Invalid membership for Prism group {name!r}")
            result[name] = members
        return result

    def allowed_instances(membership: dict[str, list[str]] | None = None) -> list[Path]:
        if membership is None:
            membership = groups() if group is not None else {}
        if group is not None and group not in membership:
            raise ValueError(f"Unknown Prism group {group!r}")
        result = []
        for directory in sorted(instances.iterdir()):
            instance_id = directory.name
            if instance is not None and instance_id != instance:
                continue
            if group is not None and instance_id not in membership[group]:
                continue
            config = directory / "instance.cfg"
            if not real_directory(directory) or config.resolve() != config or not config.is_file():
                continue
            result.append(directory)
        return result

    def target(instance_id: str, relative: str, *, allow_root: bool = False) -> Path:
        if not any(directory.name == instance_id for directory in allowed_instances()):
            raise ValueError("Instance is unavailable in the configured scope")
        if allow_root and relative == ".":
            return instances / instance_id
        parts = relative.split("/")
        if "\\" in relative or ":" in relative or any(
            not part or part in {".", ".."} or part.endswith((" ", "."))
            or PureWindowsPath(part).is_reserved() for part in parts
        ):
            raise ValueError("Use a relative, forward-slash-separated path inside the instance")
        path = instances / instance_id
        for part in parts:
            path /= part
            if path.resolve() != path:
                raise ValueError("Linked paths are unavailable")
        return path

    def mods_directory(instance_id: str) -> tuple[Path, Path]:
        instance_path = target(instance_id, ".", allow_root=True)
        modern = instance_path / "minecraft"
        game_folder = "minecraft" if modern.exists() or modern.is_symlink() else ".minecraft"
        return instance_path, target(instance_id, f"{game_folder}/mods")

    if instance is not None and not allowed_instances():
        raise ValueError(f"Instance {instance!r} is unavailable in the configured scope")
    if group is not None and instance is None:
        allowed_instances()

    server = FastMCP("prism-toolkit")

    @server.tool()
    def list_instances() -> list[dict[str, str]]:
        """List the available Prism instance folder IDs."""
        return [{"id": directory.name} for directory in allowed_instances()]

    @server.tool()
    def browse_instances(query: str = "") -> list[InstanceSummary]:
        """Browse scoped instances and their groups, Minecraft versions and mod loaders.

        Query matches part of the folder ID or display name, ignoring case.
        Use the returned ID with the file tools.
        """
        membership = groups()
        wanted = query.strip().casefold()
        result: list[InstanceSummary] = []
        for directory in allowed_instances(membership):
            name = instance_name(directory)
            if wanted not in directory.name.casefold() and wanted not in name.casefold():
                continue
            versions = component_versions(directory)
            result.append({
                "id": directory.name,
                "name": name,
                "groups": sorted(key for key, members in membership.items() if directory.name in members),
                "minecraft_version": versions.get("net.minecraft"),
                "mod_loaders": [
                    {"name": label, "version": versions[uid]}
                    for uid, label in MOD_LOADERS.items()
                    if uid in versions
                ],
            })
        return result

    @server.tool()
    def browse_mods(
        instance_id: str, query: str = "", enabled: bool | None = None
    ) -> list[ModFile]:
        """Browse mod JARs in a scoped instance, including disabled JARs.

        Search by filename, mod ID, or display name, ignoring case.
        Filter by enabled status with true or false, or omit it to see both.
        """
        instance_path, directory = mods_directory(instance_id)
        return browse_mod_files(directory, instance_path, query, enabled)

    @server.tool()
    def list_files(instance_id: str, path: str = ".") -> list[dict[str, str]]:
        """List immediate files and folders at an instance-relative path."""
        directory = target(instance_id, path, allow_root=True)
        entries = []
        for child in sorted(directory.iterdir()):
            if child.resolve() != child:
                continue
            if child.is_dir():
                entries.append({"name": child.name, "type": "directory"})
            elif child.is_file():
                entries.append({"name": child.name, "type": "file"})
        return entries

    @server.tool()
    def read_text(instance_id: str, path: str) -> str:
        """Read a UTF-8 text file up to 1 MiB from the selected instance."""
        return read_utf8(target(instance_id, path))

    @server.tool()
    def write_text(instance_id: str, path: str, content: str, overwrite: bool = False) -> str:
        """Write UTF-8 text up to 1 MiB in an existing instance directory."""
        destination = target(instance_id, path)
        encoded = content.encode("utf-8")
        if len(encoded) > MAX_TEXT_BYTES:
            raise ValueError("Text exceeds 1 MiB")
        mode = None
        if destination.exists():
            if not overwrite or not destination.is_file():
                raise ValueError("Destination exists. Only regular files can be overwritten explicitly.")
            mode = stat.S_IMODE(destination.stat().st_mode)

        stream = tempfile.NamedTemporaryFile(dir=destination.parent, delete=False)
        temporary = Path(stream.name)
        try:
            with stream:
                stream.write(encoded)
            if mode is not None:
                temporary.chmod(mode)
            if overwrite:
                temporary.replace(destination)
            else:
                os.link(temporary, destination)
        finally:
            temporary.unlink(missing_ok=True)
        return path

    if allow_downloads:
        @server.tool()
        def download_mod(instance_id: str, url: str, filename: str, sha256: str | None = None) -> str:
            """Download a JAR from a supported CDN into an instance's existing mods folder.

            Supply a direct Modrinth or CurseForge CDN URL, a new .jar filename,
            and optionally the expected SHA-256 digest. Returns its instance-relative path.
            """
            if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._+ -]*\.jar", filename, re.IGNORECASE):
                raise ValueError("Provide a plain .jar filename")
            instance_path, directory = mods_directory(instance_id)
            relative = (directory / filename).relative_to(instance_path).as_posix()
            destination = target(instance_id, relative)
            save_download(url, destination, sha256)
            return relative

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Prism Launcher MCP server over stdio.")
    parser.add_argument("--prism-root", type=Path, default=default_root())
    parser.add_argument("--group", help="Restrict access to this Prism group name")
    parser.add_argument("--instance", help="Restrict access to this instance folder ID")
    parser.add_argument("--allow-downloads", action="store_true", help="Enable mod downloads")
    args = parser.parse_args()
    try:
        server = build_server(
            args.prism_root, args.group, args.instance, allow_downloads=args.allow_downloads
        )
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    server.run()
