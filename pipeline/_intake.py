"""The light half of artwork intake: limits, messages, the error type and the SVG sanitiser.

It imports neither numpy nor cv2, so the PDF child process (pipeline/_pdf_child.py) can use it: importing numpy alone
commits about 390 MB on Windows. pipeline.artwork re-exports everything public here; callers import from there.
"""
from __future__ import annotations

import base64
import binascii
import functools
import io
import re
import warnings
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from xml.sax.saxutils import escape

from PIL import Image

MAX_UPLOAD_BYTES = 10 * 1024 * 1024
MAX_PIXELS = 40_000_000  # refused before decoding, against decompression bombs
MIN_PPI = 150
RASTER_WIDTH = 1200
CORNER_TOLERANCE = 12  # per channel, 0-255
SOLID_ALPHA = 250
MIN_SHARE = 0.05
MAX_COLOURS = 4
MERGE_DE = 8.0  # ink clusters closer than this (CIEDE2000) are one ink
INK_SAMPLE_PIXELS = 1_500_000  # inks are measured on a nearest-neighbour sample of at most this many pixels
KMEANS_SAMPLE = 200_000  # ink clusters are fitted on at most this many pixels, then every pixel is assigned
PREVIEW_PX = 1200  # longest side of a PDF's comparison preview
PICTURE_PX = 2400  # longest side of a PDF page rendered as raster artwork
MAX_RENDER_ZOOM = 16  # PDF renders go no finer than 16x (1,152 dpi): a tiny crop can't make each fill a huge canvas
PDF_PAD = 0.02  # the PDF content area is padded by this share of its longest side
PDF_RASTER_COVER = 0.5  # an image covering this share of the content area makes the page that picture
MAX_SVG_DEPTH = 24  # resvg overflows its stack near 90 levels; each opacity group is a layer of up to 23 MB
MAX_SVG_ELEMENTS = 250_000  # far above any logo; bounds the parsed tree and resvg's work
MAX_SVG_ENTITIES = 50  # Illustrator declares about ten namespace entities
MAX_ENTITY_CHARS = 256
MAX_ENTITY_NAME_CHARS = 64  # Illustrator's entity names are at most 9 characters

# --- messages: plain words for the page ---------------------------------------------------------

TOO_BIG = f"This file is over {MAX_UPLOAD_BYTES // (1024 * 1024)} MB. Ask the client for a smaller file or a vector file."
EMPTY = "This file is empty."
WRONG_TYPE = "Upload an SVG, PDF, PNG or JPG file."
MISMATCH = "This file's contents don't match its name. Ask the client to send it again."
BAD_SVG = ("This SVG file is damaged or uses features we can't accept. "
           "Ask the client for a plain SVG, a PDF or a PNG.")
PDF_LOCKED = "This PDF is password-protected. Ask the client for an unlocked file."
BAD_PDF = "This PDF can't be read. Ask the client to send it again."
PDF_SLOW = "This PDF took too long to read. Ask the client for a simpler file or an SVG."
BAD_IMAGE = "This image can't be read. Ask the client to send it again."
TOO_MANY_PIXELS = "This image is too large to use. Ask the client for a smaller file or a vector file."
NO_ART = "We couldn't find any artwork in this file."

BG_KEPT = "We couldn't remove the background; ask the client for a transparent PNG or a vector file."
BG_REMOVED = "We removed a solid background from this file; check the preview."
LIVE_TEXT = ("This SVG has live text, drawn with a font on this PC; it may not match the client's font. "
             "Ask for a file with outlined text.")
PDF_PAGES = "This PDF has {n} pages; only page 1 is used."
EMBEDDED_PICTURE = ("This file has a picture inside it, so it is treated as raster artwork: it can't be placed from "
                    "the file. Ask the client for a vector file (SVG or PDF) without pictures.")

PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
BOM = chr(0xFEFF)


class ArtworkError(ValueError):
    """The file cannot be used as artwork. The message is plain words for the page."""


