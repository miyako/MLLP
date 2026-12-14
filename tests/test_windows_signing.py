"""Central Windows Authenticode signing regressions use synthetic files only."""
import hashlib
import json
import os
import shutil
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import build_provenance
import verify_signed_windows_artifact as service


def _pe(tag):
    """Minimal x64 PE32+ image with a distinctive trailing marker."""
    image = bytearray(b"MZ" + b"\x00" * 62)
    image[60:64] = (128).to_bytes(4, "little")   # e_lfanew
    image += b"\x00" * 64
    image[128:132] = b"PE\0\0"
    image[132:134] = (0x8664).to_bytes(2, "little")
    image += b"\x00" * 18
    image[152:154] = (0x20B).to_bytes(2, "little")
    return bytes(image) + tag


def _signature():
    return {
        "valid": True,
        "timestamped": True,
        "subject": service.PUBLISHER_SUBJECT,
        "profile_eku": service.PROFILE_EKU,
        "signer_root_sha256": service.SIGNER_ROOT_SHA256,
        "timestamp_root_sha256": service.TIMESTAMP_ROOT_SHA256,
    }


def _evidence(commit, original_sha, signed_sha, run_id="1", attempt="1",
              artifact_id="42", artifact_sha="a" * 64, **overrides):
    source = {
        "repository": service.REPOSITORY,
        "repository_id": service.REPOSITORY_ID,
        "owner_id": service.OWNER_ID,
        "workflow_ref": service.CALLER_WORKFLOW,
        "service_workflow_ref": service.CENTRAL_WORKFLOW,
        "ref": "refs/heads/main",
        "event": "workflow_dispatch",
        "commit": commit,
        "run_id": run_id,
        "run_attempt": attempt,
        "artifact_id": artifact_id,
        "artifact_sha256": "sha256:" + artifact_sha,
        "policy_ref": service.CENTRAL_POLICY,
        "policy_sha": "b" * 40,
    }
    source.update(overrides.get("source", {}))
    evidence = {
        "schema_version": 1,
        "source": source,
        "files": [{
            "path": service.EXECUTABLE,
            "original_sha256": original_sha,
            "signed_sha256": signed_sha,
            "signature": _signature(),
        }],
    }
    evidence.update(overrides.get("evidence", {}))
    return evidence


class BuildProvenanceSigningTests(unittest.TestCase):
    def setUp(self):
        self.workspace = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.workspace, ignore_errors=True)
        self.target = Path(self.workspace) / "windows-x64"
        self.target.mkdir()
        self.executable = self.target / "mllp.exe"
        self.executable.write_bytes(_pe(b"unsigned"))
        self.status = build_provenance.record(ROOT, "windows-x64", self.executable, True, "test")
        self.signed = self.target / "signed.tmp"
        self.signed.write_bytes(_pe(b"signed!"))

    def tearDown(self):
        os.environ.pop("GITHUB_REPOSITORY", None)

    def stage_signed(self, evidence, executable_bytes=None):
        shutil.copyfile(self.signed, self.executable)
        (self.target / "mllp.exe.signing-evidence.json").write_text(
            json.dumps(evidence, indent=2) + "\n")
        if executable_bytes is not None:
            self.executable.write_bytes(executable_bytes)

    def evidence(self, **overrides):
        commit = overrides.pop("commit", self.status["commit"])
        return _evidence(commit, self.status["binary_sha256"],
                         hashlib.sha256(_pe(b"signed!")).hexdigest(), **overrides)

    def test_unsigned_verification_is_unchanged(self):
        self.assertEqual(build_provenance.verify(ROOT, "windows-x64", self.executable),
                         self.status)

    def test_signed_substitution_requires_evidence(self):
        shutil.copyfile(self.signed, self.executable)
        with self.assertRaises(ValueError):
            build_provenance.verify(ROOT, "windows-x64", self.executable)

    def test_valid_evidence_accepts_signed_executable(self):
        self.stage_signed(self.evidence())
        self.assertEqual(build_provenance.verify(ROOT, "windows-x64", self.executable),
                         self.status)

    def test_evidence_binds_repository_when_in_github_actions(self):
        os.environ["GITHUB_REPOSITORY"] = service.REPOSITORY
        self.stage_signed(self.evidence())
        self.assertIsNotNone(build_provenance.verify(ROOT, "windows-x64", self.executable))
        os.environ["GITHUB_REPOSITORY"] = "miyako/other"
        with self.assertRaises(ValueError):
            build_provenance.verify(ROOT, "windows-x64", self.executable)

    def test_tampered_signed_bytes_are_rejected(self):
        self.stage_signed(self.evidence(), executable_bytes=_pe(b"tampered"))
        with self.assertRaises(ValueError):
            build_provenance.verify(ROOT, "windows-x64", self.executable)

    def test_evidence_must_match_recorded_unsigned_build(self):
        evidence = self.evidence()
        evidence["files"][0]["original_sha256"] = "c" * 64
        self.stage_signed(evidence)
        with self.assertRaises(ValueError):
            build_provenance.verify(ROOT, "windows-x64", self.executable)

    def test_evidence_must_bind_the_release_commit(self):
        self.stage_signed(self.evidence(commit="d" * 40))
        with self.assertRaises(ValueError):
            build_provenance.verify(ROOT, "windows-x64", self.executable)

    def test_evidence_must_carry_the_publisher_signature(self):
        evidence = self.evidence()
        evidence["files"][0]["signature"]["subject"] = "CN=Unexpected"
        self.stage_signed(evidence)
        with self.assertRaises(ValueError):
            build_provenance.verify(ROOT, "windows-x64", self.executable)

    def test_evidence_must_require_timestamp(self):
        evidence = self.evidence()
        evidence["files"][0]["signature"]["timestamped"] = False
        self.stage_signed(evidence)
        with self.assertRaises(ValueError):
            build_provenance.verify(ROOT, "windows-x64", self.executable)

    def test_symlinked_evidence_is_rejected(self):
        evidence_path = self.target / "mllp.exe.signing-evidence.json"
        evidence_path.symlink_to(self.executable)
        with self.assertRaises(ValueError):
            build_provenance.verify(ROOT, "windows-x64", self.executable)


