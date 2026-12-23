#!/usr/bin/env python3
"""Normalize a logo SVG onto the canonical 0 0 512 512 canvas.

The artwork itself is not rewritten: all children are wrapped in a
<g transform="translate(...) scale(...)"> that maps the original
viewBox onto the canonical canvas, centered, aspect preserved.
Without a viewBox the file would not scale at all (1 unit = 1 px:
clipped when displayed smaller, tiny in the corner when larger), so
every logo in logos/ must carry exactly viewBox="0 0 512 512".

Usage: python3 tools/normalize-logo.py logos/<name>.svg [...]
"""

from pathlib import Path
from xml.etree import ElementTree as ET
import re
import sys

CANVAS = 512


def fmt(value):
    text = f"{value:.6f}".rstrip("0").rstrip(".")
    return text if text not in ("-0", "") else "0"


def source_box(root, filename):
    viewbox = root.get("viewBox")
    if viewbox:
        parts = [float(p) for p in re.split(r"[\s,]+", viewbox.strip()) if p]
        if len(parts) != 4 or parts[2] <= 0 or parts[3] <= 0:
            raise ValueError(f"{filename}: ungültige viewBox {viewbox!r}")
        return parts

    width, height = root.get("width"), root.get("height")
    try:
        return [0.0, 0.0, float(width), float(height)]
    except (TypeError, ValueError):
        raise ValueError(
            f"{filename}: keine viewBox und keine numerischen "
            "width/height — ohne viewBox skaliert das Logo nicht"
        )


def normalize(path):
    text = path.read_text(encoding="utf-8")
    root = ET.fromstring(text)
    x, y, width, height = source_box(root, path.name)

    if (x, y, width, height) == (0, 0, CANVAS, CANVAS) and not (
        root.get("width") or root.get("height")
    ):
        print(f"  {path.name}: bereits kanonisch")
        return False

    scale = CANVAS / max(width, height)
    tx = (CANVAS - width * scale) / 2 - x * scale
    ty = (CANVAS - height * scale) / 2 - y * scale
    transform = f"translate({fmt(tx)} {fmt(ty)}) scale({fmt(scale)})"

    # Textual wrap: keeps the original formatting and path data
    # byte-identical, only the root tag and the wrapper are new.
    open_match = re.search(r"<svg\b[^>]*>", text)
    close_match = re.search(r"</svg\s*>\s*$", text)
    if not open_match or not close_match:
        raise ValueError(f"{path.name}: <svg>-Root nicht gefunden")

    root_tag = open_match.group(0)
    root_tag = re.sub(r'\sviewBox="[^"]*"', "", root_tag)
    root_tag = re.sub(r'\s(?:width|height)="[^"]*"', "", root_tag)
    root_tag = root_tag[:-1] + f' viewBox="0 0 {CANVAS} {CANVAS}">'

    inner = text[open_match.end():close_match.start()]
    new_text = (
        text[:open_match.start()]
        + root_tag
        + f'<g transform="{transform}">'
        + inner
        + "</g></svg>\n"
    )
    path.write_text(new_text, encoding="utf-8")
    print(f"  {path.name}: {x:g} {y:g} {width:g} {height:g} -> 512x512 ({transform})")
    return True


def main(argv):
    if not argv:
        print(__doc__)
        return 2
    for name in argv:
        normalize(Path(name))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except ValueError as error:
        print(f"✗ Fehler: {error}", file=sys.stderr)
        sys.exit(1)
