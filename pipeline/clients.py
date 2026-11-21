"""Client logos: the clients/designs.json registry, upload, the proposed text, and confirmation.

    python -m pipeline.clients upload <file> --client "<name>"    # id, type, warnings, proposed text (one vision read)
    python -m pipeline.clients confirm <id> (--text "<text>" | --no-text) [--preview-matches]
    python -m pipeline.clients list

A person uploads the client's file; a vision read (ledgered) proposes its text; the person confirms or corrects it.
Only a confirmed logo is offered and verified (designs.design_for), and a confirmed entry never changes: a correction
is a new upload with a new id, so a chain already running verifies against the text and file it was made with.

Everything stays under clients/ (git-ignored): clients/<slug>/<id>... and the registry. The original bytes are kept
as <id>-original.* for the later artwork pack; they are never served or rendered. Raster artwork (a PNG or JPG, or an
SVG or PDF with a picture inside) keeps only its PNG as the artwork file, so nothing can composite it.
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import secrets
import sys
import threading
import unicodedata
from pathlib import Path

from PIL import Image

from . import artwork, designs, ledger
from .artwork import MIN_PPI, ArtworkError
from .compile import WORD_RANGE
from .logo import normalise_text
from .specs import longest_prompt_words

NAME_MAX = 40
SLUG_MAX = 20  # with the id's 4 hex, a client shot's file names stay well under Windows' 260-character path limit
TEXT_CHARS_MAX = 60
TEXT_WORDS_MAX = 8
ID_ATTEMPTS = 64  # fresh random ids tried before giving up (65,536 per client slug)
DEVICE_NAMES = frozenset({"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)),
                          *(f"lpt{i}" for i in range(1, 10))})
ORIGINAL_EXT = {"svg": "svg", "pdf": "pdf", "png": "png", "jpeg": "jpg"}
SOURCE_TYPE = {"svg": "svg", "pdf": "pdf", "png": "png", "jpeg": "png"}

RASTER_WARNING = ("Raster artwork: if the image model gets it wrong, it can't be placed from the file. "
                  "A vector file (SVG or PDF) is better.")
NAME_EMPTY = "Type the client's name, using letters or numbers."
NAME_LONG = f"Keep the client name to {NAME_MAX} characters."
TEXT_EMPTY = "Type what the logo says, or tick “This logo has no text”."
TEXT_LONG = f"Keep the logo text to {TEXT_CHARS_MAX} characters."
TEXT_WORDS = "This text would make some prompts too long; keep it to {n} words or fewer."
TEXT_UNCHECKABLE = ("The check can't read any letters or numbers in this text; "
                    "tick “This logo has no text” instead.")
TEXT_NO_ROOM = ("The active prompt rules leave no room for logo text right now. Tick “This logo has no text”, "
                "or ask a teammate to switch off a long rule.")
CONFIRMED = "This logo is already confirmed. Upload the file again to change it."
PREVIEW_FIRST = "Check that the preview matches the PDF first."
NOT_FOUND = "This logo isn't in the list. Upload it again."
RESOLUTION = ("At {size:g} cm this logo is about {ppi:.0f} pixels per inch; below {min_ppi} it may look soft. "
              "Ask the client for a bigger file or a vector file.")

_FOLDER_LOCK = threading.Lock()  # a client folder is made and claimed, or removed when empty, one at a time


class AlreadyConfirmed(ArtworkError):
    """The logo is confirmed and never changes; a correction is a new upload."""


class UnknownLogo(LookupError):
    """No client logo has this id."""


# --- registry -----------------------------------------------------------------------------------

def _write_registry(doc: dict) -> None:
    """Write the registry whole: a temporary file next to it, then a replace, so no reader sees half."""
    path = designs.CLIENT_REGISTRY
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_name(f"{path.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def _update(change):
    """Read the registry, apply change(designs list) and write it, all under designs.REGISTRY_LOCK (same process only;
    the studio is the one writer in practice); returns change's result. A change that raises writes nothing."""
    with designs.REGISTRY_LOCK:
        doc = designs.client_registry()
        result = change(doc["designs"])
        _write_registry(doc)
    return result


