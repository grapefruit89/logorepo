#!/usr/bin/env python3

from pathlib import Path
from xml.etree import ElementTree as ET
import json
import re
import sys

ROOT = Path(__file__).resolve().parent.parent
LOGOS = ROOT / "logos"
OUTPUT = ROOT / "icons.svg"
PREVIEW_OUTPUT = ROOT / "preview.svg"
MANIFEST_OUTPUT = ROOT / "manifest.json"
METADATA = ROOT / "logos.json"

# Keys allowed per logo in logos.json. Unknown ids/keys are a build
# error so typos cannot silently do nothing.
METADATA_KEYS = {"scale", "background", "padding", "variants"}

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"

ET.register_namespace("", SVG_NS)

URL_REF_RE = re.compile(r"url\(#([^)]+)\)")
HASH_REF_RE = re.compile(r"^#(.+)$")
PAINT_TAGS = {
    "linearGradient",
    "radialGradient",
    "pattern",
    "clipPath",
    "mask",
    "filter",
    "marker",
}


def local_name(tag):
    return tag.rsplit("}", 1)[-1]


def make_id(filename):
    name = Path(filename).stem.lower()
    name = re.sub(r"[^a-z0-9_-]+", "-", name)
    name = re.sub(r"-+", "-", name)
    return name.strip("-")


FILENAME_RE = re.compile(r"^[a-z0-9-]+\.svg$")


def validate_filenames(files):
    """Reject filenames that don't survive as a raw GitHub URL as-is.

    make_id() already normalizes the sprite id regardless of the source
    filename, but consumers (e.g. Homepage) link directly to
    logos/<filename>.svg, so the filename itself has to be clean too.
    """
    reserved = [
        path
        for path in files
        if path.stem.endswith(("--circle", "--tile"))
    ]
    if reserved:
        raise SystemExit(
            "Fehler: Die Suffixe --circle und --tile sind für generierte "
            "Varianten reserviert und dürfen kein Dateiname sein:\n\n"
            + "\n".join(f"    {path.name}" for path in reserved)
        )

    invalid = [path for path in files if not FILENAME_RE.match(path.name)]

    if not invalid:
        return

    lines = [
        f"    {path.name}  ->  {make_id(path.name)}.svg"
        for path in invalid
    ]

    raise SystemExit(
        "Fehler: Dateinamen in logos/ dürfen nur a-z, 0-9 und - enthalten "
        "(Endung .svg, keine Leerzeichen/Großbuchstaben):\n\n"
        + "\n".join(lines)
        + "\n\nBitte umbenennen (git mv) und erneut pushen."
    )


FORBIDDEN_TAGS = {
    "script",
    "foreignobject",
    "iframe",
    "object",
    "embed",
    "form",
    "input",
    "audio",
    "video",
    "handler",
}

# url(...) references inside attributes/styles; only #fragment targets
# are allowed into the sprite.
URL_VALUE_RE = re.compile(r"url\(\s*['\"]?([^)'\"]+)['\"]?\s*\)")


