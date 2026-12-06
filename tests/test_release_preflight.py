"""Release preflight tests: history guard and the dispatched preflight flow."""
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
import sys
sys.path.insert(0, str(ROOT / "scripts"))

import release_preflight
from release_preflight import check_history


class CheckHistoryTests(unittest.TestCase):
    def test_accepts_versions_newer_than_every_stable_tag(self):
        self.assertIsNone(check_history("0.1.6", []))
        self.assertIsNone(check_history("0.2.0", ["v0.1.9", "v0.1.6"]))

    def test_rejects_versions_at_or_behind_release_history(self):
        with self.assertRaisesRegex(ValueError, "Bump version"):
            check_history("0.1.6", ["v0.1.6"])
        with self.assertRaisesRegex(ValueError, "Bump version"):
            check_history("0.1.5", ["v0.1.6", "v0.1.2"])


class PreflightFlowTests(unittest.TestCase):
    def test_dispatched_preflight_writes_outputs(self):
        scratch = tempfile.TemporaryDirectory(prefix=".preflight-test-")
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name).resolve()
        output = root / "github-output.txt"
        environment = {"GITHUB_OUTPUT": str(output), "GITHUB_REPOSITORY": "miyako/MLLP"}
        result = {"version": "0.1.6"}
        with patch.object(release_preflight, "dispatch_source",
                          return_value=("refs/heads/main", "a" * 40)), \
             patch.object(release_preflight, "require_main"), \
             patch.object(release_preflight, "configuration", return_value=result), \
             patch.object(release_preflight, "available"), \
             patch.object(release_preflight, "git", return_value=""), \
             patch.dict("os.environ", environment, clear=True):
            with patch.object(sys, "argv", ["release_preflight.py", "--root", str(root)]):
                captured = json.loads(self.capture_stdout(release_preflight.main))
        self.assertEqual(captured, {"source_sha": "a" * 40, "release_tag": "0.1.6"})
        self.assertEqual(sorted(line.split("=")[0] for line in
                                output.read_text().splitlines()),
                         ["release_tag", "source_sha"])

    @staticmethod
    def capture_stdout(function):
        import contextlib
        import io
        buffer = io.StringIO()
        with contextlib.redirect_stdout(buffer):
            function()
        return buffer.getvalue()


if __name__ == "__main__":
    unittest.main()
