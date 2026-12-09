#!/usr/bin/env python3
"""Download and install a SHA-256-pinned tool4d build from resources-download.4d.com.

The build coordinates are read from package.json["tool"]; no repo variables needed.
The constructed URL is:
  https://resources-download.4d.com/release/{branch}/{version}/{build}/mac/tool4d_arm64.tar.xz

Usage: python scripts/tool4d.py [--root .]
Writes: .tools/tool4d.app/Contents/MacOS/tool4d  (executable)
        .tools/tool4d-install.json               (provenance record)
Prints the tool4d executable path to stdout.
"""
import argparse
import hashlib
import json
import re
import shutil
import stat
import tarfile
import tempfile
import urllib.parse
import urllib.request
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parents[1]
DOWNLOAD_HOST = "resources-download.4d.com"


def tool_pin(root=ROOT):
    """Read build coordinates from package.json and return (url, sha256)."""
    manifest = json.loads((Path(root) / "package.json").read_text(encoding="utf-8"))
    tool = manifest.get("tool")
    if not isinstance(tool, dict):
        raise ValueError("package.json must contain a 'tool' object with the compiler pin")
    if (tool.get("platform") != "macos"
            or tool.get("arch") != "arm"
            or not isinstance(tool.get("branch"), str)
            or not re.fullmatch(r"[0-9]+\.x", tool["branch"])
            or not isinstance(tool.get("version"), str)
            or not re.fullmatch(r"[0-9]+\.[0-9]+", tool["version"])
            or not isinstance(tool.get("build"), str)
            or not re.fullmatch(r"[1-9][0-9]*", tool["build"])
            or not isinstance(tool.get("sha256"), str)
            or not re.fullmatch(r"[0-9a-fA-F]{64}", tool["sha256"])):
        raise ValueError(
            "package.json.tool requires platform=macos, arch=arm, "
            "numeric branch/version/build, and a 64-hex sha256")
    url = (f"https://{DOWNLOAD_HOST}/release/{tool['branch']}/"
           f"{tool['version']}/{tool['build']}/mac/tool4d_arm64.tar.xz")
    return url, tool["sha256"].lower()


def _check_url(url):
    parsed = urllib.parse.urlsplit(url)
    if (parsed.scheme != "https"
            or parsed.hostname != DOWNLOAD_HOST
            or parsed.username or parsed.password
            or parsed.query or parsed.fragment):
        raise ValueError(f"tool4d URL must be a plain HTTPS URL on {DOWNLOAD_HOST}: {url}")
    if any(part.lower() == "latest"
           for part in PurePosixPath(urllib.parse.unquote(parsed.path)).parts):
        raise ValueError("tool4d URL must pin a concrete build, not 'latest'")


class _RedirectHandler(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        _check_url(newurl)
        return super().redirect_request(req, fp, code, msg, headers, newurl)


def _extract_tar(archive, dest):
    """Extract a tool4d TAR.XZ, permitting only the app-framework symlinks 4D uses."""
    base = dest.resolve()
    with tarfile.open(archive, "r:xz") as tf:
        members = tf.getmembers()
        links = {}
        destinations = set()
        for m in members:
            path = PurePosixPath(m.name)
            if (not m.name or path.is_absolute() or ".." in path.parts
                    or "\\" in m.name or ":" in m.name
                    or not (m.isdir() or m.isfile() or m.issym())):
                raise ValueError(f"unsafe entry in tool4d archive: {m.name!r}")
            target_path = dest.joinpath(*path.parts)
            if target_path in destinations:
                raise ValueError(f"duplicate archive path: {m.name!r}")
            destinations.add(target_path)
            if (not target_path.resolve().is_relative_to(base)
                    or target_path.is_symlink()
                    or any(p.is_symlink() for p in target_path.parents)):
                raise ValueError(f"unsafe extraction destination: {m.name!r}")
            if m.issym():
                link_target = PurePosixPath(m.linkname)
                if (link_target.is_absolute() or "\\" in m.linkname or ":" in m.linkname
                        or not (target_path.parent / m.linkname).resolve().is_relative_to(base)):
                    raise ValueError(f"unsafe symlink target: {m.linkname!r}")
                links[target_path] = m.linkname
        # No extraction destination may be a child of a symlink we are about to create.
        if any(parent in links
               for dst in destinations
               for parent in dst.parents):
            raise ValueError("archive entries must not traverse a planned symlink")
        for m in members:
            dst = dest.joinpath(*PurePosixPath(m.name).parts)
            if m.isdir():
                dst.mkdir(parents=True, exist_ok=True)
            elif m.isfile():
                dst.parent.mkdir(parents=True, exist_ok=True)
                with tf.extractfile(m) as src, dst.open("wb") as out:
                    shutil.copyfileobj(src, out)
                dst.chmod(m.mode & 0o777 or 0o644)
        created = []
        try:
            for dst, link in links.items():
                dst.parent.mkdir(parents=True, exist_ok=True)
                dst.symlink_to(link)
                created.append(dst)
            for dst in created:
                if not dst.resolve().is_relative_to(base):
                    raise ValueError("symlink chain escapes extraction directory")
        except (ValueError, OSError):
            for dst in created:
                dst.unlink(missing_ok=True)
            raise


def download(root=ROOT):
    """Download, verify, and install tool4d. Returns the executable Path."""
    root = Path(root).resolve()
    url, digest = tool_pin(root)
    _check_url(url)

    tools = root / ".tools"
    if any(p.is_symlink() for p in [tools, *list(tools.parents)[:3]]):
        raise ValueError(".tools must not be a symlink")
    tools.mkdir(exist_ok=True)

    archive = tools / "tool4d.download"
    if archive.is_symlink():
        raise ValueError("download destination must not be a symlink")

    sha = hashlib.sha256()
    try:
        opener = urllib.request.build_opener(_RedirectHandler())
        with opener.open(url, timeout=120) as resp, archive.open("wb") as out:
            _check_url(resp.geturl())
            while chunk := resp.read(1 << 20):
                sha.update(chunk)
                out.write(chunk)
    except (OSError, ValueError):
        archive.unlink(missing_ok=True)
        raise

    if sha.hexdigest() != digest:
        archive.unlink()
        raise ValueError(
            f"tool4d SHA-256 mismatch: got {sha.hexdigest()}, expected {digest}")

    installed = tools / "tool4d.app"
    if installed.is_symlink():
        raise ValueError("tool4d.app destination must not be a symlink")
    if installed.exists():
        raise ValueError(
            "tool4d.app already present; remove .tools/tool4d.app before reinstalling")

    try:
        with tempfile.TemporaryDirectory(prefix="tool4d-stage-", dir=tools) as tmp:
            stage = Path(tmp)
            _extract_tar(archive, stage)
            app = stage / "tool4d.app"
            executable = app / "Contents" / "MacOS" / "tool4d"
            if not executable.is_file() or executable.is_symlink():
                raise ValueError(
                    "archive must contain tool4d.app/Contents/MacOS/tool4d as a regular file")
            executable.chmod(0o755)
            app.rename(installed)
    finally:
        archive.unlink(missing_ok=True)

    (tools / "tool4d-install.json").write_text(
        json.dumps({"url": url, "sha256": sha.hexdigest(), "host": "macOS-arm64"},
                   indent=2) + "\n",
        encoding="utf-8")

    return installed / "Contents" / "MacOS" / "tool4d"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        path = download(args.root)
        print(path)
    except (ValueError, OSError) as e:
        parser.exit(2, f"tool4d download failed: {e}\n")


if __name__ == "__main__":
    main()