def validate_content(root, filename, raw_text=""):
    """Reject active/external content before it reaches the sprite.

    Logos come from third-party sources. Inlined into a page, a
    <script>, an on* handler or a javascript: URL would be XSS, and an
    external href would turn every consumer into a tracker/offline
    break. Embedded raster images are allowed but reported, because
    they silently bloat the sprite (maintainerr: 68 KB PNG).
    """
    if "<!DOCTYPE" in raw_text or "<!ENTITY" in raw_text:
        raise ValueError(
            f"{filename}: DOCTYPE/ENTITY ist nicht erlaubt "
            "(Entity-Expansion / externe Entities)"
        )

    for element in root.iter():
        tag = local_name(element.tag).lower()

        if tag in FORBIDDEN_TAGS:
            raise ValueError(
                f"{filename}: <{tag}> ist in Logos nicht erlaubt"
            )

        for name, value in element.attrib.items():
            attr = local_name(name).lower()
            stripped = value.strip()

            if attr.startswith("on") and len(attr) > 2:
                raise ValueError(
                    f"{filename}: Event-Handler {attr!r} ist nicht erlaubt"
                )

            if attr == "href":
                if stripped.startswith("#"):
                    pass
                elif stripped.lower().startswith("data:image/"):
                    print(
                        f"Warnung: {filename}: eingebettetes Rasterbild "
                        f"({len(stripped) // 1024} KB data:-URL) im Logo",
                        file=sys.stderr,
                    )
                else:
                    raise ValueError(
                        f"{filename}: externe Referenz {stripped[:60]!r} "
                        "ist nicht erlaubt (nur #fragment)"
                    )

            for target in URL_VALUE_RE.findall(value):
                if not target.strip().startswith("#"):
                    raise ValueError(
                        f"{filename}: externe url()-Referenz "
                        f"{target.strip()[:60]!r} ist nicht erlaubt"
                    )

            if "javascript:" in value.lower().replace(" ", ""):
                raise ValueError(
                    f"{filename}: javascript:-URL ist nicht erlaubt"
                )

        if tag == "style" and element.text:
            css = element.text
            for target in URL_VALUE_RE.findall(css):
                if not target.strip().startswith("#"):
                    raise ValueError(
                        f"{filename}: externe url()-Referenz im <style> "
                        f"{target.strip()[:60]!r} ist nicht erlaubt"
                    )
            lowered = css.lower().replace(" ", "")
            if "javascript:" in lowered or "expression(" in lowered:
                raise ValueError(
                    f"{filename}: aktives CSS im <style> ist nicht erlaubt"
                )


def load_svg(path):
    try:
        tree = ET.parse(path)
    except ET.ParseError as error:
        raise ValueError(f"{path.name}: ungültiges SVG/XML: {error}")

    root = tree.getroot()

    if local_name(root.tag) != "svg":
        raise ValueError(f"{path.name}: Root-Element ist kein <svg>")

    return root


def modernize_xlink(root):
    xlink_href = f"{{{XLINK_NS}}}href"

    for element in root.iter():
        if xlink_href in element.attrib:
            value = element.attrib.pop(xlink_href)
            element.set("href", value)


def collect_ids(root):
    ids = {}

    for element in root.iter():
        element_id = element.get("id")
        if element_id:
            ids[element_id] = element

    return ids


def referenced_ids(root):
    found = set()

    for element in root.iter():
        for value in element.attrib.values():
            found.update(URL_REF_RE.findall(value))

            match = HASH_REF_RE.match(value)
            if match:
                found.add(match.group(1))

        if element.text:
            found.update(URL_REF_RE.findall(element.text))

    return found


def rewrite_value(value, mapping):
    def replace_url(match):
        old_id = match.group(1)
        new_id = mapping.get(old_id, old_id)
        return f"url(#{new_id})"

    value = URL_REF_RE.sub(replace_url, value)

    match = HASH_REF_RE.match(value)
    if match:
        old_id = match.group(1)
        if old_id in mapping:
            value = f"#{mapping[old_id]}"

    return value


def clone_element(element, drop_id=True):
    attrib = dict(element.attrib)
    if drop_id:
        attrib.pop("id", None)

    clone = ET.Element(element.tag, attrib)
    clone.text = element.text
    clone.tail = element.tail

    for child in element:
        clone.append(clone_element(child, drop_id=drop_id))

    return clone


def local_href(element):
    value = element.get("href")
    if not value:
        return None

    match = HASH_REF_RE.match(value)
    if not match:
        return None

    return match.group(1)


def combine_transform(base, extra):
    parts = [part for part in (base, extra) if part]
    return " ".join(parts) if parts else None


