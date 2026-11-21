"""Client logo registry (pipeline.clients): upload, text proposal, confirmation, and the raster rule.

Fake vision and an in-memory ledger: no paid calls. The registry is the conftest's isolated temporary file, and the
files go under the conftest's temporary clients/ folder (designs.CLIENTS_DIR), never the real one.
"""
import base64
import io
import json
import uuid
from contextlib import closing
from pathlib import Path

import dotenv
import numpy as np
import pymupdf
import pytest
from PIL import Image, ImageDraw

from pipeline import artwork, clients, designs, ledger, logo
from pipeline.artwork import BAD_IMAGE, EMBEDDED_PICTURE, ArtworkError
from pipeline.clients import (
    CONFIRMED, NAME_EMPTY, NAME_LONG, PREVIEW_FIRST, RASTER_WARNING, TEXT_EMPTY, TEXT_LONG, AlreadyConfirmed,
    UnknownLogo,
)
from pipeline.compile import CompileError, compile_spec
from pipeline.providers import vision as vision_mod
from pipeline.providers.vision import VisionResult
from pipeline.specs import build_spec, longest_prompt_words
from studio import db
from studio import worker as worker_mod
from studio.worker import NEEDS_VECTOR, Worker

ROOT = Path(__file__).resolve().parents[1]
SVG_NS = "http://www.w3.org/2000/svg"
VECTOR_SVG = (f'<svg xmlns="{SVG_NS}" viewBox="0 0 200 80">'
              '<rect x="0" y="10" width="200" height="60" fill="#1F2A44"/></svg>').encode("utf-8")
PIECES = [{"text": "COFFEE CO.", "box": [10, 60, 90, 80]}, {"text": "NORTHBANK", "box": [10, 10, 90, 40]}]
PLAIN = {"purpose": "client", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
         "recipe": "packshot-front"}


def encoded(img: Image.Image, fmt: str = "PNG") -> bytes:
    buf = io.BytesIO()
    img.save(buf, fmt)
    return buf.getvalue()


def png_logo(width: int = 300, height: int = 150) -> bytes:
    """A transparent PNG whose ink spans its full width."""
    img = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    ImageDraw.Draw(img).ellipse((0, 10, width - 1, height - 11), fill=(0x1F, 0x2A, 0x44, 255))
    return encoded(img)


def vector_pdf() -> bytes:
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=300)
    page.draw_rect(pymupdf.Rect(50, 60, 300, 160), color=None, fill=(0.8, 0.1, 0.1))
    return doc.tobytes()


def scanned_pdf() -> bytes:
    scan = Image.new("RGB", (640, 480), "white")
    ImageDraw.Draw(scan).ellipse((120, 80, 520, 400), fill="#5A1F2B")
    doc = pymupdf.open()
    page = doc.new_page(width=612, height=792)
    page.insert_image(page.rect, stream=encoded(scan))
    page.insert_text((72, 300), "ACME WORKS LOGO", fontsize=36, render_mode=3)
    return doc.tobytes()


def name() -> str:
    return f"ZZ Test {uuid.uuid4().hex[:8]}"


def registry() -> list[dict]:
    return json.loads(designs.CLIENT_REGISTRY.read_text(encoding="utf-8"))["designs"]


def disk(stored: str) -> Path:
    """A client file the registry names (clients/<slug>/<name>), on disk in the test's own clients/ folder."""
    return ROOT / designs.client_path(stored)


def files_of(entry: dict) -> list[Path]:
    return sorted((designs.CLIENTS_DIR / entry["client_slug"]).glob(f"{entry['id']}*"))


class FakeVision:
    name, model = "gemini", "fake-vision"
    made = 0
    pieces: list = []
    error: Exception | None = None

    def __init__(self):
        FakeVision.made += 1

    def estimate(self):
        return {"cost_usd": 0.005}

    def read_all_text(self, image):
        assert Path(image).is_file()
        if FakeVision.error:
            raise FakeVision.error
        return VisionResult([dict(p) for p in FakeVision.pieces], 0.0042, {"input_tokens": 1, "output_tokens": 1})

    def locate_and_read(self, image, what):
        return VisionResult([], 0.001, {})


@pytest.fixture
def env(monkeypatch, client_folders):
    rows: list[dict] = []

    def record(e):
        rows.append({"ts": ledger.now().isoformat(timespec="seconds"), **ledger.tags(), **e})
        return rows[-1]
    monkeypatch.setattr(ledger, "entries", lambda: rows)
    monkeypatch.setattr(ledger, "record", record)
    FakeVision.made, FakeVision.pieces, FakeVision.error = 0, list(PIECES), None
    monkeypatch.setattr(vision_mod, "GeminiVision", FakeVision)
    return rows


def upload_svg(client: str | None = None, data: bytes = VECTOR_SVG) -> dict:
    return clients.upload(data, "logo.svg", client or name(), "owner")


# --- names and folders (Review Focus 3) ---------------------------------------------------------

