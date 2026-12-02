"""Plan 5 Task 7: puff print (a raised ink with its own composite preset) and sublimation (tees and jerseys, by the
owner's amendment). Sublimation is dyed into the fabric, so it is never composited: every path that could place it
from the file refuses it before anything is read or spent, and a fault goes to a person, as a raster logo's does.

Fake vision, an in-memory ledger and temporary specs (the review API tests' fixtures): no paid calls.
"""
import copy
import json
import sys
from contextlib import closing
from pathlib import Path

import dotenv
import numpy as np
import pytest

import test_hoodie_snapshot as snapshot
from pipeline import clients, finish, garments, ledger, logo
from pipeline.compile import CompileError, compile_spec, load_json
from pipeline.designs import design_for
from pipeline.providers import vision as vision_mod
from pipeline.providers.vision import VisionResult
from pipeline.specs import build_spec, longest_answers, longest_prompt_words
from studio import db
from studio import worker as worker_mod
from studio.app import BadAnswers, checked
from studio.worker import NeedsPerson, Worker

from test_review_api import LOGO_REFUSED, client, env, logo_result, post, steps  # noqa: F401  (fixtures)

ROOT = Path(__file__).resolve().parents[1]
NOTE = "Sublimation is dyed into the fabric, so it can't be placed from the file."
PLACEHOLDER = NOTE + " It must be rendered and verified (generate_and_verify)."
# final fix wave P5: the needs-person reason says the logo failed its check, then why it can't be placed
PERSON = "The logo did not pass its check. " + NOTE + " Please look."
OLD_PRESETS = {"screen print": "print", "flat embroidery": "flat_embroidery", "3D puff embroidery": "3d_puff"}
PUFF_PRINT = {"fold": 0.7, "texture": 0.4, "bevel": 18.0, "shadow": 0.35, "shadow_px": 4, "thread": 0.0}
TEES = ("tee-boxy", "tee-graphic", "tee-long-sleeve")
JERSEYS = ("jersey-soccer", "jersey-rugby", "jersey-basketball")
ART = "brand/designs/oakmere-athletic.svg"
TEE_PLAIN = {"purpose": "website", "catalogue": "tee-graphic", "colour": "washed-black",
             "fabric": "heavyweight-jersey", "recipe": "packshot-front", "decoration": "none"}
SUBLIMATED = {**TEE_PLAIN, "decoration": "design", "design": "oakmere-athletic", "technique": "sublimation",
              "placement": "centre chest", "size_cm": 22}
PUFF = {**SUBLIMATED, "technique": "puff print"}
COMPOSITE = {"complete": True, "next": "composite", "next_code": "logo_text", "codes": ["logo_text"]}
SIZE_ONLY = {"complete": True, "next": "repair", "next_code": "logo_size", "codes": ["logo_size"]}


class FakeVision:
    """Counts every vision adapter made: a refusal must come before any."""
    name, model, made = "gemini", "fake-vision", 0

    def __init__(self):
        FakeVision.made += 1

    def estimate(self):
        return {"cost_usd": 0.005}

    def locate_and_read(self, image, what):
        return VisionResult([], 0.001, {})


@pytest.fixture
def vision(monkeypatch):
    FakeVision.made = 0
    monkeypatch.setattr(vision_mod, "GeminiVision", FakeVision)
    monkeypatch.setattr(logo, "placement_geometry", lambda *a, **k: pytest.fail("placement geometry asked"))
    return FakeVision


def options(client, answers: dict, section: str = "technique") -> list[str]:
    r = client.post("/api/questions", json={"answers": answers})
    assert r.status_code == 200, r.text
    return [o["id"] for o in next(s for s in r.json()["sections"] if s["id"] == section)["options"]]


def composite_entry(env, shot, source: str, suffix: str = "logo-s1") -> str:
    """A ledgered studio composite of the shot's own design onto `source`, logged under the shot."""
    comp = f"out/finals/{shot.sid}_final_{suffix}.jpg"
    env.record({"shot_id": shot.sid, "provider": "local", "phase": "finish", "op": "composite", "status": "ok",
                "file": comp, "source": source, "root": comp, "cost_usd": 0.0,
                "composite": {"artwork": ART, "placement": "centre chest"}})
    return comp


