import hashlib
import os
import re
import tempfile
import time
from pathlib import Path
from urllib.error import URLError
from urllib.parse import urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener
from zipfile import is_zipfile

DOWNLOAD_HOSTS = {"cdn.modrinth.com", "edge.forgecdn.net", "mediafilez.forgecdn.net"}
MAX_DOWNLOAD_BYTES = 128 * 1024 * 1024
DOWNLOAD_TIMEOUT = 60


class NoRedirects(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def validate_download_url(url: str) -> None:
    parsed = urlsplit(url)
    if (
        parsed.scheme != "https"
        or parsed.netloc.lower() not in DOWNLOAD_HOSTS
        or not parsed.path.lower().endswith(".jar")
        or parsed.fragment
    ):
        raise ValueError("Use a direct HTTPS JAR URL from Modrinth or CurseForge's download CDN")


def download_mod(url: str, destination: Path, sha256: str | None) -> None:
    validate_download_url(url)
    if sha256 is not None and not re.fullmatch(r"[0-9a-fA-F]{64}", sha256):
        raise ValueError("Expected a 64-character SHA-256 hex digest")
    if destination.exists():
        raise ValueError("A file with this name already exists")
    if not destination.parent.is_dir():
        raise ValueError("The instance must already have a mods directory")

    opener = build_opener(NoRedirects())
    request = Request(url, headers={"User-Agent": "prism-toolkit/0.1"})
    digest = hashlib.sha256()
    deadline = time.monotonic() + DOWNLOAD_TIMEOUT
    stream = tempfile.NamedTemporaryFile(dir=destination.parent, suffix=".part", delete=False)
    temporary = Path(stream.name)
    try:
        with stream, opener.open(request, timeout=10) as response:
            if response.status != 200:
                raise ValueError("Expected a complete HTTP 200 response")
            declared_size = response.headers.get("Content-Length")
            if declared_size is not None and not 0 <= int(declared_size) <= MAX_DOWNLOAD_BYTES:
                raise ValueError("Download exceeds 128 MiB or has an invalid Content-Length")
            size = 0
            while chunk := response.read1(64 * 1024):
                size += len(chunk)
                if size > MAX_DOWNLOAD_BYTES:
                    raise ValueError("Download exceeds 128 MiB")
                if time.monotonic() > deadline:
                    raise ValueError("Download exceeded the time limit")
                digest.update(chunk)
                stream.write(chunk)
            if declared_size is not None and size != int(declared_size):
                raise ValueError("Download size differs from the declared Content-Length")
        if sha256 is not None and digest.hexdigest() != sha256.lower():
            raise ValueError("Downloaded file does not match the expected SHA-256")
        if not is_zipfile(temporary):
            raise ValueError("Downloaded file is not a ZIP-based JAR")
        os.link(temporary, destination)
    except URLError as exc:
        raise ValueError("Download request failed or the server attempted a redirect") from exc
    finally:
        temporary.unlink(missing_ok=True)
