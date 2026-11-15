"""Artwork intake: an uploaded SVG, PDF, PNG or JPG becomes clean, measurable artwork.

Uploads are untrusted client files, and nothing here reads anything outside the file itself:
- the type comes from the file's first bytes, and its name must agree;
- SVG with a DOCTYPE is refused outright (no entity expansion); scripts, event handlers, foreign elements and every
  external reference (href, CSS url() and @import) are stripped; resvg renders the cleaned SVG in a child process,
  because a hostile file can crash the native renderer (a deep <use> chain overflows its stack) and that must not take
  the studio down with it;
- raster sizes are checked from the header before a pixel is decoded (decompression bombs), for uploads, for images
  embedded in an SVG and for images inside a PDF;
- PDF page 1 becomes sanitised SVG when it is vector artwork, or its picture when it is a scan. Coverage by an image
  decides first, so an invisible OCR layer cannot make a scan count as vector.

Pure file and pixel work: no registry, no studio, no network, no spend.
"""
from __future__ import annotations

import base64
import binascii
import io
import os
import re
import subprocess
import sys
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
PREVIEW_PX = 1200  # longest side of a PDF's comparison preview
PDF_PAD = 0.02  # the PDF content area is padded by this share of its longest side
PDF_RASTER_COVER = 0.5  # an image covering this share of the content area makes the page a picture
MAX_SVG_DEPTH = 64  # resvg overflows its stack near 90 nested elements; no logo comes close
RENDER_TIMEOUT_S = 60
KMEANS_SAMPLE = 200_000  # ink clusters are fitted on at most this many pixels, then every pixel is assigned

# --- messages: plain words for the page ---------------------------------------------------------

TOO_BIG = f"This file is over {MAX_UPLOAD_BYTES // (1024 * 1024)} MB. Ask the client for a smaller file or a vector file."
EMPTY = "This file is empty."
WRONG_TYPE = "Upload an SVG, PDF, PNG or JPG file."
MISMATCH = "This file's contents don't match its name. Ask the client to send it again."
BAD_SVG = ("This SVG file is damaged or uses features we can't accept. "
           "Ask the client for a plain SVG, a PDF or a PNG.")
PDF_LOCKED = "This PDF is password-protected. Ask the client for an unlocked file."
BAD_PDF = "This PDF can't be read. Ask the client to send it again."
BAD_IMAGE = "This image can't be read. Ask the client to send it again."
TOO_MANY_PIXELS = "This image is too large to use. Ask the client for a smaller file or a vector file."
NO_ART = "We couldn't find any artwork in this file."

BG_KEPT = "We couldn't remove the background; ask the client for a transparent PNG or a vector file."
BG_REMOVED = "We removed a solid background from this file; check the preview."
LIVE_TEXT = ("This SVG has live text, drawn with a font on this PC; it may not match the client's font. "
             "Ask for a file with outlined text.")
PDF_PAGES = "This PDF has {n} pages; only page 1 is used."


class ArtworkError(ValueError):
    """The file cannot be used as artwork. The message is plain words for the page."""


# --- sniff --------------------------------------------------------------------------------------

EXTENSIONS = {"svg": "svg", "pdf": "pdf", "png": "png", "jpg": "jpeg", "jpeg": "jpeg"}
PNG_MAGIC = b"\x89PNG\r\n\x1a\n"
JPEG_MAGIC = b"\xff\xd8\xff"
# The patterns that read untrusted text use possessive quantifiers and disjoint alternatives, so a hostile file
# cannot make them backtrack for hours (test_hostile_text_cannot_stall_the_parsers).
_PROLOG_ITEM = re.compile(r"\s*+(?:<\?.*?\?>|<!--.*?-->|<!DOCTYPE(?:[^\[>]++|\[[^\]]*+\])*+>)", re.S | re.I)
_SVG_START = re.compile(r"\s*+<(?:[A-Za-z_][\w.-]*+:)?svg[\s/>]")


def _looks_like_svg(data: bytes) -> bool:
    """UTF-8 text (BOM allowed) whose first element, after the prolog and comments, is svg."""
    try:
        text = data.decode("utf-8").removeprefix("\ufeff")
    except UnicodeDecodeError:
        return False
    pos = 0
    while (m := _PROLOG_ITEM.match(text, pos)) and m.end() > pos:
        pos = m.end()
    return _SVG_START.match(text, pos) is not None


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
    if _content_type(data) != claimed:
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
_DOCTYPE = re.compile(r"<!\s*+(?:DOCTYPE|ENTITY)", re.I)
_CSS_COMMENT = re.compile(r"/\*.*?(?:\*/|\Z)", re.S)
_CSS_IMPORT = re.compile(r"@import\b[^;]*;?", re.I)
_CSS_URL = re.compile(r"""url\s*+\(\s*+(?:"([^"]*+)"|'([^']*+)'|([^)"'\s]*+))\s*+\)""", re.I)
# Anything that can still fetch once the url()s are handled: refuse the whole declaration block.
_CSS_FETCH = re.compile(r"@import|(?:url|image(?:-set)?|cross-fade|element|src)\s*+\(", re.I)
_RISKY_VALUE = re.compile(r"@import|\\|(?:url|image(?:-set)?|cross-fade|element|src)\s*+\(", re.I)
_DATA_IMAGE = re.compile(r"data:image/(png|jpeg);base64,(.*)\Z", re.I | re.S)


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