def out_of_memory_guard(fn):
    """Running out of memory is a plain refusal, not a crash."""
    @functools.wraps(fn)
    def guarded(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except MemoryError:
            raise ArtworkError(TOO_MANY_PIXELS) from None
    return guarded


def open_image(data: bytes, formats: list[str]) -> Image.Image:
    """Header only. MAX_PIXELS decides, so Pillow's own DecompressionBombWarning is silenced (its error still raises)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        return Image.open(io.BytesIO(data), formats=formats)


def png_pixels(png: bytes | bytearray) -> int | None:
    """Width x height from a PNG's IHDR, or None when it isn't a PNG."""
    if not png.startswith(PNG_MAGIC) or png[12:16] != b"IHDR":
        return None
    return int.from_bytes(png[16:20], "big") * int.from_bytes(png[20:24], "big")


# --- SVG ----------------------------------------------------------------------------------------

SVG_NS = "http://www.w3.org/2000/svg"
XLINK_NS = "http://www.w3.org/1999/xlink"
XML_NS = "http://www.w3.org/XML/1998/namespace"
ET.register_namespace("", SVG_NS)
ET.register_namespace("xlink", XLINK_NS)

# Never kept: script and foreignObject, plus animation (it can rewrite an href to javascript: after cleaning) and
# SVG Tiny event elements. resvg draws none of them, so the render is unchanged.
_DROPPED = {"script", "foreignobject", "set", "animate", "animatemotion", "animatetransform", "animatecolor",
            "discard", "handler", "listener"}
# The patterns that read untrusted text use possessive quantifiers and disjoint alternatives, so a hostile file
# cannot make them backtrack for hours.
_PROLOG_SKIP = re.compile(r"\s*+(?:<\?.*?\?>|<!--.*?-->)", re.S)
_SPACE = re.compile(r"\s*+")
# The one DOCTYPE allowed (controller rulings): "svg", optionally a W3C SVG public id, optionally an internal subset
# of plain entity declarations (Illustrator's namespace entities). It is never fetched; we expand the entities and
# remove it, so the XML parser never sees a DTD.
_DOCTYPE_DECL = re.compile(
    r"""<!DOCTYPE\s++svg"""
    r"""(?:\s++PUBLIC\s++(["'])-//W3C//DTD SVG [^"'<>\[\]]*+\1\s++(["'])[^"'<>\[\]]*+\2)?"""
    r"""\s*+(?:\[([^\]]*+)\]\s*+)?>""")
# An entity name, at most MAX_ENTITY_NAME_CHARS long. A longer name doesn't match: refused where it is declared, left
# for the parser (which refuses it as undeclared) where it is referenced.
_ENTITY_NAME = rf"[A-Za-z_][\w.-]{{0,{MAX_ENTITY_NAME_CHARS - 1}}}+"
# One entity declaration: a name and a quoted literal with no &, % or < in it (no references, no parameter
# entities, no markup). Anything else in the subset (SYSTEM, %, ELEMENT, ATTLIST, comments) is refused.
_ENTITY_DECL = re.compile(rf"""\s*+<!ENTITY\s++({_ENTITY_NAME})\s++(?:"([^"&%<]*+)"|'([^'&%<]*+)')\s*+>""")
# Every entity reference, found with this one fixed pattern: compiling one from a file's declared names took
# quadratic time in their shared prefix (640 KB took 108 s) and left each pattern in re's cache.
_ENTITY_REF = re.compile(rf"&({_ENTITY_NAME});")
_PREDEFINED = {"amp", "lt", "gt", "quot", "apos"}
_DOCTYPE = re.compile(r"<!\s*+(?:DOCTYPE|ENTITY)", re.I)
_CSS_COMMENT = re.compile(r"/\*.*?(?:\*/|\Z)", re.S)
_CSS_IMPORT = re.compile(r"@import\b[^;]*;?", re.I)
_CSS_URL = re.compile(r"""url\s*+\(\s*+(?:"([^"]*+)"|'([^']*+)'|([^)"'\s]*+))\s*+\)""", re.I)
# Anything that can still fetch once the url()s are handled: refuse the whole declaration block.
_CSS_FETCH = re.compile(r"@import|(?:url|image(?:-set)?|cross-fade|element|src)\s*+\(", re.I)
_RISKY_VALUE = re.compile(r"@import|\\|(?:url|image(?:-set)?|cross-fade|element|src)\s*+\(", re.I)
_DATA_IMAGE = re.compile(r"data:image/(png|jpeg);base64,(.*)\Z", re.I | re.S)
_PARSE_CHUNK = 1 << 16


@dataclass
class _Cleaning:
    budget: int  # pixels the embedded pictures may still decode to, together
    picture: bool = False  # a data:image href was kept


def _local(name: str) -> str:
    return name.rsplit("}", 1)[-1]


def _namespace(name: str) -> str:
    return name[1:].split("}", 1)[0] if name.startswith("{") else ""


def _entities(subset: str) -> dict[str, str]:
    """The internal subset's entities, when it holds nothing but plain ones; otherwise BAD_SVG."""
    entities: dict[str, str] = {}
    pos, declared = 0, 0
    while not _SPACE.fullmatch(subset, pos):
        m = _ENTITY_DECL.match(subset, pos)
        if not m:
            raise ArtworkError(BAD_SVG)
        name, literal = m.group(1), m.group(2) if m.group(2) is not None else m.group(3)
        declared += 1
        if name in _PREDEFINED or len(literal) > MAX_ENTITY_CHARS or declared > MAX_SVG_ENTITIES:
            raise ArtworkError(BAD_SVG)
        entities.setdefault(name, literal)  # XML: the first declaration of a name binds
        pos = m.end()
    return entities


def _expand(text: str, entities: dict[str, str], cap: int) -> str:
    """Replace each &name; of a declared entity with its literal, escaped for XML, in one pass that counts the output
    and stops past `cap`. Any other reference (&amp;, an undeclared name) is left as it is, for the parser. Expanded
    text is never scanned again: a bare & next to a value ("&&a;;" with a = "b") leaves "&b;" for the parser, which
    refuses it as undeclared, instead of expanding it uncounted."""
    values = {name: escape(literal, {'"': "&quot;", "'": "&apos;"}) for name, literal in entities.items()}
    size = len(text)

    def value_of(m: re.Match) -> str:
        nonlocal size
        value = values.get(m.group(1))
        if value is None:
            return m.group(0)
        size += len(value) - len(m.group(0))
        if size > cap:
            raise ArtworkError(BAD_SVG)
        return value

    return _ENTITY_REF.sub(value_of, text)


def _without_doctype(text: str) -> str:
    """The text with its prolog DOCTYPE removed (and its entities expanded), when it is one we accept."""
    pos = 0
    while (m := _PROLOG_SKIP.match(text, pos)) and m.end() > pos:
        pos = m.end()
    pos = _SPACE.match(text, pos).end()
    if not text.startswith("<!DOCTYPE", pos):
        return text
    m = _DOCTYPE_DECL.match(text, pos)
    if not m:
        raise ArtworkError(BAD_SVG)
    rest = text[m.end():]
    entities = _entities(m.group(3) or "")
    if entities:
        rest = _expand(rest, entities, 2 * len(text) + 1_000_000)
    return text[:pos] + rest


def _clean_css(css: str) -> str | None:
    """CSS with every @import and every url() except url(#...) removed; None when it cannot be cleaned safely
    (a CSS escape, an unclosed url(, image-set() and the like)."""
    css = _CSS_COMMENT.sub("", css)
    if "\\" in css:  # escapes can spell url( or @import in ways a regex cannot follow
        return None
    css = _CSS_IMPORT.sub("", css)

    def local_only(m: re.Match) -> str:
        target = next(g for g in m.groups() if g is not None).strip()
        return m.group(0) if target.startswith("#") else "none"

    css = _CSS_URL.sub(local_only, css)
    return None if _CSS_FETCH.search(_CSS_URL.sub("", css)) else css


def _safe_href(value: str, cleaning: _Cleaning) -> str | None:
    """Keep "#id", or an embedded PNG/JPEG that really is one and fits the pixel budget; drop anything else."""
    value = value.strip()
    if value.startswith("#"):
        return value
    m = _DATA_IMAGE.match(value)
    if not m:
        return None
    kind, payload = m.group(1).lower(), re.sub(r"\s+", "", m.group(2))
    try:
        raw = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError):
        return None
    if not raw.startswith(PNG_MAGIC if kind == "png" else JPEG_MAGIC):
        return None
    try:
        with open_image(raw, ["PNG" if kind == "png" else "JPEG"]) as img:
            pixels = img.width * img.height
    except Image.DecompressionBombError:
        raise ArtworkError(TOO_MANY_PIXELS) from None
    except (OSError, SyntaxError, ValueError):
        return None
    if pixels > cleaning.budget:
        raise ArtworkError(TOO_MANY_PIXELS)
    cleaning.budget -= pixels
    cleaning.picture = True
    return f"data:image/{kind};base64,{payload}"


def _clean_attributes(el: ET.Element, cleaning: _Cleaning) -> None:
    for name, value in list(el.attrib.items()):
        local = _local(name).casefold()
        if local.startswith("on") or local == "src" or (_namespace(name) == XML_NS and local == "base"):
            del el.attrib[name]  # handlers; src (never an SVG attribute, but a URL to anything else); xml:base
        elif local == "href":
            kept = _safe_href(value, cleaning)
            if kept is None:
                del el.attrib[name]
            else:
                el.attrib[name] = kept
        elif local == "style" or _RISKY_VALUE.search(value):  # presentation attributes (fill, mask...) take url() too
            css = _clean_css(value)
            if css is None:
                del el.attrib[name]
            else:
                el.attrib[name] = css


def _parse_svg(text: str) -> ET.Element:
    """Parse while counting elements, so a flood of them is refused before the whole tree is built. A str is read
    as UTF-8 whatever the XML declaration says."""
    parser = ET.XMLPullParser(events=("start",))
    root, count = None, 0
    try:
        for i in range(0, len(text), _PARSE_CHUNK):
            parser.feed(text[i:i + _PARSE_CHUNK])
            for _, el in parser.read_events():
                count += 1
                if count > MAX_SVG_ELEMENTS:
                    raise ArtworkError(BAD_SVG)
                root = el if root is None else root
        parser.close()
    except ArtworkError:
        raise
    except (ET.ParseError, ValueError):
        raise ArtworkError(BAD_SVG) from None
    if root is None:
        raise ArtworkError(BAD_SVG)
    return root


def _clean_children(el: ET.Element, svg_ns: str) -> list[ET.Element]:
    """Drop the children we never keep and clean <style> text, in one pass: the kept children are assigned back once,
    and the text that followed a dropped child is joined onto what came before it (it can sit inside <text>)."""
    kept: list[ET.Element] = []
    tails: list[list[str]] = []
    lead: list[str] = []
    dropped = False
    for child in el:
        name = _local(child.tag).casefold() if isinstance(child.tag, str) else ""
        drop = not name or _namespace(child.tag) != svg_ns or name in _DROPPED
        if not drop and name == "style":
            css = _clean_css("".join(child.itertext()))
            if css is None:
                drop = True
            else:
                child[:] = []
                child.text = css
        if drop:
            dropped = True
            if child.tail:
                (tails[-1] if kept else lead).append(child.tail)
            continue
        kept.append(child)
        tails.append([child.tail] if child.tail else [])
    if dropped:
        if lead:
            el.text = (el.text or "") + "".join(lead)
        for child, parts in zip(kept, tails):
            child.tail = "".join(parts) or None
        el[:] = kept
    return kept


@out_of_memory_guard
def clean_svg(data: bytes) -> tuple[bytes, list[str]]:
    """Sanitised SVG bytes and warnings (LIVE_TEXT, EMBEDDED_PICTURE).

    The cleaned SVG is for resvg only; it is never served to a browser.

    Refused (BAD_SVG) when it is not UTF-8; has a DOCTYPE other than the accepted one (a W3C SVG public id and/or an
    internal subset of at most MAX_SVG_ENTITIES plain entities, expanded here and removed unread) or any other
    entity; is not well-formed; has a root that is not svg; has more than MAX_SVG_ELEMENTS elements; or nests deeper
    than MAX_SVG_DEPTH."""
    return clean_svg_within(data, MAX_PIXELS)


def clean_svg_within(data: bytes, budget: int) -> tuple[bytes, list[str]]:
    """clean_svg with the pixel budget its embedded pictures may use (the PDF child passes what its images left)."""
    try:
        text = data.decode("utf-8").removeprefix(BOM)
    except UnicodeDecodeError:
        raise ArtworkError(BAD_SVG) from None
    if "\x00" in text:
        raise ArtworkError(BAD_SVG)
    text = _without_doctype(text)
    if _DOCTYPE.search(text):  # any DOCTYPE or ENTITY left, anywhere
        raise ArtworkError(BAD_SVG)
    root = _parse_svg(text)
    svg_ns = _namespace(root.tag)
    if _local(root.tag) != "svg" or svg_ns not in (SVG_NS, ""):
        raise ArtworkError(BAD_SVG)

    notes: list[str] = []
    cleaning = _Cleaning(budget)
    stack = [(root, 1)]
    while stack:
        el, depth = stack.pop()
        if depth > MAX_SVG_DEPTH:
            raise ArtworkError(BAD_SVG)
        _clean_attributes(el, cleaning)
        if _local(el.tag) == "text" and LIVE_TEXT not in notes:
            notes.append(LIVE_TEXT)
        stack.extend((child, depth + 1) for child in _clean_children(el, svg_ns))
    if cleaning.picture:
        notes.append(EMBEDDED_PICTURE)
    return ET.tostring(root, encoding="unicode").encode("utf-8"), notes


def svg_has_picture(svg_bytes: bytes) -> bool:
    """Whether the SVG keeps an embedded picture, which makes it raster artwork (it is cleaned first)."""
    return EMBEDDED_PICTURE in clean_svg(svg_bytes)[1]