class CentralArtifactVerificationTests(unittest.TestCase):
    def setUp(self):
        self.workspace = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.workspace, ignore_errors=True)
        self.original = _pe(b"unsigned")
        self.signed = _pe(b"signed!")
        self.expected = {
            "run_id": "7",
            "run_attempt": "1",
            "head_sha": "e" * 40,
            "artifact_id": "99",
            "artifact_digest": "sha256:" + "1" * 64,
            "unsigned_artifact_id": "42",
            "unsigned_artifact_digest": "sha256:" + "a" * 64,
        }

    def artifact(self, **overrides):
        return _evidence(
            self.expected["head_sha"],
            hashlib.sha256(self.original).hexdigest(),
            hashlib.sha256(self.signed).hexdigest(),
            run_id=self.expected["run_id"],
            attempt=self.expected["run_attempt"],
            artifact_id=self.expected["unsigned_artifact_id"],
            artifact_sha=self.expected["unsigned_artifact_digest"].split(":", 1)[1],
            **overrides)

    def layout(self, evidence, *, signed_bytes=None):
        root = self.workspace / "windows-signed"
        (root / "original").mkdir(parents=True)
        (root / "signed").mkdir()
        (root / "evidence.json").write_text(json.dumps(evidence, indent=2) + "\n")
        (root / "original" / service.EXECUTABLE).write_bytes(self.original)
        (root / "signed" / service.EXECUTABLE).write_bytes(
            self.signed if signed_bytes is None else signed_bytes)
        return root

    def test_valid_artifact_layout_passes(self):
        evidence = service._verify_artifact_files(self.layout(self.artifact()), self.expected)
        self.assertEqual(evidence["files"][0]["path"], service.EXECUTABLE)

    def test_unexpected_layout_is_rejected(self):
        root = self.layout(self.artifact())
        (root / "extra.txt").write_text("surprise")
        with self.assertRaises(ValueError):
            service._verify_artifact_files(root, self.expected)

    def test_tampered_signed_copy_is_rejected(self):
        with self.assertRaises(ValueError):
            service._verify_artifact_files(
                self.layout(self.artifact(), signed_bytes=_pe(b"evil")), self.expected)

    def test_unbound_run_is_rejected(self):
        with self.assertRaises(ValueError):
            service._verify_artifact_files(
                self.layout(self.artifact(source={"run_id": "8"})), self.expected)

    def test_wrong_publisher_is_rejected(self):
        evidence = self.artifact()
        evidence["files"][0]["signature"]["subject"] = "CN=Other Publisher"
        with self.assertRaises(ValueError):
            service._verify_artifact_files(self.layout(evidence), self.expected)

    def test_non_pe_bytes_are_rejected(self):
        with self.assertRaises(ValueError):
            service._verify_artifact_files(
                self.layout(self.artifact(), signed_bytes=b"not a PE file"), self.expected)

    def test_signed_artifact_metadata_binding(self):
        artifact = {
            "id": 99,
            "expired": False,
            "name": "windows-signed-7-1",
            "digest": self.expected["artifact_digest"],
            "workflow_run": {"id": 7, "head_sha": self.expected["head_sha"],
                             "repository_id": int(service.REPOSITORY_ID)},
        }
        service._verify_artifact_metadata(artifact, self.expected)
        artifact["name"] = "windows-signed-7-2"
        with self.assertRaises(ValueError):
            service._verify_artifact_metadata(artifact, self.expected)


if __name__ == "__main__":
    unittest.main()