def _safe_href(value: str, budget: list[int]) -> str | None:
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
        with Image.open(io.BytesIO(raw), formats=["PNG" if kind == "png" else "JPEG"]) as img:
            pixels = img.width * img.height
    except Image.DecompressionBombError:
        raise ArtworkError(TOO_MANY_PIXELS) from None
    except (OSError, SyntaxError, ValueError):
        return None
    if pixels > budget[0]:
        raise ArtworkError(TOO_MANY_PIXELS)
    budget[0] -= pixels
    return f"data:image/{kind};base64,{payload}"


def _clean_attributes(el: ET.Element, budget: list[int]) -> None:
    for name, value in list(el.attrib.items()):
        local = _local(name).casefold()
        if local.startswith("on") or (_namespace(name) == XML_NS and local == "base"):
            del el.attrib[name]
        elif local == "href":
            kept = _safe_href(value, budget)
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


def _drop(parent: ET.Element, child: ET.Element, before: ET.Element | None) -> None:
    if child.tail:  # keep the text that followed the dropped element (it can sit inside <text>)
        if before is None:
            parent.text = (parent.text or "") + child.tail
        else:
            before.tail = (before.tail or "") + child.tail
    parent.remove(child)


def clean_svg(data: bytes) -> tuple[bytes, list[str]]:
    """Sanitised SVG bytes and warnings. Refused (BAD_SVG) when it has a DOCTYPE or entity, is not well-formed UTF-8
    XML, has a root that is not svg, or nests deeper than MAX_SVG_DEPTH."""
    try:
        text = data.decode("utf-8").removeprefix("\ufeff")
    except UnicodeDecodeError:
        raise ArtworkError(BAD_SVG) from None
    if "\x00" in text or _DOCTYPE.search(text):
        raise ArtworkError(BAD_SVG)
    try:
        root = ET.fromstring(text)  # str input: expat reads it as UTF-8 whatever the declaration says
    except (ET.ParseError, ValueError):
        raise ArtworkError(BAD_SVG) from None
    svg_ns = _namespace(root.tag)
    if _local(root.tag) != "svg" or svg_ns not in (SVG_NS, ""):
        raise ArtworkError(BAD_SVG)

    warnings: list[str] = []
    budget = [MAX_PIXELS]  # pixels all embedded images may decode to, together
    stack = [(root, 1)]
    while stack:
        el, depth = stack.pop()
        if depth > MAX_SVG_DEPTH:
            raise ArtworkError(BAD_SVG)
        _clean_attributes(el, budget)
        if _local(el.tag) == "text" and LIVE_TEXT not in warnings:
            warnings.append(LIVE_TEXT)
        kept = None
        for child in list(el):
            name = _local(child.tag).casefold() if isinstance(child.tag, str) else ""
            if not name or _namespace(child.tag) != svg_ns or name in _DROPPED:
                _drop(el, child, kept)
                continue
            if name == "style":
                css = _clean_css("".join(child.itertext()))
                if css is None:
                    _drop(el, child, kept)
                    continue
                for grandchild in list(child):
                    child.remove(grandchild)
                child.text = css
            stack.append((child, depth + 1))
            kept = child
    return ET.tostring(root, encoding="unicode").encode("utf-8"), warnings


_RENDER_CHILD = (
    "import sys, resvg_py\n"
    "svg = sys.stdin.buffer.read().decode('utf-8')\n"
    "png = resvg_py.svg_to_bytes(svg_string=svg, width=int(sys.argv[1]), height=int(sys.argv[2]))\n"
    "sys.stdout.buffer.write(bytes(png))\n"
)


# The render child gets only what Python and the font lookup need: never the keys python-dotenv put in os.environ.
_CHILD_ENV_KEYS = ("SYSTEMROOT", "WINDIR", "LOCALAPPDATA", "APPDATA", "USERPROFILE", "HOME", "XDG_DATA_HOME",
                   "XDG_DATA_DIRS", "PATH", "TEMP", "TMP")


