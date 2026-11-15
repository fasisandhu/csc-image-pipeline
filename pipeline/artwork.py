"""Artwork intake: an uploaded SVG, PDF, PNG or JPG becomes clean, measurable artwork.

Uploads are untrusted client files, and nothing here reads anything outside the file itself:
- the type comes from the file's first bytes, and its name must agree;
- SVG with a DOCTYPE is refused (no entity expansion), except a bare public SVG DTD line, which is removed unread;
  scripts, event handlers, foreign elements and every external reference (href, CSS url() and @import) are stripped;
- the native parsers run in child processes with a timeout and no keys in their environment: resvg (a deep <use>
  chain overflows its stack and kills the process) and MuPDF (a 1.5 KB PDF can keep it busy for minutes, and inside
  the studio it would hold the whole server);
- raster sizes are checked from headers before a pixel is decoded (decompression bombs): uploads, images embedded in
  an SVG, and every image and soft mask on a PDF's page 1, as one running total;
- a picture inside an SVG or PDF makes it raster artwork, because CLAUDE.md composites only from real vector files.
  A PDF page that is mostly one picture (a scan, even under an invisible OCR layer) is that picture.

Pure file and pixel work: no registry, no studio, no network, no spend.
"""
from __future__ import annotations

import base64
import binascii
import functools
import io
import json
import os
import re
import subprocess
import sys
import warnings
import xml.etree.ElementTree as ET
from dataclasses import dataclass, field
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from .colour import de2000, rgb_to_hex, srgb_to_lab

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
RENDER_BOX = (RASTER_WIDTH, 4 * RASTER_WIDTH)  # resvg fits the art inside 1200 x 4800 (at most 5.76 MP)
RENDER_TIMEOUT_S = 60
PDF_TIMEOUT_S = 30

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


class ArtworkError(ValueError):
    """The file cannot be used as artwork. The message is plain words for the page."""


def _memory_guard(fn):
    """Running out of memory anywhere in intake is a plain refusal, not a crash."""
    @functools.wraps(fn)
    def guarded(*args, **kwargs):
        try:
            return fn(*args, **kwargs)
        except MemoryError:
            raise ArtworkError(TOO_MANY_PIXELS) from None
        except cv2.error as e:  # OpenCV reports its own allocation failures
            if "memory" in str(e).lower():
                raise ArtworkError(TOO_MANY_PIXELS) from None
            raise
    return guarded


def _open_image(data: bytes, formats: list[str]) -> Image.Image:
    """Header only. MAX_PIXELS decides, so Pillow's own DecompressionBombWarning is silenced (its error still raises)."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", Image.DecompressionBombWarning)
        return Image.open(io.BytesIO(data), formats=formats)


# --- sniff --------------------------------------------------------------------------------------

EXTENSIONS = {"svg": "svg", "pdf": "pdf", "png": "png", "jpg": "jpeg", "jpeg": "jpeg"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
_BOM = chr(0xFEFF)
# The patterns that read untrusted text use possessive quantifiers and disjoint alternatives, so a hostile file
# cannot make them backtrack for hours (test_hostile_text_cannot_stall_the_parsers).
_PROLOG_ITEM = re.compile(r"\s*+(?:<\?.*?\?>|<!--.*?-->|<!DOCTYPE(?:[^\[>]++|\[[^\]]*+\])*+>)", re.S | re.I)
_SVG_START = re.compile(r"\s*+<(?:[A-Za-z_][\w.-]*+:)?svg[\s/>]")


def _starts_with_svg(text: str) -> bool:
    """Whether the first element, after the prolog and comments, is svg."""
    text = text.removeprefix(_BOM)
    pos = 0
    while (m := _PROLOG_ITEM.match(text, pos)) and m.end() > pos:
        pos = m.end()
    return _SVG_START.match(text, pos) is not None


def _looks_like_svg(data: bytes) -> bool:
    try:
        return _starts_with_svg(data.decode("utf-8"))
    except UnicodeDecodeError:
        return False


def _svg_in_another_encoding(data: bytes) -> bool:
    """An SVG in UTF-16 or UTF-32 (by its byte-order mark) or in an 8-bit encoding: an SVG we can't accept, not a
    misnamed file."""
    if data[:4] in (b"\xff\xfe\x00\x00", b"\x00\x00\xfe\xff"):
        encoding = "utf-32"
    elif data[:2] in (b"\xff\xfe", b"\xfe\xff"):
        encoding = "utf-16"
    else:
        encoding = "latin-1"
    try:
        return _starts_with_svg(data.decode(encoding))
    except UnicodeDecodeError:
        return False


def _content_type(data: bytes) -> str | None:
    if data.startswith(b"%PDF-"):
        return "pdf"
    if data.startswith(PNG_MAGIC):
        return "png"
    if data.startswith(JPEG_MAGIC):
        return "jpeg"
    return "svg" if _looks_like_svg(data) else None


def sniff(data: bytes, filename: str) -> str:
    """"svg", "pdf", "png" or "jpeg", from the first bytes; the file name's extension must agree."""
    if not data:
        raise ArtworkError(EMPTY)
    if len(data) > MAX_UPLOAD_BYTES:
        raise ArtworkError(TOO_BIG)
    name = re.split(r"[\\/]", filename or "")[-1]
    claimed = EXTENSIONS.get(name.rsplit(".", 1)[1].lower()) if "." in name else None
    if claimed is None:
        raise ArtworkError(WRONG_TYPE)
    content = _content_type(data)
    if content != claimed:
        if claimed == "svg" and content is None and _svg_in_another_encoding(data):
            raise ArtworkError(BAD_SVG)
        raise ArtworkError(MISMATCH)
    return claimed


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
# The one DOCTYPE allowed (controller ruling): a bare public SVG DTD line, as older Illustrator exports carry. It is
# removed before parsing and never fetched. Anything with an internal subset, or any other DOCTYPE, is refused.
_SVG_PUBLIC_DOCTYPE = re.compile(
    r"""<!DOCTYPE\s++svg\s++PUBLIC\s++(["'])-//W3C//DTD SVG [^"'<>\[\]]*+\1\s++(["'])[^"'<>\[\]]*+\2\s*+>""")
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
        with _open_image(raw, ["PNG" if kind == "png" else "JPEG"]) as img:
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


