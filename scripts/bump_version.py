#!/usr/bin/env python3
"""Bump and push MLLP's version surfaces from a selected-branch dispatch.

MLLP keeps the tag-driven release flow, so unlike the canonical
bump_release.apply() this touches only its literal version surfaces:
template.json, package.json, cli/main.go, and the root Info.plist when present.
The test contracts read template.json at run time and tests/cli-contract.json
uses a $VERSION placeholder, so no other surface can go stale.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import plistlib

from ci_config import ROOT


# Version surfaces carry stable SemVer only; prerelease tags never gate a release.
STABLE = r"(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)"


def git(*arguments):
    return subprocess.run(["git", *arguments], cwd=ROOT, check=True,
                          capture_output=True, text=True, encoding="utf-8").stdout.strip()


def dispatch_source(env=None):
    """Reuse the canonical dispatch guard: a selected-branch dispatch at a clean, matching checkout."""
    env = os.environ if env is None else env
    ref, revision = env.get("GITHUB_REF", ""), env.get("GITHUB_SHA", "")
    if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch" or not ref.startswith("refs/heads/"):
        raise ValueError("release actions require an explicitly selected branch dispatch")
    git("check-ref-format", ref)
    if not re.fullmatch(r"[0-9a-f]{40}", revision, flags=re.ASCII):
        raise ValueError("dispatch requires a full normalized source SHA")
    if git("rev-parse", "HEAD") != revision:
        raise ValueError("checkout must match the immutable dispatch SHA")
    if git("status", "--porcelain", "--untracked-files=all"):
        raise ValueError("release source checkout must be clean, including the index")
    return ref, revision


def stable(text):
    if not re.fullmatch(STABLE, text, flags=re.ASCII):
        raise ValueError("version must be stable SemVer: " + text)
    return tuple(int(part) for part in text.split("."))


def next_version(source, tags, mode):
    """Increment the higher of synchronized source version and release history."""
    if mode not in ("patch", "minor", "major"):
        raise ValueError("mode must be patch, minor, or major")
    releases = [stable(tag.removeprefix("v")) for tag in tags
                if re.fullmatch("v?" + STABLE, tag, flags=re.ASCII)]
    base = max([stable(source)] + releases)
    if mode == "major":
        return ".".join(map(str, (base[0] + 1, 0, 0)))
    if mode == "minor":
        return ".".join(map(str, (base[0], base[1] + 1, 0)))
    return ".".join(map(str, (base[0], base[1], base[2] + 1)))


def read_json(root, relative):
    return json.loads((root / relative).read_text(encoding="utf-8"))


def apply(root, version):
    """Rewrite every version surface; returns the sorted changed paths."""
    config = read_json(root, "template.json")
    old = config.get("version")
    if stable(old) >= stable(version):
        raise ValueError("new version must exceed the configured source version")
    manifest = read_json(root, "package.json")
    if manifest.get("version") != old:
        raise ValueError("package.json version must match template.json before bumping")
    source = root / "cli" / "main.go"
    source_text = source.read_text(encoding="utf-8")
    pattern = re.compile(r'(?m)^const version = "([^"]+)"$')
    matches = pattern.findall(source_text)
    if len(matches) != 1 or matches[0] != old:
        raise ValueError("inconsistent version literal in cli/main.go")
    surfaces = {"template.json": json.dumps(dict(config, version=version), indent=2,
                                            ensure_ascii=False) + "\n",
                "package.json": json.dumps(dict(manifest, version=version), indent=2,
                                           ensure_ascii=False) + "\n",
                "cli/main.go": pattern.sub('const version = "' + version + '"', source_text)}
    info_path = root / "Info.plist"
    if info_path.exists():
        before_info = info_path.read_text(encoding="utf-8")
        info = plistlib.loads(before_info.encode("utf-8"))
        if (info.get("CFBundleShortVersionString") != old
                or info.get("CFBundleVersion") != old):
            raise ValueError("inconsistent version literal in Info.plist")
        info["CFBundleShortVersionString"] = version
        info["CFBundleVersion"] = version
        surfaces["Info.plist"] = plistlib.dumps(
            info, fmt=plistlib.FMT_XML, sort_keys=False).decode("utf-8")
    changed = []
    for relative, after in surfaces.items():
        before = (root / relative).read_text(encoding="utf-8")
        if before != after:
            (root / relative).write_text(after, encoding="utf-8")
            changed.append(relative)
    if not changed:
        raise ValueError("version bump did not change any source metadata")
    return sorted(changed)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--mode", choices=("patch", "minor", "major"), required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    try:
        ref, _ = dispatch_source()
        source = read_json(root, "template.json")["version"]
        tags = git("tag", "--list").splitlines()
        version = next_version(source, tags, args.mode)
        changed = apply(root, version)
        for relative in changed:
            git("add", relative)
        git("-c", "user.name=github-actions[bot]", "-c",
            "user.email=41898282+github-actions[bot]@users.noreply.github.com",
            "commit", "-m", "Bump version to " + version)
        git("push", "origin", "HEAD:" + ref)
        result = {"version": version, "source_sha": git("rev-parse", "HEAD"),
                  "branch": ref.removeprefix("refs/heads/")}
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(2, f"version bump failed: {error}\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
            for key, value in result.items():
                stream.write(f"{key}={value}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
