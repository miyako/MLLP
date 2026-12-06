#!/usr/bin/env python3
"""Package the compiled mllp component as MLLP.zip for the 4D Dependency Manager.

Output layout inside the ZIP:
  mllp.4dbase/
    mllp.4DZ                          compiled bytecode (inner zip)
    Resources/bin/macOS/mllp          universal binary (signed when release)
    Resources/bin/Windows/mllp.exe    x64 binary
    Resources/licenses/Go-LICENSE.txt
    Resources/licenses/LICENSE
    Documentation/…                   if present

The .4DZ is itself a deterministic ZIP of Project/ minus interpreted source.
Interpreted .4dm source files and the Data/ directory are always excluded.
"""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import stat
import struct
import zipfile

ROOT = Path(__file__).resolve().parents[1]
EXCLUDED = {"data", "logs", ".git", ".ds_store", "__macosx"}
RUNTIME_NOTICE = "Go-LICENSE.txt"
COMPILE_TARGETS = {"x86_64_generic", "arm64_macOS_lib"}


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_config(root=ROOT):
    path = Path(root) / "template.json"
    config = json.loads(path.read_text(encoding="utf-8"))
    if config.get("schema") != 1 or config.get("language") != "go":
        raise ValueError("template.json is invalid or not a Go project")
    pkg = json.loads((Path(root) / "package.json").read_text(encoding="utf-8"))
    if pkg.get("version") != config["version"]:
        raise ValueError("package.json version does not match template.json")
    return config


def write_zip(stream, entries):
    """Write a deterministic ZIP. entries: [(name, bytes, mode)]."""
    directories = {
        parent.as_posix() + "/"
        for name, _, _ in entries
        for parent in PurePosixPath(name).parents
        if parent.as_posix() != "."
    }
    with zipfile.ZipFile(stream, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=9) as arc:
        for name, content, mode in sorted(
            [*((d, b"", 0o755) for d in directories), *entries]
        ):
            info = zipfile.ZipInfo(name, date_time=(1980, 1, 1, 0, 0, 0))
            info.create_system = 3
            is_dir = name.endswith("/")
            info.external_attr = (
                (stat.S_IFDIR if is_dir else stat.S_IFREG) | mode
            ) << 16
            info.compress_type = zipfile.ZIP_STORED if is_dir else zipfile.ZIP_DEFLATED
            arc.writestr(info, content, compresslevel=9)


def validate_universal_binary(path):
    """Raise if path is not a two-slice universal Mach-O (x86_64 + arm64)."""
    data = Path(path).read_bytes()
    if len(data) < 8 or data[:4] not in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
        raise ValueError(f"macOS binary must be a universal Mach-O: {path}")
    wide = data[:4] == b"\xca\xfe\xba\xbf"
    count = struct.unpack_from(">I", data, 4)[0]
    entry_size = 32 if wide else 20
    if count != 2 or len(data) < 8 + count * entry_size:
        raise ValueError("universal binary must contain exactly two slices (Intel + ARM)")
    cpus = set()
    for i in range(count):
        pos = 8 + i * entry_size
        cpu = struct.unpack_from(">I", data, pos)[0]
        offset, size = struct.unpack_from(">QQ" if wide else ">II", data, pos + 8)
        if (offset + size > len(data)
                or data[offset:offset + 4] != b"\xcf\xfa\xed\xfe"
                or struct.unpack_from("<I", data, offset + 4)[0] != cpu):
            raise ValueError("invalid Mach-O slice")
        cpus.add(cpu)
    if cpus != {0x01000007, 0x0100000C}:
        raise ValueError("universal binary must contain x86_64 and arm64 slices")


def validate_windows_binary(path):
    data = Path(path).read_bytes()
    if len(data) < 64 or data[:2] != b"MZ":
        raise ValueError(f"Windows binary must be a PE executable: {path}")
    offset = struct.unpack_from("<I", data, 0x3C)[0]
    if (offset < 64 or len(data) < offset + 26
            or data[offset:offset + 4] != b"PE\0\0"
            or struct.unpack_from("<H", data, offset + 4)[0] != 0x8664
            or struct.unpack_from("<H", data, offset + 24)[0] != 0x20B):
        raise ValueError("Windows binary must be an x64 PE32+ executable")


def validate_resources(component, cli):
    mac = Path(component) / "Resources/bin/macOS" / cli
    win = Path(component) / "Resources/bin/Windows" / (cli + ".exe")
    for path in (mac, win):
        if not path.is_file() or path.is_symlink():
            raise ValueError(f"missing native resource: {path}")
    validate_universal_binary(mac)
    validate_windows_binary(win)
    return mac, win


def validate_compile(root, component):
    marker = Path(root) / "build/compile-status.json"
    if not marker.is_file() or marker.is_symlink():
        raise ValueError("build/compile-status.json is required; run tool4d compilation first")
    status = json.loads(marker.read_text(encoding="utf-8"))
    if (status.get("success") is not True
            or not isinstance(status.get("targets"), list)
            or set(status["targets"]) != COMPILE_TARGETS):
        raise ValueError(f"compile marker must confirm success for {COMPILE_TARGETS}")
    compiled = Path(component) / "Project/DerivedData/CompiledCode"
    required = [compiled / "classes.json", compiled / "map.json"]
    for path in required:
        if not path.is_file() or path.stat().st_size == 0:
            raise ValueError(f"required compiled artifact missing: {path.name}")
    objects = [p for p in compiled.iterdir()
               if re.fullmatch(r"MX64 [0-9]+", p.name) and p.is_file()]
    if not objects:
        raise ValueError("CompiledCode contains no MX64 objects")