@_memory_guard
def clean_svg(data: bytes) -> tuple[bytes, list[str]]:
    """Sanitised SVG bytes and warnings (LIVE_TEXT, EMBEDDED_PICTURE).

    The cleaned SVG is for resvg only; it is never served to a browser.

    Refused (BAD_SVG) when it is not UTF-8, has a DOCTYPE (other than a bare public SVG DTD line, which is removed
    unread) or an entity, is not well-formed, has a root that is not svg, has more than MAX_SVG_ELEMENTS elements, or
    nests deeper than MAX_SVG_DEPTH."""
    return _clean_svg(data, MAX_PIXELS)


def _clean_svg(data: bytes, budget: int) -> tuple[bytes, list[str]]:
    try:
        text = data.decode("utf-8").removeprefix(_BOM)
    except UnicodeDecodeError:
        raise ArtworkError(BAD_SVG) from None
    text = _SVG_PUBLIC_DOCTYPE.sub("", text, count=1)
    if "\x00" in text or _DOCTYPE.search(text):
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


# --- child processes ----------------------------------------------------------------------------

# A child gets only what Python and the font lookup need: never the keys python-dotenv put in os.environ.
_CHILD_ENV_KEYS = ("SYSTEMROOT", "WINDIR", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "XDG_DATA_HOME",
                   "XDG_DATA_DIRS", "PATH", "TEMP", "TMP")
_REPO = str(Path(__file__).resolve().parent.parent)
# The result travels on the real stdout; anything a library prints is sent to stderr instead.
_CHILD_PRELUDE = (
    "import os, sys\n"
    "out = os.fdopen(os.dup(1), 'wb')\n"
    "os.dup2(2, 1)\n"
    "sys.stdout = sys.stderr\n"
)
_RENDER_CHILD = _CHILD_PRELUDE + (
    "import resvg_py\n"
    "svg = sys.stdin.buffer.read().decode('utf-8')\n"
    "out.write(bytes(resvg_py.svg_to_bytes(svg_string=svg, width=int(sys.argv[1]), height=int(sys.argv[2]))))\n"
    "out.flush()\n"
)
_PDF_CHILD = _CHILD_PRELUDE + (
    "sys.path.insert(0, sys.argv[1])\n"
    "from pipeline.artwork import _pdf_child\n"
    "_pdf_child(sys.stdin.buffer.read(), sys.argv[2], out)\n"
)


