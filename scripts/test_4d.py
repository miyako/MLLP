#!/usr/bin/env python3
"""Exercise the MLLP component API from an actual host project using free tool4d."""
import argparse
import json
from pathlib import Path
import socket
import subprocess
import sys
import shutil
import tempfile
import os
import time


def _stage_tool4d_runtime(package, repository):
    """Create the legacy tool4d 20.8 view in a disposable host copy."""
    contents = package / "Contents"
    if contents.is_symlink():
        raise ValueError("host runtime view cannot traverse a Contents symlink")
    if not contents.is_dir():
        return
    archive = contents / (repository + ".4DZ")
    if not archive.is_file() or archive.is_symlink():
        raise ValueError("compiled host test is missing its archived .4DZ")
    for name in ("Resources", "Libraries"):
        source = contents / name
        if not source.is_dir() or source.is_symlink():
            raise ValueError("compiled host test is missing " + name)
    destinations = [package / archive.name, package / "Resources", package / "Libraries"]
    if any(path.exists() or path.is_symlink() for path in destinations):
        raise ValueError("host runtime view already contains legacy payload")
    shutil.copy2(archive, destinations[0])
    for name, destination in zip(("Resources", "Libraries"), destinations[1:]):
        shutil.copytree(contents / name, destination)


def test_4d(root, tool4d, component=None):
    root = Path(root).resolve()
    config = json.loads((root / "template.json").read_text(encoding="utf-8"))
    if not config["initialized"]:
        raise ValueError("initialize the destination before running 4D host tests")
    output = root / "build" / "host-status.json"
    output.parent.mkdir(exist_ok=True)
    output.unlink(missing_ok=True)
    source = Path(component).resolve() if component else root / "component" / config["repository"]
    prefix = "4d host 日本語 " if os.name == "nt" else '4d host 日本語 "quoted" '
    # Bind an ephemeral port and hand it to the smoke so server and client
    # never collide with a concurrent run.
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as listener:
        listener.bind(("127.0.0.1", 0))
        port = listener.getsockname()[1]
    with tempfile.TemporaryDirectory(prefix=prefix, dir=output.parent) as temporary:
        host = Path(temporary) / "Host"
        shutil.copytree(root / "tests" / "host", host,
                        ignore=shutil.ignore_patterns("DerivedData", "userPreferences.*", "Data", "Logs"))
        (host / "environment4d.json").unlink()
        package = host / "Components" / (config["repository"] + ".4dbase")
        shutil.copytree(source, package, ignore=shutil.ignore_patterns("userPreferences.*", "Data", "Logs"))
        if component is not None:
            _stage_tool4d_runtime(package, config["repository"])
        probe = Path(temporary) / ("argument probe.exe" if os.name == "nt" else "argument probe")
        env = dict(os.environ, CGO_ENABLED="0", GOTOOLCHAIN="local")
        env.pop("GOOS", None)
        env.pop("GOARCH", None)
        subprocess.run(["go", "build", "-trimpath", "-o", str(probe), str(root / "tests/probe/main.go")],
                       env=env, check=True, timeout=120)
        request = Path(temporary) / "host request.json"
        request.write_text(json.dumps({"status": str(output), "expectCompiled": component is not None,
                                       "probe": str(probe), "version": config["version"], "port": port},
                                      ensure_ascii=False) + "\n", encoding="utf-8")
        subprocess.run([str(Path(tool4d).resolve()), str(host / "Project" / "Host.4DProject"),
                        "--skip-onstartup", "--startup-method=Smoke", "--dataless",
                        "--user-param=" + str(request)], check=True, timeout=180)
    if not output.is_file():
        raise ValueError("tool4d did not write host-status.json; host execution is unverified")
    status = json.loads(output.read_text())
    if (status.get("success") is not True or status.get("finished") is not True
            or status.get("phase") != "complete"):
        raise ValueError("4D host contract failed: " + json.dumps(status, ensure_ascii=False))
    if component is not None and status.get("compiled") is not True:
        raise ValueError("release component was not running compiled code")
    cases = status.get("cases", [])
    labels = [case.get("case") for case in cases]
    if not cases or any(case.get("passed") is not True for case in cases):
        raise ValueError("4D host smoke reported failing cases: " + json.dumps(status, ensure_ascii=False))
    expected = (["version", "invalid_arguments", "nul_argument", "numeric_argument"]
                + ["round_trip"] * 7
                + ["message_received", "remote_ack", "graceful_stop"])
    if labels != expected:
        raise ValueError("4D host did not exercise the full smoke contract: " + str(labels))
    return status


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--tool4d", type=Path, required=True)
    parser.add_argument("--component", type=Path, help="load this unpacked .4dbase instead of the source project")
    args = parser.parse_args()
    try:
        test_4d(args.root, args.tool4d, args.component)
    except (ValueError, OSError, subprocess.SubprocessError) as error:
        print(f"4D host tests failed: {error}", file=sys.stderr)
        return 1
    print("4D host contract passed")
    return 0


if __name__ == "__main__":
    sys.exit(main())
