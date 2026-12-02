"""The weight model (plan 5, Task 5): a style is sold by GSM or by a named fabric option, and that weight flows through
shot ids, anchors, answers and the builder's fabric section. Hoodie ids and anchor names stay exactly as they were."""
from __future__ import annotations

import copy
import json
import re
import shutil

import pytest

from pipeline import compile as compiler
from pipeline import finish, garments, ledger, qa
from pipeline.garments import CompileError, weight_key, weight_options, weight_token, weight_value
from pipeline.specs import build_spec, find_anchor, shot_id_for

HOODIE_WORDS = re.compile(r"(?i)\b(hoodies?|hoods?|drawcords?|kangaroo|fleece|aglets?|pullovers?)\b")
ZZ = {"catalogue": "zz-canvas", "colour": "olive", "fabric": "zz-canvas", "recipe": "packshot-front",
      "decoration": "none"}
OLIVE_380 = {"purpose": "website", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
             "recipe": "packshot-front", "decoration": "none"}


def _snapshot() -> dict:
    return json.loads((garments.ROOT / "tests" / "snapshots" / "hoodie.json").read_text(encoding="utf-8"))


@pytest.fixture
def fabric_style(monkeypatch, tmp_path):
    """The real catalogue plus a style sold by a named fabric (zz-canvas, kind zz)."""
    folder = tmp_path / "catalogue"
    folder.mkdir()
    for path in garments.CATALOGUE_DIR.glob("*.json"):
        shutil.copy(path, folder / path.name)
    hoodie = json.loads((garments.CATALOGUE_DIR / "pullover-oversized.json").read_text(encoding="utf-8"))
    zz = {"id": "zz-canvas", "kind": "zz", "style_name": "ZZ Canvas Coat",
          "fabric_options": [{"id": "zz-canvas", "name": "zz canvas", "look": "heavy zz canvas"}],
          "fit": "Straight fit, hip length.", "shoulder": "set-in", "construction": {"collar": "zz collar"},
          "decoration_placements": hoodie["decoration_placements"], "decoration_types": hoodie["decoration_types"],
          "labels": hoodie["labels"]}
    (folder / "zz-canvas.json").write_text(json.dumps(zz), encoding="utf-8")
    doc = json.loads(garments.KINDS_PATH.read_text(encoding="utf-8"))
    kind = copy.deepcopy(doc["kinds"]["hoodie"])
    recipes = {}
    for rid, parts in kind["recipes"].items():  # the hoodie's recipe parts, minus every hoodie word
        kept = {k: v for k, v in parts.items() if k != "pose" or not HOODIE_WORDS.search(v)}
        if "must_show" in kept:
            kept["must_show"] = [x for x in kept["must_show"] if not HOODIE_WORDS.search(x)]
        recipes[rid] = kept
    kind.update(noun="zzjacket", plural="zzjackets", texture="canvas", construction_keys=["collar"],
                checklist_tags=[], alt_weight={"fabric": "{fabric}"}, recipes=recipes,
                negatives=["unintended text, letters or logos"])
    doc["kinds"]["zz"] = kind
    kinds_path = tmp_path / "garment_kinds.json"
    kinds_path.write_text(json.dumps(doc), encoding="utf-8")
    monkeypatch.setattr(garments, "CATALOGUE_DIR", folder)
    monkeypatch.setattr(garments, "KINDS_PATH", kinds_path)
    return zz


