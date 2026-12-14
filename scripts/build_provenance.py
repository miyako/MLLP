"""Content identity for same-source CLI builds, independent of checkout directory."""
import hashlib
import json
import os
from pathlib import Path
import re
import subprocess


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def source_digest(root):
    root = Path(root).resolve()
    files = [root / "template.json", root / "package.json"]
    if (root / "workflow-contract.json").exists():
        files.append(root / "workflow-contract.json")
    # Sort by the ordinal POSIX path string: sorting Path objects directly is
    # case-insensitive on Windows and case-sensitive elsewhere, which made the
    # same checkout hash differently per platform (vendored mixed-case names).
    files += sorted((path for path in (root / "cli").rglob("*")
                     if path.is_file() and path.relative_to(root / "cli").parts[0] not in {"target", "build"}),
                    key=lambda path: path.relative_to(root).as_posix())
    digest = hashlib.sha256()
    for path in files:
        if any(parent.is_symlink() for parent in [path, *path.parents]):
            raise ValueError("CLI source inputs must not traverse symlinks")
        digest.update(path.relative_to(root).as_posix().encode("utf-8") + b"\0" + path.read_bytes() + b"\0")
    return digest.hexdigest()


def commit(root):
    result = subprocess.run(["git", "rev-parse", "--show-toplevel", "HEAD"], cwd=root,
                            capture_output=True, text=True)
    if result.returncode:
        return None  # Disposable Use-this-template validation fixtures may have no .git.
    lines = result.stdout.splitlines()
    if len(lines) != 2:
        return None
    # A component may be hosted inside a larger worktree (monorepo): the
    # enclosing repository's HEAD is its release revision, matching the exact
    # dispatch SHA the workflows bind evidence to. Only reject roots outside
    # any repository (or outside the resolved toplevel).
    toplevel = Path(lines[0]).resolve()
    if not Path(root).resolve().is_relative_to(toplevel):
        return None
    return lines[1]


def record(root, target, executable, tested, toolchain):
    status = {"schema": 1, "target": target, "source_sha256": source_digest(root),
              "commit": commit(root), "binary_sha256": sha256(executable),
              "execution": "passed" if tested else "not_run", "toolchain": toolchain}
    executable.with_name("build-manifest.json").write_text(json.dumps(status, indent=2) + "\n")
    return status


def verify(root, target, executable):
    manifest = executable.with_name("build-manifest.json")
    if not manifest.is_file() or manifest.is_symlink():
        raise ValueError("missing build-manifest.json; rebuild all targets from the current source")
    status = json.loads(manifest.read_text())
    expected = {"target": target, "source_sha256": source_digest(root),
                "commit": commit(root), "binary_sha256": sha256(executable)}
    # The Windows Authenticode signing service replaces the built executable
    # with its signed form. Accept that substitution only with the central
    # evidence file binding the exact recorded build hash to the signed hash;
    # the evidence chain then replaces the direct binary hash comparison.
    signed_sha = verify_signing_evidence(root, executable, status)
    if signed_sha is not None:
        del expected["binary_sha256"]
    mismatched = sorted(name for name, value in expected.items() if status.get(name) != value)
    if mismatched:
        raise ValueError("stale or mixed-source CLI build manifest ({}): {}".format(
            ", ".join(mismatched), target))
    return status


def verify_signing_evidence(root, executable, status):
    """Return the evidenced signed SHA-256, or None when no evidence is present.

    Raises for any evidence file that does not bind the recorded unsigned build
    to the currently staged signed bytes under the approved central service.
    """
    import verify_signed_windows_artifact as service
    evidence_path = executable.with_name(executable.name + ".signing-evidence.json")
    if evidence_path.is_symlink():
        raise ValueError("signing evidence must not be a symlink")
    if not evidence_path.is_file():
        return None
    evidence = json.loads(evidence_path.read_text())
    if not isinstance(evidence, dict) or evidence.get("schema_version") != 1 \
            or not isinstance(evidence.get("source"), dict):
        raise ValueError("malformed Windows signing evidence: " + evidence_path.name)
    source = evidence["source"]
    repository = os.environ.get("GITHUB_REPOSITORY")
    if repository and source.get("repository") != repository:
        raise ValueError("signing evidence does not name this repository")
    if (source.get("workflow_ref") != service.CALLER_WORKFLOW
            or source.get("service_workflow_ref") != service.CENTRAL_WORKFLOW
            or source.get("ref") != "refs/heads/main"
            or source.get("event") != "workflow_dispatch"
            or source.get("commit") != status.get("commit")):
        raise ValueError("signing evidence does not bind the approved release run and build commit")
    files = evidence.get("files")
    if not isinstance(files, list) or len(files) != 1 or not isinstance(files[0], dict):
        raise ValueError("signing evidence must contain exactly the approved executable")
    item = files[0]
    if item.get("path") != executable.name:
        raise ValueError("signing evidence names an unexpected executable")
    if item.get("original_sha256") != status.get("binary_sha256"):
        raise ValueError("signing evidence does not match the recorded unsigned build hash")
    signed_sha = item.get("signed_sha256")
    if not isinstance(signed_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{64}", signed_sha):
        raise ValueError("signing evidence signed SHA-256 is missing or malformed")
    if signed_sha.lower() != sha256(executable):
        raise ValueError("staged executable does not match the evidenced signed bytes")
    signature = item.get("signature")
    if not isinstance(signature, dict) \
            or signature.get("valid") is not True \
            or signature.get("timestamped") is not True \
            or signature.get("subject") != service.PUBLISHER_SUBJECT \
            or signature.get("profile_eku") != service.PROFILE_EKU \
            or str(signature.get("signer_root_sha256", "")).lower() != service.SIGNER_ROOT_SHA256 \
            or str(signature.get("timestamp_root_sha256", "")).lower() != service.TIMESTAMP_ROOT_SHA256:
        raise ValueError("signing evidence signature or timestamp validation failed")
    return signed_sha.lower()