@pytest.mark.parametrize("typed, slug", [
    ("Northbank Coffee Co.", "northbank-coffee-co"),
    ("../../brand", "brand"),
    ("a/b\\c", "a-b-c"),
    ("CON", "con-client"),
    ("Café Nord", "cafe-nord"),
    ("lpt9", "lpt9-client"),
    ("COM¹", "com1-client"),  # NFKD folds the superscript: still a device name
    ("A very long client name for the folder", "a-very-long-client-n"),
    ("abcdefghijklmnopqrs tuv", "abcdefghijklmnopqrs"),  # the cut never leaves a trailing hyphen
])
def test_client_name_slug_and_refusals(typed, slug):
    assert clients.client_slug(typed) == slug
    assert (designs.CLIENTS_DIR / slug).resolve().parent == designs.CLIENTS_DIR.resolve()


@pytest.mark.parametrize("typed, message", [
    ("", NAME_EMPTY), ("   ", NAME_EMPTY), ("///", NAME_EMPTY), ("a\nb", NAME_EMPTY), ("a‮b", NAME_EMPTY),
    ("..", NAME_EMPTY), ("日本", NAME_EMPTY), ("x" * 41, NAME_LONG),
])
def test_client_name_refusals(typed, message):
    with pytest.raises(ArtworkError) as err:
        clients.client_slug(typed)
    assert str(err.value) == message
    assert clients.client_slug("x" * 40) == "x" * 20


def test_bad_name_writes_nothing(env):
    before = sorted(p.name for p in designs.CLIENTS_DIR.glob("*")) if designs.CLIENTS_DIR.exists() else []
    with pytest.raises(ArtworkError, match="Type the client's name"):
        clients.upload(VECTOR_SVG, "logo.svg", "../..", "owner")
    after = sorted(p.name for p in designs.CLIENTS_DIR.glob("*")) if designs.CLIENTS_DIR.exists() else []
    assert before == after and registry() == []


# --- upload ------------------------------------------------------------------------------------

def test_upload_svg_writes_files_and_pending_entry(env):
    client = name()
    e = upload_svg(client)
    slug = clients.client_slug(client)
    assert e["id"].startswith(f"client-{slug}-") and len(e["id"]) == len(f"client-{slug}-") + 4
    stem = f"clients/{slug}/{e['id']}"
    assert e["file"] == f"{stem}.svg" and e["png"] == f"{stem}.png" and e["ref_png"] == f"{stem}_ref.png"
    assert e["original"] == f"{stem}-original.svg" and e["pdf_page"] is None
    for rel in (e["file"], e["png"], e["ref_png"], e["original"]):
        assert disk(rel).is_file() and disk(rel).is_relative_to(designs.CLIENTS_DIR)
    assert disk(e["original"]).read_bytes() == VECTOR_SVG
    assert e["source_type"] == "svg" and e["raster"] is False and e["status"] == "pending"
    assert e["client"] == client and e["brand_name"] == client and e["client_slug"] == slug
    assert e["uploaded_by"] == "owner" and e["uploaded_at"] and e["confirmed_by"] is None
    assert e["suggested"] == {} and e["proposed_text"] is None and e["warnings"] == []
    assert e["colours"] == ["#1F2A44"] and e["for_garments"] == "light"
    assert e["width_px"] == 1200 and 0 < e["height_px"] < 1200
    assert registry() == [e]
    assert designs.design_for(e["id"]) is None and designs.design_for(e["file"]) is None  # pending: never offered
    assert designs.client_designs() == [] and designs.client_designs(confirmed_only=False) == [e]


def test_svg_with_a_picture_is_raster(env):
    picture = encoded(Image.new("RGB", (40, 20), "#5A1F2B"))
    data = (f'<svg xmlns="{SVG_NS}" viewBox="0 0 100 50"><rect width="40" height="20" fill="#1F2A44"/>'
            f'<image href="data:image/png;base64,{base64.b64encode(picture).decode()}" x="50" width="40" '
            'height="20"/></svg>').encode("utf-8")
    e = upload_svg(data=data)
    assert e["raster"] is True and e["source_type"] == "svg"
    assert e["file"] == e["png"] and e["file"].endswith(".png")
    assert not disk(e["png"]).with_suffix(".svg").exists()  # nothing a composite could take as a vector
    assert EMBEDDED_PICTURE in e["warnings"] and RASTER_WARNING in e["warnings"]


def test_upload_png_is_raster_with_ppi(env):
    e = clients.upload(png_logo(), "logo.png", name(), "owner")
    assert e["source_type"] == "png" and e["raster"] is True and e["file"] == e["png"]
    assert e["original"].endswith("-original.png") and e["width_px"] == 300
    assert RASTER_WARNING in e["warnings"]
    note = clients.resolution_note(e, 9)
    assert "about 85 pixels per inch" in note and note.startswith("At 9 cm")
    assert clients.resolution_note(e, 5) is None
    vector = upload_svg()
    assert clients.resolution_note(vector, 30) is None  # vector artwork has no pixel limit

    jpg = Image.new("RGB", (200, 100), "white")
    ImageDraw.Draw(jpg).rectangle((20, 20, 180, 80), fill="#1F2A44")
    j = clients.upload(encoded(jpg, "JPEG"), "logo.JPG", name(), "owner")
    assert j["source_type"] == "png" and j["raster"] is True and j["original"].endswith("-original.jpg")