def test_weight_model_reads_the_catalogue(fabric_style):
    hoodie, zz = garments.load_catalogue("pullover-oversized"), garments.load_catalogue("zz-canvas")
    assert (weight_key(hoodie), weight_key(zz)) == ("gsm", "fabric")
    assert weight_options(hoodie)[-1] == {"id": "450", "value": 450, "label": "450 GSM",
                                          "look": hoodie["weight_look"]["450"]}
    assert [o["id"] for o in weight_options(hoodie)] == ["320", "380", "450"]
    assert weight_options(zz) == [{"id": "zz-canvas", "value": "zz-canvas", "label": "zz canvas",
                                   "look": "heavy zz canvas"}]
    assert (weight_value(hoodie, {"gsm": 380}), weight_value(zz, {"fabric": "zz-canvas"})) == (380, "zz-canvas")
    assert (weight_token(hoodie, {"gsm": 380}), weight_token(hoodie, {"gsm": "450"})) == ("380", "450")
    assert weight_token(zz, {"fabric": "zz-canvas", "gsm": 450}) == "zz-canvas"
    for bad in ({"id": "x"}, {"id": "x", "gsm_options": [450], "weight_look": {"450": "a"},
                              "fabric_options": [{"id": "a", "name": "a", "look": "a"}]}):
        with pytest.raises(CompileError, match="give gsm_options or fabric_options, not both"):
            weight_key(bad)
    for fid in ("Canvas", "zz_canvas", "450", "-zz", ""):
        with pytest.raises(CompileError, match="fabric id"):
            weight_options({**zz, "fabric_options": [{"id": fid, "name": "n", "look": "l"}]})


def test_weight_token_ids_and_anchors(fabric_style, monkeypatch, tmp_path):
    from test_hoodie_snapshot import ANSWERS
    from studio import library
    from pipeline import specs as specs_mod

    assert shot_id_for(ZZ).startswith("zz-canvas-olive-zz-canvas-packshot-front-")
    snap = _snapshot()["specs"]
    for name, answers in ANSWERS:  # every hoodie id and garment in the snapshot, unchanged
        assert shot_id_for(answers) == snap[name]["shot"]["shot_id"], name
        assert build_spec(answers)["shot"]["garment"] == snap[name]["shot"]["garment"], name
    assert library.anchor_name(build_spec(OLIVE_380)) == "pullover-oversized_olive_380_front.png"
    assert library.anchor_name(build_spec(ZZ)) == "zz-canvas_olive_zz-canvas_front.png"
    assert build_spec(ZZ)["shot"]["garment"] == {"catalogue": "zz-canvas", "colour": "olive", "fabric": "zz-canvas"}
    assert find_anchor("zz-canvas", "olive", "zz-canvas") is None and not build_spec(ZZ)["set"]["reference_images"]
    rel = "refs/anchors/zz-canvas_olive_zz-canvas_front.png"
    (tmp_path / rel).parent.mkdir(parents=True)
    (tmp_path / rel).write_bytes(b"png")
    monkeypatch.setattr(specs_mod, "ROOT", tmp_path)
    assert find_anchor("zz-canvas", "olive", "zz-canvas") == rel
    assert build_spec(ZZ)["set"]["reference_images"][0]["path"] == rel
    assert find_anchor("pullover-oversized", "olive", 380) is None  # only the tmp folder is looked in


def test_fabric_prompt_words(fabric_style):
    c = compiler.compile_spec(build_spec(ZZ))
    paragraph, flux = c.prompts["paragraph"], json.loads(c.prompts["flux_json"])
    assert "zz canvas coat in zz canvas" in paragraph and "The fabric is heavy zz canvas." in paragraph
    assert "GSM" not in paragraph and "GSM" not in c.prompts["flux_json"]
    assert flux["garment"].startswith("zz canvas coat, zz canvas, straight fit, hip length, set-in shoulder; "
                                      "fabric is heavy zz canvas; colour Olive")
    assert not any(line.startswith("Drape matches") for line in c.qa)
    assert finish.alt_text(build_spec(ZZ)) == "Olive zz canvas coat in zz canvas"
    hoodie = compiler.compile_spec(build_spec(OLIVE_380))
    assert any(line.startswith("Drape matches 380 GSM") for line in hoodie.qa)


def test_checklist_fill_names_the_fabric(fabric_style, monkeypatch, tmp_path):
    checklist = compiler.load_json("brand/qa_checklist.json")
    checklist["items"].append({"id": "zz", "when": "fabric", "text": "Fabric reads as {fabric_name}: {fabric_look}"})
    real = compiler.load_json
    monkeypatch.setattr(compiler, "load_json",
                        lambda rel: checklist if str(rel) == "brand/qa_checklist.json" else real(rel))
    assert "Fabric reads as zz canvas: heavy zz canvas" in compiler.compile_spec(build_spec(ZZ)).qa
    assert not any(line.startswith("Fabric reads") for line in compiler.compile_spec(build_spec(OLIVE_380)).qa)


