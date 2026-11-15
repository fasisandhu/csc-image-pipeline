"""The PDF child process's work: read page 1 of an untrusted PDF with MuPDF.

pipeline.artwork.read_pdf runs this in a child process (a timeout, a memory cap, no keys in its environment) and
parses the one-line JSON reply plus payloads that `main` writes. It imports neither numpy nor cv2: they would commit
hundreds of MB before the PDF is even opened.
"""
from __future__ import annotations

import io
import json
import math
import re
import struct
import zlib

import pymupdf
from PIL import Image

from . import _intake
from ._intake import (
    BAD_PDF, BAD_SVG, EMBEDDED_PICTURE, NO_ART, PDF_LOCKED, PDF_PAGES, TOO_MANY_PIXELS, ArtworkError,
    clean_svg_within,
)

_JPX_HEAD = 1 << 20  # a wrapped JPX codestream's header must show up within this many inflated bytes
_PICTURE_MARKS = ("fill-image", "fill-imgmask", "fill-shade")  # bbox-log entries that paint pixels, not vectors


def main(data: bytes, limits: str, out) -> None:
    """Read the PDF, then write one JSON line and the payloads (svg, raster, page_png) to `out`."""
    settings = json.loads(limits)
    _intake.MAX_PIXELS = int(settings["max_pixels"])  # the parent's limit, so tests that lower it reach the child
    payloads: tuple = ()
    try:
        pages, vector, svg, raster, page_png, notes = _read_pdf(data)
        payloads = (svg, raster, page_png)
        reply = {"pages": pages, "vector": vector, "warnings": notes,
                 "sizes": [-1 if p is None else len(p) for p in payloads]}
        if sum(len(p) for p in payloads if p) > int(settings["max_reply"]) - 4096:
            payloads, reply = (), {"error": TOO_MANY_PIXELS}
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


def _out_of_memory(e: BaseException) -> bool:
    """MuPDF reports a failed allocation as an ordinary error with "malloc"/"out of memory" in its message, and its
    own size refusal as "Overly large image": both are the pixel limit, not a damaged file."""
    words = str(e).lower()
    return isinstance(e, MemoryError) or any(
        w in words for w in ("malloc", "calloc", "realloc", "out of memory", "overly large image"))


def _read_pdf(data: bytes):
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
            return _read_page_one(doc)
        except ArtworkError:
            raise
        except Exception as e:
            raise ArtworkError(TOO_MANY_PIXELS if _out_of_memory(e) else BAD_PDF) from e


# --- pixel counts, before anything is decoded --------------------------------------------------

def _xref_int(doc, xref: int, key: str) -> int:
    try:
        return int(float(doc.xref_get_key(xref, key)[1]))
    except ValueError:
        raise ArtworkError(BAD_PDF) from None


def _image_pixels(doc, xref: int, width: int, height: int) -> int:
    """What decoding this image object costs: its /Width x /Height, or its JPX codestream's size when larger."""
    return max(max(width, 0) * max(height, 0), _jpx_pixels(doc, xref))


def _mask_pixels(doc, xref: int) -> int:
    """Pixels in the image's soft mask and explicit mask, without decoding: /Width x /Height, or a JPX mask's own
    codestream size."""
    total = 0
    for key in ("SMask", "Mask"):
        kind, value = doc.xref_get_key(xref, key)
        if kind != "xref":  # absent, or a colour-key array: nothing to decode
            continue
        mask = int(value.split()[0])
        total += _image_pixels(doc, mask, _xref_int(doc, mask, "Width"), _xref_int(doc, mask, "Height"))
    return total


def _siz_pixels(data: bytes) -> int | None:
    """Width x height from a JPEG 2000 codestream's SIZ marker, raw (J2K) or inside a JP2 file's jp2c box."""
    codestream = None
    if data.startswith(b"\xff\x4f\xff\x51"):
        codestream = data
    elif data[4:8] == b"jP  ":
        pos = 0
        while pos + 8 <= len(data):
            length, kind, header = int.from_bytes(data[pos:pos + 4], "big"), data[pos + 4:pos + 8], 8
            if length == 1:
                length, header = int.from_bytes(data[pos + 8:pos + 16], "big"), 16
            elif length == 0:
                length = len(data) - pos
            if kind == b"jp2c":
                codestream = data[pos + header:pos + length]
                break
            if length < header:
                return None
            pos += length
    if codestream is None or not codestream.startswith(b"\xff\x4f\xff\x51") or len(codestream) < 24:
        return None
    xsiz, ysiz, xosiz, yosiz = struct.unpack(">IIII", codestream[8:24])  # SOC, SIZ, Lsiz, Rsiz, then these
    width, height = xsiz - xosiz, ysiz - yosiz
    return width * height if width > 0 and height > 0 else None


