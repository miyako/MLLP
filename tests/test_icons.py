"""Icon generator tests: synthetic PNG chunks never touch the component assets."""
import base64
import json
from pathlib import Path
import struct
import sys
import unittest
import zlib


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import generate_icons


def chunk(kind, payload):
    return (struct.pack(">I", len(payload)) + kind + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF))


def make_png(width=1, height=1, color_type=2):
    channels = {0: 1, 2: 3, 3: 1, 4: 2, 6: 4}[color_type]
    ihdr = struct.pack(">IIBBBBB", width, height, 8, color_type, 0, 0, 0)
    chunks = [chunk(b"IHDR", ihdr)]
    if color_type == 3:
        chunks.append(chunk(b"PLTE", b"\x00\x00\x00"))
    scanline = b"\x00" + b"\x00" * (width * channels)
    chunks.extend((chunk(b"IDAT", zlib.compress(scanline * height)),
                   chunk(b"IEND", b"")))
    return b"\x89PNG\r\n\x1a\n" + b"".join(chunks)


def svg_embedded_png(path):
    svg = path.read_text(encoding="utf-8")
    marker = 'xlink:href="data:image/png;base64,'
    start = svg.index(marker) + len(marker)
    end = svg.index('" y="0"/>', start)
    return base64.b64decode(svg[start:end], validate=True)


class IconTests(unittest.TestCase):
    def test_png_validator_requires_512x512_rgba(self):
        generate_icons.validate_png(make_png(width=512, height=512, color_type=6))
        for kwargs in ({"width": 2, "height": 1},
                       {"width": 512, "height": 512, "color_type": 2},
                       {"width": 256, "height": 256, "color_type": 6}):
            with self.subTest(**kwargs):
                with self.assertRaisesRegex(ValueError, "512x512"):
                    generate_icons.validate_png(make_png(**kwargs))
        with self.assertRaisesRegex(ValueError, "not a PNG"):
            generate_icons.validate_png(b"not a PNG")

    def test_committed_icons_match_assets_logo_png(self):
        name = json.loads((ROOT / "template.json").read_text())["repository"]
        resources = ROOT / "component" / name / "Resources"
        source = (ROOT / "assets" / "logo.png").read_bytes()
        generate_icons.validate_png(source)
        expected_svg = generate_icons.render_svg(source)
        self.assertEqual((resources / "logo.png").read_bytes(), source)
        self.assertEqual((ROOT / "assets" / "logo.svg").read_bytes(), expected_svg)
        self.assertEqual((resources / "logo.svg").read_bytes(), expected_svg)
        self.assertEqual(svg_embedded_png(resources / "logo.svg"), source)


if __name__ == "__main__":
    unittest.main()