def include_project(relative):
    """True for Project/ files that belong in the .4DZ (no .4dm, no Data/)."""
    parts = relative.parts
    if not parts or parts[0] != "Project" or relative.suffix.lower() == ".4dm":
        return False
    if len(parts) == 2:
        return relative.suffix == ".4DProject"
    if parts[1] == "Sources":
        return not any(p.lower() in {"classes", "methods"} for p in parts[2:])
    if parts[1] == "DerivedData":
        return (parts[2] == "CompiledCode"
                or (len(parts) == 3 and parts[2] in {
                    "methodAttributes.json", "formAttributes.json", "webservices.json"}))
    return False


def package(root=ROOT, tag=None):
    root = Path(root).resolve()
    config = load_config(root)
    version = tag or config["version"]
    # Validate version matches config (tag is the release version, not a branch name)
    if version != config["version"]:
        raise ValueError(f"tag {version!r} does not match template.json version {config['version']!r}")

    component = root / "host-4d/component/mllp"
    if component.is_symlink():
        raise ValueError("component directory must not be a symlink")

    validate_resources(component, config["cli"])

    notice = component / "Resources/licenses" / RUNTIME_NOTICE
    if not notice.is_file() or notice.is_symlink() or not notice.read_bytes().strip():
        raise ValueError(f"Go runtime license notice missing: {notice}")

    validate_compile(root, component)

    license_path = root / "LICENSE"
    if not license_path.is_file() or license_path.is_symlink():
        raise ValueError("root LICENSE is required")

    # Collect all files from the component directory
    files = []
    for path in sorted(component.rglob("*")):
        relative = path.relative_to(component)
        parts = relative.parts
        if any(p.lower() in EXCLUDED for p in parts):
            continue
        if any(p.lower() in {".tools", "tool4d.app"} for p in parts):
            raise ValueError(f"vendor tooling must not be packaged: {relative}")
        if path.is_symlink():
            raise ValueError(f"symlinks are prohibited in packages: {relative}")
        if any("\\" in p or ":" in p for p in parts):
            raise ValueError(f"unsafe path: {relative}")
        if path.is_file():
            if (include_project(relative)
                    or parts[0] in {"Resources", "Documentation", "Libraries"}):
                files.append((relative.as_posix(), path))

    # Replace any bundled LICENSE with the root one
    files = [(n, p) for n, p in files if n != "Resources/licenses/LICENSE"]
    files.append(("Resources/licenses/LICENSE", license_path))

    # Build the inner .4DZ from Project/ files
    project_entries = [
        (name, path.read_bytes(), 0o644)
        for name, path in files if name.startswith("Project/")
    ]
    inner = io.BytesIO()
    write_zip(inner, project_entries)

    # Build the outer MLLP.zip with mllp.4dbase/ prefix
    prefix = "mllp.4dbase/"
    dest = root / "dist" / "MLLP.zip"
    if any(p.is_symlink() for p in [dest, *list(dest.parents)[:3]]):
        raise ValueError("dist path must not traverse symlinks")
    dest.parent.mkdir(parents=True, exist_ok=True)

    entries = [(prefix + "mllp.4DZ", inner.getvalue(), 0o644)]
    for name, path in files:
        if name.startswith("Project/"):
            continue
        is_exec = name in (
            f"Resources/bin/macOS/{config['cli']}",
            f"Resources/bin/Windows/{config['cli']}.exe",
        )
        is_lib = name.startswith("Libraries/") and path.stat().st_mode & 0o111
        entries.append((prefix + name, path.read_bytes(), 0o755 if is_exec or is_lib else 0o644))

    with dest.open("wb") as f:
        write_zip(f, entries)

    print(f"packaged: {dest}  ({dest.stat().st_size:,} bytes, sha256={sha256(dest)})")
    return dest


def unpack_for_test(root, archive):
    """Unpack the MLLP.zip into build/release-test/mllp.4dbase/ for host testing."""
    root = Path(root).resolve()
    base = root / "build/release-test"
    destination = base / "mllp.4dbase"
    import shutil
    if destination.exists():
        shutil.rmtree(destination)
    prefix = "mllp.4dbase/"
    with zipfile.ZipFile(archive) as zf:
        for entry in zf.infolist():
            if not entry.filename.startswith(prefix):
                raise ValueError(f"unexpected archive entry: {entry.filename}")
            rel = entry.filename[len(prefix):]
            if not rel:
                continue
            path = base / "mllp.4dbase" / rel
            if entry.is_dir():
                path.mkdir(parents=True, exist_ok=True)
            else:
                path.parent.mkdir(parents=True, exist_ok=True)
                with zf.open(entry) as src, path.open("wb") as dst:
                    shutil.copyfileobj(src, dst)
                mode = (entry.external_attr >> 16) & 0o777
                path.chmod(mode or 0o644)
    return destination


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--tag", help="release version tag (must match template.json)")
    args = parser.parse_args()
    try:
        package(args.root, args.tag)
    except (ValueError, OSError, struct.error) as e:
        parser.exit(2, f"packaging failed: {e}\n")


if __name__ == "__main__":
    main()