# A name, or a reference that starts a run of digits: without the lookbehind, a long run of digits (in a string, say)
# was retried from every digit, which is quadratic.
_FILTER_TOKEN = re.compile(r"/(\w++)|(?<!\d)(\d++)\s++\d++\s++R")
_MAX_FILTER_TOKENS = 8  # a real /Filter chain names about four filters


def _filters(doc, value: str) -> list[str]:
    """The filter names in a /Filter value, following indirect references ("9 0 R", "[9 0 R]") up to three levels
    deep. BAD_PDF past that, or once the walk has seen more than _MAX_FILTER_TOKENS names and references in all:
    arrays of 5,000 references at two levels kept the child busy for the whole timeout."""
    names: list[str] = []
    seen = 0

    def walk(value: str, depth: int) -> None:
        nonlocal seen
        if depth > 3:
            raise ArtworkError(BAD_PDF)
        for m in _FILTER_TOKEN.finditer(value):
            seen += 1
            if seen > _MAX_FILTER_TOKENS:
                raise ArtworkError(BAD_PDF)
            if m.group(1):
                names.append(m.group(1))
            else:
                walk(doc.xref_object(int(m.group(2)), compressed=True), depth + 1)

    walk(value, 0)
    return names


def _jpx_pixels(doc, xref: int) -> int:
    """For a /JPXDecode image, the pixels its codestream declares: MuPDF decodes at that size, whatever /Width and
    /Height say. 0 for any other image; BAD_PDF for a JPX whose size can't be read."""
    kind, value = doc.xref_get_key(xref, "Filter")
    filters = _filters(doc, value) if kind in ("name", "array", "xref") else []
    if "JPXDecode" not in filters:
        return 0
    raw = doc.xref_stream_raw(xref)
    if filters == ["JPXDecode"]:
        head = raw
    elif filters == ["FlateDecode", "JPXDecode"]:
        try:
            head = zlib.decompressobj().decompress(raw, _JPX_HEAD)
        except zlib.error:
            raise ArtworkError(BAD_PDF) from None
    else:
        raise ArtworkError(BAD_PDF)
    pixels = _siz_pixels(head)
    if pixels is None:
        raise ArtworkError(BAD_PDF)
    return pixels


def _count_pixels(doc, page, images: list) -> int:
    """One running total over every image object on page 1 (the larger of its /Width x /Height and, for JPX, its
    codestream's size), its masks, and every inline picture; TOO_MANY_PIXELS past MAX_PIXELS.

    Listed images are counted before anything interprets the page. Inline pictures are only found by interpreting
    it (get_image_info), and MuPDF loads them while it does; the child's memory cap bounds that one load."""
    used = 0

    def add(pixels: int) -> None:
        nonlocal used
        used += pixels
        if used > _intake.MAX_PIXELS:
            raise ArtworkError(TOO_MANY_PIXELS)

    for img in images:
        add(_image_pixels(doc, img[0], img[2], img[3]) + _mask_pixels(doc, img[0]))
    listed = {(img[2], img[3]) for img in images}
    for info in page.get_image_info():  # each placement; one whose size matches no listed image is inline
        if (info["width"], info["height"]) not in listed:
            add(max(info["width"], 0) * max(info["height"], 0))
    return used


# --- pictures and renders -----------------------------------------------------------------------

def _pix_image(pix) -> Image.Image:
    if pix.colorspace is None or pix.colorspace.n not in (1, 3):
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)  # CMYK and the like: PNG holds grey or RGB
    mode = ("L" if pix.colorspace.n == 1 else "RGB") + ("A" if pix.alpha else "")
    return Image.frombytes(mode, (pix.width, pix.height), pix.samples)


def _picture_png(doc, img) -> bytes:
    """A scan's picture at its own resolution, with its soft mask as alpha (resampled when the sizes differ)."""
    xref, smask = img[0], img[1]
    picture = _pix_image(pymupdf.Pixmap(doc, xref))
    if smask and "A" not in picture.mode:
        try:
            mask = _pix_image(pymupdf.Pixmap(doc, smask)).convert("L")
            if mask.size != picture.size:
                mask = mask.resize(picture.size, Image.Resampling.BILINEAR)
            picture.putalpha(mask)
        except Exception:  # MuPDF raises its own error types; a mask we can't apply leaves the picture opaque
            pass
    buf = io.BytesIO()
    picture.save(buf, "PNG")
    return buf.getvalue()


