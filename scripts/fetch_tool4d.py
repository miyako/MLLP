#!/usr/bin/env python3
"""Download and unpack the pinned tool4d compiler build.

The official download URL is derived from the versioned pin in package.json
("tool" key): https://resources-download.4d.com/release/<branch>/<version>/<build>/mac/tool4d_arm64.tar.xz
TOOL4D_URL and TOOL4D_SHA256 may override both — but only together. Prints the
path to the tool4d executable on success.
"""
import hashlib
import json
import os
from pathlib import Path, PurePosixPath
import re
import sys
import tarfile
import tempfile
import urllib.parse
import urllib.request

ROOT = Path(__file__).resolve().parents[1]
DOWNLOAD_HOSTS = {"resources-download.4d.com", "builds2.4d.com"}


def tool_pin(root=ROOT):
    """Derive the official URL from versioned public metadata, not mutable latest."""
    manifest = json.loads((Path(root) / "package.json").read_text(encoding="utf-8"))
    tool = manifest.get("tool")
    if not isinstance(tool, dict):
        raise ValueError("package.json.tool must specify the approved compiler build and SHA256")
    if (tool.get("platform") != "macos" or tool.get("arch") != "arm"
            or not isinstance(tool.get("branch"), str) or not re.fullmatch(r"[0-9]+\.x", tool["branch"])
            or not isinstance(tool.get("version"), str) or not re.fullmatch(r"[0-9]+\.[0-9]+", tool["version"])
            or not isinstance(tool.get("build"), str) or not re.fullmatch(r"[1-9][0-9]*", tool["build"])
            or not isinstance(tool.get("sha256"), str) or not re.fullmatch(r"[0-9a-fA-F]{64}", tool["sha256"])):
        raise ValueError("package.json.tool requires fixed numeric build, macos/arm and a 64-hex SHA256")
    url = (f"https://resources-download.4d.com/release/{tool['branch']}/"
           f"{tool['version']}/{tool['build']}/mac/tool4d_arm64.tar.xz")
    return url, tool["sha256"].lower()


def resolve_pin(root=ROOT):
    env_url = os.environ.get("TOOL4D_URL", "")
    env_digest = os.environ.get("TOOL4D_SHA256", "")
    if env_url or env_digest:
        if not env_url or not env_digest:
            raise ValueError("TOOL4D_URL and TOOL4D_SHA256 overrides must be supplied together")
        if (urllib.parse.urlsplit(env_url).hostname != "resources-download.4d.com"
                or not re.fullmatch(r"[0-9a-fA-F]{64}", env_digest)):
            raise ValueError("tool4d override must be an official URL and 64-hex SHA256")
        return env_url, env_digest.lower()
    return tool_pin(root)


def checked_url(url):
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https" or parsed.hostname not in DOWNLOAD_HOSTS
            or parsed.username or parsed.password or parsed.port not in (None, 443)):
        raise ValueError("tool4d download redirected outside official HTTPS origin")
    return url


def main():
    root = Path(sys.argv[1] if len(sys.argv) > 1 else ROOT).resolve()
    url, digest = resolve_pin(root)
    tools = root / ".tools"
    if any(path.is_symlink() for path in [tools, *tools.parents]):
        raise ValueError(".tools must not be a symlink")
    tools.mkdir(exist_ok=True)
    installed = tools / "tool4d.app"
    if installed.is_symlink():
        raise ValueError("installed tool4d.app must not be a symlink")
    if installed.exists():
        raise ValueError("tool4d.app already exists; inspect/remove it before reinstalling")
    archive = tools / "tool4d.download"
    sha = hashlib.sha256()
    try:
        with urllib.request.urlopen(urllib.request.Request(checked_url(url)), timeout=120) as response:
            checked_url(response.geturl())
            with archive.open("wb") as output:
                while chunk := response.read(1024 * 1024):
                    sha.update(chunk)
                    output.write(chunk)
        if sha.hexdigest().lower() != digest:
            raise ValueError("tool4d SHA-256 mismatch")
        with tempfile.TemporaryDirectory(prefix="tool4d-stage-", dir=tools) as stage_dir:
            stage = Path(stage_dir)
            with tarfile.open(archive, mode="r:xz") as tar:
                stage_resolved = stage.resolve()
                for member in tar.getmembers():
                    path = PurePosixPath(member.name)
                    if (not member.name or path.is_absolute() or ".." in path.parts
                            or "\\" in member.name or ":" in member.name
                            or not (member.isdir() or member.isfile() or member.issym())):
                        raise ValueError(f"unsafe entry in tool4d archive: {member.name}")
                    target = (stage / member.name).resolve()
                    if not target.is_relative_to(stage_resolved):
                        raise ValueError(f"unsafe extraction destination: {member.name}")
                    if member.issym():
                        link = PurePosixPath(member.linkname)
                        if (link.is_absolute() or "\\" in member.linkname or ":" in member.linkname
                                or not (target.parent / member.linkname).resolve().is_relative_to(stage_resolved)):
                            raise ValueError(f"unsafe symlink target: {member.name}")
                    tar.extract(member, stage)
            app = stage / "tool4d.app"
            executable = app / "Contents" / "MacOS" / "tool4d"
            if not executable.is_file() or executable.is_symlink():
                raise ValueError("archive must contain tool4d.app/Contents/MacOS/tool4d")
            executable.chmod(0o755)
            app.rename(installed)
    finally:
        archive.unlink(missing_ok=True)
    (tools / "tool4d-install.json").write_text(json.dumps({
        "url": url, "sha256": sha.hexdigest(), "host": "macOS-arm64",
    }, indent=2) + "\n", encoding="utf-8")
    print(installed / "Contents" / "MacOS" / "tool4d")


if __name__ == "__main__":
    try:
        main()
    except (ValueError, OSError, urllib.error.URLError) as e:
        sys.exit(f"tool4d download failed: {e}")