def test_upload_pdf_vector_and_scanned(env):
    v = clients.upload(vector_pdf(), "logo.pdf", name(), "owner")
    assert v["source_type"] == "pdf" and v["raster"] is False and v["file"].endswith(".svg")
    assert v["pdf_page"] == f"clients/{v['client_slug']}/{v['id']}_pdfpage.png" and disk(v["pdf_page"]).is_file()
    assert v["original"].endswith("-original.pdf") and RASTER_WARNING not in v["warnings"]

    s = clients.upload(scanned_pdf(), "scan.pdf", name(), "owner")
    assert s["source_type"] == "pdf" and s["raster"] is True
    assert s["file"].endswith(".png") and s["file"] == s["png"] and disk(s["pdf_page"]).is_file()
    assert not disk(s["png"]).with_suffix(".svg").exists()
    assert RASTER_WARNING in s["warnings"]


@pytest.mark.parametrize("where", ["clean_raster", "ref_image", "ink_profile", "registry"])
def test_failed_upload_leaves_no_files(env, monkeypatch, where):
    client = name()
    slug = clients.client_slug(client)

    def boom(*a, **k):
        raise ArtworkError(BAD_IMAGE) if where == "clean_raster" else RuntimeError("disk full")
    if where == "registry":
        monkeypatch.setattr(clients, "_write_registry", boom)
    else:
        monkeypatch.setattr(artwork, where, boom)
    with pytest.raises((ArtworkError, RuntimeError)):
        clients.upload(png_logo(), "logo.png", client, "owner")
    folder = designs.CLIENTS_DIR / slug
    assert not folder.exists() or list(folder.iterdir()) == []
    assert registry() == []


def test_refused_files_write_nothing(env):
    client = name()
    with pytest.raises(ArtworkError):  # PNG bytes named .svg
        clients.upload(png_logo(), "logo.svg", client, "owner")
    with pytest.raises(ArtworkError):  # refused after its original was written: that is removed too
        clients.upload(f'<svg xmlns="{SVG_NS}"><g></svg>'.encode("utf-8"), "logo.svg", client, "owner")
    assert not (designs.CLIENTS_DIR / clients.client_slug(client)).exists() and registry() == []


# --- text --------------------------------------------------------------------------------------

def test_propose_text_logs_vision_cost(env):
    e = upload_svg()
    assert clients.propose_text(e["id"]) == "NORTHBANK COFFEE CO."
    assert registry()[0]["proposed_text"] == "NORTHBANK COFFEE CO." and registry()[0]["status"] == "pending"
    (row,) = [r for r in env if r.get("event") == "vision"]
    assert row["purpose"] == "client_logo_text" and row["tier"] == "qa" and row["image"] == e["ref_png"]
    assert row["provider"] == "gemini" and row["model"] == "fake-vision" and row["cost_usd"] == 0.0042

    FakeVision.pieces = []  # nothing read: an empty proposal, not None
    assert clients.propose_text(e["id"]) == ""

    from pipeline.providers import ProviderError
    FakeVision.error = ProviderError("gemini vision: 503 UNAVAILABLE: busy")
    made = FakeVision.made
    with pytest.raises(ProviderError):
        clients.propose_text(e["id"])
    assert FakeVision.made == made + 1  # one call, no retry
    assert registry()[0]["proposed_text"] == ""

    FakeVision.error = None
    env.append({"ts": ledger.now().isoformat(), "provider": "gemini", "cost_usd": ledger.GEMINI_MONTHLY_CAP_USD})
    with pytest.raises(ledger.BudgetError):
        clients.propose_text(e["id"])
    with pytest.raises(UnknownLogo):
        clients.propose_text("client-nope-0000")


def test_confirm_text_no_text_and_limits(env):
    a = upload_svg()
    with pytest.raises(UnknownLogo):
        clients.confirm("client-nope-0000", "X", "owner")
    for text, message in (("", TEXT_EMPTY), ("   ", TEXT_EMPTY), ("A" * 61, TEXT_LONG),
                          ("one two three four five six seven eight nine",
                           "This text would make some prompts too long; keep it to 8 words or fewer.")):
        with pytest.raises(ArtworkError) as err:
            clients.confirm(a["id"], text, "owner")
        assert str(err.value) == message
    assert registry()[0]["status"] == "pending"

    done = clients.confirm(a["id"], "  Northbank   Coffee Co. ", "owner")
    assert done["status"] == "confirmed" and done["text"] == "Northbank Coffee Co." and done["has_text"] is True
    assert done["confirmed_by"] == "owner" and done["confirmed_at"]
    assert designs.design_for(a["id"])["text"] == "Northbank Coffee Co."

    b = upload_svg()
    none = clients.confirm(b["id"], None, "teammate")
    assert none["text"] == "" and none["has_text"] is False and none["confirmed_by"] == "teammate"

    pdf = clients.upload(vector_pdf(), "logo.pdf", name(), "owner")
    with pytest.raises(ArtworkError) as err:
        clients.confirm(pdf["id"], "ACME", "owner")
    assert str(err.value) == PREVIEW_FIRST
    assert clients.confirm(pdf["id"], "ACME", "owner", preview_matches=True)["status"] == "confirmed"