def expand_use_elements(root):
    """Replace local <use href=\"#id\"> with copies of the referenced nodes.

    That removes geometry IDs that would otherwise leak into the sprite
    and make the public logo IDs ambiguous.
    """
    for _ in range(32):
        uses = [
            element
            for element in root.iter()
            if local_name(element.tag) == "use" and local_href(element)
        ]

        if not uses:
            return

        ids = collect_ids(root)
        expanded = 0

        for use in uses:
            parent = None
            index = None

            for candidate in root.iter():
                children = list(candidate)
                if use in children:
                    parent = candidate
                    index = children.index(use)
                    break

            if parent is None:
                continue

            target_id = local_href(use)
            target = ids.get(target_id)

            if target is None or target is use:
                continue

            replacement = clone_element(target, drop_id=True)

            for name, value in use.attrib.items():
                if name in {"id", "href"}:
                    continue

                if name == "transform":
                    # Transform lists apply outermost first: the <use>
                    # transform wraps the target's own transform.
                    # Reversed, nixos (matrix + rotate uses) tore apart.
                    replacement.set(
                        "transform",
                        combine_transform(value, replacement.get("transform")),
                    )
                    continue

                if name not in replacement.attrib:
                    replacement.set(name, value)

            replacement.tail = use.tail
            parent.remove(use)
            parent.insert(index, replacement)
            expanded += 1

        if expanded == 0:
            return

    raise ValueError("konnte interne <use>-Referenzen nicht vollständig auflösen")


def parent_of(root, target):
    for element in root.iter():
        if target in list(element):
            return element
    return None


def drop_unused_defs(root):
    used = referenced_ids(root)

    for defs in list(root.iter()):
        if local_name(defs.tag) != "defs":
            continue

        for child in list(defs):
            # <style> has no id but styles the whole logo (oauth2-proxy
            # keeps its .cls-1 rule inside <defs>); dropping it would
            # silently unstyle the logo.
            if local_name(child.tag) == "style":
                continue
            child_id = child.get("id")
            if child_id and child_id in used:
                continue
            defs.remove(child)

        if len(defs) == 0:
            parent = parent_of(root, defs)
            if parent is not None:
                parent.remove(defs)


def namespace_internal_ids(root, symbol_id):
    """Keep only referenced paint-server IDs. Prefix them so they cannot be
    mistaken for public logo IDs when someone scans every id attribute.
    """
    existing = collect_ids(root)
    used = referenced_ids(root)
    mapping = {}

    for old_id, element in existing.items():
        if old_id not in used:
            del element.attrib["id"]
            continue

        if local_name(element.tag) not in PAINT_TAGS:
            del element.attrib["id"]
            continue

        new_id = f"_{symbol_id}-{old_id}"
        mapping[old_id] = new_id
        element.set("id", new_id)

    if mapping:
        for element in root.iter():
            for name, value in list(element.attrib.items()):
                rewritten = rewrite_value(value, mapping)
                if rewritten != value:
                    element.set(name, rewritten)

            if element.text:
                rewritten = rewrite_value(element.text, mapping)
                if rewritten != element.text:
                    element.text = rewritten

    drop_unused_defs(root)

    return mapping


def namespace_classes(root, symbol_id, id_mapping=None):
    """Prefix CSS class names (and #id selectors in <style>) per logo.

    Source files bring generic classes like .st0/.st1/.cls-1. Without a
    prefix, two logos using the same class with different declarations
    would restyle each other in the combined sprite, and the classes
    would leak into any page that inlines the sprite.
    """
    classes = set()

    for element in root.iter():
        value = element.get("class")
        if value:
            classes.update(value.split())

    mapping = {name: f"_{symbol_id}-{name}" for name in classes}

    if mapping:
        for element in root.iter():
            value = element.get("class")
            if value:
                element.set(
                    "class",
                    " ".join(mapping.get(name, name) for name in value.split()),
                )

    # Rewrite selectors inside <style>: .old-class and #old-id.
    # The lookahead keeps longer names that merely start with the old
    # name (e.g. .st01 when renaming .st0) untouched.
    selector_map = {}
    for old, new in mapping.items():
        selector_map[f".{old}"] = f".{new}"
    for old, new in (id_mapping or {}).items():
        selector_map[f"#{old}"] = f"#{new}"

    if selector_map:
        pattern = re.compile(
            "("
            + "|".join(
                re.escape(old)
                for old in sorted(selector_map, key=len, reverse=True)
            )
            + r")(?![A-Za-z0-9_-])"
        )

        for element in root.iter():
            if local_name(element.tag) == "style" and element.text:
                element.text = pattern.sub(
                    lambda match: selector_map[match.group(1)],
                    element.text,
                )


