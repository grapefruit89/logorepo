"""Tests for tools/build-sprite.py (stdlib only).

Run: python3 -m unittest discover -s tests
"""

import importlib.util
import unittest
from pathlib import Path
from xml.etree import ElementTree as ET

ROOT = Path(__file__).resolve().parent.parent
_spec = importlib.util.spec_from_file_location(
    "build_sprite", ROOT / "tools" / "build-sprite.py"
)
builder = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(builder)

SVG = "http://www.w3.org/2000/svg"


def parse(markup):
    return ET.fromstring(markup)


class NamespaceClassesTest(unittest.TestCase):
    def test_same_class_in_two_logos_stays_separate(self):
        logo_a = parse(
            f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
            "<style>.st0{fill:#f00}</style>"
            '<path class="st0" d="M0 0h10v10H0z"/></svg>'
        )
        logo_b = parse(
            f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
            "<style>.st0{fill:#00f}</style>"
            '<path class="st0" d="M0 0h10v10H0z"/></svg>'
        )
        builder.namespace_classes(logo_a, "logo-a")
        builder.namespace_classes(logo_b, "logo-b")

        self.assertIn("._logo-a-st0{fill:#f00}", logo_a[0].text)
        self.assertIn("._logo-b-st0{fill:#00f}", logo_b[0].text)
        self.assertEqual(logo_a[1].get("class"), "_logo-a-st0")
        self.assertEqual(logo_b[1].get("class"), "_logo-b-st0")

    def test_longer_class_name_is_not_partially_rewritten(self):
        root = parse(
            f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
            "<style>.st0{fill:#f00}.st01{fill:#0f0}</style>"
            '<path class="st0 st01" d="M0 0h10v10H0z"/></svg>'
        )
        builder.namespace_classes(root, "logo")
        self.assertIn("._logo-st0{fill:#f00}", root[0].text)
        self.assertIn("._logo-st01{fill:#0f0}", root[0].text)

    def test_id_selectors_in_style_are_rewritten(self):
        root = parse(
            f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
            "<style>#grad{stop-color:#f00}</style>"
            '<path d="M0 0h10v10H0z"/></svg>'
        )
        builder.namespace_classes(root, "logo", {"grad": "_logo-grad"})
        self.assertIn("#_logo-grad{stop-color:#f00}", root[0].text)


class CopyRootAttrsTest(unittest.TestCase):
    def test_presentation_attrs_survive(self):
        root = parse(
            f'<svg xmlns="{SVG}" viewBox="0 0 24 24" fill="currentColor"'
            ' fill-rule="evenodd" clip-rule="evenodd" opacity=".9">'
            '<path d="M0 0h24v24H0z"/></svg>'
        )
        symbol = ET.Element(f"{{{SVG}}}symbol")
        builder.copy_root_attrs(root, symbol, "test.svg")
        self.assertEqual(symbol.get("fill"), "currentColor")
        self.assertEqual(symbol.get("fill-rule"), "evenodd")
        self.assertEqual(symbol.get("clip-rule"), "evenodd")
        self.assertEqual(symbol.get("opacity"), ".9")

    def test_unknown_attr_warns_instead_of_vanishing(self):
        import contextlib
        import io

        root = parse(
            f'<svg xmlns="{SVG}" viewBox="0 0 24 24" frobnicate="yes">'
            '<path d="M0 0h24v24H0z"/></svg>'
        )
        symbol = ET.Element(f"{{{SVG}}}symbol")
        stderr = io.StringIO()
        with contextlib.redirect_stderr(stderr):
            builder.copy_root_attrs(root, symbol, "test.svg")
        self.assertIn("frobnicate", stderr.getvalue())
        self.assertIsNone(symbol.get("frobnicate"))


if __name__ == "__main__":
    unittest.main()