def entry(design_id: str) -> dict:
    """The registry entry for a client logo id, whatever its status (UnknownLogo when there is none)."""
    found = next((d for d in designs.client_designs(confirmed_only=False) if d.get("id") == design_id), None)
    if found is None:
        raise UnknownLogo(NOT_FOUND)
    return found


def _in(items: list[dict], design_id: str) -> dict:
    found = next((d for d in items if d.get("id") == design_id), None)
    if found is None:
        raise UnknownLogo(NOT_FOUND)
    return found


# --- names --------------------------------------------------------------------------------------

def _typed(name: str) -> str:
    """The name as typed, without surrounding spaces; refused when empty, too long or holding a control or format
    character (a line break, a right-to-left override)."""
    if not isinstance(name, str) or any(unicodedata.category(c)[0] == "C" or unicodedata.category(c) in ("Zl", "Zp")
                                        for c in name):
        raise ArtworkError(NAME_EMPTY)
    typed = name.strip()
    if not typed:
        raise ArtworkError(NAME_EMPTY)
    if len(typed) > NAME_MAX:
        raise ArtworkError(NAME_LONG)
    return typed


def client_slug(name: str) -> str:
    """The client's folder name: ASCII letters and digits in runs joined by "-", at most SLUG_MAX characters. It can
    never hold a separator, a dot or a Windows device name, so clients/<slug> is always one folder directly inside
    clients/."""
    folded = unicodedata.normalize("NFKD", _typed(name)).encode("ascii", "ignore").decode("ascii").lower()
    slug = "-".join(re.findall(r"[a-z0-9]+", folded))[:SLUG_MAX].rstrip("-")
    if not slug:
        raise ArtworkError(NAME_EMPTY)
    return f"{slug}-client" if slug in DEVICE_NAMES else slug


# --- upload -------------------------------------------------------------------------------------

def _rel(path: Path) -> str:
    """A client file as the registry names it, clients/<slug>/<name> (designs.client_path finds it on disk)."""
    return f"{designs.CLIENTS_FOLDER}/{path.relative_to(designs.CLIENTS_DIR).as_posix()}"


def _png(img: Image.Image) -> bytes:
    buf = io.BytesIO()
    img.save(buf, "PNG")
    return buf.getvalue()


def _remove_if_empty(folder: Path) -> None:
    with _FOLDER_LOCK:
        try:
            folder.rmdir()  # only when empty: another upload's files keep it
        except OSError:
            pass


def _claim(folder: Path, slug: str, data: bytes, ext: str) -> tuple[str, Path]:
    """A new id, claimed by creating its original file exclusively (two uploads can never share an id or a file),
    with the uploaded bytes written into it."""
    taken = {d.get("id") for d in designs.client_designs(confirmed_only=False)}
    for _ in range(ID_ATTEMPTS):
        design_id = f"{designs.CLIENT_ID_PREFIX}{slug}-{secrets.token_hex(2)}"
        if design_id in taken:
            continue
        original = folder / f"{design_id}-original.{ext}"
        with _FOLDER_LOCK:
            folder.mkdir(parents=True, exist_ok=True)
            if any(folder.glob(f"{design_id}*")):  # left over from an upload cut off mid-way: never reused
                continue
            try:
                handle = open(original, "xb")
            except FileExistsError:
                continue
        try:
            with handle:
                handle.write(data)
        except BaseException:
            original.unlink(missing_ok=True)
            _remove_if_empty(folder)
            raise
        return design_id, original
    raise RuntimeError(f"no free id for client folder {slug!r} after {ID_ATTEMPTS} tries")


def _unique(items: list[str]) -> list[str]:
    return list(dict.fromkeys(items))


