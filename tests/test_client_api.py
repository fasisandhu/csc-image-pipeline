"""Studio client logo API: upload, confirm and list; PNG previews only; client logos as design options.

Fake vision, fake brain, an in-memory ledger and a temporary database: no paid calls. The client registry is the
conftest's temporary file; uploads write under the conftest's temporary clients/ folder, never the real one.
"""
import json
import shutil
import subprocess
import uuid
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import pytest
from fastapi.testclient import TestClient
from PIL import Image

from pipeline import designs, ledger
from pipeline.artwork import MAX_UPLOAD_BYTES, MISMATCH, TOO_BIG
from pipeline.compile import compile_spec, write
from pipeline.clients import CONFIRMED, NAME_EMPTY, NOT_FOUND, PREVIEW_FIRST, TEXT_LONG
from pipeline.providers import ProviderError
from pipeline.providers import vision as vision_mod
from pipeline.providers.vision import VisionResult
from pipeline.specs import build_spec
from studio import app as app_mod
from studio import db
from studio import worker as worker_mod
from studio.client_logos import PRODUCTION_NOTE, TEXT_NOTE, upload_tip
from studio.worker import Worker

from test_clients import PIECES, VECTOR_SVG, png_logo, vector_pdf

ROOT = Path(__file__).resolve().parents[1]
LOGOS = "/api/clients/logos"
NOT_SERVED = {"error": "image not found"}
CLIENT_ONLY = "client logos are for client mockups only"
SAMPLE = {"purpose": "website", "catalogue": "pullover-oversized", "colour": "washed-black", "gsm": 450,
          "recipe": "packshot-front", "decoration": "design", "design": "oakmere-athletic",
          "technique": "3D puff embroidery", "placement": "centre chest", "size_cm": 22}


def client_answers(design_id: str, **more) -> dict:
    return {"purpose": "client", "catalogue": "pullover-oversized", "colour": "cream", "gsm": 380,
            "recipe": "packshot-front", "decoration": "design", "design": design_id,
            "technique": "screen print", "placement": "left chest", "size_cm": 9, **more}


class FakeVision:
    name, model = "gemini", "fake-vision"
    reads = 0
    error: Exception | None = None

    def estimate(self):
        return {"cost_usd": 0.005}

    def read_all_text(self, image):
        FakeVision.reads += 1
        assert Path(image).is_file()
        if FakeVision.error:
            raise FakeVision.error
        return VisionResult([dict(p) for p in PIECES], 0.0042, {"input_tokens": 1, "output_tokens": 1})


class FakeBrain:
    def __init__(self):
        self.calls, self.answer = [], {}

    def ask_json(self, task, prompt, schema, images=(), user="owner"):
        self.calls.append({"task": task, "prompt": prompt, "schema": schema})
        return SimpleNamespace(data=self.answer, provider="fake", fallback=False)


@pytest.fixture
def env(monkeypatch, tmp_path, client_folders):
    for k in ("GEMINI_API_KEY", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"):
        monkeypatch.setenv(k, "test")
    rows: list[dict] = []

    def record(e):
        rows.append({"ts": ledger.now().isoformat(timespec="seconds"), **ledger.tags(), **e})
        return rows[-1]
    monkeypatch.setattr(ledger, "entries", lambda: rows)
    monkeypatch.setattr(ledger, "record", record)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "studio.db")
    monkeypatch.setattr(worker_mod, "SPEC_DIR", tmp_path / "specs")
    FakeVision.reads, FakeVision.error = 0, None
    monkeypatch.setattr(vision_mod, "GeminiVision", FakeVision)
    brain = FakeBrain()
    monkeypatch.setattr(app_mod, "get_brain", lambda user, fast=False: brain)
    return SimpleNamespace(rows=rows, brain=brain, record=record)


@pytest.fixture
def client():
    return TestClient(app_mod.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))


def name() -> str:
    return f"ZZ Test {uuid.uuid4().hex[:8]}"


