import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import test_4d as runner


class HostRunnerTests(unittest.TestCase):
    def test_contents_release_gets_tool4d_runtime_view(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "template.json").write_text(json.dumps({
                "initialized": True, "repository": "MLLP", "version": "21.0.0",
            }), encoding="utf-8")
            fixture = root / "tests/host"
            fixture.mkdir(parents=True)
            (fixture / "environment4d.json").write_text("{}", encoding="utf-8")
            (root / "tests/probe").mkdir()
            (root / "tests/probe/main.go").write_text("package main\n", encoding="utf-8")
            component = root / "component/MLLP"
            contents = component / "Contents"
            (contents / "Resources/bin/macOS").mkdir(parents=True)
            (contents / "Libraries").mkdir()
            (contents / "MLLP.4DZ").write_bytes(b"compiled")
            (contents / "Resources/bin/macOS/mllp").write_bytes(b"native")
            (contents / "Libraries/lib4d-arm64.dylib").write_bytes(b"library")
            labels = (["version", "invalid_arguments", "nul_argument", "numeric_argument"]
                      + ["round_trip"] * 7
                      + ["message_received", "remote_ack", "graceful_stop"])

            def fake_run(args, **kwargs):
                if args[0] == "go":
                    return subprocess.CompletedProcess(args, 0)
                request_path = Path(next(arg.split("=", 1)[1] for arg in args
                                         if arg.startswith("--user-param=")))
                request = json.loads(request_path.read_text(encoding="utf-8"))
                package = request_path.parent / "Host/Components/MLLP.4dbase"
                self.assertEqual((package / "MLLP.4DZ").read_bytes(), b"compiled")
                self.assertEqual((package / "Contents/MLLP.4DZ").read_bytes(), b"compiled")
                self.assertEqual((package / "Resources/bin/macOS/mllp").read_bytes(), b"native")
                self.assertEqual((package / "Libraries/lib4d-arm64.dylib").read_bytes(), b"library")
                status = {
                    "success": True, "finished": True, "phase": "complete", "compiled": True,
                    "cases": [{"case": label, "passed": True} for label in labels],
                }
                Path(request["status"]).write_text(json.dumps(status), encoding="utf-8")
                return subprocess.CompletedProcess(args, 0)

            with patch.object(runner.subprocess, "run", side_effect=fake_run):
                result = runner.test_4d(root, "/fake/tool4d", component)
            self.assertTrue(result["compiled"])


if __name__ == "__main__":
    unittest.main()
