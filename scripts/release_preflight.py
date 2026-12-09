#!/usr/bin/env python3
"""MLLP release preflight: dispatch guards, release history and tag availability.

MLLP keeps the literal-free version layout (template.json, package.json and
cli/main.go only), so unlike the canonical release_source.preflight this
validates exactly what MLLP carries — no canonical Documentation, README or
host-contract version surfaces — while reusing the canonical origin, ancestry
and availability checks.
"""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess

from bump_release import configuration
from bump_version import STABLE, dispatch_source, git, stable
from ci_config import ROOT
from release_ref import available, require_main


def check_history(version, tags):
    """The release version must be newer than every existing stable tag."""
    releases = [stable(tag.removeprefix("v")) for tag in tags
                if re.fullmatch("v?" + STABLE, tag, flags=re.ASCII)]
    if releases and stable(version) <= max(releases):
        raise ValueError("source version must exceed stable release history; run Bump version first")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, default=ROOT)
    args = parser.parse_args()
    try:
        _, revision = dispatch_source()
        require_main()
        root = args.root.resolve()
        repository = os.environ["GITHUB_REPOSITORY"]
        version = configuration(root, repository)["version"]
        git("fetch", "--no-tags", "origin", "+refs/heads/main:refs/remotes/origin/main")
        git("merge-base", "--is-ancestor", revision, "refs/remotes/origin/main")
        check_history(version, git("tag", "--list").splitlines())
        available(root, repository, version)
        result = {"source_sha": revision, "release_tag": version}
    except (ValueError, OSError, KeyError, TypeError, subprocess.SubprocessError) as error:
        parser.exit(2, f"release preflight failed: {error}\n")
    if os.environ.get("GITHUB_OUTPUT"):
        with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
            for key, value in result.items():
                stream.write(f"{key}={value}\n")
    print(json.dumps(result))


if __name__ == "__main__":
    main()