def post_logo(client, data: bytes = VECTOR_SVG, filename: str = "logo.svg", who: str | None = None, **kw):
    return client.post(LOGOS, files={"file": (filename, data, "application/octet-stream")},
                       data={"client": name() if who is None else who}, **kw)


def uploaded(client, data: bytes = VECTOR_SVG, filename: str = "logo.svg", who: str | None = None) -> dict:
    r = post_logo(client, data, filename, who)
    assert r.status_code == 201, r.text
    return r.json()["logo"]


def confirm(client, design_id: str, text: str | None = "NORTHBANK COFFEE CO.", preview_matches: bool = False):
    return client.post(f"{LOGOS}/{design_id}/confirm",
                       json={"text": text or "", "no_text": text is None, "preview_matches": preview_matches})


def confirmed(client, data: bytes = VECTOR_SVG, filename: str = "logo.svg", text: str | None = "NORTHBANK",
              who: str | None = None) -> dict:
    logo = uploaded(client, data, filename, who)
    r = confirm(client, logo["id"], text, preview_matches=filename.endswith(".pdf"))
    assert r.status_code == 200, r.text
    return r.json()["logo"]


def entry(design_id: str) -> dict:
    return next(d for d in designs.client_designs(confirmed_only=False) if d["id"] == design_id)


def design_options(client, answers: dict) -> list[dict]:
    r = client.post("/api/questions", json={"answers": answers})
    assert r.status_code == 200, r.text
    return next(s for s in r.json()["sections"] if s["id"] == "design")["options"]


def client_files() -> set[Path]:
    return {p for p in designs.CLIENTS_DIR.rglob("*")} if designs.CLIENTS_DIR.exists() else set()


# --- upload, confirm, list --------------------------------------------------------------------

def test_upload_confirm_and_list(env, client):
    who = name()
    r = post_logo(client, who=who)
    assert r.status_code == 201, r.text
    body = r.json()
    logo = body["logo"]
    assert logo["status"] == "pending" and logo["client"] == who and logo["source_type"] == "svg"
    assert logo["raster"] is False and logo["proposed_text"] == "NORTHBANK COFFEE CO."
    assert body["text_note"] is None and FakeVision.reads == 1
    assert logo["production"] == PRODUCTION_NOTE and logo["uploaded_by"] == "owner"
    assert logo["needs_preview_check"] is False and logo["sharp_up_to_cm"] is None and logo["pdf_page"] is None
    assert [e for e in env.rows if e.get("purpose") == "client_logo_text"]  # the read is ledgered

    listed = client.get(LOGOS).json()
    assert [x["id"] for x in listed["logos"]] == [logo["id"]]
    assert listed["limits"] == {"max_mb": 10, "min_ppi": 150}
    assert listed["tip"] == upload_tip() and "up to 10 MB" in listed["tip"]
    assert listed["production"] == PRODUCTION_NOTE

    newer = uploaded(client)
    assert [x["id"] for x in client.get(LOGOS).json()["logos"]] == [newer["id"], logo["id"]]  # newest first

    r = confirm(client, logo["id"], "NORTHBANK COFFEE CO.")
    assert r.status_code == 200, r.text
    done = r.json()["logo"]
    assert done["status"] == "confirmed" and done["text"] == "NORTHBANK COFFEE CO." and done["has_text"] is True

    opts = design_options(client, {"purpose": "client", "decoration": "design"})
    assert opts[0]["id"] == logo["id"]  # confirmed client logos first; a pending one is never offered
    assert newer["id"] not in [o["id"] for o in opts]
    assert opts[0] == {"id": logo["id"], "label": who, "sub": "client logo", "disabled": False, "reason": ""}
    assert any(o["id"] == "oakmere-athletic" for o in opts)

    website = design_options(client, {"purpose": "website", "decoration": "design"})
    mine = next(o for o in website if o["id"] == logo["id"])
    assert mine["disabled"] is True and mine["reason"] == CLIENT_ONLY
    r = client.post("/api/preview", json={"answers": client_answers(logo["id"], purpose="website")})
    assert r.status_code == 422  # a website sample never takes a client logo