# Presentation attributes that may sit on a source <svg> root and must
# survive onto the <symbol>, or the logo renders differently in the
# sprite than standalone (hermes lost fill-rule="evenodd" this way).
ROOT_ATTRS = (
    "preserveAspectRatio",
    "fill",
    "fill-opacity",
    "fill-rule",
    "stroke",
    "stroke-width",
    "stroke-opacity",
    "stroke-linecap",
    "stroke-linejoin",
    "stroke-miterlimit",
    "stroke-dasharray",
    "stroke-dashoffset",
    "clip-rule",
    "clip-path",
    "mask",
    "filter",
    "color",
    "opacity",
    "style",
    "font-family",
    "font-size",
    "font-weight",
    "text-anchor",
)

# Root attributes that are meaningless on a <symbol> and are dropped
# silently. Anything else unknown is reported instead of swallowed.
ROOT_ATTRS_DROPPED = {
    "id",
    "x",
    "y",
    "width",
    "height",
    "viewBox",
    "version",
    "data-name",
}


def copy_root_attrs(root, symbol, filename):
    for attribute in ROOT_ATTRS:
        value = root.get(attribute)
        if value is not None:
            if attribute == "style" and symbol.get("style"):
                # Keep the dark-mode protection, append source style
                # without duplicating its declarations.
                extra = ";".join(
                    part
                    for part in value.split(";")
                    if part.strip()
                    and "forced-color-adjust" not in part
                    and "color-scheme" not in part
                )
                if extra:
                    symbol.set("style", symbol.get("style") + ";" + extra)
            else:
                symbol.set(attribute, value)

    for attribute in root.attrib:
        name = local_name(attribute)
        if (
            name in ROOT_ATTRS
            or name in ROOT_ATTRS_DROPPED
            or name.startswith("data-")
            or attribute.startswith("{http://www.w3.org/XML/1998/namespace}")
            or attribute.startswith("{http://www.w3.org/2000/xmlns/}")
        ):
            continue
        print(
            f"Warnung: {filename}: Root-Attribut {name!r} wird nicht "
            "auf das <symbol> übernommen",
            file=sys.stderr,
        )


def load_metadata(symbol_ids):
    if not METADATA.exists():
        return {}

    data = json.loads(METADATA.read_text(encoding="utf-8"))
    metadata = {}

    for symbol_id, entry in data.items():
        if symbol_id.startswith("_"):
            continue
        if symbol_id not in symbol_ids:
            raise ValueError(
                f"logos.json: unbekannte Logo-ID {symbol_id!r} "
                "(keine passende Datei in logos/)"
            )
        if not isinstance(entry, dict):
            raise ValueError(f"logos.json: {symbol_id!r} muss ein Objekt sein")
        unknown = set(entry) - METADATA_KEYS
        if unknown:
            raise ValueError(
                f"logos.json: {symbol_id!r} hat unbekannte Schlüssel "
                f"{sorted(unknown)} (erlaubt: {sorted(METADATA_KEYS)})"
            )
        metadata[symbol_id] = entry

    return metadata