def test_text_with_nothing_to_check_is_refused(env):
    """A text with no letters or digits the check can read would pass any render: say "no text" instead."""
    e = upload_svg()
    with pytest.raises(ArtworkError) as err:
        clients.confirm(e["id"], "★ ★", "owner")
    assert str(err.value) == clients.TEXT_UNCHECKABLE


def test_text_words_follow_the_room_left(env, monkeypatch):
    e = upload_svg()
    monkeypatch.setattr(clients, "text_room", lambda: 3)
    with pytest.raises(ArtworkError) as err:
        clients.confirm(e["id"], "one two three four", "owner")
    assert str(err.value) == "This text would make some prompts too long; keep it to 3 words or fewer."
    assert clients.confirm(e["id"], "one two three", "owner")["has_text"] is True


def test_confirmed_design_is_frozen(env):
    """Review Focus 4: a confirmed logo never changes; a correction is a new upload with a new id."""
    first = upload_svg()
    clients.confirm(first["id"], "NORTHBANK", "owner")
    file_bytes = disk(first["file"]).read_bytes()
    with pytest.raises(AlreadyConfirmed) as err:
        clients.confirm(first["id"], "NORTHBANK COFFEE", "owner")
    assert str(err.value) == CONFIRMED and isinstance(err.value, ArtworkError)
    with pytest.raises(AlreadyConfirmed):
        clients.confirm(first["id"], None, "teammate")
    made = FakeVision.made
    with pytest.raises(AlreadyConfirmed):  # no paid read of a confirmed logo, and no change
        clients.propose_text(first["id"])
    assert FakeVision.made == made and not [r for r in env if r.get("event") == "vision"]

    again = upload_svg(first["client"])
    assert again["id"] != first["id"] and again["client_slug"] == first["client_slug"]
    clients.confirm(again["id"], "NORTHBANK COFFEE", "owner")
    kept = next(d for d in registry() if d["id"] == first["id"])
    assert kept["text"] == "NORTHBANK" and kept["confirmed_by"] == "owner"
    assert disk(first["file"]).read_bytes() == file_bytes
    assert designs.design_for(first["id"])["text"] == "NORTHBANK"
    assert designs.design_for(first["file"])["text"] == "NORTHBANK"
    assert designs.design_for(again["id"])["text"] == "NORTHBANK COFFEE"


def test_registry_writes_are_safe_across_threads(env):
    """Uploads, reads and confirms at once in one process: every upload kept with its own id, no read meets a
    half-written or replaced file, and two confirms of one logo give exactly one winner."""
    import threading
    made, errors, done = [], [], threading.Event()

    def one():
        try:
            made.append(clients.upload(png_logo(60, 30), "logo.png", "ZZ Test threads", "owner")["id"])
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)

    def read():
        try:
            while not done.is_set():
                designs.design_for("oakmere-athletic")
                designs.client_designs(confirmed_only=False)
        except Exception as e:  # pragma: no cover - reported below
            errors.append(e)
    readers = [threading.Thread(target=read) for _ in range(2)]
    threads = [threading.Thread(target=one) for _ in range(6)]
    for t in readers + threads:
        t.start()
    for t in threads:
        t.join()
    assert not errors and len(set(made)) == 6
    assert sorted(d["id"] for d in registry()) == sorted(made)

    results = []

    def settle(text):
        try:
            results.append(clients.confirm(made[0], text, "owner")["text"])
        except AlreadyConfirmed:
            results.append("refused")
    racers = [threading.Thread(target=settle, args=(t,)) for t in ("FIRST", "SECOND")]
    for t in racers:
        t.start()
    for t in racers:
        t.join()
    done.set()
    for t in readers:
        t.join()
    assert not errors and len(results) == 2 and results.count("refused") == 1
    assert designs.design_for(made[0])["text"] == next(r for r in results if r != "refused")


# --- both registries ---------------------------------------------------------------------------

def test_design_for_reads_both_registries(env):
    brand = designs.design_for("oakmere-athletic")
    assert brand["file"] == "brand/designs/oakmere-athletic.svg"
    assert designs.design_for("brand/designs/oakmere-athletic.svg") == brand
    e = upload_svg()
    clients.confirm(e["id"], "NORTHBANK", "owner")
    got = designs.design_for(e["id"])
    assert got["id"] == e["id"] and got["status"] == "confirmed" and designs.design_for(e["file"]) == got
    stem = f"clients/{e['client_slug']}/{e['id']}"
    assert designs.rgba_png(e["file"]) == designs.client_path(f"{stem}.png")
    assert designs.ref_png(e["file"]) == designs.client_path(f"{stem}_ref.png")
    assert ROOT / designs.rgba_png(e["file"]) == designs.CLIENTS_DIR / e["client_slug"] / f"{e['id']}.png"
    assert designs.rgba_png("brand/designs/oakmere-athletic.svg") == "brand/designs/png/oakmere-athletic.png"
    assert designs.ref_png("brand/designs/oakmere-athletic.svg") == "brand/designs/png/oakmere-athletic_ref.png"
    ids = [d["id"] for d in designs.all_designs()]
    assert ids[:len(designs.brand_designs())] == [d["id"] for d in designs.brand_designs()] and ids[-1] == e["id"]
    assert designs.is_raster(e["file"]) is False and designs.is_raster("brand/designs/oakmere-athletic.svg") is False
    assert designs.is_raster("clients/zz-gone/client-zz-gone-0000.svg") is True  # unknown client artwork: closed