def upload(data: bytes, filename: str, client: str, by: str) -> dict:
    """Take a client's SVG, PDF, PNG or JPG and add it as a pending logo; returns its registry entry.

    The file is sniffed and the name checked before anything is written. Then: the original is kept; SVG is cleaned
    and rendered, PDF page 1 read (vector or raster) with its preview kept, PNG/JPG cleaned; the PNG and its
    reference image are written; colours, tone, size and warnings are filled in; and the entry is added last. On any
    error every file of this id is removed (and the client folder too, when that leaves it empty), nothing is added,
    and the error is raised again (ArtworkError carries plain words for the page)."""
    kind = artwork.sniff(data, filename)
    typed = _typed(client)
    slug = client_slug(typed)
    folder = designs.CLIENTS_DIR / slug
    design_id, original = _claim(folder, slug, data, ORIGINAL_EXT[kind])
    written = [original]

    def write(suffix: str, payload: bytes) -> Path:
        path = folder / f"{design_id}{suffix}"
        with open(path, "xb") as f:  # exclusive: never over another file
            written.append(path)
            f.write(payload)
        return path

    try:
        notes: list[str] = []
        svg_path = pdf_page = None
        if kind == "svg":
            cleaned, found = artwork.clean_svg(data)
            notes += found
            raster = artwork.svg_has_picture(cleaned)
            if raster:  # a picture inside: rendered from the original (cleaned again there), never kept as SVG
                rgba, more = artwork.rasterize_svg(original)
            else:
                svg_path = write(".svg", cleaned)
                rgba, more = artwork.rasterize_svg(svg_path)
        elif kind == "pdf":
            art = artwork.read_pdf(data)
            notes += art.warnings
            pdf_page = write("_pdfpage.png", art.page_png)
            raster = not art.vector or art.svg is None or artwork.svg_has_picture(art.svg)
            if raster:
                rgba, more = artwork.clean_raster(art.raster or art.page_png)
            else:
                svg_path = write(".svg", art.svg)
                rgba, more = artwork.rasterize_svg(svg_path)
        else:
            raster = True
            rgba, more = artwork.clean_raster(data)
        notes += more
        png_path = write(".png", _png(rgba))
        ref_path = write("_ref.png", _png(artwork.ref_image(rgba)))
        colours, tone = artwork.ink_profile(rgba)
        if raster:
            notes.append(RASTER_WARNING)
        new = {
            "id": design_id,
            "client": typed,
            "client_slug": slug,
            "brand_name": typed,
            "file": _rel(png_path if raster else svg_path),
            "png": _rel(png_path),
            "ref_png": _rel(ref_path),
            "pdf_page": _rel(pdf_page) if pdf_page else None,
            "original": _rel(original),
            "source_type": SOURCE_TYPE[kind],
            "raster": bool(raster),
            # placed from the file only when vector with no live text (resvg would draw live text in a substitute font)
            "compositable": not raster and artwork.LIVE_TEXT not in notes,
            "width_px": rgba.width,
            "height_px": rgba.height,
            "colours": colours,
            "for_garments": tone,
            "suggested": {},  # placement, technique and size come from the builder; nothing is guessed
            "warnings": _unique(notes),
            "proposed_text": None,
            "text": None,
            "has_text": None,
            "status": "pending",
            "uploaded_by": by,
            "uploaded_at": ledger.now().isoformat(timespec="seconds"),
            "confirmed_by": None,
            "confirmed_at": None,
        }

        def add(items: list[dict]) -> None:
            if any(d.get("id") == design_id for d in items):
                raise RuntimeError(f"client logo id {design_id} is already in the registry")
            items.append(new)
        _update(add)
    except BaseException:
        for path in reversed(written):
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
        _remove_if_empty(folder)
        raise
    return dict(new)


# --- text ---------------------------------------------------------------------------------------

