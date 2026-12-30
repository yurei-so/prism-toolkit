import json
import sys
import zlib
from pathlib import Path
from typing import TypedDict
from zipfile import BadZipFile, ZipFile

if sys.version_info >= (3, 11):
    import tomllib
else:
    import tomli as tomllib

MAX_MANIFEST_BYTES = 1024 * 1024

MANIFESTS = (
    ("fabric.mod.json", "Fabric"),
    ("quilt.mod.json", "Quilt"),
    ("META-INF/neoforge.mods.toml", "NeoForge"),
    ("META-INF/mods.toml", "Forge"),
)


class ModMetadata(TypedDict):
    id: str
    name: str
    version: str | None
    loader: str


class ModFile(TypedDict):
    filename: str
    path: str
    enabled: bool
    mods: list[ModMetadata]


def manifest_records(text: str, loader: str) -> list[tuple[dict, str, str]]:
    if loader in {"Forge", "NeoForge"}:
        records = tomllib.loads(text).get("mods")
        if isinstance(records, list):
            return [(record, "modId", "displayName") for record in records if isinstance(record, dict)]
        return []

    manifest = json.loads(text)
    if not isinstance(manifest, dict):
        return []
    if loader == "Fabric":
        return [(manifest, "id", "name")]

    metadata = manifest.get("quilt_loader")
    if not isinstance(metadata, dict):
        return []
    display = metadata.get("metadata")
    if isinstance(display, dict):
        metadata = {**metadata, "name": display.get("name")}
    return [(metadata, "id", "name")]


def read_mod_metadata(path: Path) -> list[ModMetadata]:
    result: list[ModMetadata] = []
    try:
        with ZipFile(path) as archive:
            for filename, loader in MANIFESTS:
                try:
                    with archive.open(filename) as stream:
                        raw = stream.read(MAX_MANIFEST_BYTES + 1)
                    if len(raw) > MAX_MANIFEST_BYTES:
                        continue
                    records = manifest_records(raw.decode("utf-8-sig"), loader)
                except (KeyError, ValueError, BadZipFile, RuntimeError, zlib.error):
                    continue
                for record, id_key, name_key in records:
                    mod_id = record.get(id_key)
                    if not isinstance(mod_id, str) or not mod_id:
                        continue
                    name = record.get(name_key)
                    version = record.get("version")
                    result.append({
                        "id": mod_id,
                        "name": name if isinstance(name, str) and name else mod_id,
                        "version": version if isinstance(version, str) else None,
                        "loader": loader,
                    })
    except (OSError, BadZipFile):
        pass
    return result


def browse_mod_files(directory: Path, instance: Path, query: str, enabled: bool | None) -> list[ModFile]:
    if not directory.exists():
        return []
    wanted = query.strip().casefold()
    result: list[ModFile] = []
    for path in sorted(directory.iterdir()):
        filename = path.name.casefold()
        if not filename.endswith((".jar", ".jar.disabled")):
            continue
        is_enabled = filename.endswith(".jar")
        if enabled is not None and enabled != is_enabled:
            continue
        if path.is_symlink() or not path.is_file() or path.resolve() != path:
            continue
        metadata = read_mod_metadata(path)
        if wanted not in filename and not any(
            wanted in mod["name"].casefold() or wanted in mod["id"].casefold()
            for mod in metadata
        ):
            continue
        result.append({
            "filename": path.name,
            "path": path.relative_to(instance).as_posix(),
            "enabled": is_enabled,
            "mods": metadata,
        })
    return result