# --- the raster rule (Review Focus 2) ----------------------------------------------------------

def plain_source(env, monkeypatch, tmp_path) -> str:
    """A logged render of a plain front packshot (its spec in a temporary specs folder qa.spec_path reads): what a
    composite may be placed on."""
    from pipeline import qa
    specs = tmp_path / "plain-specs"
    specs.mkdir(exist_ok=True)
    spec = build_spec({**PLAIN, "decoration": "none"})
    (specs / f"{spec['shot']['shot_id']}.json").write_text(json.dumps(spec), encoding="utf-8")
    real = qa.spec_path
    monkeypatch.setattr(qa, "spec_path", lambda sid: specs / f"{sid}.json" if (specs / f"{sid}.json").exists()
                        else real(sid))
    render = f"out/finals/zz-test-{uuid.uuid4().hex[:6]}_anchor.jpg"
    env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                "phase": "final", "provider": "gemini", "file": render, "cost_usd": 0.134})
    return render


def raster_shot(env, pdf: bool = True) -> tuple[dict, dict]:
    """A confirmed raster client logo (a scanned PDF, or a PNG) and a generate_and_verify front packshot using it."""
    if pdf:
        e = clients.upload(scanned_pdf(), "scan.pdf", name(), "owner")
        clients.confirm(e["id"], "ACME WORKS LOGO", "owner", preview_matches=True)
    else:
        e = clients.upload(png_logo(), "logo.png", name(), "owner")
        clients.confirm(e["id"], None, "owner")
    spec = build_spec({**PLAIN, "decoration": "design", "design": e["id"], "technique": "screen print",
                       "placement": "left chest", "size_cm": 9})
    assert spec["shot"]["decoration"][0]["artwork"] == e["file"]
    return e, spec


@pytest.mark.parametrize("pdf", [True, False], ids=["scanned-pdf", "png"])
def test_raster_client_logo_never_composited(env, monkeypatch, tmp_path, pdf):
    e, spec = raster_shot(env, pdf)
    assert designs.is_raster(e["file"]) and designs.is_raster(e["id"])

    # logo.composite refuses before any vision call
    with pytest.raises(logo.LogoError) as err:
        logo.composite(ROOT / "out" / "finals" / "zz-test-none.jpg", e["file"], "left chest", 9, "print")
    assert str(err.value) == ("This logo is raster artwork; it is never placed from the file. "
                              "Ask the client for a vector file (SVG or PDF).")
    assert FakeVision.made == 0 and not [r for r in env if r.get("event") == "vision"]

    # it can never be planned as "placed later"
    placeholder = json.loads(json.dumps(spec))
    placeholder["shot"]["decoration"][0]["render_mode"] = "placeholder_then_composite"
    with pytest.raises(CompileError) as err:
        compile_spec(placeholder)
    assert str(err.value) == ("A raster client logo can't be placed later; it must be rendered and verified "
                              "(generate_and_verify).")
    assert compile_spec(spec).client is True  # rendered and verified is fine

    # the studio chain hands a failed raster logo to a person: no anchor lookup, no step queued
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "studio.db")
    monkeypatch.setattr(worker_mod, "anchor_source", lambda spec: pytest.fail("anchor looked up"))
    render = f"out/finals/zz-test-{uuid.uuid4().hex[:6]}_final.jpg"
    env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                "phase": "final", "provider": "gemini", "file": render, "cost_usd": 0.134})
    with closing(db.connect()) as conn:
        jid = db.create_job(conn, "owner", "final", {}, spec, {"base_usd": 0.134})
        db.add_step(conn, jid, "check", render)
        (step,) = db.steps_for(conn, jid)
        r = {"complete": True, "next": "composite", "next_code": "logo_text", "codes": ["logo_text"]}
        assert Worker(db.connect)._decide(conn, step, db.get_job(conn, jid), r) == ("needs_person", NEEDS_VECTOR, None)
        assert [s["id"] for s in db.steps_for(conn, jid)] == [step["id"]]

    # a composite of raster artwork in the ledger never clears the gate
    comp = f"out/finals/zz-test-{uuid.uuid4().hex[:6]}_final_logo-s1.jpg"
    env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                "provider": "local", "phase": "finish", "op": "composite", "file": comp, "source": render,
                "root": comp, "cost_usd": 0.0, "composite": {"artwork": e["file"], "placement": "left chest"}})
    assert logo.made_from_composite(ledger.find(comp)) is True
    assert logo.gate(ROOT / comp, spec) == logo.RASTER_NEVER_PLACED