def _reading_order(pieces: list[dict]) -> str:
    """The pieces' text joined with spaces, top to bottom, then left to right (a piece without a box goes last)."""
    def key(piece: dict) -> tuple:
        box = piece.get("box")
        try:
            return 0, float(box[1]), float(box[0])
        except (TypeError, ValueError, IndexError):
            return 1, 0.0, 0.0
    texts = (" ".join(str(p.get("text") or "").split()) for p in sorted(pieces, key=key))
    return " ".join(t for t in texts if t)


def propose_text(design_id: str) -> str:
    """Read the logo's text with Gemini vision (one ledgered call on its reference image, no retry) and store it as
    the proposal. ProviderError and BudgetError go to the caller. A confirmed logo is never read or changed
    (AlreadyConfirmed)."""
    from .providers.vision import GeminiVision

    found = entry(design_id)
    if found.get("status") == "confirmed":
        raise AlreadyConfirmed(CONFIRMED)
    vision = GeminiVision()
    image = designs.ROOT / designs.client_path(found["ref_png"])
    res = ledger.logged_call(
        {"event": "vision", "purpose": "client_logo_text", "provider": vision.name, "model": vision.model,
         "tier": "qa", "image": found["ref_png"]},
        vision.estimate(),
        lambda: vision.read_all_text(image),
    )
    text = _reading_order(res.data)

    def store(items: list[dict]) -> None:
        d = _in(items, design_id)
        if d.get("status") == "confirmed":  # confirmed while the read ran: it stays as confirmed
            raise AlreadyConfirmed(CONFIRMED)
        d["proposed_text"] = text
    _update(store)
    return text


def text_room() -> int:
    """How many words a design's text may have so that every prompt, with the active rules, stays within
    WORD_RANGE: the room left in the longest prompt plus the words of the longest text already in it."""
    longest = max((len((d.get("text") or "").split()) for d in designs.all_designs()), default=0)
    return WORD_RANGE[1] - longest_prompt_words("all") + longest


def confirm(design_id: str, text: str | None, by: str, preview_matches: bool = False) -> dict:
    """Confirm what the logo says (text None: it has no text). Once confirmed, the entry never changes.

    Refused: a confirmed logo (AlreadyConfirmed); a PDF whose preview nobody checked (PREVIEW_FIRST); an empty text
    (TEXT_EMPTY); over TEXT_CHARS_MAX characters (TEXT_LONG); a text with nothing the check can read
    (TEXT_UNCHECKABLE); no room at all under the active rules (TEXT_NO_ROOM); more words than
    min(TEXT_WORDS_MAX, text_room()) (TEXT_WORDS). Spaces are tidied."""
    found = entry(design_id)
    if found.get("status") == "confirmed":
        raise AlreadyConfirmed(CONFIRMED)
    if found.get("source_type") == "pdf" and not preview_matches:
        raise ArtworkError(PREVIEW_FIRST)
    clean = ""
    if text is not None:
        clean = " ".join(text.split())
        if not clean:
            raise ArtworkError(TEXT_EMPTY)
        if len(clean) > TEXT_CHARS_MAX:
            raise ArtworkError(TEXT_LONG)
        if not normalise_text(clean):
            raise ArtworkError(TEXT_UNCHECKABLE)
        room = text_room()
        if room < 1:
            raise ArtworkError(TEXT_NO_ROOM)
        limit = min(TEXT_WORDS_MAX, room)
        if len(clean.split()) > limit:
            raise ArtworkError(TEXT_WORDS.format(n=limit))
    when = ledger.now().isoformat(timespec="seconds")

    def settle(items: list[dict]) -> dict:
        d = _in(items, design_id)
        if d.get("status") == "confirmed":  # another confirm got there first
            raise AlreadyConfirmed(CONFIRMED)
        d.update(status="confirmed", text=clean, has_text=bool(clean), confirmed_by=by, confirmed_at=when)
        return dict(d)
    return _update(settle)