# --- the data -----------------------------------------------------------------------------------------------------
def test_technique_file_and_catalogues():
    doc = load_json("brand/techniques.json")["techniques"]
    assert doc == {
        "screen print": {"preset": "print", "prompt": "screen print", "placed_note": None},
        "flat embroidery": {"preset": "flat_embroidery", "prompt": "flat embroidery", "placed_note": None},
        "3D puff embroidery": {"preset": "3d_puff", "prompt": "3D puff embroidery", "placed_note": None},
        "puff print": {"preset": "puff_print", "prompt": "raised puff print", "placed_note": None},
        "sublimation": {"preset": None, "prompt": "dye-sublimated print", "placed_note": NOTE},
    }
    assert all(len(t["prompt"].split()) <= 3 for t in doc.values())  # at most "3D puff embroidery"'s words
    for cid, cat in garments.catalogues().items():
        assert set(cat["decoration_types"]) <= set(doc), cid  # every offered technique has its wording
        assert "puff print" in cat["decoration_types"], cid
        assert ("sublimation" in cat["decoration_types"]) is (cid in TEES + JERSEYS), cid
        assert ("3D puff embroidery" in cat["decoration_types"]) is (cat["kind"] == "hoodie"), cid
    assert garments.technique("puff print")["prompt"] == "raised puff print"
    with pytest.raises(CompileError, match="decoration type 'zz print' not offered"):
        garments.technique("zz print")
    assert garments.placed_note("sublimation") == NOTE
    assert garments.placed_note("screen print") is None and garments.placed_note("zz print") is None


def test_existing_techniques_unchanged():
    assert {t: logo.preset_for(t) for t in OLD_PRESETS} == OLD_PRESETS
    assert logo.preset_for("zz") == "print"  # an unknown name keeps today's fallback
    assert not hasattr(logo, "TECHNIQUE_PRESET")
    with pytest.raises(logo.LogoError) as e:
        logo.preset_for("sublimation")
    assert str(e.value) == NOTE


# --- puff print ---------------------------------------------------------------------------------------------------
def test_puff_print_prompt_and_preset(env, monkeypatch, tmp_path):
    tee = build_spec({**PUFF, "catalogue": "tee-boxy", "placement": "left chest", "size_cm": 9})
    assert "is raised puff print of the logo shown in Image" in compile_spec(tee).prompts["paragraph"]
    assert longest_prompt_words("all") == 190 and clients.text_room() == 33
    assert logo.preset_for("puff print") == "puff_print" and logo.PRESETS["puff_print"] == PUFF_PRINT

    # the worker places a puff-print logo with its own preset
    anchor, shot = env.final(TEE_PLAIN), env.final(PUFF)
    seen = []

    def composite(image, artwork, placement, size_cm, preset, geometry=None):
        seen.append(preset)
        return np.zeros((8, 8, 3), np.float32), {"artwork": artwork, "placement": placement, "size_cm": size_cm,
                                                 "preset": preset, "chest_cm_assumed": True}
    monkeypatch.setattr(logo, "composite", composite)
    with closing(db.connect()) as conn:
        job = db.get_job(conn, shot.id)
    out = Worker(db.connect)._composite({"id": 77, "input": anchor.file}, job)
    env.made.append(ROOT / out.output)
    assert seen == ["puff_print"] and out.then == ("check", out.output, None)

    # and a puff-print composite of the shot's own design on a plain render clears the gate
    comp = composite_entry(env, shot, anchor.file)
    assert logo.gate(ROOT / comp, shot.spec) is None


def test_logo_cli_preset_follows_the_as_shot_technique(env, monkeypatch):
    """Final fix wave P3: with no --preset, the logo CLI finishes the composite as the shot it is logged under was
    decorated (preset_for its technique), not as the design's suggested technique; --preset still wins."""
    anchor, shot = env.final(TEE_PLAIN), env.final(PUFF)
    assert design_for("oakmere-athletic")["suggested"]["technique"] == "3D puff embroidery"  # would give 3d_puff
    seen = []

    def composite(image, artwork, placement, size_cm, preset, geometry=None):
        seen.append(preset)
        return np.zeros((8, 8, 3), np.float32), {"artwork": artwork, "placement": placement, "size_cm": size_cm,
                                                 "preset": preset, "px_per_cm": 1.0, "chest_cm": 60.0,
                                                 "chest_cm_assumed": True}
    monkeypatch.setattr(logo, "composite", composite)
    monkeypatch.setattr(finish, "_derived", lambda *a, **k: ROOT / anchor.file)  # nothing written
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    for preset, want in (([], "puff_print"), (["--preset", "print"], "print")):
        monkeypatch.setattr(sys, "argv", ["pipeline.logo", "composite", str(ROOT / anchor.file), "--design",
                                          "oakmere-athletic", "--placement", "centre chest", "--size-cm", "22",
                                          "--as-shot", shot.sid, *preset])
        assert logo.main() == 0
        assert seen[-1] == want, preset