def test_design_section_words():
    from studio.questions import resolve
    secs = {s.id: s for s in resolve({})}
    assert secs["design"].title == "Design"
    assert secs["design"].hint == "Sample designs use invented brands; a client mockup can use the client's own logo"
    assert "client's own logo" in secs["design"].tip and "dark or light garments" in secs["design"].tip
    assert next(o for o in secs["decoration"].options if o.id == "design").label == "Design"


def test_raster_option_says_raster(env, client):
    logo = confirmed(client, png_logo(), "logo.png", text=None)
    opts = design_options(client, {"purpose": "client", "decoration": "design", "colour": "cream"})
    assert next(o for o in opts if o["id"] == logo["id"])["sub"] == "client logo, raster artwork"
    dark = design_options(client, {"purpose": "client", "decoration": "design", "colour": "navy"})
    mine = next(o for o in dark if o["id"] == logo["id"])  # its dark ink is drawn for light garments
    assert mine["disabled"] is True and mine["reason"] == "made for light garments"


def test_upload_limits(env, client, monkeypatch):
    before = client_files()
    parsed = []
    real_form = app_mod.upload_form

    def spy(request):
        parsed.append(request.headers.get("content-type", "").split(";")[0])
        return real_form(request)
    monkeypatch.setattr(app_mod, "upload_form", spy)

    way_over = post_logo(client, b"<svg" + b" " * (MAX_UPLOAD_BYTES + 70_000), who=name())
    assert way_over.status_code == 413 and way_over.json() == {"error": TOO_BIG}
    assert parsed == []  # refused from Content-Length, before the body is parsed

    just_over = post_logo(client, b"<svg" + b" " * (MAX_UPLOAD_BYTES - 3), who=name())
    assert just_over.status_code == 413 and just_over.json() == {"error": TOO_BIG}
    assert parsed == ["multipart/form-data"]

    def chunks():
        yield b"--x\r\n"
    r = client.post(LOGOS, content=chunks(), headers={"content-type": "multipart/form-data; boundary=x"})
    assert r.status_code == 411 and r.json() == {"error": app_mod.NO_LENGTH}  # no Content-Length: never read

    r = post_logo(client, png_logo(), "logo.svg")
    assert r.status_code == 422 and r.json() == {"error": MISMATCH}
    for who in ("", "   ", "///"):
        r = post_logo(client, who=who)
        assert r.status_code == 422 and r.json() == {"error": NAME_EMPTY}
    r = client.post(LOGOS, data={"client": name()})
    assert r.status_code == 422 and r.json() == {"error": app_mod.NO_FILE}
    r = client.post(LOGOS, files={"file": ("logo.svg", VECTOR_SVG, "image/svg+xml"),
                                  "other": ("b.svg", VECTOR_SVG, "image/svg+xml")}, data={"client": name()})
    assert r.status_code == 400 and r.json() == {"error": app_mod.BAD_FORM}  # one file only

    for headers in ({"Origin": "http://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
        r = post_logo(client, headers=headers)
        assert r.status_code == 403 and r.json() == {"error": app_mod.CROSS_SITE}
    remote = TestClient(app_mod.app, base_url="http://127.0.0.1", client=("10.0.0.5", 50000))
    assert post_logo(remote).status_code == 403
    assert remote.get(LOGOS).status_code == 403

    assert client_files() == before and FakeVision.reads == 0  # nothing written, nothing read
    assert designs.client_designs(confirmed_only=False) == []


def test_upload_body_stays_in_memory(env, client, monkeypatch):
    """Final review M2: a client file over Starlette's 1 MB spool size is parsed in memory, never spooled to a file
    under the OS temp folder (left behind if the process died mid-request). The size is capped before parsing."""
    import tempfile

    from starlette import formparsers

    spools, rolled = [], []

    class Spy(tempfile.SpooledTemporaryFile):
        def __init__(self, *a, **kw):
            super().__init__(*a, **kw)
            spools.append(self._max_size)

        def rollover(self):
            rolled.append(self._max_size)
            super().rollover()
    monkeypatch.setattr(formparsers, "SpooledTemporaryFile", Spy)

    big = VECTOR_SVG.replace(b"</svg>", b"<!--" + b" " * (3 * 1024 * 1024) + b"--></svg>")  # 3 MB, a valid SVG
    r = post_logo(client, big)
    assert r.status_code == 201, r.text
    assert spools == [MAX_UPLOAD_BYTES + app_mod.UPLOAD_SLACK] and rolled == []

    r = post_logo(client, b"<svg" + b" " * (MAX_UPLOAD_BYTES - 3))  # just over the cap: refused, still in memory
    assert r.status_code == 413 and rolled == []


def test_only_previews_are_served(env, client):
    logo = uploaded(client)
    e = entry(logo["id"])
    slug, did = e["client_slug"], e["id"]
    assert logo["preview"] == f"clients/{slug}/{did}_ref.png"
    r = client.get(f"/api/files/{logo['preview']}")
    assert r.status_code == 200 and r.headers["content-type"] == "image/png"
    assert r.headers["x-content-type-options"] == "nosniff"
    for path in (f"clients/{slug}/{did}.svg", f"clients/{slug}/{did}-original.svg", f"clients/{slug}/{did}.png",
                 "clients/designs.json", f"clients/{slug}/%2E%2E/designs.json", f"clients/{slug}/sub/{did}_ref.png",
                 f"clients/{slug}/{did}_REF.png",
                 f"Clients/{slug}/{did}_ref.png", f"clients/{slug}/{did}_ref.png.", f"clients/{did}_ref.png",
                 f"clients/{slug}/{did}_ref.svg",
                 f"clients/{slug}/{did}_missing.png", f"clients/{slug}/client-nope-0000_ref.png"):
        r = client.get(f"/api/files/{path}")
        assert r.status_code == 404 and r.json() == NOT_SERVED, path
    assert (designs.CLIENTS_DIR / slug / f"{did}.svg").is_file()
    for path in (f"clients/{slug}/../{slug}/{did}_ref.png", f"./clients/{slug}/{did}_ref.png",
                 f"clients//{slug}/{did}_ref.png", "\\".join(("clients", slug, f"{did}_ref.png")),f"clients/{slug}/./{did}_ref.png",
                 str(designs.CLIENTS_DIR / slug / f"{did}_ref.png"), f"clients/{slug}/{did}_ref.png ",
                 f"clients/{slug}/{did}_ref.png::$DATA"):
        assert app_mod.servable(path) is None, path  # paths a URL client would tidy first
    assert app_mod.servable(logo["preview"]) is not None
    assert app_mod.servable(e["file"]) is None and app_mod.servable(e["original"]) is None
    assert app_mod.servable(e["png"]) is None

    pdf = uploaded(client, vector_pdf(), "logo.pdf")
    assert pdf["pdf_page"] and pdf["pdf_page"].endswith("_pdfpage.png") and pdf["needs_preview_check"] is True
    assert client.get(f"/api/files/{pdf['pdf_page']}").status_code == 200
    original = entry(pdf["id"])["original"]
    assert original.endswith("-original.pdf") and client.get(f"/api/files/{original}").json() == NOT_SERVED


def test_confirm_rules(env, client):
    logo = uploaded(client)
    assert confirm(client, logo["id"]).status_code == 200
    again = confirm(client, logo["id"], "SOMETHING ELSE")
    assert again.status_code == 409 and again.json() == {"error": CONFIRMED}
    assert entry(logo["id"])["text"] == "NORTHBANK COFFEE CO."  # a confirmed logo never changes

    pdf = uploaded(client, vector_pdf(), "logo.pdf")
    r = confirm(client, pdf["id"])
    assert r.status_code == 422 and r.json() == {"error": PREVIEW_FIRST}
    assert confirm(client, pdf["id"], preview_matches=True).status_code == 200

    other = uploaded(client)
    r = confirm(client, other["id"], "x" * 61)
    assert r.status_code == 422 and r.json() == {"error": TEXT_LONG}
    assert confirm(client, other["id"], "x" * 201).status_code == 422  # the body's own limit
    r = client.post(f"{LOGOS}/{other['id']}/confirm", json={"text": "", "no_text": "yes", "preview_matches": False})
    assert r.status_code == 422  # StrictBool
    assert entry(other["id"])["status"] == "pending"

    r = confirm(client, "client-zz-test-none-0000")
    assert r.status_code == 404 and r.json() == {"error": NOT_FOUND}

    no_text = confirm(client, other["id"], None)
    assert no_text.status_code == 200 and no_text.json()["logo"]["has_text"] is False
    assert no_text.json()["logo"]["text"] == ""


def test_vision_failure_still_uploads(env, client):
    FakeVision.error = ProviderError("vision down")
    r = post_logo(client)
    assert r.status_code == 201, r.text
    assert r.json()["text_note"] == TEXT_NOTE and r.json()["logo"]["proposed_text"] == ""
    assert r.json()["logo"]["status"] == "pending" and FakeVision.reads == 1  # read once, never again


def test_budget_refusal_still_uploads(env, client, monkeypatch):
    def refuse(meta, est, fn):
        raise ledger.BudgetError("cap reached")
    monkeypatch.setattr(ledger, "logged_call", refuse)
    r = post_logo(client)
    assert r.status_code == 201, r.text
    assert r.json()["text_note"] == TEXT_NOTE and r.json()["logo"]["proposed_text"] == ""
    assert FakeVision.reads == 0


def test_raster_preview_warns_resolution_and_production(env, client):
    logo = confirmed(client, png_logo(300), "logo.png", text=None)
    assert logo["raster"] is True and logo["sharp_up_to_cm"] == round(300 / 150 * 2.54, 1)
    r = client.post("/api/preview", json={"answers": client_answers(logo["id"])})
    assert r.status_code == 200, r.text
    body = r.json()
    assert any("about 85 pixels per inch" in w for w in body["warnings"])
    assert body["production_note"] == PRODUCTION_NOTE

    small = client.post("/api/preview", json={"answers": client_answers(logo["id"], size_cm=5)}).json()
    assert not any("pixels per inch" in w for w in small["warnings"])

    sample = client.post("/api/preview", json={"answers": SAMPLE}).json()
    assert sample["production_note"] is None
    assert not any("pixels per inch" in w for w in sample["warnings"])
    plain = {k: SAMPLE[k] for k in ("purpose", "catalogue", "colour", "gsm", "recipe")}
    assert client.post("/api/preview", json={"answers": {**plain, "decoration": "none"}}).json()[
        "production_note"] is None

    vector = confirmed(client)
    v = client.post("/api/preview", json={"answers": client_answers(vector["id"])}).json()
    assert v["production_note"] == PRODUCTION_NOTE and not any("pixels per inch" in w for w in v["warnings"])


def test_client_logo_shot_is_premium(env, client):
    logo = confirmed(client)
    answers = client_answers(logo["id"])
    assert build_spec(answers)["shot"]["tier"] == "premium"
    r = client.post("/api/preview", json={"answers": answers})
    assert r.status_code == 200 and r.json()["tier"] == "premium"


def test_brief_never_sends_client_logo_ids(env, client):
    who = name()
    logo = confirmed(client, who=who)
    env.brain.answer = {"purpose": "client", "decoration": "design", "design": logo["id"]}
    r = client.post("/api/brief", json={"text": "A client mockup with our customer's logo on the chest",
                                        "answers": {"purpose": "client", "decoration": "design"}})
    assert r.status_code == 200, r.text
    (call,) = env.brain.calls
    sent = call["prompt"] + json.dumps(call["schema"])
    assert designs.CLIENT_ID_PREFIX not in sent and logo["id"] not in sent
    assert entry(logo["id"])["client_slug"] not in sent and who not in sent
    assert "oakmere-athletic" in call["prompt"]  # sample designs are still listed
    assert r.json()["answers"].get("design") != logo["id"]  # the person clicks the client logo


def test_list_never_names_client_files(env, client):
    uploaded(client)
    uploaded(client, vector_pdf(), "logo.pdf")
    uploaded(client, png_logo(), "logo.png")
    body = client.get(LOGOS).text
    for word in ("-original", ".svg", ".pdf\"", "designs.json", '"file"', '"png":', '"original"', "client_slug",
                 str(ROOT), "\\\\"):
        assert word not in body, word
    for logo in client.get(LOGOS).json()["logos"]:
        assert set(logo) == {"id", "client", "source_type", "raster", "status", "text", "has_text", "proposed_text",
                             "colours", "for_garments", "warnings", "preview", "pdf_page", "needs_preview_check",
                             "sharp_up_to_cm", "production", "uploaded_by", "uploaded_at"}


def _git_status() -> str | None:
    if shutil.which("git") is None:
        return None
    try:
        out = subprocess.run(["git", "status", "--porcelain", "--untracked-files=all"], cwd=ROOT,
                             capture_output=True, text=True, timeout=60)
    except (OSError, subprocess.SubprocessError):
        return None
    return out.stdout if out.returncode == 0 else None


def test_client_flow_leaves_git_status_unchanged(env, client, monkeypatch):
    before = _git_status()
    if before is None:
        pytest.skip("git is not available")
    real_specs = ROOT / "out" / "specs"  # the worker's real folder: git-ignored
    monkeypatch.setattr(worker_mod, "SPEC_DIR", real_specs)
    made: list[Path] = []
    who = name()
    try:
        logo = confirmed(client, text="NORTHBANK", who=who)
        answers = client_answers(logo["id"], colour="cream")
        assert client.post("/api/preview", json={"answers": answers}).status_code == 200

        r = client.post("/api/jobs", json={"answers": answers, "kind": "final"})
        assert r.status_code == 201, r.text
        jid = r.json()["id"]
        made.append(real_specs / f"{build_spec(answers)['shot']['shot_id']}.json")  # the worker writes it

        def runner(c, route):
            path = ROOT / "out" / "finals" / f"zz-test-{uuid.uuid4().hex[:8]}.jpg"
            path.parent.mkdir(parents=True, exist_ok=True)
            Image.new("RGB", (40, 50), (230, 225, 210)).save(path)
            made.append(path)
            rel = path.relative_to(ROOT).as_posix()
            env.record({"shot_id": c.shot_id, "tier": "premium", "provider": "gemini", "phase": "final",
                        "status": "ok", "file": rel, "cost_usd": 0.134})
            return path, SimpleNamespace(cost_usd=0.134)
        assert Worker(db.connect, runner=runner).run_once() is True
        with closing(db.connect()) as conn:
            job = db.get_job(conn, jid)
            assert job["status"] == "done", job
            assert (real_specs / f"{job['spec']['shot']['shot_id']}.json").is_file()
            (step,) = db.steps_for(conn, jid)
            db.set_step(conn, step["id"], "done", output=step["input"], result={}, cost_usd=0.0)
            db.set_review(conn, jid, "ready")
        r = client.post(f"/api/reviews/{jid}/reject", json={"note": f"The {who} logo is too small."})
        assert r.status_code == 200, r.text
        assert any(e.get("event") == "rejected" for e in env.rows)
        assert _git_status() == before

        # the rule drafted from that note, switched on, names the client: a website shot using it stays out of git
        index = r.json()["rule"]["index"]
        r = client.post(f"/api/rules/{index}/activate",
                        json={"prompt_text": f"Keep the {who} logo larger", "applies_to": "all"})
        assert r.status_code == 200, r.text
        website = build_spec(SAMPLE)
        wid = f"zz-test-{uuid.uuid4().hex[:8]}"
        website["shot"]["shot_id"] = website["set"]["set_id"] = wid
        compiled = compile_spec(website)
        assert who in compiled.prompts["paragraph"]
        md = write(compiled)
        made += [md, md.with_suffix(".json"), ROOT / "prompts" / f"{wid}.md", ROOT / "prompts" / f"{wid}.json"]
        assert md.parent == ROOT / "out" / "prompts"
        assert _git_status() == before
    finally:
        for p in made:
            p.unlink(missing_ok=True)