def _run_child(code: str, args: list[str], data: bytes, timeout: float) -> subprocess.CompletedProcess:
    """A child Python: -I keeps PYTHON* variables and the current folder out of it. If the studio itself dies
    mid-call, the child is orphaned until its own work ends; that is accepted."""
    env = {k: os.environ[k] for k in _CHILD_ENV_KEYS if k in os.environ}
    return subprocess.run([sys.executable, "-I", "-c", code, *args], input=data, capture_output=True,
                          timeout=timeout, check=False, env=env)


# --- SVG rendering ------------------------------------------------------------------------------

def _render(svg: bytes) -> Image.Image:
    """resvg in a child process, fitting the art inside RENDER_BOX: ordinary and wide art comes out exactly
    RASTER_WIDTH wide, and art taller than 4:1 is scaled to 4800 px tall, so neither a sliver-thin viewBox nor
    nested opacity layers on it can ask for a huge canvas."""
    try:
        proc = _run_child(_RENDER_CHILD, [str(RENDER_BOX[0]), str(RENDER_BOX[1])], svg, RENDER_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise ArtworkError(BAD_SVG) from None
    if proc.returncode != 0 or not proc.stdout.startswith(PNG_MAGIC):
        raise ArtworkError(BAD_SVG)
    img = Image.open(io.BytesIO(proc.stdout), formats=["PNG"])
    if img.width * img.height > MAX_PIXELS:
        raise ArtworkError(TOO_MANY_PIXELS)
    return img.convert("RGBA")


def _crop_to_ink(rgba: Image.Image) -> Image.Image:
    box = rgba.getchannel("A").getbbox()
    if box is None:
        raise ArtworkError(NO_ART)
    return rgba.crop(box)


@_memory_guard
def rasterize_svg(svg_path: Path) -> tuple[Image.Image, list[str]]:
    """The SVG fitted to RENDER_BOX (RASTER_WIDTH wide unless taller than 4:1), RGBA, cropped to its ink. A solid
    background (four opaque corners that agree) is removed. The file is sanitised again first, so resvg only ever
    sees clean SVG; that pass's warnings are clean_svg's to report, not repeated here."""
    cleaned, _ = clean_svg(Path(svg_path).read_bytes())
    rgba = _render(cleaned)
    notes = []
    cleared = remove_background(rgba)
    if cleared is not None:
        rgba = cleared
        notes.append(BG_REMOVED)
    return _crop_to_ink(rgba), notes


# --- raster -------------------------------------------------------------------------------------

_BAND_ROWS = 256  # the ring fade runs in bands of rows, so its float maths never spans the whole image


@_memory_guard
def remove_background(rgba: Image.Image) -> Image.Image | None:
    """The image with a uniform background made transparent, or None when the four corners are not opaque or do not
    agree. The 1-px ring touching the cleared area fades with its colour distance to the background, so no ring of
    background colour is left. Works in uint8 masks; no float copy of the whole image."""
    rgba = rgba if rgba.mode == "RGBA" else rgba.convert("RGBA")
    w, h = rgba.size
    k = min(5, h, w)
    boxes = [(0, 0, k, k), (w - k, 0, w, k), (0, h - k, k, h), (w - k, h - k, w, h)]
    medians = np.array([np.median(np.asarray(rgba.crop(b)).reshape(-1, 4), axis=0) for b in boxes])
    if (medians[:, 3] < 255).any():
        return None
    rgb_medians = medians[:, :3]
    if (rgb_medians.max(axis=0) - rgb_medians.min(axis=0) > CORNER_TOLERANCE).any():
        return None
    background = rgb_medians.mean(axis=0).astype(np.float32)

    rgb = np.array(rgba.convert("RGB"))  # writable: floodFill takes an input-output image even with MASK_ONLY
    mask = np.zeros((h + 2, w + 2), np.uint8)
    flags = 8 | cv2.FLOODFILL_FIXED_RANGE | cv2.FLOODFILL_MASK_ONLY | (255 << 8)
    diff = (CORNER_TOLERANCE,) * 3
    for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        if not mask[y + 1, x + 1]:
            cv2.floodFill(rgb, mask, (x, y), (0, 0, 0), diff, diff, flags)
    filled = mask[1:-1, 1:-1]  # 255 where the background was cleared
    ring = cv2.dilate(filled, np.ones((3, 3), np.uint8))
    cv2.subtract(ring, filled, dst=ring)  # 255 on the 1-px ring only

    alpha = np.array(rgba.getchannel("A"))
    cv2.bitwise_and(alpha, cv2.bitwise_not(filled), dst=alpha)
    for y0 in range(0, h, _BAND_ROWS):
        on_ring = ring[y0:y0 + _BAND_ROWS] > 0
        if not on_ring.any():
            continue
        distance = np.linalg.norm(rgb[y0:y0 + _BAND_ROWS][on_ring].astype(np.float32) - background, axis=1)
        faded = np.round(np.clip(distance / (3 * CORNER_TOLERANCE), 0, 1) * 255).astype(np.uint8)
        band = alpha[y0:y0 + _BAND_ROWS]
        band[on_ring] = np.minimum(band[on_ring], faded)
    cleared = rgba.copy()
    cleared.putalpha(Image.fromarray(alpha))
    return cleared


@_memory_guard
def clean_raster(data: bytes) -> tuple[Image.Image, list[str]]:
    """A PNG or JPG as RGBA cropped to its ink. Transparency is kept; otherwise a uniform background is removed or,
    failing that, the image stays opaque with BG_KEPT. The size is checked from the header, before decoding."""
    try:
        img = _open_image(data, ["PNG", "JPEG"])
    except Image.DecompressionBombError:
        raise ArtworkError(TOO_MANY_PIXELS) from None
    except (OSError, SyntaxError, ValueError):
        raise ArtworkError(BAD_IMAGE) from None
    if img.width * img.height > MAX_PIXELS:
        raise ArtworkError(TOO_MANY_PIXELS)
    try:
        rgba = ImageOps.exif_transpose(img).convert("RGBA")
    except (OSError, SyntaxError, ValueError):
        raise ArtworkError(BAD_IMAGE) from None

    notes = []
    if rgba.getchannel("A").getextrema()[0] == 255:
        cleared = remove_background(rgba)
        if cleared is None:
            notes.append(BG_KEPT)
        else:
            rgba = cleared
            notes.append(BG_REMOVED)
    return _crop_to_ink(rgba), notes


def ref_image(rgba: Image.Image) -> Image.Image:
    """Artwork flattened on a contrasting grey and padded 15%: the generator's reference image (it takes no SVG)."""
    rgba = rgba.convert("RGBA")
    arr = np.asarray(rgba).astype(float)
    ink = arr[..., 3] > 128
    ink_l = srgb_to_lab(arr[..., :3][ink]).mean(axis=0)[0] if ink.any() else 50
    bg = (217, 217, 217) if ink_l < 50 else (51, 51, 51)
    flat = Image.new("RGB", rgba.size, bg)
    pad = Image.new("RGB", (int(rgba.width * 1.15), int(rgba.height * 1.15)), bg)
    flat.paste(rgba, (0, 0), rgba)
    pad.paste(flat, ((pad.width - flat.width) // 2, (pad.height - flat.height) // 2))
    return pad


# --- ink ----------------------------------------------------------------------------------------

_LAB_CHUNK = 262_144


def _ink_sample(rgba: Image.Image) -> np.ndarray:
    """RGBA pixels, nearest-neighbour sampled down to at most INK_SAMPLE_PIXELS: exact colours and alpha, no blends."""
    n = rgba.width * rgba.height
    if n > INK_SAMPLE_PIXELS:
        scale = (INK_SAMPLE_PIXELS / n) ** 0.5
        size = (max(1, int(rgba.width * scale)), max(1, int(rgba.height * scale)))
        rgba = rgba.resize(size, Image.Resampling.NEAREST)
    return np.asarray(rgba.convert("RGBA"))


def _lab32(rgb: np.ndarray) -> np.ndarray:
    """sRGB (N, 3) uint8 to Lab float32, in chunks so the float64 maths never spans the whole sample."""
    lab = np.empty((len(rgb), 3), np.float32)
    for i in range(0, len(rgb), _LAB_CHUNK):
        lab[i:i + _LAB_CHUNK] = srgb_to_lab(rgb[i:i + _LAB_CHUNK])
    return lab


def _ink_clusters(rgba: Image.Image) -> list[tuple[str, float, float]]:
    """(hex, share, L*) per ink, largest share first. Only solid pixels count, so a halo or anti-aliased fringe is
    not ink (falls back to every visible pixel only when nothing is solid)."""
    arr = _ink_sample(rgba)
    alpha = arr[..., 3]
    px = arr[..., :3][alpha >= SOLID_ALPHA]
    if not len(px):
        px = arr[..., :3][alpha > 0]
    if not len(px):
        return []
    packed = (px[:, 0].astype(np.uint32) << 16) | (px[:, 1].astype(np.uint32) << 8) | px[:, 2]
    k = min(MAX_COLOURS, len(np.unique(packed)))
    lab = _lab32(px)
    if k == 1:
        labels = np.zeros(len(px), int)
        centres = lab.mean(axis=0, keepdims=True)
    else:
        rng = np.random.default_rng(0)
        fit = lab if len(lab) <= KMEANS_SAMPLE else lab[rng.choice(len(lab), KMEANS_SAMPLE, replace=False)]
        cv2.setRNGSeed(0)
        criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 50, 0.1)
        _, _, centres = cv2.kmeans(fit, k, None, criteria, 3, cv2.KMEANS_PP_CENTERS)
        labels = np.argmin(np.stack([((lab - c) ** 2).sum(axis=1) for c in centres], axis=1), axis=1)

    group = list(range(len(centres)))  # merge clusters within MERGE_DE of each other (single linkage)

    def find(i: int) -> int:
        while group[i] != i:
            i = group[i]
        return i

    for i in range(len(centres)):
        for j in range(i + 1, len(centres)):
            if de2000(centres[i], centres[j]) < MERGE_DE:
                group[find(j)] = find(i)
    roots = np.array([find(i) for i in range(len(centres))])[labels]

    inks = []
    for r in np.unique(roots):
        members = px[roots == r]
        share = len(members) / len(px)
        if share < MIN_SHARE:
            continue
        median = np.median(members, axis=0)
        inks.append((rgb_to_hex(median), share, float(srgb_to_lab(np.round(median))[0])))
    return sorted(inks, key=lambda ink: -ink[1])


@_memory_guard
def ink_profile(rgba: Image.Image) -> tuple[list[str], str]:
    """(colours, tone) in one pass. Colours: hex of each solid ink (median of its cluster), largest share first;
    inks under MIN_SHARE are dropped. Tone, "dark" or "light": the garment tone the ink suits. Light ink
    (share-weighted mean L* >= 50) suits dark; no visible ink at all gives "light"."""
    inks = _ink_clusters(rgba)
    colours = [hex_ for hex_, _, _ in inks]
    if not inks:
        return colours, "light"
    mean_l = sum(share * l for _, share, l in inks) / sum(share for _, share, _ in inks)
    return colours, "dark" if mean_l >= 50 else "light"


def ink_colours(rgba: Image.Image) -> list[str]:
    return ink_profile(rgba)[0]


def garment_tone(rgba: Image.Image) -> str:
    return ink_profile(rgba)[1]


def ppi_at(width_px: int, size_cm: float) -> float:
    return width_px / (size_cm / 2.54)


def sharp_up_to_cm(width_px: int) -> float:
    """The widest print, in cm, that still has MIN_PPI."""
    return width_px / MIN_PPI * 2.54


# --- PDF ----------------------------------------------------------------------------------------

@dataclass
class PdfArt:
    pages: int
    vector: bool  # page 1 is vector artwork: no picture anywhere on it
    svg: bytes | None  # sanitised SVG of page 1 (vector only)
    raster: bytes | None  # PNG of page 1's picture (a scan) or of the cropped page (raster only)
    page_png: bytes  # the comparison preview
    warnings: list[str] = field(default_factory=list)


_PDF_ERRORS = frozenset({BAD_PDF, PDF_LOCKED, TOO_MANY_PIXELS, NO_ART})
_PDF_NOTES = frozenset({EMBEDDED_PICTURE, LIVE_TEXT})
_PDF_PAGES_NOTE = re.compile(r"This PDF has \d+ pages; only page 1 is used\.\Z")


@_memory_guard
def read_pdf(data: bytes) -> PdfArt:
    """Page 1 of a PDF as artwork: vector (sanitised SVG) or raster (a PNG), plus a PNG preview.

    MuPDF runs in a child process with PDF_TIMEOUT_S and no keys in its environment: a 1.5 KB PDF can keep it busy
    for minutes, and inside the studio it would hold the whole server. Past the timeout the answer is PDF_SLOW; a
    crash, or anything but our own reply, is BAD_PDF."""
    try:
        proc = _run_child(_PDF_CHILD, [_REPO, json.dumps({"max_pixels": MAX_PIXELS})], data, PDF_TIMEOUT_S)
    except subprocess.TimeoutExpired:
        raise ArtworkError(PDF_SLOW) from None
    head, newline, body = proc.stdout.partition(b"\n")
    try:
        if proc.returncode != 0 or not newline:
            raise ValueError("no reply")
        reply = json.loads(head)
        if "error" in reply:
            raise ArtworkError(reply["error"] if reply["error"] in _PDF_ERRORS else BAD_PDF)
        parts, pos = [], 0
        for size in reply["sizes"]:
            parts.append(None if size < 0 else body[pos:pos + size])
            pos += max(size, 0)
        notes = list(reply["warnings"])
        if (pos != len(body) or len(parts) != 3 or not parts[2]
                or not all(n in _PDF_NOTES or _PDF_PAGES_NOTE.match(n) for n in notes)):
            raise ValueError("unexpected reply")
        return PdfArt(int(reply["pages"]), bool(reply["vector"]), parts[0], parts[1], parts[2], notes)
    except ArtworkError:
        raise
    except (ValueError, KeyError, TypeError):
        raise ArtworkError(BAD_PDF) from None


def _pdf_child(data: bytes, limits: str, out) -> None:
    """The PDF child's work: read the PDF, then write one JSON line and the payloads to `out`."""
    global MAX_PIXELS
    MAX_PIXELS = int(json.loads(limits)["max_pixels"])  # the parent's limit, so tests that lower it reach the child
    payloads: tuple = ()
    try:
        art = _read_pdf_here(data)
        payloads = (art.svg, art.raster, art.page_png)
        reply = {"pages": art.pages, "vector": art.vector, "warnings": art.warnings,
                 "sizes": [-1 if p is None else len(p) for p in payloads]}
    except ArtworkError as e:
        reply = {"error": str(e)}
    except MemoryError:
        reply = {"error": TOO_MANY_PIXELS}
    except Exception:  # anything else MuPDF or we raise: the page says the PDF can't be read
        reply = {"error": BAD_PDF}
    out.write(json.dumps(reply).encode("utf-8") + b"\n")
    for p in payloads:
        if p:
            out.write(p)
    out.flush()


def _read_pdf_here(data: bytes) -> PdfArt:
    import pymupdf

    pymupdf.TOOLS.mupdf_display_errors(False)
    pymupdf.TOOLS.mupdf_display_warnings(False)
    try:
        doc = pymupdf.open(stream=data, filetype="pdf")
    except Exception as e:  # MuPDF raises several types for a damaged file
        raise ArtworkError(BAD_PDF) from e
    with doc:
        if doc.needs_pass:
            raise ArtworkError(PDF_LOCKED)
        try:
            return _read_page_one(pymupdf, doc)
        except ArtworkError:
            raise
        except MemoryError:
            raise ArtworkError(TOO_MANY_PIXELS) from None
        except Exception as e:
            raise ArtworkError(BAD_PDF) from e


def _on_page(r, width: float, height: float) -> bool:
    return (all(np.isfinite(v) for v in (r[0], r[1], r[2], r[3]))
            and r[2] >= 0 and r[0] <= width and r[3] >= 0 and r[1] <= height)


def _overlap(r, a) -> float:
    return max(0.0, min(r[2], a[2]) - max(r[0], a[0])) * max(0.0, min(r[3], a[3]) - max(r[1], a[1]))


def _mask_pixels(doc, xref: int) -> int:
    """Pixels in the image's soft mask and explicit mask, read from their /Width and /Height without decoding."""
    total = 0
    for key in ("SMask", "Mask"):
        kind, value = doc.xref_get_key(xref, key)
        if kind != "xref":  # absent, or a colour-key array: nothing to decode
            continue
        mask = int(value.split()[0])
        try:
            width, height = (int(float(doc.xref_get_key(mask, k)[1])) for k in ("Width", "Height"))
        except ValueError:
            raise ArtworkError(BAD_PDF) from None
        total += max(width, 0) * max(height, 0)
    return total


def _pix_image(pymupdf, pix) -> Image.Image:
    if pix.colorspace is None or pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)  # CMYK and the like: PNG holds grey or RGB
    mode = ("L" if pix.colorspace.n == 1 else "RGB") + ("A" if pix.alpha else "")
    return Image.frombytes(mode, (pix.width, pix.height), pix.samples)


def _picture_png(pymupdf, doc, img) -> bytes:
    """A scan's picture at its own resolution, with its soft mask as alpha (resampled when the sizes differ)."""
    xref, smask = img[0], img[1]
    picture = _pix_image(pymupdf, pymupdf.Pixmap(doc, xref))
    if smask and "A" not in picture.mode:
        try:
            mask = _pix_image(pymupdf, pymupdf.Pixmap(doc, smask)).convert("L")
            if mask.size != picture.size:
                mask = mask.resize(picture.size, Image.Resampling.BILINEAR)
            picture.putalpha(mask)
        except Exception:  # MuPDF raises its own error types; a mask we can't apply leaves the picture opaque
            pass
    buf = io.BytesIO()
    picture.save(buf, "PNG")
    return buf.getvalue()


def _render_page(pymupdf, page, longest_px: int, alpha: bool) -> bytes:
    """The (cropped) page as PNG, longest side longest_px, never finer than MAX_RENDER_ZOOM or over MAX_PIXELS."""
    width, height = page.rect.width, page.rect.height
    zoom = min(longest_px / max(width, height), MAX_RENDER_ZOOM, (MAX_PIXELS / (width * height)) ** 0.5)
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=alpha).tobytes("png")