def test_hoodie_snapshot_unchanged(monkeypatch, tmp_path):
    snapshot.test_hoodie_strings_unchanged(monkeypatch, tmp_path)


def test_every_technique_inside_the_word_guard():
    """Every style's longest prompt with each technique it offers stays within the 190-word rule-free maximum."""
    worst = {}
    for a in longest_answers():
        if a.get("decoration") != "design":
            continue
        for technique in garments.load_catalogue(a["catalogue"])["decoration_types"]:
            words = compile_spec(build_spec({**a, "technique": technique})).word_count
            worst[technique] = max(worst.get(technique, 0), words)
    assert set(worst) == set(load_json("brand/techniques.json")["techniques"])
    assert max(worst.values()) == 190, worst


# --- sublimation: where it is offered -------------------------------------------------------------------------------
def test_sublimation_only_on_tees_and_jerseys(client):
    for cid in TEES + JERSEYS:
        assert "sublimation" in options(client, {"catalogue": cid}), cid
        assert "puff print" in options(client, {"catalogue": cid}), cid
    for cid in ("pullover-oversized", "zip", "jacket-bomber", "jacket-varsity"):
        assert "sublimation" not in options(client, {"catalogue": cid}), cid
        assert "puff print" in options(client, {"catalogue": cid}), cid
    assert {"sublimation", "puff print"} <= set(options(client, {}))  # no style yet: what any style offers

    bomber = {**SUBLIMATED, "catalogue": "jacket-bomber", "fabric": "nylon-twill"}
    with pytest.raises(BadAnswers, match="invalid answer for technique"):
        checked(bomber)
    with pytest.raises(BadAnswers, match="invalid answer for technique"):
        checked({**SUBLIMATED, "catalogue": "pullover-oversized", "gsm": 450})
    assert checked(SUBLIMATED)["technique"] == "sublimation"
    assert checked({**SUBLIMATED, "catalogue": "jersey-soccer", "fabric": "sublimated-polyester"})

    tip = next(s for s in load_json("studio/questions/images.json")["sections"] if s["id"] == "technique")["tip"]
    assert tip == ("Screen print lies flat on the fabric. Puff print is a raised, soft-touch ink. Flat embroidery is "
                   "stitched thread. 3D puff embroidery is raised stitching that stands up from the fabric. "
                   "Sublimation dyes the design into the fabric, on tees and jerseys only.")