def test_vector_client_composite_still_clears(env, monkeypatch, tmp_path):
    anchor = plain_source(env, monkeypatch, tmp_path)
    e = upload_svg()
    clients.confirm(e["id"], None, "owner")
    spec = build_spec({**PLAIN, "decoration": "design", "design": e["id"], "technique": "screen print",
                       "placement": "left chest", "size_cm": 9})
    render, comp = "out/finals/zz-test-v_final.jpg", "out/finals/zz-test-v_final_logo-s1.jpg"
    env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                "phase": "final", "provider": "gemini", "file": render, "cost_usd": 0.134})
    env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                "provider": "local", "phase": "finish", "op": "composite", "file": comp, "source": anchor,
                "root": comp, "cost_usd": 0.0, "composite": {"artwork": e["file"]}})
    assert logo.gate(ROOT / comp, spec) is None

    # another upload of the same client, or another client's logo, never clears this shot (final review I1)
    same_client, other_client = upload_svg(e["client"]), upload_svg()
    for other in (same_client, other_client):
        clients.confirm(other["id"], None, "owner")
        placed = f"out/finals/zz-test-{uuid.uuid4().hex[:6]}_final_logo-s2.jpg"
        env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                    "provider": "local", "phase": "finish", "op": "composite", "file": placed, "source": anchor,
                    "root": placed, "cost_usd": 0.0, "composite": {"artwork": other["file"]}})
        assert logo.gate(ROOT / placed, spec) == logo.DIFFERENT_DESIGN
    # nor does the right logo placed over the shot's own AI render
    over = f"out/finals/zz-test-{uuid.uuid4().hex[:6]}_final_logo-s3.jpg"
    env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                "provider": "local", "phase": "finish", "op": "composite", "file": over, "source": render,
                "root": over, "cost_usd": 0.0, "composite": {"artwork": e["file"]}})
    assert logo.gate(ROOT / over, spec) == logo.SOURCE_UNKNOWN  # no spec on disk for it: not shown to be plain
    (tmp_path / "plain-specs" / f"{spec['shot']['shot_id']}.json").write_text(json.dumps(spec), encoding="utf-8")
    assert logo.gate(ROOT / over, spec) == logo.NOT_PLAIN


def test_text_check_folds_accents():
    assert logo.normalise_text("Café") == logo.normalise_text("CAFE") == "CAFE"
    assert logo.normalise_text("Ñandú Crème") == "NANDUCREME"
    assert logo.normalise_text("OAKMERE ATHLETIC") == "OAKMEREATHLETIC"


def test_client_text_counts_in_the_longest_prompt(env):
    brand_max = max(len((d.get("text") or "").split()) for d in designs.brand_designs())
    assert brand_max == 3
    before, room = longest_prompt_words("all"), clients.text_room()
    e = upload_svg()
    clients.confirm(e["id"], "ONE TWO THREE FOUR FIVE", "owner")
    assert longest_prompt_words("all") == before + 2
    assert clients.text_room() == room  # the room is for the longest text, whichever design has it


# --- CLI ---------------------------------------------------------------------------------------

def test_clients_cli_upload_and_confirm(env, monkeypatch, tmp_path, capsys):
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    path = tmp_path / "logo.svg"
    path.write_bytes(VECTOR_SVG)
    client = name()
    assert clients.main(["upload", str(path), "--client", client]) == 0
    out = capsys.readouterr().out
    (e,) = registry()
    assert e["id"] in out and "svg" in out and "NORTHBANK COFFEE CO." in out and e["uploaded_by"] == "user"
    assert clients.main(["confirm", e["id"], "--no-text"]) == 0
    assert registry()[0]["status"] == "confirmed" and registry()[0]["has_text"] is False
    assert clients.main(["list"]) == 0
    assert e["id"] in capsys.readouterr().out

    with pytest.raises(SystemExit) as err:  # plain errors, no traceback
        clients.main(["confirm", e["id"], "--text", "X"])
    assert str(err.value) == f"error: {CONFIRMED}"
    with pytest.raises(SystemExit):
        clients.main(["confirm", e["id"]])  # --text or --no-text is required
    bad = tmp_path / "logo.png"
    bad.write_bytes(VECTOR_SVG)
    with pytest.raises(SystemExit) as err:
        clients.main(["upload", str(bad), "--client", client])
    assert "don't match its name" in str(err.value)


def test_cli_read_failure_still_uploads(env, monkeypatch, tmp_path, capsys):
    from pipeline.providers import ProviderError
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    FakeVision.error = ProviderError("gemini vision: 503 UNAVAILABLE: busy")
    path = tmp_path / "logo.svg"
    path.write_bytes(VECTOR_SVG)
    assert clients.main(["upload", str(path), "--client", name()]) == 0
    assert len(registry()) == 1 and "couldn't read" in capsys.readouterr().out.lower()


# --- fix round 1 -------------------------------------------------------------------------------

