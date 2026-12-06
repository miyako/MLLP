#!/usr/bin/env python3
"""Bump the project version across all version surfaces and commit.

Version surfaces:
  template.json          → .version
  package.json           → .version
  cmd/mllp/main.go       → const version = "X.Y.Z"
  tests/cli-contract.json → --version stdout case

Usage (CI):
  python scripts/bump_release.py --mode patch   # or minor, major
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys

ROOT = Path(__file__).resolve().parents[1]
STABLE = r"(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)\.(?:0|[1-9][0-9]*)"


def stable(version):
    if not isinstance(version, str) or not re.fullmatch(STABLE, version):
        raise ValueError(f"version must be X.Y.Z without leading zeros, got {version!r}")
    return tuple(map(int, version.split(".")))


def git(root, *args, check=True):
    return subprocess.run(["git", *args], cwd=root, check=check,
                          capture_output=True, text=True, encoding="utf-8").stdout.strip()


def load_versions(root):
    t = json.loads((root / "template.json").read_text(encoding="utf-8"))
    p = json.loads((root / "package.json").read_text(encoding="utf-8"))
    if t.get("version") != p.get("version"):
        raise ValueError(
            f"template.json ({t.get('version')}) and package.json ({p.get('version')}) versions differ")
    return t["version"]


def next_version(current, mode, root):
    major, minor, patch = stable(current)
    # Also consider existing release tags to never go backwards.
    tags = git(root, "tag", "--list").splitlines()
    releases = [stable(t.lstrip("v")) for t in tags if re.fullmatch(r"v?" + STABLE, t)]
    base = max([(major, minor, patch), *releases]) if releases else (major, minor, patch)
    bm, bn, bp = base
    result = {"patch": (bm, bn, bp + 1), "minor": (bm, bn + 1, 0), "major": (bm + 1, 0, 0)}[mode]
    return ".".join(map(str, result))


def apply(root, old, new):
    """Update every version surface and return the list of changed paths."""
    changed = []

    def update_json(rel):
        path = root / rel
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        if data.get("version") != old:
            raise ValueError(f"{rel}: expected version {old!r}, found {data.get('version')!r}")
        data["version"] = new
        path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        changed.append(rel)

    def update_go(rel):
        path = root / rel
        text = path.read_text(encoding="utf-8")
        pattern = r'(const\s+version\s*=\s*")' + re.escape(old) + r'"'
        if not re.search(pattern, text):
            raise ValueError(f"{rel}: could not find 'const version = \"{old}\"'")
        new_text = re.sub(pattern, r'\g<1>' + new + '"', text)
        path.write_text(new_text, encoding="utf-8")
        changed.append(rel)

    def update_contract(rel):
        path = root / rel
        if not path.is_file():
            return
        text = path.read_text(encoding="utf-8")
        data = json.loads(text)
        modified = False
        for case in data.get("cases", []):
            if case.get("args") == ["version"] or case.get("args") == ["--version"]:
                stdout = case.get("stdout")
                if isinstance(stdout, dict) and stdout.get("protocol") == 1:
                    # Accept either the old version or the $VERSION placeholder
                    if stdout.get("version") == old:
                        stdout["version"] = new
                        modified = True
        if modified:
            path.write_text(json.dumps(data, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
            changed.append(rel)

    update_json("template.json")
    update_json("package.json")
    update_go("cmd/mllp/main.go")
    update_contract("tests/cli-contract.json")
    return changed


def bump(root, mode, env=None):
    root = Path(root).resolve()
    env = os.environ if env is None else env

    # Validate that this is a clean workflow_dispatch on a branch.
    ref = env.get("GITHUB_REF", "")
    revision = env.get("GITHUB_SHA", "")
    if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch" or not ref.startswith("refs/heads/"):
        raise ValueError("bump must be called from a workflow_dispatch on a branch")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("GITHUB_SHA must be a full 40-hex SHA")
    if git(root, "rev-parse", "HEAD") != revision:
        raise ValueError("checkout HEAD does not match GITHUB_SHA")
    if git(root, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("working tree must be clean before bumping")

    # Fetch the branch to verify it hasn't moved.
    remote = "refs/remotes/origin/" + ref.removeprefix("refs/heads/")
    subprocess.run(["git", "fetch", "--no-tags", "origin",
                    "+" + ref + ":" + remote],
                   cwd=root, check=True, capture_output=True)
    if git(root, "rev-parse", remote) != revision:
        raise ValueError("branch moved since dispatch; run again")

    old = load_versions(root)
    new = next_version(old, mode, root)
    changed = apply(root, old, new)

    if not changed:
        raise ValueError("version bump changed nothing")

    subprocess.run(
        ["git", "-c", "user.name=github-actions[bot]",
         "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
         "add", "--", *changed],
        cwd=root, check=True, capture_output=True)
    subprocess.run(
        ["git", "-c", "user.name=github-actions[bot]",
         "-c", "user.email=41898282+github-actions[bot]@users.noreply.github.com",
         "commit", "-m", f"Bump version to {new}"],
        cwd=root, check=True, capture_output=True)
    subprocess.run(
        ["git", "push", "origin", f"HEAD:{ref}"],
        cwd=root, check=True, capture_output=True)

    new_sha = git(root, "rev-parse", "HEAD")
    result = {"old_version": old, "version": new, "tag": new,
              "source_sha": new_sha, "branch": ref, "changed_paths": changed}

    if env.get("GITHUB_OUTPUT"):
        with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as f:
            for key, value in result.items():
                v = json.dumps(value) if isinstance(value, list) else value
                f.write(f"{key}={v}\n")

    print(json.dumps(result, indent=2))
    return result


def preflight(root, env=None):
    """Validate that main is clean, version is new, and no tag for it exists yet."""
    root = Path(root).resolve()
    env = os.environ if env is None else env

    ref = env.get("GITHUB_REF", "")
    revision = env.get("GITHUB_SHA", "")
    if env.get("GITHUB_EVENT_NAME") != "workflow_dispatch":
        raise ValueError("release preflight requires workflow_dispatch")
    if ref != "refs/heads/main":
        raise ValueError("release must be dispatched from main")
    if not re.fullmatch(r"[0-9a-f]{40}", revision):
        raise ValueError("GITHUB_SHA must be a full 40-hex SHA")
    if git(root, "rev-parse", "HEAD") != revision:
        raise ValueError("checkout HEAD does not match GITHUB_SHA")
    if git(root, "status", "--porcelain", "--untracked-files=all"):
        raise ValueError("working tree must be clean")

    # Verify main ancestry
    remote = "refs/remotes/origin/main"
    subprocess.run(["git", "fetch", "--no-tags", "origin",
                    "+refs/heads/main:" + remote],
                   cwd=root, check=True, capture_output=True)
    subprocess.run(["git", "merge-base", "--is-ancestor", revision, remote],
                   cwd=root, check=True, capture_output=True)

    version = load_versions(root)
    stable(version)  # validates format

    # Version must exceed all existing stable tags
    tags = git(root, "tag", "--list").splitlines()
    releases = [stable(t.lstrip("v")) for t in tags if re.fullmatch(r"v?" + STABLE, t)]
    if releases and stable(version) <= max(releases):
        raise ValueError(
            f"source version {version} must exceed all existing stable tags; run Bump version first")

    # Tag must not already exist
    if version in tags or ("v" + version) in tags:
        raise ValueError(f"tag {version} already exists")

    result = {"source_sha": revision, "release_tag": version}

    if env.get("GITHUB_OUTPUT"):
        with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as f:
            for key, value in result.items():
                f.write(f"{key}={value}\n")

    print(json.dumps(result))
    return result


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    sub = parser.add_subparsers(dest="command", required=True)
    sub.add_parser("bump").add_argument(
        "--mode", choices=("patch", "minor", "major"), required=True)
    sub.add_parser("preflight")
    args = parser.parse_args()
    try:
        if args.command == "bump":
            bump(args.root, args.mode)
        else:
            preflight(args.root)
    except (ValueError, OSError, subprocess.SubprocessError) as e:
        parser.exit(2, f"{args.command} failed: {e}\n")


if __name__ == "__main__":
    main()