# --- sublimation: never composited (Review Focus 5) -----------------------------------------------------------------
def test_sublimation_never_composited(env, vision, monkeypatch):
    shot, anchor = env.final(SUBLIMATED), env.final(TEE_PLAIN)
    assert "is dye-sublimated print of the logo shown in Image" in compile_spec(shot.spec).prompts["paragraph"]

    # 1. compile refuses it as a placeholder, on a tee and on a jersey
    for spec in (shot.spec, build_spec({**SUBLIMATED, "catalogue": "jersey-rugby", "fabric": "rugby-knit"})):
        placeholder = copy.deepcopy(spec)
        placeholder["shot"]["decoration"][0]["render_mode"] = "placeholder_then_composite"
        with pytest.raises(CompileError) as e:
            compile_spec(placeholder)
        assert str(e.value) == PLACEHOLDER

    # 2. the worker sends it to a person before the anchor lookup: no step queued, no vision
    monkeypatch.setattr(worker_mod, "anchor_source", lambda spec: pytest.fail("anchor looked up"))
    with closing(db.connect()) as conn:
        (step,) = db.steps_for(conn, shot.id)
        job = db.get_job(conn, shot.id)
        assert Worker(db.connect)._decide(conn, step, job, COMPOSITE) == ("needs_person", PERSON, None)
        # a size-only fault keeps its AI repair (as a raster logo's does), never a placement
        assert Worker(db.connect)._decide(conn, step, job, SIZE_ONLY) == ("fixing", None, ("repair", None, "logo_size"))
    assert [s["id"] for s in steps(shot.id)] == [step["id"]]

    # a composite step queued anyway (an older queue) fails to a person before anything is read
    real_composite, real_as_shot = logo.composite, logo.as_shot_spec
    monkeypatch.setattr(logo, "composite", lambda *a, **k: pytest.fail("composited"))
    monkeypatch.setattr(logo, "as_shot_spec", lambda sid: pytest.fail("spec read"))
    with pytest.raises(NeedsPerson) as e:
        Worker(db.connect)._composite({"id": 5, "input": anchor.file}, job)
    assert str(e.value) == PERSON
    env.step(shot.id, "composite", anchor.file, status="queued", code="logo_text")
    assert Worker(db.connect).run_step() is True
    assert steps(shot.id)[-1]["status"] == "failed"
    with closing(db.connect()) as conn:
        after = db.get_job(conn, shot.id)
    assert (after["review"], after["review_reason"]) == ("needs_person", PERSON)

    # 3. a ledgered composite of it never clears the gate (the same entry of a puff-print shot does)
    comp = composite_entry(env, shot, anchor.file)
    assert logo.made_from_composite(ledger.find(comp)) is True
    assert logo.gate(ROOT / comp, shot.spec) == NOTE
    puff = env.final(PUFF)
    assert logo.gate(ROOT / composite_entry(env, puff, anchor.file), puff.spec) is None
    # a hand-written spec that leaves it as a placeholder has no rendered decoration, and still never clears
    placeholder = copy.deepcopy(shot.spec)
    placeholder["shot"]["decoration"][0]["render_mode"] = "placeholder_then_composite"
    assert logo.gate(ROOT / comp, placeholder) == NOTE
    assert logo.gate(ROOT / shot.file, placeholder) is None  # not a composite: nothing placed from the file

    # 4. the logo CLI refuses it before any work, whatever preset is asked for
    monkeypatch.setattr(logo, "composite", real_composite)
    monkeypatch.setattr(logo, "as_shot_spec", real_as_shot)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    composites = len([r for r in env.rows if r.get("op") == "composite"])
    hand = f"{shot.sid}-hand"
    (Path(env.anchors).parent / "specs" / f"{hand}.json").write_text(
        json.dumps({**placeholder, "shot": {**placeholder["shot"], "shot_id": hand}}), encoding="utf-8")
    for as_shot, preset in ((shot.sid, []), (shot.sid, ["--preset", "print"]), (hand, [])):
        monkeypatch.setattr(sys, "argv", ["pipeline.logo", "composite", str(ROOT / anchor.file), "--design",
                                          "oakmere-athletic", "--placement", "centre chest", "--size-cm", "22",
                                          "--as-shot", as_shot, *preset])
        with pytest.raises(SystemExit) as e:
            logo.main()
        assert str(e.value) == f"error: {NOTE}", (as_shot, preset)
    written = ROOT / "out" / "finals" / f"{Path(anchor.file).stem}_logo-oakmere-athletic.jpg"
    env.made.append(written)
    assert not written.exists() and len([r for r in env.rows if r.get("op") == "composite"]) == composites

    # 5. logo.composite itself refuses an image whose own shot is sublimated
    with pytest.raises(logo.LogoError) as e:
        logo.composite(ROOT / shot.file, ART, "centre chest", 22, "print")
    assert str(e.value) == NOTE
    assert FakeVision.made == 0 and not [r for r in env.rows if r.get("event") == "vision"]


def test_sublimation_refusal_comes_before_the_vector_advice(env, vision, monkeypatch):
    """Final fix wave P1: a raster logo printed by sublimation gets the sublimation refusal, not advice to ask for a
    vector file (a vector file could not be placed either); a raster logo of a technique that can be placed still
    gets the vector advice."""
    monkeypatch.setattr(worker_mod, "is_raster", lambda artwork: True)
    monkeypatch.setattr(worker_mod, "anchor_source", lambda spec: pytest.fail("anchor looked up"))
    sublimated, puff = env.final(SUBLIMATED), env.final(PUFF)
    with closing(db.connect()) as conn:
        job = db.get_job(conn, sublimated.id)
        assert Worker(db.connect)._placement(conn, job, job["spec"]) == (PERSON, None)
        job = db.get_job(conn, puff.id)
        assert Worker(db.connect)._placement(conn, job, job["spec"]) == (worker_mod.NEEDS_VECTOR, None)