def test_weight_value_refusals(fabric_style):
    hoodie, zz = garments.load_catalogue("pullover-oversized"), garments.load_catalogue("zz-canvas")
    with pytest.raises(CompileError, match="999 GSM not offered"):
        weight_value(hoodie, {"gsm": 999})
    with pytest.raises(CompileError, match="fabric 'silk' not offered"):
        weight_value(zz, {"fabric": "silk"})
    for cat, garment in ((hoodie, {"gsm": 450, "fabric": "zz-canvas"}), (zz, {"gsm": 450, "fabric": "zz-canvas"})):
        with pytest.raises(CompileError, match="give gsm or fabric, not both"):
            weight_value(cat, garment)
    for cat, garment in ((hoodie, {"fabric": "zz-canvas"}), (zz, {"gsm": 450}), (hoodie, {}), (zz, {})):
        with pytest.raises(CompileError):
            weight_value(cat, garment)
    spec = build_spec(OLIVE_380)
    for garment, words in (({"gsm": 999}, "999 GSM not offered"), ({"fabric": "zz-canvas"}, "pullover-oversized"),
                           ({"gsm": 380, "fabric": "zz-canvas"}, "not both")):
        broken = copy.deepcopy(spec)
        broken["shot"]["garment"] = {"catalogue": "pullover-oversized", "colour": "olive", **garment}
        with pytest.raises(CompileError, match=words):
            compiler.compile_spec(broken)
    with pytest.raises(CompileError, match="fabric 'silk' not offered"):
        build_spec({**ZZ, "fabric": "silk"})
    with pytest.raises(CompileError, match="fabric 'silk' not offered"):
        shot_id_for({**ZZ, "fabric": "silk"})  # a fabric id becomes part of a file name: only an offered one


def test_other_weight_answer_dropped(fabric_style):
    from studio.app import checked, drop_other_weight, usable

    zz_answers = {**ZZ, "purpose": "website"}
    assert "gsm" not in usable({**zz_answers, "gsm": 450})
    assert usable({**zz_answers, "gsm": 450})["fabric"] == "zz-canvas"
    assert checked({**zz_answers, "gsm": 450}) == zz_answers
    assert shot_id_for({**ZZ, "gsm": 450}) == shot_id_for(ZZ)
    snap = _snapshot()["specs"]["studio-olive-380-packshot-front"]["shot"]["shot_id"]
    assert shot_id_for({**OLIVE_380, "fabric": "zz-canvas"}) == shot_id_for(OLIVE_380) == snap
    assert checked({**OLIVE_380, "fabric": "zz-canvas"}) == OLIVE_380
    assert usable({**OLIVE_380, "fabric": "zz-canvas"}) == OLIVE_380
    assert drop_other_weight({**OLIVE_380, "fabric": "x"}) == OLIVE_380
    for odd in ({"gsm": 450, "fabric": "x"}, {"catalogue": "nope", "gsm": 450, "fabric": "x"},
                {"catalogue": {"a": 1}, "fabric": "x"}):
        assert drop_other_weight(odd) == odd  # no style known: nothing to drop, and never an error


def test_needs_anchor_and_anchor_answers_use_the_weight(fabric_style):
    from studio.app import anchor_answers, needs_anchor

    on_model = {**ZZ, "purpose": "website", "recipe": "on-model-front", "cast": "Maya", "scene": "warm-studio"}
    assert needs_anchor(on_model) is True
    assert anchor_answers(on_model) == {"purpose": "website", "catalogue": "zz-canvas", "colour": "olive",
                                        "fabric": "zz-canvas", "recipe": "packshot-front", "decoration": "none"}
    hoodie = {**OLIVE_380, "recipe": "on-model-front", "cast": "Maya", "scene": "warm-studio"}
    assert needs_anchor(hoodie) is False  # refs/anchors/pullover-oversized_olive_380_front.png exists
    assert anchor_answers(hoodie) == {**OLIVE_380, "recipe": "packshot-front", "decoration": "none"}