def resolution_note(design: dict, size_cm: float) -> str | None:
    """For raster artwork printed at size_cm: a plain warning below MIN_PPI, else None. Vector artwork has no
    pixel limit."""
    if not design.get("raster") or not size_cm or size_cm <= 0:
        return None
    ppi = artwork.ppi_at(int(design["width_px"]), float(size_cm))
    if ppi >= MIN_PPI:
        return None
    return RESOLUTION.format(size=float(size_cm), ppi=ppi, min_ppi=MIN_PPI)


# --- CLI ----------------------------------------------------------------------------------------

def _print_upload(e: dict) -> None:
    print(f"id: {e['id']}")
    print(f"type: {e['source_type']}" + (" (raster artwork: never placed from the file)" if e["raster"] else ""))
    for w in e["warnings"]:
        print(f"warn  {w}")
    print(f"preview: {e['ref_png']}")
    if e["pdf_page"]:
        print(f"PDF page 1: {e['pdf_page']} (check it matches the preview, then confirm with --preview-matches)")


def _run(args) -> int:
    from .providers import ProviderError

    if args.op == "upload":
        from dotenv import load_dotenv

        load_dotenv(designs.ROOT / ".env")
        path = Path(args.file)
        try:
            if path.stat().st_size > artwork.MAX_UPLOAD_BYTES:
                raise ArtworkError(artwork.TOO_BIG)
            data = path.read_bytes()
        except OSError:
            raise SystemExit(f"error: can't read {path.name}") from None
        e = upload(data, path.name, args.client, args.by)
        _print_upload(e)
        try:
            text = propose_text(e["id"])
        except (ProviderError, ledger.BudgetError) as err:
            print(f"proposed text: couldn't read it ({err}); type it with --text, or use --no-text")
        else:
            print(f"proposed text: {text}" if text else "proposed text: none read")
        print(f'next: python -m pipeline.clients confirm {e["id"]} (--text "<what it says>" | --no-text)'
              + (" --preview-matches" if e["source_type"] == "pdf" else ""))
        return 0
    if args.op == "confirm":
        e = confirm(args.id, None if args.no_text else args.text, args.by, args.preview_matches)
        print(f"confirmed: {e['id']} " + (f"text {e['text']!r}" if e["has_text"] else "(no text)"))
        return 0
    for e in designs.client_designs(confirmed_only=False):  # list
        kind = f"{e['source_type']}{', raster' if e.get('raster') else ''}"
        said = (repr(e["text"]) if e.get("has_text") else "no text") if e["status"] == "confirmed" \
            else f"proposed {e.get('proposed_text')!r}"
        print(f"{e['id']}  {e['status']}  {kind}  {e['client']}  {said}")
    return 0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(prog="python -m pipeline.clients", description="Client logos: upload, confirm, list.")
    sub = ap.add_subparsers(dest="op", required=True)
    up = sub.add_parser("upload", help="add a client's SVG, PDF, PNG or JPG (reads its text: about $0.005)")
    up.add_argument("file")
    up.add_argument("--client", required=True, help="the client's name, as it should be shown")
    up.add_argument("--by", default="user")
    co = sub.add_parser("confirm", help="confirm what the logo says; it never changes afterwards")
    co.add_argument("id")
    said = co.add_mutually_exclusive_group(required=True)
    said.add_argument("--text")
    said.add_argument("--no-text", action="store_true")
    co.add_argument("--preview-matches", action="store_true", help="a PDF: its preview matches page 1")
    co.add_argument("--by", default="user")
    sub.add_parser("list", help="every client logo, pending and confirmed")
    args = ap.parse_args(argv)
    try:
        return _run(args)
    except (ArtworkError, UnknownLogo) as e:  # nothing was spent: a plain CLI error, no traceback
        raise SystemExit(f"error: {e}") from None


if __name__ == "__main__":
    sys.exit(main())
