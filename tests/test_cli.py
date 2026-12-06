import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


ROOT = Path(__file__).resolve().parents[1]
USAGE_ERROR = (
    b'{"code":"startup_error","kind":"error",'
    b'"message":"usage: mllp <listen|connect|send|convert|probe|version>","protocol":1}\n'
)
UTF8_ERROR = (
    b'{"code":"startup_error","kind":"error",'
    b'"message":"arguments must be valid UTF-8","protocol":1}\n'
)
SAMPLE_ER7 = (
    "MSH|^~\\&|APP|FAC|APP2|FAC2|20240101||ADT^A01|MSG00001|P|2.5\r"
    "EVN|A01|20240101\r"
)


def json_line(value):
    return (json.dumps(value, ensure_ascii=False, separators=(",", ":")) + "\n").encode("utf-8")


class GoCLI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        selected = os.environ.get("TEST_CLI_LANGUAGE")
        if selected == "none":
            raise unittest.SkipTest("CLI toolchain disabled by TEST_CLI_LANGUAGE=none")
        if selected not in (None, "go"):
            raise RuntimeError("TEST_CLI_LANGUAGE must be none or go")
        config = json.loads((ROOT / "template.json").read_text(encoding="utf-8"))
        if not config.get("initialized") or config.get("language") != "go":
            raise RuntimeError("template.json must configure an initialized Go CLI")
        original = ROOT / "cli"
        if not original.is_dir():
            raise RuntimeError("missing CLI source directory: " + str(original))
        if shutil.which("go") is None:
            raise RuntimeError("configured Go toolchain unavailable: go")

        scratch = tempfile.TemporaryDirectory(prefix=".cli-test path ", dir=Path(__file__).parent)
        cls.addClassCleanup(scratch.cleanup)
        root = Path(scratch.name)
        source = root / "source"
        shutil.copytree(original, source)
        executable_name = config["cli"] + (".exe" if os.name == "nt" else "")
        directory_name = "executables with spaces 世界"
        if os.name == "posix":
            directory_name += ' "quotes"'
        execution_directory = root / directory_name
        execution_directory.mkdir()
        cls.executable = execution_directory / executable_name
        work = root / "work"
        work.mkdir()
        environment = os.environ.copy()
        environment.pop("GOOS", None)
        environment.pop("GOARCH", None)
        environment.update(
            CGO_ENABLED="0",
            TMPDIR=str(work),
            GOCACHE=str(root / "go-cache"),
            GOPATH=str(root / "go-path"),
            GOTOOLCHAIN="local",
            GOPROXY="off",
            GOSUMDB="off",
            GOTMPDIR=str(work),
        )
        for command in [
            ["go", "test", "./..."],
            ["go", "build", "-o", str(cls.executable), "."],
        ]:
            result = subprocess.run(
                command, cwd=source, env=environment, capture_output=True, timeout=180
            )
            if result.returncode:
                raise RuntimeError(
                    "Go validation failed: " + repr(command) + "\n"
                    + result.stdout.decode("utf-8", errors="replace")
                    + result.stderr.decode("utf-8", errors="replace")
                )

    def assert_result(self, arguments, status, stdout, stderr):
        result = subprocess.run(
            [os.fspath(self.executable), *arguments], capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, status)
        self.assertEqual(result.stdout, stdout)
        self.assertEqual(result.stderr, stderr)

    def assert_error(self, arguments, message):
        result = subprocess.run(
            [os.fspath(self.executable), *arguments], capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, 2)
        self.assertEqual(result.stdout, b"")
        payload = json.loads(result.stderr)
        self.assertEqual(payload["protocol"], 1)
        self.assertEqual(payload["kind"], "error")
        self.assertEqual(payload["code"], "startup_error")
        self.assertEqual(payload["message"], message)

    def test_version(self):
        version = json.loads((ROOT / "template.json").read_text(encoding="utf-8"))["version"]
        expected = json_line({"protocol": 1, "version": version})
        self.assert_result(["version"], 0, expected, b"")
        self.assert_result(["--version"], 0, expected, b"")

    def test_usage_errors(self):
        cases = [
            [],
            ["unknown"],
            ["--help"],
            ["help"],
            ["VERSION"],
            ["greet", "--name", "World"],
            ["generate"],
        ]
        for arguments in cases:
            with self.subTest(arguments=arguments):
                self.assert_result(arguments, 2, b"", USAGE_ERROR)

    def test_flag_errors(self):
        cases = [
            (["convert"], "convert: --from and --to are required"),
            (["convert", "--from", "er7"], "convert: --from and --to are required"),
            (["convert", "--from", "xml", "--to", "json"],
             'convert: unsupported --from format "xml" (supported: er7)'),
            (["convert", "--from", "er7", "--to", "xml"],
             'convert: unsupported --to format "xml" (supported: json, fhir)'),
            (["listen", "--bind", "0.0.0.0:2575"],
             "listen: --bind requires a concrete IP address; wildcard binds are forbidden"),
            (["listen", "--bind", "not-an-address"],
             "listen: invalid --bind address: address not-an-address: missing port in address"),
            (["listen", "--tls-cert", "cert.pem"],
             "listen: --tls-cert and --tls-key must be supplied together"),
        ]
        for arguments, message in cases:
            with self.subTest(arguments=arguments):
                self.assert_error(arguments, message)

    @unittest.skipUnless(os.name == "posix", "raw byte arguments require POSIX")
    def test_malformed_utf8(self):
        for value in [
            b"\x80", b"\xff", b"\xc0\xaf", b"\xc2", b"\xe2\x82",
            b"\xed\xa0\x80", b"\xf4\x90\x80\x80", b"version\xfe",
        ]:
            for arguments in ([value], [b"convert", value]):
                with self.subTest(arguments=arguments):
                    self.assert_result(arguments, 2, b"", UTF8_ERROR)

    def test_convert_json_from_stdin(self):
        result = subprocess.run(
            [os.fspath(self.executable), "convert", "--from", "er7", "--to", "json"],
            input=SAMPLE_ER7.encode("utf-8"), capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        value = json.loads(result.stdout)
        self.assertEqual(set(value), {
            "protocol", "kind", "id", "connectionId", "direction",
            "receivedAt", "transport", "hl7",
        })
        self.assertEqual(value["protocol"], 1)
        self.assertEqual(value["kind"], "message")
        self.assertEqual(value["connectionId"], "offline")
        self.assertEqual(value["direction"], "inbound")
        hl7 = value["hl7"]
        self.assertEqual(hl7["version"], "2.5")
        self.assertEqual(hl7["messageType"], "ADT^A01")
        self.assertEqual(hl7["controlId"], "MSG00001")
        self.assertEqual(result.stdout, json_line(value))

    def test_convert_normalizes_line_endings(self):
        for payload in (SAMPLE_ER7, SAMPLE_ER7.replace("\r", "\r\n"), SAMPLE_ER7.replace("\r", "\n")):
            with self.subTest(line_ending=repr(payload[-8:])):
                result = subprocess.run(
                    [os.fspath(self.executable), "convert", "--from", "er7", "--to", "json"],
                    input=payload.encode("utf-8"), capture_output=True, timeout=10
                )
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(json.loads(result.stdout)["hl7"]["controlId"], "MSG00001")

    def test_convert_json_from_file(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "message.hl7"
            path.write_bytes(SAMPLE_ER7.encode("utf-8"))
            result = subprocess.run(
                [os.fspath(self.executable), "convert", "--from", "er7", "--to", "json",
                 "--file", str(path)],
                capture_output=True, timeout=10
            )
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(json.loads(result.stdout)["hl7"]["controlId"], "MSG00001")

    def test_convert_fhir_bundle(self):
        result = subprocess.run(
            [os.fspath(self.executable), "convert", "--from", "er7", "--to", "fhir"],
            input=SAMPLE_ER7.encode("utf-8"), capture_output=True, timeout=10
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        value = json.loads(result.stdout)
        self.assertEqual(value["fhirVersion"], "R4")
        self.assertEqual(value["resource"]["resourceType"], "Bundle")
        self.assertEqual(result.stdout, json_line(value))

    def test_convert_rejects_malformed_input(self):
        for payload in (b"", b"x", b"EVN|A01\r"):
            with self.subTest(payload=payload):
                result = subprocess.run(
                    [os.fspath(self.executable), "convert", "--from", "er7", "--to", "json"],
                    input=payload, capture_output=True, timeout=10
                )
                self.assertEqual(result.returncode, 2)
                self.assertEqual(result.stdout, b"")
                payload_error = json.loads(result.stderr)
                self.assertEqual(payload_error["code"], "startup_error")


if __name__ == "__main__":
    unittest.main()