def test_fabric_section_follows_style(fabric_style):
    from studio.questions import missing, resolve, valid_value

    def sec(answers, sid):
        return next(s for s in resolve(answers) if s.id == sid)

    gsm, fabric = sec({}, "gsm"), sec({}, "fabric")
    assert gsm.visible and [o.id for o in gsm.options] == ["320", "380", "450"] and not fabric.visible
    # brief pre-fill: every fabric style's options (read from the data), first-seen order, no looks
    every = list(dict.fromkeys(o["id"] for c in garments.catalogues().values() if weight_key(c) == "fabric"
                               for o in weight_options(c)))
    assert "zz-canvas" in every and [o.id for o in fabric.options] == every and {o.sub for o in fabric.options} == {""}
    chosen = {"catalogue": "zz-canvas"}
    assert not sec(chosen, "gsm").visible and sec(chosen, "gsm").options == []
    fabric = sec(chosen, "fabric")
    assert fabric.visible and [(o.id, o.label, o.sub) for o in fabric.options] == [("zz-canvas", "zz canvas",
                                                                                     "heavy zz canvas")]
    gaps = missing({"purpose": "website", "catalogue": "zz-canvas", "colour": "olive", "recipe": "packshot-front",
                    "decoration": "none"})
    assert gaps == ["fabric"]
    assert valid_value("fabric", "zz-canvas", chosen) and not valid_value("gsm", 450, chosen)
    hoodie = {"catalogue": "pullover-oversized"}
    assert sec(hoodie, "gsm").visible and not sec(hoodie, "fabric").visible and sec(hoodie, "fabric").options == []
    assert [(o.id, o.sub) for o in sec(hoodie, "gsm").options][0] == ("320", "drapes softly")
    assert "zz-canvas" in [o.id for o in sec({}, "catalogue").options]


def test_technique_without_style_is_the_union(fabric_style):
    from studio.questions import resolve

    zz_path = garments.CATALOGUE_DIR / "zz-canvas.json"
    zz = json.loads(zz_path.read_text(encoding="utf-8"))
    zz["decoration_types"] = ["zz print"]
    zz_path.write_text(json.dumps(zz), encoding="utf-8")
    techniques = next(s for s in resolve({}) if s.id == "technique").options
    # every real style's techniques, first-seen in style order (plan 5 Task 7 added puff print and sublimation), then
    # the zz style's own
    real = [t for cid, cat in garments.catalogues().items() if cid != "zz-canvas" for t in cat["decoration_types"]]
    assert [o.id for o in techniques] == list(dict.fromkeys(real)) + ["zz print"]
    assert [o.id for o in techniques][:3] == ["flat embroidery", "3D puff embroidery", "screen print"]
    chosen = next(s for s in resolve({"catalogue": "zz-canvas"}) if s.id == "technique").options
    assert [o.id for o in chosen] == ["zz print"]


def test_anchor_source_matches_by_token(fabric_style, monkeypatch, tmp_path):
    from studio import worker

    finals = tmp_path / "out" / "finals"
    finals.mkdir(parents=True)
    monkeypatch.setattr(worker, "ROOT", tmp_path)
    monkeypatch.setattr(worker, "FINALS_DIR", finals)
    hoodie_pack, zz_pack = build_spec(OLIVE_380), build_spec(ZZ)
    # a stored spec from before the weight model: its garment names only catalogue, colour and gsm
    stored = {hoodie_pack["shot"]["shot_id"]: hoodie_pack, zz_pack["shot"]["shot_id"]: zz_pack}
    files = {}
    for sid in stored:
        files[sid] = f"out/finals/{sid}_final.jpg"
        (tmp_path / files[sid]).write_bytes(b"x")
    spec_dir = tmp_path / "specs"
    spec_dir.mkdir()
    for sid, spec in stored.items():
        (spec_dir / f"{sid}.json").write_text(json.dumps(spec), encoding="utf-8")
    monkeypatch.setattr(qa, "spec_path", lambda sid: spec_dir / f"{sid}.json")
    by_file = {f: {"shot_id": sid, "file": f} for sid, f in files.items()}
    monkeypatch.setattr(ledger, "find", lambda file: by_file.get(file))

    def events(*sids):
        return [{"event": "anchor_approved", "file": files[s]} for s in sids]

    hoodie_logo = build_spec({**OLIVE_380, "decoration": "design", "design": "oakmere-athletic",
                              "technique": "3D puff embroidery", "placement": "centre chest", "size_cm": 22})
    zz_logo = build_spec({**ZZ, "decoration": "design", "design": "oakmere-athletic",
                          "technique": "3D puff embroidery", "placement": "centre chest", "size_cm": 22})
    hsid, zsid = hoodie_pack["shot"]["shot_id"], zz_pack["shot"]["shot_id"]
    monkeypatch.setattr(ledger, "entries", lambda: events(hsid, zsid))
    assert worker.anchor_source(hoodie_logo) == tmp_path / files[hsid]
    assert worker.anchor_source(zz_logo) == tmp_path / files[zsid]
    monkeypatch.setattr(ledger, "entries", lambda: events(zsid, hsid))
    assert worker.anchor_source(hoodie_logo) == tmp_path / files[hsid]
    assert worker.anchor_source(zz_logo) == tmp_path / files[zsid]
    monkeypatch.setattr(ledger, "entries", lambda: events(hsid))
    assert worker.anchor_source(zz_logo) is None  # never the hoodie's
    monkeypatch.setattr(ledger, "entries", lambda: events(zsid))
    assert worker.anchor_source(hoodie_logo) is None