def build_symbol(path, metadata=None):
    symbol_id = make_id(path.name)

    if not symbol_id:
        raise ValueError(
            f"{path.name}: konnte keine gültige Sprite-ID erzeugen"
        )

    root = load_svg(path)
    validate_content(root, path.name, path.read_text(encoding="utf-8", errors="replace"))

    viewbox = root.get("viewBox")

    # Canonical canvas for every logo. Without a viewBox an SVG does
    # not scale (1 unit = 1 px: clipped or tiny in the corner), and
    # mixed viewBoxes make variants and optical sizing uncomputable.
    # tools/normalize-logo.py maps any source onto the canvas.
    if viewbox != "0 0 512 512":
        raise ValueError(
            f"{path.name}: viewBox muss '0 0 512 512' sein "
            f"(ist: {viewbox!r}). Bitte normalisieren: "
            f"python3 tools/normalize-logo.py logos/{path.name}"
        )

    modernize_xlink(root)
    expand_use_elements(root)
    drop_unused_defs(root)
    id_mapping = namespace_internal_ids(root, symbol_id)
    namespace_classes(root, symbol_id, id_mapping)

    leftover_uses = [
        element
        for element in root.iter()
        if local_name(element.tag) == "use" and local_href(element)
    ]
    if leftover_uses:
        raise ValueError(
            f"{path.name}: unaufgelöste interne Referenz {[local_href(u) for u in leftover_uses]}"
        )

    symbol = ET.Element(
        f"{{{SVG_NS}}}symbol",
        {
            "id": symbol_id,
            "viewBox": viewbox,
            # Brand colors are fixed (#17): forced-colors mode and
            # dark-mode recoloring must not touch them. copy_root_attrs
            # may append a source style after this.
            "style": "forced-color-adjust:none;color-scheme:light",
        },
    )

    copy_root_attrs(root, symbol, path.name)

    children = list(root)
    for child in children:
        root.remove(child)

    # Optical size correction (#6): a few logos carry so much built-in
    # air that they look smaller than the rest in a grid. logos.json
    # holds the measured correction factor for those exceptions;
    # everyone else stays at scale 1 (padding is the consumer's job).
    scale = (metadata or {}).get("scale", 1)
    if scale != 1:
        if not isinstance(scale, (int, float)) or not 0.5 <= scale <= 2:
            raise ValueError(
                f"logos.json: scale für {symbol_id!r} muss zwischen "
                f"0.5 und 2 liegen (ist: {scale!r})"
            )
        wrapper = ET.Element(
            f"{{{SVG_NS}}}g",
            {
                "transform": (
                    f"translate(256 256) scale({scale}) "
                    "translate(-256 -256)"
                )
            },
        )
        for child in children:
            wrapper.append(child)
        symbol.append(wrapper)
    else:
        for child in children:
            symbol.append(child)

    return symbol


def indent(element, level=0):
    indentation = "\n" + "  " * level

    if len(element):
        if not element.text or not element.text.strip():
            element.text = indentation + "  "

        for child in element:
            indent(child, level + 1)

            if not child.tail or not child.tail.strip():
                child.tail = indentation + "  "

        element[-1].tail = indentation


PREVIEW_COLS = 6
PREVIEW_CELL = 96
PREVIEW_LABEL = 22
PREVIEW_GAP = 28
PREVIEW_PAD = 28
PREVIEW_HEADING = 34


def build_preview_document(all_symbols, sections, metadata=None):
    """Standalone preview.svg: symbol definitions plus a visible sheet.

    Kept out of icons.svg (#11) so the production sprite contains only
    symbols. The definitions are copied in because an SVG loaded as
    <img> cannot reference external files.
    """
    cols = PREVIEW_COLS
    width = PREVIEW_PAD * 2 + cols * PREVIEW_CELL + (cols - 1) * PREVIEW_GAP

    height = PREVIEW_PAD
    for _title, ids in sections:
        rows = (len(ids) + cols - 1) // cols
        height += (
            PREVIEW_HEADING
            + rows * (PREVIEW_CELL + PREVIEW_LABEL)
            + (rows - 1) * PREVIEW_GAP
            + PREVIEW_GAP
        )
    height += PREVIEW_PAD - PREVIEW_GAP

    document = ET.Element(
        f"{{{SVG_NS}}}svg",
        {
            "viewBox": f"0 0 {width} {height}",
            "width": str(width),
            "height": str(height),
            "role": "img",
        },
    )

    for symbol in all_symbols:
        document.append(clone_element(symbol, drop_id=False))

    document.append(
        ET.Element(
            f"{{{SVG_NS}}}rect",
            {"width": "100%", "height": "100%", "fill": "#f3f4f6"},
        )
    )

    y_offset = PREVIEW_PAD

    for title, ids in sections:
        heading = ET.Element(
            f"{{{SVG_NS}}}text",
            {
                "x": str(PREVIEW_PAD),
                "y": str(y_offset + 20),
                "font-family": "ui-sans-serif, system-ui, sans-serif",
                "font-size": "18",
                "font-weight": "600",
                "fill": "#111827",
            },
        )
        heading.text = title
        document.append(heading)
        y_offset += PREVIEW_HEADING

        for index, symbol_id in enumerate(ids):
            col = index % cols
            row = index // cols
            x = PREVIEW_PAD + col * (PREVIEW_CELL + PREVIEW_GAP)
            y = y_offset + row * (PREVIEW_CELL + PREVIEW_LABEL + PREVIEW_GAP)
            is_variant = "--" in symbol_id
            base_id = symbol_id.split("--")[0]

            # White logos need a dark tile or they are invisible;
            # logos.json says which background each exception needs.
            background = (metadata or {}).get(base_id, {}).get(
                "background", "#fff"
            )
            if not re.fullmatch(r"#[0-9a-fA-F]{3,8}", background):
                raise ValueError(
                    f"logos.json: background für {base_id!r} muss eine "
                    f"Hex-Farbe sein (ist: {background!r})"
                )

            document.append(
                ET.Element(
                    f"{{{SVG_NS}}}rect",
                    {
                        "x": str(x),
                        "y": str(y),
                        "width": str(PREVIEW_CELL),
                        "height": str(PREVIEW_CELL),
                        "rx": "16",
                        "fill": "#fff" if is_variant else background,
                        "stroke": "#e5e7eb",
                    },
                )
            )
            inset = 0 if is_variant else 12
            document.append(
                ET.Element(
                    f"{{{SVG_NS}}}use",
                    {
                        "href": f"#{symbol_id}",
                        "x": str(x + inset),
                        "y": str(y + inset),
                        "width": str(PREVIEW_CELL - 2 * inset),
                        "height": str(PREVIEW_CELL - 2 * inset),
                    },
                )
            )
            label = ET.Element(
                f"{{{SVG_NS}}}text",
                {
                    "x": str(x + PREVIEW_CELL / 2),
                    "y": str(y + PREVIEW_CELL + 16),
                    "text-anchor": "middle",
                    "font-family": "ui-sans-serif, system-ui, sans-serif",
                    "font-size": "12",
                    "fill": "#374151",
                },
            )
            label.text = symbol_id
            document.append(label)

        rows = (len(ids) + cols - 1) // cols
        y_offset += (
            rows * (PREVIEW_CELL + PREVIEW_LABEL)
            + (rows - 1) * PREVIEW_GAP
            + PREVIEW_GAP
        )

    return document