def _read_page_one(pymupdf, doc) -> PdfArt:
    pages = doc.page_count
    if pages < 1:
        raise ArtworkError(BAD_PDF)
    notes = [PDF_PAGES.format(n=pages)] if pages > 1 else []
    page = doc[0]
    images = list({img[0]: img for img in page.get_images(full=True)}.values())  # one entry per image object
    used = 0
    for img in images:  # one running total, masks included, before MuPDF decodes any of them
        used += img[2] * img[3] + _mask_pixels(doc, img[0])
        if used > MAX_PIXELS:
            raise ArtworkError(TOO_MANY_PIXELS)

    # get_drawings, get_text and get_image_rects all report unrotated coordinates from the cropbox's top-left
    box = page.cropbox
    width, height = box.width, box.height
    drawn = [d["rect"] for d in page.get_drawings() if _on_page(d["rect"], width, height)]
    text = [b[:4] for b in page.get_text("blocks") if b[6] == 0 and b[4].strip() and _on_page(b[:4], width, height)]
    placed = [(img, r) for img in images for r in page.get_image_rects(img[0]) if _on_page(r, width, height)]
    rects = [*drawn, *text, *(r for _, r in placed)]
    if not rects:
        raise ArtworkError(NO_ART)
    x0, y0 = min(r[0] for r in rects), min(r[1] for r in rects)
    x1, y1 = max(r[2] for r in rects), max(r[3] for r in rects)
    pad = PDF_PAD * max(x1 - x0, y1 - y0)
    area = (max(0.0, x0 - pad), max(0.0, y0 - pad), min(width, x1 + pad), min(height, y1 + pad))
    area_size = (area[2] - area[0]) * (area[3] - area[1])
    if area_size <= 0:
        raise ArtworkError(NO_ART)

    crop = pymupdf.Rect(area[0] + box.x0, area[1] + box.y0, area[2] + box.x0, area[3] + box.y0) & page.mediabox
    try:
        page.set_cropbox(crop)
    except ValueError:
        pass  # odd page boxes: keep the whole page; the artwork is cropped to its ink later anyway
    page_png = _render_page(pymupdf, page, PREVIEW_PX, alpha=False)

    if placed:
        biggest = max(placed, key=lambda p: _overlap(p[1], area))
        if _overlap(biggest[1], area) >= PDF_RASTER_COVER * area_size:  # a scan: the picture is the artwork
            return PdfArt(pages, False, None, _picture_png(pymupdf, doc, biggest[0]), page_png, notes)
    else:  # no listed image, but the SVG can still hold one (an inline image, a shading)
        try:
            svg, svg_notes = _clean_svg(page.get_svg_image(text_as_path=True).encode("utf-8"), MAX_PIXELS - used)
        except ArtworkError as e:
            if str(e) == BAD_SVG:  # the client sent a PDF; an SVG message would only confuse
                raise ArtworkError(BAD_PDF) from e
            raise
        if EMBEDDED_PICTURE not in svg_notes:
            return PdfArt(pages, True, svg, None, page_png, notes + svg_notes)
    # a picture mixed into the page (on a background rectangle, beside vector art): the cropped page, as raster
    return PdfArt(pages, False, None, _render_page(pymupdf, page, PICTURE_PX, alpha=True), page_png,
                  notes + [EMBEDDED_PICTURE])