def test_pending_client_logo_is_never_composited(env, monkeypatch, tmp_path):
    """A pending logo has no confirmed record: composite refuses it before any work, and a ledgered composite of it
    never clears the gate (nor does one made for a shot whose design is pending)."""
    e = upload_svg()
    for art in (e["id"], e["file"]):
        with pytest.raises(logo.LogoError) as err:
            logo.composite(ROOT / "out" / "finals" / "zz-test-none.jpg", art, "left chest", 9, "print")
        assert str(err.value) == logo.NOT_CONFIRMED == "This client logo isn't confirmed yet; confirm its text first."
    assert FakeVision.made == 0 and not [r for r in env if r.get("event") == "vision"]

    confirmed = upload_svg()
    clients.confirm(confirmed["id"], None, "owner")
    spec = build_spec({**PLAIN, "decoration": "design", "design": confirmed["id"], "technique": "screen print",
                       "placement": "left chest", "size_cm": 9})
    render = f"out/finals/zz-test-{uuid.uuid4().hex[:6]}_final.jpg"
    env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                "phase": "final", "provider": "gemini", "file": render, "cost_usd": 0.134})

    def composite_row(artwork: str) -> str:
        comp = f"out/finals/zz-test-{uuid.uuid4().hex[:6]}_final_logo-s1.jpg"
        env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                    "provider": "local", "phase": "finish", "op": "composite", "file": comp, "source": anchor,
                    "root": comp, "cost_usd": 0.0, "composite": {"artwork": artwork}})
        return comp
    anchor = plain_source(env, monkeypatch, tmp_path)
    assert logo.gate(ROOT / composite_row(confirmed["file"]), spec) is None
    assert logo.gate(ROOT / composite_row(e["file"]), spec) == logo.NOT_CONFIRMED  # pending artwork placed
    pending_spec = json.loads(json.dumps(spec))
    pending_spec["shot"]["decoration"][0]["artwork"] = e["file"]
    assert logo.gate(ROOT / composite_row(confirmed["file"]), pending_spec) == logo.NOT_CONFIRMED


def test_trademark_marks_never_count_in_text_checks(monkeypatch):
    from pipeline import qa
    for read, expected in (("ACME™", "ACME"), ("ACME", "ACME™"), ("ACME®", "ACME"), ("© ACME ℠", "ACME")):
        assert logo.normalise_text(read) == logo.normalise_text(expected) == "ACME"
    assert logo.normalise_text("Café") == "CAFE" and logo.normalise_text("ＡＣＭＥ １") == "ACME1"

    rows: list = []
    monkeypatch.setattr(ledger, "entries", lambda: rows)
    monkeypatch.setattr(ledger, "record", lambda e: rows.append(e))
    monkeypatch.setattr(ledger, "check", lambda provider, est: None)
    monkeypatch.setattr(vision_mod.GeminiVision, "__init__", lambda self: None)
    monkeypatch.setattr(vision_mod.GeminiVision, "read_all_text", lambda self, image: VisionResult(
        [{"text": "ACME™", "box": [0, 0, 10, 10]}, {"text": "®", "box": [0, 0, 5, 5]}], 0.004, {}))
    result = qa.stray_text_check("out/finals/x.jpg", ["ACME"])
    assert result["result"] == "pass" and result["stray"] == []


def test_needs_vector_names_pictures_inside_files():
    assert NEEDS_VECTOR == ("This client logo is raster artwork (a PNG or JPG, or a file with a picture inside), "
                            "so it cannot be placed from the file. Ask the client for a vector file (SVG or PDF).")


def test_no_room_for_text_says_so(env, monkeypatch):
    e = upload_svg()
    monkeypatch.setattr(clients, "text_room", lambda: 0)
    with pytest.raises(ArtworkError) as err:
        clients.confirm(e["id"], "ACME", "owner")
    assert str(err.value) == clients.TEXT_NO_ROOM == (
        "The active prompt rules leave no room for logo text right now. Tick “This logo has no text”, or ask a "
        "teammate to switch off a long rule.")
    assert registry()[0]["status"] == "pending"
    assert clients.confirm(e["id"], None, "owner")["has_text"] is False  # no text still confirms


# --- final fix wave: the suite's own clients/ folder (M4) --------------------------------------

def test_suite_writes_client_files_only_in_its_own_folder(env, monkeypatch):
    """The conftest moves designs.CLIENTS_DIR to a temporary folder: an upload lands there, the registry still names
    it clients/<slug>/<name>, and the real clients/ folder is never the one in use."""
    real = designs.ROOT / designs.CLIENTS_FOLDER
    assert designs.CLIENTS_DIR.resolve() != real.resolve()
    e = upload_svg()
    assert e["file"].startswith(f"clients/{e['client_slug']}/") and not (real / e["client_slug"]).exists()
    assert files_of(e) and all(p.is_relative_to(designs.CLIENTS_DIR) for p in files_of(e))
    assert designs.is_client(designs.client_path(e["file"])) and designs.is_client("clients/zz/x.png")

    # in the studio itself CLIENTS_DIR is the repo's clients/ folder: a registry path is opened as it is written
    monkeypatch.setattr(designs, "CLIENTS_DIR", real)
    assert designs.client_path("clients/acme/client-acme-0000.png") == "clients/acme/client-acme-0000.png"
    assert designs.client_path("brand/designs/png/oakmere-athletic.png") == "brand/designs/png/oakmere-athletic.png"


# --- final fix wave: live text is never placed from the file (M3) ------------------------------

LIVE_TEXT_SVG = (f'<svg xmlns="{SVG_NS}" viewBox="0 0 200 80"><rect x="0" y="10" width="200" height="60" '
                 'fill="#1F2A44"/><text x="10" y="50" font-size="30" fill="#EDE6D6">NORTHBANK</text></svg>'
                 ).encode("utf-8")


