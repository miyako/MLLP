#!/usr/bin/env python3
"""Apple Developer ID signing and notarization for the mllp release.

Flow:
  1. Import certificate into a temporary keychain.
  2. Sign Resources/bin/macOS/mllp and any .dylib under Libraries/.
  3. Wrap the signed .4dbase in a DMG.
  4. Sign the DMG, notarize via notarytool, staple.
  5. Mount the stapled DMG and repack MLLP.zip from the mounted image.
  6. Verify the resulting ZIP contains the signed, notarized binary.
  7. Write dist/MLLP-signing.json with chain-of-custody metadata.

Requires: macOS, GitHub Actions, six secrets (see SECRET_NAMES).

Usage: python scripts/sign_release.py sign --root .
       python scripts/sign_release.py policy --root .
"""
import argparse
import base64
import binascii
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import platform
import plistlib
import re
import shlex
import shutil
import stat
import struct
import subprocess
import sys
import tempfile
import uuid
import zipfile

ROOT = Path(__file__).resolve().parents[1]

SECRET_NAMES = (
    "APPLE_DEVELOPER_ID_CERTIFICATE",
    "APPLE_DEVELOPER_ID_CERTIFICATE_PASSWORD",
    "KEYCHAIN_PASSWORD",
    "NOTARYTOOL_APPLE_ID",
    "NOTARYTOOL_TEAM_ID",
    "NOTARYTOOL_PASSWORD",
)
OPTIONAL_SECRET_NAMES = ("CODESIGN_APPLE_ID",)

SECURITY  = "/usr/bin/security"
CODESIGN  = "/usr/bin/codesign"
HDIUTIL   = "/usr/bin/hdiutil"
XCRUN     = "/usr/bin/xcrun"
GIT       = "/usr/bin/git"
TRUSTED   = {SECURITY, CODESIGN, HDIUTIL, XCRUN, GIT}

IDENTITY_LINE = re.compile(
    r'^\s*\d+\)\s+([0-9A-Fa-f]{40})\s+"(Developer ID Application: .*\(([A-Z0-9]+)\))"\s*$')


class SigningError(ValueError):
    pass


class CommandError(SigningError):
    def __init__(self, label, result, secrets):
        self.stdout = result.stdout
        super().__init__(f"{label}: exit {result.returncode}: "
                         + redact(result.stderr + "\n" + result.stdout, secrets))


def redact(text, secrets):
    values = set(secrets.values())
    cert = secrets.get("APPLE_DEVELOPER_ID_CERTIFICATE", "")
    if cert:
        values.add("".join(cert.split()))
    values.update(json.dumps(v, ensure_ascii=True)[1:-1] for v in tuple(values) if v)
    values.update(json.dumps(v, ensure_ascii=False)[1:-1] for v in tuple(values) if v)
    for v in sorted((v for v in values if v), key=len, reverse=True):
        text = text.replace(v, "[REDACTED]")
    return text