def _render(svg: bytes) -> Image.Image:
    """resvg in a child process, RASTER_WIDTH wide. -I keeps PYTHON* variables and the current folder out of it.

    The height cap makes resvg fit the art inside RASTER_WIDTH x (MAX_PIXELS / RASTER_WIDTH), so a sliver-thin
    viewBox cannot ask for gigapixels; ordinary artwork comes out exactly RASTER_WIDTH wide."""
    env = {k: os.environ[k] for k in _CHILD_ENV_KEYS if k in os.environ}
    try:
        proc = subprocess.run(
            [sys.executable, "-I", "-c", _RENDER_CHILD, str(RASTER_WIDTH), str(MAX_PIXELS // RASTER_WIDTH)],
            input=svg, capture_output=True, timeout=RENDER_TIMEOUT_S, check=False, env=env)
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


def rasterize_svg(svg_path: Path) -> tuple[Image.Image, list[str]]:
    """The SVG at RASTER_WIDTH, RGBA, cropped to its ink. A solid background (four opaque corners that agree) is
    removed. The file is sanitised again first, so resvg only ever sees clean SVG; that pass's warnings are
    clean_svg's to report, not repeated here."""
    cleaned, _ = clean_svg(Path(svg_path).read_bytes())
    rgba = _render(cleaned)
    warnings = []
    cleared = remove_background(rgba)
    if cleared is not None:
        rgba = cleared
        warnings.append(BG_REMOVED)
    return _crop_to_ink(rgba), warnings


# --- raster -------------------------------------------------------------------------------------

def remove_background(rgba: Image.Image) -> Image.Image | None:
    """The image with a uniform background made transparent, or None when the four corners are not opaque or do not
    agree. The 1-px ring touching the cleared area fades with its colour distance to the background, so no ring of
    background colour is left."""
    arr = np.array(rgba.convert("RGBA"))
    h, w = arr.shape[:2]
    k = min(5, h, w)
    corners = [arr[:k, :k], arr[:k, w - k:], arr[h - k:, :k], arr[h - k:, w - k:]]
    medians = np.array([np.median(c.reshape(-1, 4), axis=0) for c in corners])
    if (medians[:, 3] < 255).any():
        return None
    rgb_medians = medians[:, :3]
    if (rgb_medians.max(axis=0) - rgb_medians.min(axis=0) > CORNER_TOLERANCE).any():
        return None
    background = rgb_medians.mean(axis=0)

    rgb = np.ascontiguousarray(arr[..., :3])
    mask = np.zeros((h + 2, w + 2), np.uint8)
    flags = 8 | cv2.FLOODFILL_FIXED_RANGE | cv2.FLOODFILL_MASK_ONLY | (255 << 8)
    diff = (CORNER_TOLERANCE,) * 3
    for x, y in ((0, 0), (w - 1, 0), (0, h - 1), (w - 1, h - 1)):
        if not mask[y + 1, x + 1]:
            cv2.floodFill(rgb, mask, (x, y), (0, 0, 0), diff, diff, flags)
    filled = mask[1:-1, 1:-1] > 0
    ring = (cv2.dilate(filled.astype(np.uint8), np.ones((3, 3), np.uint8)) > 0) & ~filled

    alpha = arr[..., 3].astype(np.float64)
    alpha[filled] = 0
    distance = np.linalg.norm(rgb.astype(np.float64) - background, axis=-1)
    faded = np.clip(distance / (3 * CORNER_TOLERANCE), 0, 1) * 255
    alpha[ring] = np.minimum(alpha[ring], faded[ring])
    arr[..., 3] = np.round(alpha).astype(np.uint8)
    return Image.fromarray(arr)


def clean_raster(data: bytes) -> tuple[Image.Image, list[str]]:
    """A PNG or JPG as RGBA cropped to its ink. Transparency is kept; otherwise a uniform background is removed or,
    failing that, the image stays opaque with BG_KEPT. The size is checked from the header, before decoding."""
    try:
        img = Image.open(io.BytesIO(data), formats=["PNG", "JPEG"])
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

    warnings = []
    if np.asarray(rgba.getchannel("A")).min() == 255:
        cleared = remove_background(rgba)
        if cleared is None:
            warnings.append(BG_KEPT)
        else:
            rgba = cleared
            warnings.append(BG_REMOVED)
    return _crop_to_ink(rgba), warnings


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

def _ink_clusters(rgba: Image.Image) -> list[tuple[str, float, float]]:
    """(hex, share, L*) per ink, largest share first. Only solid pixels count, so a halo or anti-aliased fringe is
    not ink (falls back to every visible pixel only when nothing is solid)."""
    arr = np.asarray(rgba.convert("RGBA"))
    alpha = arr[..., 3]
    px = arr[..., :3][alpha >= SOLID_ALPHA]
    if not len(px):
        px = arr[..., :3][alpha > 0]
    if not len(px):
        return []
    packed = (px[:, 0].astype(np.uint32) << 16) | (px[:, 1].astype(np.uint32) << 8) | px[:, 2]
    k = min(MAX_COLOURS, len(np.unique(packed)))
    lab = srgb_to_lab(px).astype(np.float32)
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


def ink_colours(rgba: Image.Image) -> list[str]:
    """Hex of each solid ink (median of its cluster), largest share first; inks under MIN_SHARE are dropped."""
    return [hex_ for hex_, _, _ in _ink_clusters(rgba)]


def garment_tone(rgba: Image.Image) -> str:
    """"dark" or "light": the garment tone the ink suits. Light ink (share-weighted mean L* >= 50) suits dark; no
    visible ink at all gives "light"."""
    inks = _ink_clusters(rgba)
    if not inks:
        return "light"
    mean_l = sum(share * l for _, share, l in inks) / sum(share for _, share, _ in inks)
    return "dark" if mean_l >= 50 else "light"


def ppi_at(width_px: int, size_cm: float) -> float:
    return width_px / (size_cm / 2.54)


def sharp_up_to_cm(width_px: int) -> float:
    """The widest print, in cm, that still has MIN_PPI."""
    return width_px / MIN_PPI * 2.54


# --- PDF ----------------------------------------------------------------------------------------

@dataclass
class PdfArt:
    pages: int
    vector: bool  # page 1 is vector artwork
    svg: bytes | None  # sanitised SVG of page 1 (vector only)
    raster: bytes | None  # PNG bytes of page 1's picture (raster only)
    page_png: bytes  # the comparison preview
    warnings: list[str] = field(default_factory=list)


def _on_page(r, width: float, height: float) -> bool:
    return (all(np.isfinite(v) for v in (r[0], r[1], r[2], r[3]))
            and r[2] >= 0 and r[0] <= width and r[3] >= 0 and r[1] <= height)


def _overlap(r, a) -> float:
    return max(0.0, min(r[2], a[2]) - max(r[0], a[0])) * max(0.0, min(r[3], a[3]) - max(r[1], a[1]))


def read_pdf(data: bytes) -> PdfArt:
    """Page 1 of a PDF as artwork: vector (sanitised SVG) or raster (its picture), plus a PNG preview."""
    import pymupdf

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
        except Exception as e:
            raise ArtworkError(BAD_PDF) from e


def _read_page_one(pymupdf, doc) -> PdfArt:
    pages = doc.page_count
    if pages < 1:
        raise ArtworkError(BAD_PDF)
    warnings = [PDF_PAGES.format(n=pages)] if pages > 1 else []
    page = doc[0]
    images = page.get_images(full=True)
    if any(img[2] * img[3] > MAX_PIXELS for img in images):  # checked before MuPDF decodes any of them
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

    biggest = max(placed, key=lambda p: _overlap(p[1], area), default=None)
    raster = biggest is not None and (_overlap(biggest[1], area) >= PDF_RASTER_COVER * area_size
                                      or not (drawn or text))

    crop = pymupdf.Rect(area[0] + box.x0, area[1] + box.y0, area[2] + box.x0, area[3] + box.y0) & page.mediabox
    try:
        page.set_cropbox(crop)
    except ValueError:
        pass  # odd page boxes: keep the whole page; the artwork is cropped to its ink later anyway
    zoom = PREVIEW_PX / max(page.rect.width, page.rect.height)
    page_png = page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=False).tobytes("png")

    if raster:
        xref, smask = biggest[0][0], biggest[0][1]
        pix = pymupdf.Pixmap(doc, xref)  # the picture at its own resolution
        if pix.colorspace is not None and pix.colorspace.n not in (1, 3):
            pix = pymupdf.Pixmap(pymupdf.csRGB, pix)  # CMYK and the like: PNG holds grey or RGB
        if smask and not pix.alpha:
            try:
                pix = pymupdf.Pixmap(pix, pymupdf.Pixmap(doc, smask))
            except (RuntimeError, ValueError):
                pass  # a soft mask that does not fit its image: keep the picture opaque
        return PdfArt(pages, False, None, pix.tobytes("png"), page_png, warnings)

    try:
        svg, svg_warnings = clean_svg(page.get_svg_image(text_as_path=True).encode("utf-8"))
    except ArtworkError as e:
        if str(e) == BAD_SVG:  # the client sent a PDF; an SVG message would only confuse
            raise ArtworkError(BAD_PDF) from e
        raise
    return PdfArt(pages, True, svg, None, page_png, warnings + svg_warnings)