def _render_page(page, longest_px: int, alpha: bool) -> bytes:
    """The (cropped) page as PNG, longest side longest_px, never finer than MAX_RENDER_ZOOM or over MAX_PIXELS."""
    width, height = page.rect.width, page.rect.height
    zoom = min(longest_px / max(width, height), _intake.MAX_RENDER_ZOOM,
               (_intake.MAX_PIXELS / (width * height)) ** 0.5)
    return page.get_pixmap(matrix=pymupdf.Matrix(zoom, zoom), alpha=alpha).tobytes("png")


def _on_page(r, width: float, height: float) -> bool:
    return (all(math.isfinite(v) for v in (r[0], r[1], r[2], r[3]))
            and r[2] >= 0 and r[0] <= width and r[3] >= 0 and r[1] <= height)


def _overlap(r, a) -> float:
    return max(0.0, min(r[2], a[2]) - max(r[0], a[0])) * max(0.0, min(r[3], a[3]) - max(r[1], a[1]))


def _read_page_one(doc):
    pages = doc.page_count
    if pages < 1:
        raise ArtworkError(BAD_PDF)
    notes = [PDF_PAGES.format(n=pages)] if pages > 1 else []
    page = doc[0]
    images = list({img[0]: img for img in page.get_images(full=True)}.values())  # one entry per image object
    used = _count_pixels(doc, page, images)

    # The content area: every fill, stroke, text, image and shade the page paints (invisible text is "ignore-text",
    # so it doesn't count). The bbox log uses the same unrotated, cropbox-relative coordinates as get_drawings. It
    # doesn't apply clipping, so a shading reports an endless box: clamped to the page, nothing is lost.
    box = page.cropbox
    width, height = box.width, box.height
    marks = [(kind, rect) for kind, rect in page.get_bboxlog()
             if kind.startswith(("fill-", "stroke-")) and _on_page(rect, width, height)]
    if not marks:
        raise ArtworkError(NO_ART)
    x0, y0 = min(r[0] for _, r in marks), min(r[1] for _, r in marks)
    x1, y1 = max(r[2] for _, r in marks), max(r[3] for _, r in marks)
    pad = _intake.PDF_PAD * max(x1 - x0, y1 - y0)
    area = (max(0.0, x0 - pad), max(0.0, y0 - pad), min(width, x1 + pad), min(height, y1 + pad))
    area_size = (area[2] - area[0]) * (area[3] - area[1])
    if area_size <= 0:
        raise ArtworkError(NO_ART)
    pictures = any(kind in _PICTURE_MARKS for kind, _ in marks)
    placed = [(img, r) for img in images for r in page.get_image_rects(img[0]) if _on_page(r, width, height)]

    crop = pymupdf.Rect(area[0] + box.x0, area[1] + box.y0, area[2] + box.x0, area[3] + box.y0) & page.mediabox
    try:
        page.set_cropbox(crop)
    except ValueError:
        pass  # odd page boxes: keep the whole page; the artwork is cropped to its ink later anyway
    page_png = _render_page(page, _intake.PREVIEW_PX, alpha=False)

    if placed:
        biggest = max(placed, key=lambda p: _overlap(p[1], area))
        if _overlap(biggest[1], area) >= _intake.PDF_RASTER_COVER * area_size:  # a scan: the picture is the artwork
            return pages, False, None, _picture_png(doc, biggest[0]), page_png, notes
    elif not pictures:  # no picture in the log, but the SVG can still hold one (an image inside a pattern)
        try:
            svg, svg_notes = clean_svg_within(page.get_svg_image(text_as_path=True).encode("utf-8"),
                                              _intake.MAX_PIXELS - used)
        except ArtworkError as e:
            if str(e) == BAD_SVG:  # the client sent a PDF; an SVG message would only confuse
                raise ArtworkError(BAD_PDF) from e
            raise
        if EMBEDDED_PICTURE not in svg_notes:
            return pages, True, svg, None, page_png, notes + svg_notes
    # a picture mixed into the page (on a background, beside vector art, inline, a gradient): the page, as raster
    return pages, False, None, _render_page(page, _intake.PICTURE_PX, alpha=True), page_png, notes + [EMBEDDED_PICTURE]