# Variant presentation (#9): logo on a shape, generated per logo.
# The variant symbol references the base symbol via <use> instead of
# copying its content, so each variant costs a few hundred bytes
# regardless of logo size. Padding is the inset fraction per side.
VARIANTS = {
    "circle": {"padding": 0.18},
    "tile": {"padding": 0.14},
}


def make_variant(symbol_id, kind, metadata=None):
    metadata = metadata or {}
    padding = metadata.get("padding", VARIANTS[kind]["padding"])
    background = metadata.get("background", "#ffffff")
    inset = round(512 * padding, 2)
    size = round(512 - 2 * inset, 2)

    symbol = ET.Element(
        f"{{{SVG_NS}}}symbol",
        {
            "id": f"{symbol_id}--{kind}",
            "viewBox": "0 0 512 512",
            "style": "forced-color-adjust:none;color-scheme:light",
        },
    )

    if kind == "circle":
        shape = ET.Element(
            f"{{{SVG_NS}}}circle",
            {"cx": "256", "cy": "256", "r": "256", "fill": background},
        )
    else:
        shape = ET.Element(
            f"{{{SVG_NS}}}rect",
            {
                "width": "512",
                "height": "512",
                "rx": "112",
                "fill": background,
            },
        )
    symbol.append(shape)

    symbol.append(
        ET.Element(
            f"{{{SVG_NS}}}use",
            {
                "href": f"#{symbol_id}",
                "x": str(inset),
                "y": str(inset),
                "width": str(size),
                "height": str(size),
            },
        )
    )
    return symbol