def test_live_text_logo_is_never_composited(env, monkeypatch, tmp_path):
    """Owner's ruling on final review M3: resvg would draw live text in a substitute font, which is not the client's
    logo. Such a file is vector, but never placed from the file; a person asks for outlined text."""
    e = upload_svg(data=LIVE_TEXT_SVG)
    assert artwork.LIVE_TEXT in e["warnings"] and e["raster"] is False and e["compositable"] is False
    assert upload_svg()["compositable"] is True  # outlined (no live text): placed as before
    clients.confirm(e["id"], "NORTHBANK", "owner")
    assert logo.LIVE_TEXT_NEVER_PLACED == ("This logo uses live text, so it can't be placed from the file without "
                                           "changing its font. Ask the client for a file with outlined text.")
    for art in (e["id"], e["file"]):
        assert logo.placement_refusal(art) == logo.LIVE_TEXT_NEVER_PLACED
        with pytest.raises(logo.LogoError) as err:
            logo.composite(ROOT / "out" / "finals" / "zz-test-none.jpg", art, "left chest", 9, "print")
        assert str(err.value) == logo.LIVE_TEXT_NEVER_PLACED
    assert FakeVision.made == 0

    # an entry from before the flag counts by its warning
    old = {k: v for k, v in designs.client_entry(e["id"]).items() if k != "compositable"}
    designs.CLIENT_REGISTRY.write_text(json.dumps({"designs": [old]}), encoding="utf-8")
    assert logo.placement_refusal(e["id"]) == logo.LIVE_TEXT_NEVER_PLACED

    # a composite of it in the ledger never clears the gate
    spec = build_spec({**PLAIN, "decoration": "design", "design": e["id"], "technique": "screen print",
                       "placement": "left chest", "size_cm": 9})
    anchor = plain_source(env, monkeypatch, tmp_path)
    comp = f"out/finals/zz-test-{uuid.uuid4().hex[:6]}_final_logo-s1.jpg"
    env.append({"ts": ledger.now().isoformat(), "status": "ok", "shot_id": spec["shot"]["shot_id"],
                "provider": "local", "phase": "finish", "op": "composite", "file": comp, "source": anchor,
                "root": comp, "cost_usd": 0.0, "composite": {"artwork": e["file"]}})
    assert logo.gate(ROOT / comp, spec) == logo.LIVE_TEXT_NEVER_PLACED

    # the studio chain sends a failed live-text logo to a person with that reason: no anchor lookup, no step
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "studio.db")
    monkeypatch.setattr(worker_mod, "anchor_source", lambda spec: pytest.fail("anchor looked up"))
    render = f"out/finals/zz-test-{uuid.uuid4().hex[:6]}_final.jpg"
    with closing(db.connect()) as conn:
        jid = db.create_job(conn, "owner", "final", {}, spec, {"base_usd": 0.134})
        db.add_step(conn, jid, "check", render)
        (step,) = db.steps_for(conn, jid)
        r = {"complete": True, "next": "composite", "next_code": "logo_text", "codes": ["logo_text"]}
        decided = Worker(db.connect)._decide(conn, step, db.get_job(conn, jid), r)
        assert decided == ("needs_person", logo.LIVE_TEXT_NEVER_PLACED, None)
        assert [s["id"] for s in db.steps_for(conn, jid)] == [step["id"]]


# --- final fix wave: a removed background is never an ink (M5) ---------------------------------

CREAM, NAVY = (0xED, 0xE6, 0xD6), (0x1F, 0x2A, 0x44)


def ring_on_navy(centre=NAVY) -> bytes:
    """An opaque PNG: a cream ring on navy, its enclosed centre navy too (background removal only clears what touches
    the edges, so the centre stays opaque)."""
    img = Image.new("RGB", (300, 300), NAVY)
    draw = ImageDraw.Draw(img)
    draw.ellipse((40, 40, 260, 260), fill=CREAM)
    draw.ellipse((90, 90, 210, 210), fill=centre)
    return encoded(img)


def test_removed_background_colour_is_never_an_ink(env):
    rgba, notes = artwork.clean_raster(ring_on_navy())
    assert artwork.BG_REMOVED in notes
    assert np.asarray(rgba)[rgba.height // 2, rgba.width // 2, 3] == 255  # the enclosed centre is still opaque
    assert artwork.ink_profile(rgba) == (["#EDE6D6"], "dark")  # only cream: the navy centre is the background

    near = (NAVY[0] + 6, NAVY[1] - 5, NAVY[2] + 4)  # within CORNER_TOLERANCE per channel: still the background
    assert artwork.ink_colours(artwork.clean_raster(ring_on_navy(near))[0]) == ["#EDE6D6"]
    other = (0x8B, 0x1E, 0x2D)  # a real second ink in the centre is kept
    assert sorted(artwork.ink_colours(artwork.clean_raster(ring_on_navy(other))[0])) == ["#8B1E2D", "#EDE6D6"]

    e = clients.upload(ring_on_navy(), "logo.png", name(), "owner")  # the registry keeps cream only
    assert e["colours"] == ["#EDE6D6"] and e["for_garments"] == "dark"

    transparent = Image.new("RGBA", (300, 300), (0, 0, 0, 0))  # no background removed: every ink counts
    draw = ImageDraw.Draw(transparent)
    draw.ellipse((40, 40, 260, 260), fill=CREAM + (255,))
    draw.ellipse((90, 90, 210, 210), fill=NAVY + (255,))
    assert sorted(artwork.ink_colours(artwork.clean_raster(encoded(transparent))[0])) == ["#1F2A44", "#EDE6D6"]