def test_brief_keeps_the_fabric_as_text_and_drops_the_other_weight(fabric_style):
    from studio.tasks import read_brief

    class Brain:
        def __init__(self, data):
            self.data, self.prompts = data, []

        def ask_json(self, task, prompt, schema, images=(), user="owner"):
            self.prompts.append(prompt)
            return type("R", (), {"data": self.data, "provider": "fake", "fallback": False})()

    brain = Brain({"catalogue": "zz-canvas", "fabric": "zz-canvas", "gsm": "450"})
    r = read_brief("a zz canvas coat", brain)
    assert r["answers"] == {"catalogue": "zz-canvas", "fabric": "zz-canvas"}  # gsm judged with the style: dropped
    every = list(dict.fromkeys(o["id"] for c in garments.catalogues().values() if weight_key(c) == "fabric"
                               for o in weight_options(c)))
    assert "- fabric: one of " + json.dumps(every) in brain.prompts[0]  # no style yet: every style's fabrics
    r = read_brief("450 gsm", Brain({"gsm": "450", "fabric": "zz-canvas"}), {"catalogue": "pullover-oversized"})
    assert r["answers"] == {"catalogue": "pullover-oversized", "gsm": 450}


def test_a_missing_weight_names_the_one_the_style_needs(fabric_style):
    with pytest.raises(CompileError, match="give fabric for zz-canvas"):
        build_spec({k: v for k, v in ZZ.items() if k != "fabric"})
    with pytest.raises(CompileError, match="give gsm for pullover-oversized"):
        build_spec({**{k: v for k, v in OLIVE_380.items() if k != "gsm"}, "fabric": "zz-canvas"})


# --- fix round 1 ------------------------------------------------------------------------------------------------------
def test_fabric_option_needs_a_name_and_a_look(fabric_style):
    zz = garments.load_catalogue("zz-canvas")
    for broken in ({"id": "zz-canvas", "look": "heavy"}, {"id": "zz-canvas", "name": "zz canvas"},
                   {"id": "zz-canvas", "name": " ", "look": "heavy"}, {"id": "zz-canvas", "name": "n", "look": 7}):
        with pytest.raises(CompileError, match="fabric 'zz-canvas' needs a name and a look"):
            weight_options({**zz, "fabric_options": [broken]})


@pytest.fixture
def studio_api(fabric_style, monkeypatch, tmp_path):
    """The studio app on a temporary job store and an empty ledger; nothing is generated."""
    from fastapi.testclient import TestClient

    from pipeline import generate
    from studio import app as app_mod
    from studio import db
    from studio import library
    from studio import worker as worker_mod

    for k in ("GEMINI_API_KEY", "CLOUDFLARE_ACCOUNT_ID", "CLOUDFLARE_API_TOKEN"):
        monkeypatch.setenv(k, "test")  # the router needs a key name set; no call is made
    log: list[dict] = []
    monkeypatch.setattr(ledger, "entries", lambda: log)
    monkeypatch.setattr(ledger, "record", lambda e: log.append(e) or e)
    monkeypatch.setattr(db, "DB_PATH", tmp_path / "studio.db")
    monkeypatch.setattr(worker_mod, "SPEC_DIR", tmp_path / "specs")
    monkeypatch.setattr(library, "ANCHORS_DIR", tmp_path / "anchors")
    monkeypatch.setattr(generate, "run_route", lambda c, r: pytest.fail("a test generated an image"))
    return TestClient(app_mod.app, base_url="http://127.0.0.1", client=("127.0.0.1", 50000))