def build():
    if not LOGOS.exists():
        raise SystemExit(
            f"Fehler: {LOGOS} existiert nicht."
        )

    files = sorted(
        LOGOS.glob("*.svg"),
        key=lambda path: path.name.lower(),
    )

    if not files:
        raise SystemExit(
            f"Fehler: Keine SVG-Dateien in {LOGOS}"
        )

    validate_filenames(files)

    metadata = load_metadata({make_id(path.name) for path in files})

    used_ids = []
    symbols = []

    for path in files:
        # Size budget (#8): warn instead of silently growing. Known
        # exceptions: hermes/prowlarr (dense paths; naive coordinate
        # rounding corrupts packed arc flags, so they stay as-is) and
        # maintainerr (embedded raster, already shrunk 68 -> 8 KB).
        size = path.stat().st_size
        if size > 8192:
            print(
                f"Warnung: {path.name} ist {size // 1024} KB groß "
                "(Budget: 8 KB pro Logo)",
                file=sys.stderr,
            )

        symbol = build_symbol(path, metadata.get(make_id(path.name)))
        symbol_id = symbol.get("id")

        if symbol_id in used_ids:
            raise ValueError(
                f"Doppelte Sprite-ID: #{symbol_id}"
            )

        used_ids.append(symbol_id)
        symbols.append(symbol)

    variant_ids = []
    variants = []

    for symbol_id in used_ids:
        entry = metadata.get(symbol_id, {})

        padding = entry.get("padding")
        if padding is not None and not (
            isinstance(padding, (int, float)) and 0 <= padding <= 0.4
        ):
            raise ValueError(
                f"logos.json: padding für {symbol_id!r} muss zwischen "
                f"0 und 0.4 liegen (ist: {padding!r})"
            )

        allowed = entry.get("variants", list(VARIANTS))
        if allowed is False:
            allowed = []
        if not isinstance(allowed, list) or not set(allowed) <= set(VARIANTS):
            raise ValueError(
                f"logos.json: variants für {symbol_id!r} muss false oder "
                f"eine Teilmenge von {sorted(VARIANTS)} sein "
                f"(ist: {allowed!r})"
            )

        for kind in allowed:
            variant = make_variant(symbol_id, kind, entry)
            variant_ids.append(variant.get("id"))
            variants.append(variant)

    # Production sprite: symbols only, no preview sheet (#11).
    sprite = ET.Element(
        f"{{{SVG_NS}}}svg",
        {
            "width": "0",
            "height": "0",
            "aria-hidden": "true",
            "data-icons": " ".join(used_ids),
            "data-variants": " ".join(variant_ids),
        },
    )

    for symbol in symbols:
        sprite.append(symbol)

    for variant in variants:
        sprite.append(variant)

    indent(sprite)
    OUTPUT.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        + ET.tostring(sprite, encoding="unicode")
        + "\n",
        encoding="utf-8",
    )

    preview = build_preview_document(
        symbols + variants,
        [
            ("Logos", used_ids),
            ("--circle", [v for v in variant_ids if v.endswith("--circle")]),
            ("--tile", [v for v in variant_ids if v.endswith("--tile")]),
        ],
        metadata,
    )
    indent(preview)
    PREVIEW_OUTPUT.write_text(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        + ET.tostring(preview, encoding="unicode")
        + "\n",
        encoding="utf-8",
    )

    manifest = {
        "canvas": "0 0 512 512",
        "sprite": "icons.svg",
        "logos": {
            symbol_id: {
                "file": f"logos/{symbol_id}.svg",
                "bytes": (LOGOS / f"{symbol_id}.svg").stat().st_size,
                "scale": metadata.get(symbol_id, {}).get("scale", 1),
                "background": metadata.get(symbol_id, {}).get("background"),
                # Signal to consumers: never invert or recolor (#17).
                "colorScheme": "fixed",
                "variants": [
                    v for v in variant_ids if v.startswith(f"{symbol_id}--")
                ],
            }
            for symbol_id in used_ids
        },
    }
    MANIFEST_OUTPUT.write_text(
        json.dumps(manifest, indent=2, ensure_ascii=False) + "\n",
        encoding="utf-8",
    )

    print()
    print("✓ SVG-Sprite gebaut")
    print()
    print(f"  Quelle : {LOGOS}")
    print(f"  Ausgabe: {OUTPUT}, {PREVIEW_OUTPUT}, {MANIFEST_OUTPUT}")
    print()
    print(f"  {len(files)} öffentliche IDs (+ {len(variant_ids)} Varianten):")

    for symbol_id in used_ids:
        print(f"    #{symbol_id}")

    print()


if __name__ == "__main__":
    try:
        build()
    except ValueError as error:
        print()
        print(f"✗ Fehler: {error}")
        print()
        sys.exit(1)