def test_ask_for_a_change_never_composites_sublimation(env, client, vision, monkeypatch):
    """"Ask for a change" queues an AI repair only; the check after it hands a placement verdict to a person."""
    monkeypatch.setattr(worker_mod, "anchor_source", lambda spec: pytest.fail("anchor looked up"))
    shot = env.final(SUBLIMATED)
    r = post(client, shot.id, "change", {"code": "logo_size"})
    assert r.status_code == 200, r.text
    fix = steps(shot.id)[-1]
    assert (fix["kind"], fix["code"]) == ("repair", "logo_size")
    assert [s["kind"] for s in steps(shot.id)] == ["check", "repair"]

    # its repair's check: a placement verdict goes to a person, a size-only one to another repair
    repaired = env.image("finals", f"{shot.sid}_final_repair1")
    env.record({"shot_id": shot.sid, "phase": "repair", "status": "ok", "root": shot.file, "file": repaired,
                "provider": "gemini", "cost_usd": 0.134})
    check = env.step(shot.id, "check", repaired, status="queued")
    with closing(db.connect()) as conn:
        step = next(s for s in db.steps_for(conn, shot.id) if s["id"] == check)
        job = db.get_job(conn, shot.id)
        assert Worker(db.connect)._decide(conn, step, job, COMPOSITE) == ("needs_person", PERSON, None)
        assert Worker(db.connect)._decide(conn, step, job, SIZE_ONLY) == ("fixing", None, ("repair", None, "logo_size"))
    assert "composite" not in [s["kind"] for s in steps(shot.id)] and FakeVision.made == 0


def test_studio_never_approves_or_exports_a_sublimation_composite(env, client):
    """A composite of a sublimation shot that somehow passed its check is the studio's 409 on approve and export, with
    the review left as it was; the same composite of a puff-print shot is approved."""
    anchor = env.final(TEE_PLAIN)
    for answers, cleared in ((SUBLIMATED, False), (PUFF, True)):
        shot = env.final(answers, review="needs_person", result=logo_result(["logo_text"]), size=(820, 1025))
        placed = env.image("finals", f"{shot.sid}_final_logo-s1", size=(820, 1025))
        env.record({"shot_id": shot.sid, "provider": "local", "phase": "finish", "op": "composite", "status": "ok",
                    "file": placed, "source": anchor.file, "root": placed, "cost_usd": 0.0,
                    "composite": {"artwork": ART, "placement": "centre chest"}})
        env.step(shot.id, "composite", anchor.file, placed)
        env.step(shot.id, "check", placed, placed, result=logo_result())
        with closing(db.connect()) as conn:
            db.set_review(conn, shot.id, "ready")
        item = client.get(f"/api/reviews/{shot.id}").json()
        assert item["latest"] == placed and item["actions"]["approve"] is cleared, answers["technique"]
        if cleared:
            assert post(client, shot.id, "approve").status_code == 200
            continue
        assert item["logo_note"] == LOGO_REFUSED["error"]
        r = post(client, shot.id, "approve", {"note": "looks fine"})
        assert (r.status_code, r.json()) == (409, LOGO_REFUSED)
        env.record({"event": "approved", "file": placed, "shot_id": shot.sid, "by": "user", "note": "cli"})
        r = client.post(f"/api/library/{shot.id}/export", json={"pdf": False})
        assert (r.status_code, r.json()) == (409, LOGO_REFUSED)
        with closing(db.connect()) as conn:
            assert db.get_job(conn, shot.id)["review"] == "ready"
        assert not (ROOT / "out" / "export" / shot.sid).exists()


# --- F1: an unknown shoulder is left out of the checklist ------------------------------------------------------------
def test_unknown_shoulder_left_out_of_the_checklist():
    def checklist(answers):
        return compile_spec(build_spec(answers)).qa

    for cid, fabric in (("tee-graphic", "heavyweight-jersey"), ("tee-long-sleeve", "heavyweight-jersey"),
                        ("jersey-soccer", "sublimated-polyester"), ("jacket-bomber", "nylon-twill")):
        qa = checklist({**TEE_PLAIN, "catalogue": cid, "fabric": fabric})
        assert not [line for line in qa if "unknown" in line.lower() or line.startswith("Shoulder seam")], (cid, qa)
    assert "Shoulder seam matches the fit (dropped)" in checklist({**TEE_PLAIN, "catalogue": "tee-boxy"})
    # the hoodies keep their confirmed shoulder's line; the full-zip's is unknown, so it has none (the snapshot's
    # second named exception, tests/test_hoodie_snapshot.py)
    hoodie = {"purpose": "website", "colour": "washed-black", "gsm": 450, "recipe": "packshot-front",
              "decoration": "none"}
    assert "Shoulder seam matches the fit (set-in)" in checklist({**hoodie, "catalogue": "pullover-classic"})
    zipped = checklist({**hoodie, "catalogue": "zip"})
    assert not [line for line in zipped if "unknown" in line.lower() or line.startswith("Shoulder seam")], zipped
    ids = [i["id"] for i in load_json("brand/qa_checklist.json")["items"]]
    assert "shoulder" in ids and not [i for i in ids if i.startswith("shoulder_")]  # one rule for every style
