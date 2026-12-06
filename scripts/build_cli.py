#!/usr/bin/env python3
"""Build the mllp CLI for a specific target, run unit tests on the native host,
and verify the compiled binary against tests/cli-contract.json."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
TARGETS = ("macos-x64", "macos-arm64", "windows-x64")
STABLE = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"


# ---------------------------------------------------------------------------
# Configuration
# ---------------------------------------------------------------------------

def load_config(root=ROOT):
    path = Path(root) / "template.json"
    if not path.is_file() or path.is_symlink():
        raise ValueError("template.json is required and must be a regular file")
    config = json.loads(path.read_text(encoding="utf-8"))
    if (not isinstance(config, dict)
            or type(config.get("schema")) is not int or config["schema"] != 1
            or config.get("language") != "go"
            or not re.fullmatch(r"[a-z][a-z0-9-]{0,62}", config.get("cli", ""))
            or not re.fullmatch(STABLE, config.get("version", ""), flags=re.ASCII)):
        raise ValueError("template.json is invalid or not a Go project")
    pkg = json.loads((Path(root) / "package.json").read_text(encoding="utf-8"))
    if pkg.get("version") != config["version"]:
        raise ValueError("package.json version does not match template.json")
    return config


# ---------------------------------------------------------------------------
# Native target detection
# ---------------------------------------------------------------------------

def native_target():
    system = platform.system()
    machine = platform.machine().lower()
    arch = {"x86_64": "x64", "amd64": "x64", "arm64": "arm64", "aarch64": "arm64"}.get(machine)
    if system == "Darwin" and arch in ("x64", "arm64"):
        translated = subprocess.run(
            ["sysctl", "-in", "sysctl.proc_translated"],
            capture_output=True, text=True, check=False)
        if translated.stdout.strip() == "1":
            raise ValueError("Rosetta translation is not a native build host")
        return "macos-" + arch
    if system == "Windows" and arch == "x64":
        return "windows-x64"
    raise ValueError(f"unsupported build host: {system}/{machine}")


# ---------------------------------------------------------------------------
# Go version gate
# ---------------------------------------------------------------------------

def require_go(minimum=(1, 23, 0)):
    out = subprocess.run(["go", "version"], check=True, capture_output=True, text=True).stdout
    match = re.search(r"\bgo(\d+)\.(\d+)(?:\.(\d+))?\b", out)
    if not match or tuple(int(x or 0) for x in match.groups()) < minimum:
        raise ValueError(f"Go {'.'.join(map(str, minimum))} or newer is required")


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------

def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def record_provenance(root, target, executable, native, version):
    manifest = {
        "target": target,
        "version": version,
        "executable": str(executable.relative_to(root)),
        "sha256": sha256(executable),
        "bytes": executable.stat().st_size,
        "native": native,
        "execution": "pending",
    }
    out = Path(root) / "build" / target / "manifest.json"
    out.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")
    return manifest, out


def mark_executed(manifest_path, manifest):
    manifest["execution"] = "passed"
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")


# ---------------------------------------------------------------------------
# CLI contract smoke test
# ---------------------------------------------------------------------------

def smoke_test(executable, version, contract_path):
    data = json.loads(Path(contract_path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or data.get("schema") != 1 or not isinstance(data.get("cases"), list):
        raise ValueError("cli-contract.json must have schema:1 and a cases array")
    cases = data["cases"]
    if not cases:
        raise ValueError("cli-contract.json must contain at least one case")
    has_success = any(isinstance(c, dict) and c.get("exitCode") == 0
                      and c.get("args") != ["--version"] for c in cases)
    has_failure = any(isinstance(c, dict) and type(c.get("exitCode")) is int
                      and c["exitCode"] > 0 for c in cases)
    if not has_success or not has_failure:
        raise ValueError("cli-contract.json needs at least one success and one failure case")

    for case in cases:
        args = case.get("args", [])
        expected_exit = case["exitCode"]
        stdin_text = case.get("stdin", "")

        result = subprocess.run(
            [str(executable), *args],
            input=stdin_text.encode("utf-8") if stdin_text else b"",
            capture_output=True, timeout=15)

        def matches(field, actual):
            pattern_key = field + "Pattern"
            if pattern_key in case:
                pattern = case[pattern_key]
                if field in case:
                    raise ValueError(f"case has both {field} and {pattern_key}")
                try:
                    return re.fullmatch(pattern, actual.decode("utf-8"), re.DOTALL) is not None
                except (UnicodeDecodeError, re.error) as e:
                    raise ValueError(f"invalid stream or pattern: {e}") from e
            if field not in case:
                return True  # not asserted
            expected = case[field]
            if isinstance(expected, dict):
                # Substitute $VERSION placeholder
                text = json.dumps(expected, ensure_ascii=False, separators=(",", ":"))
                text = text.replace("$VERSION", version)
                return actual == (text + "\n").encode("utf-8")
            return actual == expected.encode("utf-8")

        if (result.returncode != expected_exit
                or not matches("stdout", result.stdout)
                or not matches("stderr", result.stderr)):
            raise ValueError(
                f"contract failed for args {args!r}: "
                f"exit {result.returncode} (expected {expected_exit}), "
                f"stdout={result.stdout[:200]!r}, stderr={result.stderr[:200]!r}")


# ---------------------------------------------------------------------------
# Build
# ---------------------------------------------------------------------------

def build(root, target, cross=False):
    root = Path(root).resolve()
    config = load_config(root)
    version = config["version"]
    native = native_target()

    if target not in TARGETS:
        raise ValueError(f"unknown target: {target}")
    if native != target and not cross:
        raise ValueError(f"target {target} requires --cross on {native} host")

    require_go()

    output = root / "build" / target
    if any(p.is_symlink() for p in [output, *list(output.parents)[:3]]):
        raise ValueError("build output must not traverse symlinks")
    output.mkdir(parents=True, exist_ok=True)

    suffix = ".exe" if target == "windows-x64" else ""
    executable = output / (config["cli"] + suffix)
    executable.unlink(missing_ok=True)

    env = os.environ.copy()
    env.update({
        "CGO_ENABLED": "0",
        "GOTOOLCHAIN": "local",
        "GOOS": "windows" if target == "windows-x64" else "darwin",
        "GOARCH": "arm64" if target == "macos-arm64" else "amd64",
    })
    if target.startswith("macos-"):
        env["MACOSX_DEPLOYMENT_TARGET"] = "11.0"

    # Inject version via ldflags so the binary carries it without editing source
    # (source still has the const for local dev; ldflags override for releases).
    ldflags = f"-s -w -X main.version={version}"
    subprocess.run(
        ["go", "build", "-trimpath", f"-ldflags={ldflags}", "-o", str(executable), "./cmd/mllp"],
        cwd=root, env=env, check=True, timeout=300)

    if not executable.is_file():
        raise ValueError("build did not produce the expected executable")

    manifest, manifest_path = record_provenance(root, target, executable, target == native, version)

    # On the native host: run unit tests then contract smoke test.
    if target == native:
        # The release build is static (CGO_ENABLED=0), but the race detector
        # used for native tests requires cgo.
        test_env = env.copy()
        test_env["CGO_ENABLED"] = "1"
        subprocess.run(
            ["go", "test", "-race", "-count=1", "./..."],
            cwd=root, env=test_env, check=True, timeout=300)
        contract = root / "tests/cli-contract.json"
        if not contract.is_file():
            raise ValueError("tests/cli-contract.json is required")
        smoke_test(executable, version, contract)
        mark_executed(manifest_path, manifest)
        print(f"native build, tests and contract passed: {executable}")
    else:
        print(f"cross build complete (no execution on {native}): {executable}")

    return executable


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--target", required=True, choices=TARGETS)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--cross", action="store_true",
                        help="allow cross-compilation without native test execution")
    args = parser.parse_args()
    try:
        print(build(args.root, args.target, args.cross))
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        parser.exit(2, f"build failed: {e}\n")


if __name__ == "__main__":
    main()
