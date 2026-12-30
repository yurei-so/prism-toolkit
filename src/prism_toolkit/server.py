import argparse
import json
import os
import stat
import tempfile
from pathlib import Path, PureWindowsPath

from mcp.server.fastmcp import FastMCP

MAX_TEXT_BYTES = 1024 * 1024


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
    root: Path, group: str | None = None, instance: str | None = None
) -> FastMCP:
    instances = root.expanduser().resolve() / "instances"
    if not real_directory(instances):
        raise ValueError("Prism root must contain a local instances directory")

    def groups() -> dict[str, list[str]]:
        metadata = instances / "instgroups.json"
        if not metadata.exists() and not metadata.is_symlink():
            return {}
        if metadata.resolve() != metadata or not metadata.is_file():
            raise ValueError("Expected a local instgroups.json file")
        data = json.loads(metadata.read_text(encoding="utf-8-sig"))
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

    def allowed_instances() -> list[dict[str, str]]:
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
            result.append({"id": instance_id})
        return result

    def target(instance_id: str, relative: str, *, allow_root: bool = False) -> Path:
        if not any(item["id"] == instance_id for item in allowed_instances()):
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

    if instance is not None and not allowed_instances():
        raise ValueError(f"Instance {instance!r} is unavailable in the configured scope")
    if group is not None and instance is None:
        allowed_instances()

    server = FastMCP("prism-toolkit")

    @server.tool()
    def list_instances() -> list[dict[str, str]]:
        """List the available Prism instance folder IDs."""
        return allowed_instances()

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
        source = target(instance_id, path)
        if not source.is_file():
            raise ValueError("Expected a regular file")
        with source.open("rb") as stream:
            content = stream.read(MAX_TEXT_BYTES + 1)
        if len(content) > MAX_TEXT_BYTES:
            raise ValueError("Text file exceeds 1 MiB")
        return content.decode("utf-8")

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

    return server


def main() -> None:
    parser = argparse.ArgumentParser(description="Run the Prism Launcher MCP server over stdio.")
    parser.add_argument("--prism-root", type=Path, default=default_root())
    parser.add_argument("--group", help="Restrict access to this Prism group name")
    parser.add_argument("--instance", help="Restrict access to this instance folder ID")
    args = parser.parse_args()
    try:
        server = build_server(args.prism_root, args.group, args.instance)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    server.run()