def sha256(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def load_config(root=ROOT):
    config = json.loads((Path(root) / "template.json").read_text(encoding="utf-8"))
    if config.get("schema") != 1 or config.get("language") != "go":
        raise SigningError("template.json is invalid")
    return config


def release_policy(root=ROOT):
    path = Path(root) / "release-policy.json"
    if not path.exists():
        return False
    policy = json.loads(path.read_text(encoding="utf-8"))
    if policy.get("schema") != 1 or not isinstance(policy.get("apple_notarized_versions"), list):
        raise SigningError("invalid release-policy.json")
    versions = policy["apple_notarized_versions"]
    if versions == ["*"]:
        return True
    config = load_config(root)
    return config["version"] in versions


def credentials(env):
    missing = [n for n in SECRET_NAMES if not env.get(n, "").strip()]
    if missing:
        raise SigningError("missing credentials: " + ", ".join(missing))
    secrets = {n: env[n] for n in SECRET_NAMES}
    for n in OPTIONAL_SECRET_NAMES:
        if env.get(n, "").strip():
            secrets[n] = env[n].strip()
    if secrets.get("CODESIGN_APPLE_ID") == "-":
        raise SigningError("ad-hoc signing is prohibited")
    return secrets


class Commands:
    def __init__(self, env, secrets):
        self.secrets = secrets
        self.env = {k: v for k, v in env.items()
                    if k not in SECRET_NAMES + OPTIONAL_SECRET_NAMES}
        self.env["PATH"] = "/usr/bin:/bin:/usr/sbin:/sbin"

    def run(self, label, args, timeout=120, *, cwd=None):
        if not args or args[0] not in TRUSTED:
            raise SigningError("untrusted tool")
        try:
            r = subprocess.run(
                [str(a) for a in args], env=self.env, stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                encoding="utf-8", errors="replace", timeout=timeout, check=False, cwd=cwd)
        except (OSError, subprocess.SubprocessError):
            raise SigningError(f"{label}: launch failed or timed out") from None
        if r.returncode:
            raise CommandError(label, r, self.secrets)
        return r.stdout, r.stderr


class Keychain:
    def __init__(self, commands, scratch, secrets):
        self.commands = commands
        self.secrets = secrets
        self.path = scratch / ("signing-" + uuid.uuid4().hex + ".keychain-db")
        self.p12  = scratch / "certificate.p12"
        self.previous = None
        self.created  = False

    def prepare(self, data):
        fd = os.open(self.p12, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(data)
        out, _ = self.commands.run("keychain list", [SECURITY, "list-keychains", "-d", "user"])
        self.previous = shlex.split(out)
        pw = self.secrets["KEYCHAIN_PASSWORD"]
        self.created = True
        self.commands.run("keychain create",   [SECURITY, "create-keychain", "-p", pw, self.path])
        self.commands.run("keychain unlock",   [SECURITY, "unlock-keychain", "-p", pw, self.path])
        self.commands.run("keychain settings", [SECURITY, "set-keychain-settings", "-lut", "21600", self.path])
        self.commands.run("cert import", [
            SECURITY, "import", self.p12, "-k", self.path,
            "-P", self.secrets["APPLE_DEVELOPER_ID_CERTIFICATE_PASSWORD"],
            "-T", CODESIGN])
        self.commands.run("keychain acl", [
            SECURITY, "set-key-partition-list",
            "-S", "apple-tool:,apple:,codesign:", "-s", "-k", pw, self.path])
        self.commands.run("keychain isolate",
                          [SECURITY, "list-keychains", "-d", "user", "-s", self.path])
        self.p12.unlink()

    def identity(self):
        out, _ = self.commands.run("find-identity",
                                   [SECURITY, "find-identity", "-v", "-p", "codesigning", self.path])
        found = [m for m in map(IDENTITY_LINE.match, out.splitlines()) if m]
        if len(found) != 1:
            raise SigningError(f"expected one Developer ID identity, found {len(found)}")
        fingerprint, name, team = found[0].groups()
        if team != self.secrets["NOTARYTOOL_TEAM_ID"].strip():
            raise SigningError("certificate team does not match NOTARYTOOL_TEAM_ID")
        pinned = self.secrets.get("CODESIGN_APPLE_ID")
        if pinned and pinned not in (name, fingerprint) and pinned.upper() != fingerprint.upper():
            raise SigningError("certificate does not match CODESIGN_APPLE_ID")
        return fingerprint.upper()

    def cleanup(self):
        errors = []
        if self.previous is not None:
            try:
                self.commands.run("keychain restore",
                                  [SECURITY, "list-keychains", "-d", "user", "-s", *self.previous])
            except (ValueError, OSError) as e:
                errors.append(str(e))
        if self.created:
            try:
                self.commands.run("keychain delete", [SECURITY, "delete-keychain", self.path])
            except (ValueError, OSError) as e:
                errors.append(str(e))
        try:
            self.p12.unlink(missing_ok=True)
        except OSError as e:
            errors.append(str(e))
        return errors


def macho_architectures(path):
    data = Path(path).read_bytes()
    thin = {b"\xcf\xfa\xed\xfe": "<", b"\xfe\xed\xfa\xcf": ">",
            b"\xce\xfa\xed\xfe": "<", b"\xfe\xed\xfa\xce": ">"}
    cpus = {0x01000007: "x86_64", 0x0100000C: "arm64"}
    try:
        if data[:4] in thin:
            return [cpus[struct.unpack_from(thin[data[:4]] + "I", data, 4)[0]]]
        if data[:4] in (b"\xca\xfe\xba\xbe", b"\xca\xfe\xba\xbf"):
            wide = data[:4] == b"\xca\xfe\xba\xbf"
            count = struct.unpack_from(">I", data, 4)[0]
            return [cpus[struct.unpack_from(">I", data, 8 + i * (32 if wide else 20))[0]]
                    for i in range(count)]
    except (KeyError, struct.error):
        raise SigningError("invalid Mach-O header") from None
    raise SigningError("not a supported Mach-O binary")


def sign_file(commands, path, identity, keychain, identifier, *, runtime=True):
    args = [CODESIGN, "--force", "--sign", identity, "--timestamp",
            "--keychain", keychain, "--identifier", identifier]
    if runtime:
        args += ["--options", "runtime"]
    commands.run("codesign", [*args, path])


def verify_signature(commands, path, team, *, runtime=True, architectures=None):
    commands.run("codesign verify", [CODESIGN, "--verify", "--strict", "--all-architectures", path])
    for arch in (architectures or [None]):
        args = [CODESIGN, "--display", "--verbose=4"]
        if arch:
            args += ["--arch", arch]
        out, err = commands.run("codesign display", [*args, path])
        display = out + "\n" + err
        actual_team = re.search(r"^TeamIdentifier=(.+)$", display, re.MULTILINE)
        if (not re.search(r"^Authority=Developer ID Application:", display, re.MULTILINE)
                or actual_team is None or actual_team.group(1).strip() != team
                or re.search(r"^Signature=adhoc$", display, re.MULTILINE)
                or (runtime and not re.search(
                    r"^CodeDirectory .*flags=.*\(.*\bruntime\b.*\)", display, re.MULTILINE))
                or not re.search(r"^Timestamp=.+$", display, re.MULTILINE)):
            raise SigningError("required Developer ID, team, timestamp or runtime missing")


def notarize(commands, dmg, secrets):
    creds = ["--apple-id", secrets["NOTARYTOOL_APPLE_ID"],
             "--team-id", secrets["NOTARYTOOL_TEAM_ID"],
             "--password", secrets["NOTARYTOOL_PASSWORD"]]
    command_error = None
    try:
        out, _ = commands.run("notarytool submit", [
            XCRUN, "notarytool", "submit", dmg, *creds,
            "--wait", "--timeout", "30m", "--output-format", "json",
        ], timeout=1860)
    except CommandError as e:
        command_error = e
        out = e.stdout
    try:
        response = json.loads(out)
    except json.JSONDecodeError:
        if command_error:
            raise command_error
        raise SigningError("notarytool: invalid JSON response") from None
    identifier = response.get("id")
    if not isinstance(identifier, str):
        if command_error:
            raise command_error
        raise SigningError("notarytool: missing submission id")
    try:
        identifier = str(uuid.UUID(identifier))
    except ValueError:
        raise SigningError("notarytool: invalid submission UUID") from None
    if response.get("status") != "Accepted":
        if command_error:
            raise command_error
        raise SigningError(f"notarytool: status is not Accepted (got {response.get('status')!r})")
    if command_error:
        raise command_error
    commands.run("staple",   [XCRUN, "stapler", "staple",    dmg])
    commands.run("validate", [XCRUN, "stapler", "validate",  dmg])
    return identifier


def detach(commands, mount):
    errors = []
    for extra in ([], ["-force"]):
        try:
            commands.run("hdiutil detach", [HDIUTIL, "detach", *extra, mount])
            return []
        except SigningError as e:
            errors.append(str(e))
    return errors


def repack_from_mount(commands, dmg, scratch, component_name, signed_paths, secrets):
    """Mount the notarized DMG, verify signatures, repack MLLP.zip."""
    from package_component import write_zip
    mount = scratch / "mount"
    mount.mkdir()
    dest = scratch / "MLLP.zip"
    failure = None
    cleanup = []
    attached = True
    try:
        out, _ = commands.run("hdiutil attach", [
            HDIUTIL, "attach", dmg, "-readonly", "-nobrowse",
            "-mountpoint", mount, "-plist"])
        info = plistlib.loads(out.encode("utf-8"))
        entities = info.get("system-entities", [])
        points = [e.get("mount-point") for e in entities if e.get("mount-point")]
        if points != [str(mount)]:
            raise SigningError(f"unexpected mount points: {points}")
        # Verify signatures on the mounted files
        for rel in signed_paths:
            path = mount / component_name / rel
            verify_signature(commands, path, secrets["NOTARYTOOL_TEAM_ID"],
                             architectures=macho_architectures(path))
        # Repack from the mounted image
        base = mount / component_name
        entries = []
        for path in sorted(base.rglob("*")):
            if path.is_file():
                rel = path.relative_to(mount).as_posix()
                mode = stat.S_IMODE(path.stat().st_mode)
                entries.append((rel, path.read_bytes(), mode))
        write_zip(dest, entries)
    except (ValueError, OSError, plistlib.InvalidFileException) as e:
        failure = e
    finally:
        if attached:
            cleanup = detach(commands, mount)
    if failure or cleanup:
        raise SigningError("; ".join(([str(failure)] if failure else []) + cleanup))
    return dest


@contextmanager
def private_workspace(build):
    tmp = tempfile.TemporaryDirectory(prefix="mllp-signing-", dir=build)
    scratch = Path(tmp.name)
    failure = None
    try:
        scratch.chmod(0o700)
        yield scratch
    except Exception as e:
        failure = e
    finally:
        try:
            tmp.cleanup()
        except OSError as e:
            if failure is None:
                failure = e
    if failure:
        raise SigningError(str(failure))


def sign_release(root=ROOT, env=None, *, require_apple_signing=False):
    root = Path(root).resolve()
    env = os.environ if env is None else env

    if platform.system() != "Darwin" or env.get("GITHUB_ACTIONS") != "true":
        raise SigningError("sign requires macOS GitHub Actions")

    tag = env.get("RELEASE_TAG") or env.get("GITHUB_REF_NAME")
    source_sha = env.get("RELEASE_SHA") or env.get("GITHUB_SHA")
    repo = env.get("GITHUB_REPOSITORY", "")
    if not repo or not tag:
        raise SigningError("GITHUB_REPOSITORY and release tag are required")

    config = load_config(root)
    if config["version"] != tag:
        raise SigningError(f"release tag {tag!r} does not match template.json version {config['version']!r}")
    if not (release_policy(root) or require_apple_signing):
        raise SigningError("this version is not opted in to Apple notarization")

    secrets = credentials(env)
    cert_data = base64.b64decode("".join(secrets["APPLE_DEVELOPER_ID_CERTIFICATE"].split()))
    if not cert_data:
        raise SigningError("empty certificate")
    if not isinstance(source_sha, str) or not re.fullmatch(r"[0-9a-fA-F]{40}", source_sha):
        raise SigningError("RELEASE_SHA must be a 40-hex SHA")

    component = root / "host-4d/component/mllp"
    unsigned = root / "dist/MLLP.zip"
    if not unsigned.is_file() or unsigned.is_symlink():
        raise SigningError("dist/MLLP.zip is required before signing")
    unsigned_hash = sha256(unsigned)

    build = root / "build"
    build.mkdir(exist_ok=True)
    commands = Commands(env, secrets)
    head, _ = commands.run("git HEAD", [GIT, "rev-parse", "HEAD"], cwd=root)
    if head.strip().lower() != source_sha.lower():
        raise SigningError("HEAD does not match RELEASE_SHA")

    mac = component / "Resources/bin/macOS/mllp"
    libraries = sorted(p for p in (component / "Libraries").rglob("*")
                       if p.is_file()) if (component / "Libraries").exists() else []
    to_sign = [mac]
    for lib in libraries:
        try:
            macho_architectures(lib)
            to_sign.append(lib)
        except SigningError:
            if lib.suffix in {".dylib", ".so"}:
                raise
    relative_paths = [p.relative_to(component).as_posix() for p in to_sign]

    with private_workspace(build) as scratch:
        keychain = Keychain(commands, scratch, secrets)
        failure = None
        cleanup_errors = []
        proof = None
        try:
            keychain.prepare(cert_data)
            identity = keychain.identity()
            team = secrets["NOTARYTOOL_TEAM_ID"].strip()

            for path, rel in zip(to_sign, relative_paths):
                sign_file(commands, path, identity, keychain.path,
                          f"org.4d.mllp.{rel.replace('/', '.')}")
                verify_signature(commands, path, team, architectures=macho_architectures(path))

            # Stage the signed component for DMG creation
            staged_dir = scratch / "payload"
            staged_dir.mkdir()
            staged = staged_dir / "mllp.4dbase"
            shutil.copytree(component, staged)

            dmg = scratch / "MLLP.dmg"
            commands.run("hdiutil create", [
                HDIUTIL, "create", "-srcfolder", staged_dir,
                "-volname", "mllp", "-fs", "HFS+", "-format", "UDZO", dmg])
            sign_file(commands, dmg, identity, keychain.path,
                      "org.4d.mllp.release", runtime=False)
            verify_signature(commands, dmg, team, runtime=False)
            submission_id = notarize(commands, dmg, secrets)
            verify_signature(commands, dmg, team, runtime=False)

            final_zip = repack_from_mount(
                commands, dmg, scratch, "mllp.4dbase", relative_paths, secrets)

            proof = {
                "schema": 1,
                "version": config["version"],
                "sourceSHA": source_sha.lower(),
                "releaseTag": tag,
                "unsignedZIPSHA256": unsigned_hash,
                "signedFiles": [{"path": r, "verified": True} for r in relative_paths],
                "notarization": {"status": "Accepted", "submissionUUID": submission_id},
                "dmg": {"stapled": True, "validated": True, "sha256": sha256(dmg)},
                "zip": {
                    "sha256": sha256(final_zip), "stapled": False,
                    "notarizedViaDMG": True, "origin": "final-mounted-accepted-DMG",
                },
            }
        except (ValueError, OSError, TypeError, KeyError, zipfile.BadZipFile) as e:
            failure = e
        finally:
            cleanup_errors = keychain.cleanup()
        if failure or cleanup_errors:
            raise SigningError(redact(
                "; ".join(([str(failure)] if failure else []) + cleanup_errors), secrets))

        # The unsigned ZIP must still be intact before it is replaced; this
        # must run before the atomic write below overwrites it.
        if sha256(unsigned) != unsigned_hash:
            raise SigningError("unsigned MLLP.zip changed during signing")

        # Atomically write outputs from the still-open workspace
        pending = []
        try:
            proof_path = scratch / "MLLP-signing.json"
            proof_path.write_text(json.dumps(proof, indent=2) + "\n", encoding="utf-8")
            for src, dst_name in [(final_zip, "MLLP.zip"), (scratch / "MLLP.dmg", "MLLP.dmg"),
                                  (proof_path, "MLLP-signing.json")]:
                dst = root / "dist" / dst_name
                with tempfile.NamedTemporaryFile(prefix=".sign-", dir=root / "dist", delete=False) as f:
                    pending.append((Path(f.name), dst))
                    f.write(src.read_bytes())
                    os.fchmod(f.fileno(), stat.S_IMODE(src.stat().st_mode))
            for tmp, dst in pending:
                tmp.replace(dst)
        finally:
            for tmp, _ in pending:
                tmp.unlink(missing_ok=True)

    print("Apple notarization Accepted: dist/MLLP.zip, dist/MLLP.dmg, dist/MLLP-signing.json")
    return proof


def policy_command(root=ROOT, env=None, *, require_apple_signing=False):
    env = os.environ if env is None else env
    enabled = release_policy(root) or require_apple_signing
    if env.get("GITHUB_OUTPUT"):
        with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as f:
            f.write(f"apple_signing={str(enabled).lower()}\n")
    print("apple-notarized" if enabled else "unsigned")
    return enabled


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("policy", "sign"))
    parser.add_argument("--root", type=Path, default=ROOT)
    parser.add_argument("--require-apple-signing", action="store_true")
    args = parser.parse_args()
    try:
        if args.command == "policy":
            policy_command(args.root, require_apple_signing=args.require_apple_signing)
        else:
            sign_release(args.root, require_apple_signing=args.require_apple_signing)
    except (ValueError, OSError, TypeError, KeyError) as e:
        secrets = {n: os.environ.get(n, "") for n in SECRET_NAMES}
        print(f"signing failed: {redact(str(e), secrets)}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
