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


class ValidateContentTest(unittest.TestCase):
    def check(self, markup, raw=""):
        builder.validate_content(parse(markup), "test.svg", raw)

    def test_clean_logo_passes(self):
        self.check(
            f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
            '<defs><linearGradient id="g"/></defs>'
            '<path fill="url(#g)" d="M0 0h10v10H0z"/>'
            '<use href="#g"/></svg>'
        )

    def test_script_rejected(self):
        with self.assertRaises(ValueError):
            self.check(
                f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
                "<script>alert(1)</script></svg>"
            )

    def test_event_handler_rejected(self):
        with self.assertRaises(ValueError):
            self.check(
                f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
                '<path onclick="alert(1)" d="M0 0h10v10H0z"/></svg>'
            )

    def test_foreign_object_rejected(self):
        with self.assertRaises(ValueError):
            self.check(
                f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
                "<foreignObject><body/></foreignObject></svg>"
            )

    def test_external_href_rejected(self):
        with self.assertRaises(ValueError):
            self.check(
                f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
                '<image href="https://example.com/x.png"/></svg>'
            )

    def test_external_css_url_rejected(self):
        with self.assertRaises(ValueError):
            self.check(
                f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
                "<style>.a{fill:url(https://example.com/x)}</style></svg>"
            )

    def test_javascript_url_rejected(self):
        with self.assertRaises(ValueError):
            self.check(
                f'<svg xmlns="{SVG}" viewBox="0 0 10 10">'
                '<a href="javascript:alert(1)">'
                '<path d="M0 0h10v10H0z"/></a></svg>'
            )

    def test_doctype_rejected(self):
        with self.assertRaises(ValueError):
            self.check(
                f'<svg xmlns="{SVG}" viewBox="0 0 10 10"/>',
                raw='<!DOCTYPE svg [<!ENTITY x "y">]>',
            )


class ExpandUseTest(unittest.TestCase):
    def test_use_transform_wraps_target_transform(self):
        # Regression: nixos tore apart in the sprite because the
        # combined transform list was in the wrong order.
        root = parse(
            f'<svg xmlns="{SVG}" viewBox="-40 -40 80 80">'
            '<defs><path id="a" d="M0 0h10v10H0z"'
            ' transform="matrix(1 0 .5 .866 0 0)"/></defs>'
            '<use href="#a" transform="rotate(120)"/></svg>'
        )
        builder.expand_use_elements(root)
        path = root.find(f"{{{SVG}}}path")
        self.assertEqual(
            path.get("transform"),
            "rotate(120) matrix(1 0 .5 .866 0 0)",
        )


class CanonicalCanvasTest(unittest.TestCase):
    def build(self, markup):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.svg"
            path.write_text(markup, encoding="utf-8")
            return builder.build_symbol(path)

    def test_canonical_viewbox_accepted(self):
        symbol = self.build(
            f'<svg xmlns="{SVG}" viewBox="0 0 512 512">'
            '<path d="M0 0h512v512H0z"/></svg>'
        )
        self.assertEqual(symbol.get("viewBox"), "0 0 512 512")

    def test_missing_viewbox_rejected(self):
        # Without a viewBox the logo would not scale in the sprite.
        with self.assertRaises(ValueError):
            self.build(
                f'<svg xmlns="{SVG}" width="24" height="24">'
                '<path d="M0 0h24v24H0z"/></svg>'
            )

    def test_foreign_viewbox_rejected_with_instructions(self):
        with self.assertRaisesRegex(ValueError, "normalize-logo"):
            self.build(
                f'<svg xmlns="{SVG}" viewBox="0 0 24 24">'
                '<path d="M0 0h24v24H0z"/></svg>'
            )


class MetadataTest(unittest.TestCase):
    def test_unknown_id_rejected(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            meta = Path(tmp) / "logos.json"
            meta.write_text(json.dumps({"nope": {"scale": 1.1}}))
            original = builder.METADATA
            builder.METADATA = meta
            try:
                with self.assertRaises(ValueError):
                    builder.load_metadata({"jellyfin"})
            finally:
                builder.METADATA = original

    def test_unknown_key_rejected(self):
        import json
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            meta = Path(tmp) / "logos.json"
            meta.write_text(json.dumps({"jellyfin": {"colour": "red"}}))
            original = builder.METADATA
            builder.METADATA = meta
            try:
                with self.assertRaises(ValueError):
                    builder.load_metadata({"jellyfin"})
            finally:
                builder.METADATA = original

    def test_scale_wraps_content_about_center(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.svg"
            path.write_text(
                f'<svg xmlns="{SVG}" viewBox="0 0 512 512">'
                '<path d="M128 128h256v256H128z"/></svg>',
                encoding="utf-8",
            )
            symbol = builder.build_symbol(path, {"scale": 1.5})
            wrapper = symbol.find(f"{{{SVG}}}g")
            self.assertEqual(
                wrapper.get("transform"),
                "translate(256 256) scale(1.5) translate(-256 -256)",
            )


class VariantTest(unittest.TestCase):
    def test_circle_variant_references_base(self):
        symbol = builder.make_variant("jellyfin", "circle")
        self.assertEqual(symbol.get("id"), "jellyfin--circle")
        self.assertEqual(symbol.get("viewBox"), "0 0 512 512")
        circle = symbol.find(f"{{{SVG}}}circle")
        self.assertEqual(circle.get("r"), "256")
        use = symbol.find(f"{{{SVG}}}use")
        self.assertEqual(use.get("href"), "#jellyfin")

    def test_tile_variant_uses_metadata_background(self):
        symbol = builder.make_variant(
            "karakeep", "tile", {"background": "#111827"}
        )
        rect = symbol.find(f"{{{SVG}}}rect")
        self.assertEqual(rect.get("fill"), "#111827")
        self.assertEqual(rect.get("rx"), "112")


class ReservedSuffixTest(unittest.TestCase):
    def test_variant_suffix_as_filename_rejected(self):
        with self.assertRaises(SystemExit):
            builder.validate_filenames([Path("foo--circle.svg")])

    def test_normal_filename_accepted(self):
        builder.validate_filenames([Path("jellyfin.svg")])


class DarkModeProtectionTest(unittest.TestCase):
    def test_symbol_carries_forced_color_protection(self):
        import tempfile

        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "test.svg"
            path.write_text(
                f'<svg xmlns="{SVG}" viewBox="0 0 512 512"'
                ' style="flex:none">'
                '<path d="M0 0h512v512H0z"/></svg>',
                encoding="utf-8",
            )
            symbol = builder.build_symbol(path)
            style = symbol.get("style")
            self.assertIn("forced-color-adjust:none", style)
            self.assertIn("color-scheme:light", style)
            self.assertIn("flex:none", style)

    def test_variant_carries_forced_color_protection(self):
        symbol = builder.make_variant("jellyfin", "tile")
        self.assertIn(
            "forced-color-adjust:none", symbol.get("style")
        )


if __name__ == "__main__":
    unittest.main()