def test_preview_and_jobs_refuse_an_unoffered_fabric_and_drop_a_leftover_gsm(studio_api):
    from contextlib import closing

    from studio import db

    answers = {**ZZ, "purpose": "website"}
    for path in ("/api/preview", "/api/jobs"):
        r = studio_api.post(path, json={"answers": {**answers, "fabric": "silk"}, "kind": "drafts"})
        assert r.status_code == 422 and "fabric" in r.json()["error"], (path, r.text)
    r = studio_api.post("/api/preview", json={"answers": {**answers, "gsm": 450}})
    assert r.status_code == 200, r.text
    assert r.json()["shot_id"] == shot_id_for(ZZ) and "GSM" not in r.json()["prompt"]
    r = studio_api.post("/api/jobs", json={"answers": {**answers, "gsm": 450}, "kind": "drafts"})
    assert r.status_code == 201, r.text
    with closing(db.connect()) as conn:
        (job,) = [db.get_job(conn, j["id"]) for j in db.list_jobs(conn, "owner")]
    assert job["answers"] == answers
    assert job["spec"]["shot"]["garment"] == {"catalogue": "zz-canvas", "colour": "olive", "fabric": "zz-canvas"}


def test_review_list_survives_a_style_that_no_longer_resolves(studio_api, monkeypatch):
    """A stored plain front packshot whose style was retired, or whose style now takes the other weight, shows in
    the Review tab with no reference-packshot button; it never breaks the list or the button's endpoint."""
    from contextlib import closing

    from studio import db, library

    files = {}

    def done_final(answers: dict, garment: dict | None = None) -> int:
        spec = build_spec(answers)
        if garment is not None:
            spec["shot"]["garment"] = garment
        file = f"out/finals/zz-test-{len(files)}_final.jpg"  # never written: in_finals is faked below
        files[file] = {"shot_id": spec["shot"]["shot_id"], "file": file, "phase": "final", "status": "ok"}
        with closing(db.connect()) as conn:
            jid = db.create_job(conn, "owner", "final", answers, spec, {"base_usd": 0.1})
            db.complete_final(conn, jid, {"files": [file], "cost_usd": 0.1}, file)
            db.set_review(conn, jid, "ready")
        return jid

    monkeypatch.setattr(ledger, "find", lambda file: files.get(str(file).removeprefix(str(garments.ROOT) + "/")))
    monkeypatch.setattr(library, "in_finals", lambda path: bool(path))
    good = done_final(OLIVE_380)
    retired = done_final({**OLIVE_380, "catalogue": "pullover-classic"},
                         {"catalogue": "zz-retired", "colour": "olive", "gsm": 380})
    moved = done_final(ZZ, {"catalogue": "zz-canvas", "colour": "olive", "gsm": 450})  # sold by GSM when made
    r = studio_api.get("/api/reviews")
    assert r.status_code == 200, r.text
    items = {i["id"]: i for i in r.json()["items"]}
    assert set(items) == {good, retired, moved}
    assert items[good]["actions"]["anchor"] is True and items[good]["anchor_note"] is None
    for jid in (retired, moved):
        assert items[jid]["actions"]["anchor"] is False and items[jid]["actions"]["anchor_exists"] is False
        assert items[jid]["anchor_note"] == library.NO_STYLE
        assert studio_api.get(f"/api/reviews/{jid}").status_code == 200
        r = studio_api.post(f"/api/reviews/{jid}/anchor", json={"replace": True})
        assert r.status_code == 409 and r.json()["error"] == library.NO_STYLE
    assert not (library.ANCHORS_DIR).exists()
    with closing(db.connect()) as conn:
        assert library.anchor_exists(db.get_job(conn, retired)["spec"]) is False
