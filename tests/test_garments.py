"""Garment kinds (plan 5): every catalogue names a kind, and brand/garment_kinds.json holds each kind's wording."""
from __future__ import annotations

import copy
import json
import re

import pytest

from pipeline import compile as compiler
from pipeline import garments, logo, qa
from pipeline.garments import CATALOGUE_DIR, CompileError, catalogues, kind_of, kinds, load_catalogue
from pipeline.specs import build_spec

KIND_KEYS = {"label", "noun", "plural", "fabric_fallback", "texture", "construction_keys", "checklist_tags",
             "repair_codes", "negatives", "ref_roles", "segment", "logo", "creases", "alt_weight", "recipes", "brain",
             "drawing"}
SEGMENT_KEYS = {"subject", "worn", "parts", "worn_excludes"}
LOGO_KEYS = {"scale_measure", "scale_words", "assumed_cm", "panel", "occluders", "front_placements"}


def _brand(name: str) -> dict:
    return json.loads((garments.ROOT / "brand" / name).read_text(encoding="utf-8"))


def test_every_catalogue_has_a_known_kind():
    paths = sorted(CATALOGUE_DIR.glob("*.json"))
    assert paths
    for path in paths:
        assert kind_of(load_catalogue(path.stem))["id"] in kinds(), path.name
    for name in ("pullover-classic", "pullover-oversized", "pullover-boxy", "zip"):
        assert kind_of(load_catalogue(name))["id"] == "hoodie", name


def test_unknown_kind_refused():
    with pytest.raises(CompileError, match="unknown garment kind"):
        kind_of({"id": "x", "kind": "cape"})
    with pytest.raises(CompileError, match="unknown garment kind"):
        kind_of({"id": "x"})  # no kind at all


def test_unknown_catalogue_refused():
    with pytest.raises(CompileError, match="unknown catalogue entry 'no-such-style'"):
        load_catalogue("no-such-style")
    with pytest.raises(CompileError, match="unknown catalogue entry"):
        load_catalogue("../brand/brand")  # an id is a file name in catalogue/, never a path


def test_kind_schema():
    repair_codes = _brand("repairs.json")["codes"]
    recipes = _brand("recipes.json")["recipes"]
    assert kinds()
    for kid, kind in kinds().items():
        assert KIND_KEYS <= set(kind), kid
        assert SEGMENT_KEYS <= set(kind["segment"]), kid
        assert LOGO_KEYS <= set(kind["logo"]), kid
        assert {"anchor", "layout"} <= set(kind["ref_roles"]), kid
        assert "rule_example" in kind["brain"], kid
        assert all(code in repair_codes for code in kind["repair_codes"]), kid
        assert all(rid in recipes for rid in kind["recipes"]), kid


def test_hoodie_kind_equals_todays_code():
    # The values Tasks 2 and 3 moved out of the code (reference roles, segmentation target, negatives, creases, fabric
    # fallback, construction order, the recipe parts, the assumed chest width and the front placements), pinned as
    # literals. The snapshot keeps the strings.
    hoodie = kinds()["hoodie"]
    assert hoodie["ref_roles"] == {
        "anchor": "the exact garment; match colour, rib width and hood shape",
        "layout": ("a rough layout sketch; use only its framing and pose, and take every seam, the shoulder "
                   "construction, drawcords and all other garment details from the text, not from this sketch"),
    }
    assert qa.segment_target(hoodie, True) == (
        "the hoodie the person is wearing, each part as a separate entry: (1) body including hood and kangaroo pocket, "
        "(2) left sleeve including cuff, (3) right sleeve including cuff; fabric only, excluding skin, hands, face, "
        "hair, trousers and background")
    assert qa.segment_target(hoodie, False) == (
        "the hoodie, each part as a separate entry: (1) body including hood and kangaroo pocket, (2) left sleeve "
        "including cuff, (3) right sleeve including cuff; fabric only, excluding the background and the floor shadow")
    assert hoodie["negatives"] == ["unintended text, letters or logos", "extra, missing or uneven drawcords",
                                   "extra or fused fingers", "thin T-shirt-like fabric on heavy GSM"]
    assert hoodie["creases"] == "Natural creases at the elbows and pocket."
    assert hoodie["fabric_fallback"] == "cotton-rich fleece" and hoodie["texture"] == "fleece"
    assert hoodie["noun"] == "hoodie"
    assert hoodie["construction_keys"] == ["zip", "hood", "drawcords", "pockets", "cuffs_hem", "seams"]
    assert hoodie["checklist_tags"] == ["hoodie"]
    assert hoodie["logo"]["assumed_cm"] == 60
    assert hoodie["logo"]["front_placements"] == ["left chest", "centre chest"]
    assert hoodie["recipes"] == {
        "packshot-front": {"must_show": ["both drawcords with metal aglets", "the pocket openings",
                                         "rib cuffs and hem"]},
        "packshot-back": {"must_show": ["the hood's centre seam", "the full back panel", "rib cuffs and hem"]},
        "on-model-front": {"must_show": ["the shoulder seams", "both drawcords"],
                           "pose": "standing, one hand in a front pocket"},
        "on-model-back": {"must_show": ["the full back panel", "the hood"]},
        "flat-lay": {"must_show": ["both drawcords with metal aglets", "the pocket openings", "rib cuffs and hem"]},
    }


def test_catalogues_ordered_by_kind():
    # the kinds' order (hoodie, tee, jacket, jersey), then the file name
    assert list(catalogues()) == ["pullover-boxy", "pullover-classic", "pullover-oversized", "zip",
                                  "tee-boxy", "tee-graphic", "tee-long-sleeve",
                                  "jacket-bomber", "jacket-varsity", "jacket-work",
                                  "jersey-basketball", "jersey-rugby", "jersey-soccer"]


def test_kinds_and_catalogues_read_their_paths_on_every_call(monkeypatch, tmp_path):
    (tmp_path / "kinds.json").write_text(json.dumps({"kinds": {"b": {}, "a": {}}}), encoding="utf-8")
    folder = tmp_path / "catalogue"
    folder.mkdir()
    for name, kind in (("x-one", "a"), ("w-two", "b"), ("y-three", "a")):
        (folder / f"{name}.json").write_text(json.dumps({"id": name, "kind": kind}), encoding="utf-8")
    monkeypatch.setattr(garments, "KINDS_PATH", tmp_path / "kinds.json")
    monkeypatch.setattr(garments, "CATALOGUE_DIR", folder)
    assert list(kinds()) == ["b", "a"]  # file order
    assert list(catalogues()) == ["w-two", "x-one", "y-three"]  # kind order, then file name
    assert garments.kind_for_spec({"shot": {"garment": {"catalogue": "y-three"}}}) == {"id": "a"}


def test_compile_names_still_importable():
    assert compiler.CompileError is CompileError
    assert compiler.is_missing is garments.is_missing
    assert compiler.is_missing("TODO: later") and compiler.is_missing(None) and not compiler.is_missing("set-in")


# --- Task 2: compile, specs and qa read the kind --------------------------------------------------------------------
OVERSIZED = {"catalogue": "pullover-oversized", "colour": "washed-black", "gsm": 450, "recipe": "packshot-front",
             "decoration": "none"}
ON_MODEL = {**OVERSIZED, "recipe": "on-model-front", "cast": "Maya", "scene": "warm-studio"}


def _patched(monkeypatch, **changes) -> dict:
    """garments.kinds() returns a copy of the hoodie kind with these top-level changes."""
    kind = copy.deepcopy(kinds()["hoodie"])
    kind.update(changes)
    monkeypatch.setattr(garments, "kinds", lambda: {"hoodie": kind})
    return kind


def test_compile_reads_the_kind(monkeypatch):
    kind = _patched(monkeypatch, creases="ZZ creases.", negatives=["zz neg"], fabric_fallback="zz cloth")
    kind["ref_roles"]["anchor"] = "zz role"
    packshot = compiler.compile_spec(build_spec(OVERSIZED))
    assert "450 GSM zz cloth" in packshot.prompts["paragraph"] and "450 GSM zz cloth" in packshot.prompts["flux_json"]
    assert packshot.negatives[-1] == "zz neg"
    assert packshot.refs[0] == {"path": "refs/anchors/pullover-oversized_washed-black_450_front.png", "role": "zz role"}
    assert "Image 1 is zz role." in packshot.prompts["paragraph"]
    assert "ZZ creases." not in packshot.prompts["paragraph"]  # creases only on a model
    worn = compiler.compile_spec(build_spec(ON_MODEL))
    assert "ZZ creases." in worn.prompts["paragraph"]


def test_weight_phrase_without_any_fabric(monkeypatch):
    _patched(monkeypatch, fabric_fallback="")
    c = compiler.compile_spec(build_spec(OVERSIZED))
    assert "in 450 GSM: oversized boxy fit" in c.prompts["paragraph"]
    assert ", 450 GSM, oversized boxy fit" in c.prompts["flux_json"]


def test_recipe_parts_come_from_the_kind(monkeypatch):
    kind = _patched(monkeypatch, noun="zzgarment")
    kind["recipes"]["packshot-front"]["must_show"] = ["zz part"]
    shot = build_spec(OVERSIZED)["shot"]
    assert shot["must_show"][0] == "zz part"
    assert "zzgarment" in shot["purpose"]


def test_recipe_words_fill_every_text_field(monkeypatch):
    from pipeline.specs import recipe_for

    kind = _patched(monkeypatch, noun="zzgarment", texture="zzweave")
    closeup = recipe_for("decoration-closeup", kind)
    assert closeup["purpose"].endswith("the surrounding zzweave")
    assert closeup["must_show"] == ["the decoration crisp and fully in frame", "the zzweave texture around it"]
    assert "zzweave" in recipe_for("packshot-front", kind)["lighting"]
    assert recipe_for("on-model-front", kind)["pose"] == "standing, one hand in a front pocket"
    kind["recipes"] = {}
    assert recipe_for("on-model-front", kind)["pose"] == "standing relaxed, arms at the sides"
    assert recipe_for("flat-lay", kind)["must_show"] == []
    assert garments.fill_words("a {garment} in {texture}, {other}", kind) == "a zzgarment in zzweave, {other}"


def test_checklist_tags_filter_items(monkeypatch):
    _patched(monkeypatch, checklist_tags=[])
    qa_lines = compiler.compile_spec(build_spec(OVERSIZED)).qa
    assert not any(q.startswith("Two drawcords") for q in qa_lines)
    assert "Kangaroo pocket openings symmetrical, attached at the hem" in qa_lines
    assert any(q.startswith("Drape matches 450 GSM") for q in qa_lines)


def test_checklist_tags():
    hoodie = kinds()["hoodie"]
    assert garments.checklist_tags(load_catalogue("pullover-oversized"), hoodie) == {"hoodie", "pullover", "gsm"}
    assert garments.checklist_tags(load_catalogue("zip"), hoodie) == {"hoodie", "zip", "gsm"}
    assert garments.checklist_tags({"fabric_options": {}}, {"checklist_tags": ["tee"]}) == {"tee", "fabric"}


def test_construction_parts():
    kind = {"construction_keys": ["zip", "hood", "pockets", "seams"]}
    cat = {"construction": {"zip": {"type": "metal zip", "finish": "TODO"}, "hood": "TODO: later", "pockets": None,
                            "seams": "coverstitched seams"}}
    assert garments.construction_parts(cat, kind) == ["metal zip", "coverstitched seams"]
    cat["construction"]["zip"]["finish"] = "nickel"
    assert garments.construction_parts(cat, kind)[0] == "metal zip, nickel finish"
    cat["construction"]["zip"] = {"type": "TODO: confirm"}
    assert garments.construction_parts(cat, kind) == ["coverstitched seams"]  # an unconfirmed part never reaches a prompt


def test_segment_target_from_kind():
    snap = json.loads((garments.ROOT / "tests" / "snapshots" / "hoodie.json").read_text(encoding="utf-8"))
    assert qa.segment_target(kinds()["hoodie"], True) == snap["segment"]["on_model"]
    assert qa.segment_target(kinds()["hoodie"], False) == snap["segment"]["packshot"]


def test_kind_for_image_needs_a_logged_shot(monkeypatch, tmp_path):
    from pipeline import ledger

    monkeypatch.setattr(ledger, "find", lambda image: None)
    with pytest.raises(CompileError, match=re.escape("zz-test-nolog.png: no logged shot")):
        garments.kind_for_image(tmp_path / "zz-test-nolog.png")
    monkeypatch.setattr(ledger, "find", lambda image: {"shot_id": "zz-no-such-shot"})
    with pytest.raises(CompileError, match="no logged shot"):  # logged, but its spec is gone
        garments.kind_for_image(tmp_path / "zz-test-nolog.png")
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(build_spec(OVERSIZED)), encoding="utf-8")
    monkeypatch.setattr(qa, "spec_path", lambda shot_id: spec)
    assert garments.kind_for_image(tmp_path / "zz-test-nolog.png")["id"] == "hoodie"


def test_cached_mask_needs_no_ledger(monkeypatch, tmp_path):
    from pipeline import ledger
    from PIL import Image

    def boom(image):
        raise AssertionError("a cached mask must not look the image up")

    monkeypatch.setattr(ledger, "find", boom)
    monkeypatch.setattr(qa, "MASK_CACHE", tmp_path)
    (tmp_path / "zz-test-cached.json").write_text('{"polygons": [[[0, 0], [3, 0], [3, 3], [0, 3]]]}')
    image = tmp_path / "img" / "zz-test-cached.png"
    image.parent.mkdir()
    Image.new("RGB", (4, 4)).save(image)
    assert qa.garment_mask(image, True)[1] == "vision (cached)"


# --- Task 3: logo, repair, finish and worker read the kind ---------------------------------------------------------
CLASSIC_LOGO = {"catalogue": "pullover-classic", "colour": "washed-black", "gsm": 450, "recipe": "packshot-front",
                "decoration": "design", "design": "oakmere-athletic", "technique": "3D puff embroidery",
                "placement": "left chest", "size_cm": 9}


class _GeometryVision:
    """Records the geometry prompt; spends nothing."""
    name, model, prompts = "gemini", "fake-vision", []

    def estimate(self) -> dict:
        return {"cost_usd": 0.0}

    def _ask(self, image, prompt):
        _GeometryVision.prompts.append(prompt)
        return {"centre": [500, 400], "torso_box": [300, 250, 800, 750], "occluders": []}, 0.0, {}, (100, 100)


def test_logo_prompts_read_the_kind(monkeypatch, tmp_path):
    from pipeline import ledger
    import pipeline.providers.vision as vision_mod

    kind = _patched(monkeypatch, noun="zzgarment")
    kind["logo"].update(panel="zz panel", occluders="zz things")
    deco = {"type": "screen print", "placement": "left chest"}
    assert logo.locate_target(kind, deco).endswith("of the zzgarment")
    assert logo.locate_target(kind, deco) == "the screen print logo or graphic on the left chest of the zzgarment"
    prompt = logo.geometry_prompt(kind, "left chest")
    assert prompt.startswith("This is a zzgarment.")
    assert "zz panel" in prompt and "such as zz things" in prompt
    assert "the centre of the left chest print area" in prompt
    assert logo.geometry_prompt({**kind, "noun": "overshirt"}, "left chest").startswith("This is an overshirt.")

    # placement_geometry keeps its (image, placement) signature and finds the kind from the logged shot
    spec = tmp_path / "spec.json"
    spec.write_text(json.dumps(build_spec(OVERSIZED)), encoding="utf-8")
    monkeypatch.setattr(qa, "spec_path", lambda shot_id: spec)
    monkeypatch.setattr(ledger, "find", lambda image: {"shot_id": "zz-test-shot", "file": "out/finals/x.png"})
    monkeypatch.setattr(ledger, "logged_call", lambda base, estimate, fn: fn())
    monkeypatch.setattr(ledger, "record", lambda entry: entry)
    monkeypatch.setattr(vision_mod, "GeminiVision", _GeometryVision)
    _GeometryVision.prompts = []
    logo.placement_geometry(tmp_path / "zz-test-geo.png", "centre chest")
    assert _GeometryVision.prompts == [logo.geometry_prompt(kind, "centre chest")]

    # an unlogged image has no kind: refused before the vision call
    monkeypatch.setattr(ledger, "find", lambda image: None)
    with pytest.raises(CompileError, match="no logged shot"):
        logo.placement_geometry(tmp_path / "zz-test-geo.png", "centre chest")
    assert len(_GeometryVision.prompts) == 1


def test_logo_scale_reads_the_kind(monkeypatch):
    from pipeline.repair import repair_prompt

    hoodie = kinds()["hoodie"]
    oversized, classic = load_catalogue("pullover-oversized"), load_catalogue("pullover-classic")
    assert garments.logo_scale(oversized, hoodie) == (60.0, False)  # the catalogue's chest width
    assert garments.logo_scale(classic, hoodie) == (60.0, True)  # TODO in the catalogue: the kind's assumed width
    assert all(type(garments.logo_scale(cat, hoodie)[0]) is float for cat in (oversized, classic))
    prompt, _ = repair_prompt("logo_size", build_spec(CLASSIC_LOGO))
    assert "about 9 cm wide, which is about 15% of the chest width," in prompt

    kind = _patched(monkeypatch)
    kind["logo"].update(assumed_cm=55, scale_words="zz width")
    assert garments.logo_scale(classic, kind) == (55.0, True)
    assert type(garments.logo_scale(classic, kind)[0]) is float
    prompt, _ = repair_prompt("logo_size", build_spec(CLASSIC_LOGO))
    assert "about 16% of the zz width," in prompt  # 9 / 55
    kind["logo"]["scale_measure"] = "zz_measure"  # a measure the catalogue does not have: assumed
    assert garments.logo_scale(oversized, kind) == (55.0, True)


def test_construction_fill():
    kind = {"construction_keys": ["zip", "collar", "trims"]}
    cat = {"construction": {"zip": {"type": "metal zip"}, "collar": "rib collar", "trims": "TODO: confirm",
                            "cuffs": "rib cuffs", "pockets": None}}
    assert garments.construction_fill(cat, kind) == {"collar": "rib collar", "cuffs": "rib cuffs"}
    assert garments.construction_fill({}, kind) == {}


def test_alt_text_and_front_placements_read_the_kind(monkeypatch):
    from pipeline import finish
    from studio import worker

    packshot = build_spec({**OVERSIZED, "decoration": "design", "design": "oakmere-athletic",
                           "technique": "3D puff embroidery", "placement": "centre chest", "size_cm": 22})
    assert worker.front_packshot(packshot) is True
    kind = _patched(monkeypatch)
    kind["alt_weight"]["gsm"] = "{gsm} zz"
    assert finish.alt_text(build_spec(OVERSIZED)) == "Washed Black oversized pullover hoodie in 450 zz"
    kind["logo"]["front_placements"] = ["left chest"]
    assert worker.front_packshot(packshot) is False
    assert not hasattr(worker, "FRONT_PLACEMENTS") and not hasattr(logo, "ASSUMED_CHEST_WIDTH_CM")


# --- Task 4: the studio follows the kind (change codes, needs, rule scopes) ----------------------------------------
ZIP = {**OVERSIZED, "catalogue": "zip"}
CLASSIC = {**OVERSIZED, "catalogue": "pullover-classic"}
ZIP_ON_MODEL = {**ZIP, "recipe": "on-model-front", "cast": "Maya", "scene": "warm-studio"}


def _snapshot() -> dict:
    return json.loads((garments.ROOT / "tests" / "snapshots" / "hoodie.json").read_text(encoding="utf-8"))


def test_code_applies_needs_a_confirmed_part():
    codes = _brand("repairs.json")["codes"]
    oversized, zipped = load_catalogue("pullover-oversized"), load_catalogue("zip")
    assert codes["zip"]["needs"] == "zip" and codes["shoulder_seam"]["needs"] == "shoulder"
    assert garments.code_applies("zip", codes["zip"], zipped)
    assert not garments.code_applies("zip", codes["zip"], oversized)  # construction "zip": null
    assert garments.code_applies("shoulder_seam", codes["shoulder_seam"], oversized)  # top-level "shoulder"
    assert not garments.code_applies("shoulder_seam", codes["shoulder_seam"], zipped)  # "TODO: set-in or dropped"
    assert garments.code_applies("hands", codes["hands"], zipped)  # no needs: always
    assert not garments.code_applies("zip", codes["zip"], {**zipped, "construction": {"zip": {"type": "TODO"}}})
    assert not garments.code_applies("hood_shape", codes["hood_shape"], {"construction": {}})  # neither place


def test_change_codes_follow_kind_and_needs(monkeypatch, tmp_path):
    from pipeline.repair import repair_prompt
    from studio import library

    snap = _snapshot()
    for name, spec in snap["specs"].items():
        want = snap["change_codes"][name]
        if spec["shot"]["garment"]["catalogue"] == "zip":  # the plan's one named exception
            want = [c for c in want if c != "shoulder_seam"]
        assert library.change_codes(spec) == want, name

    zipped, pullover, classic = build_spec(ZIP), build_spec(OVERSIZED), build_spec(CLASSIC)
    assert "zip" in library.change_codes(zipped) and "zip" not in library.change_codes(pullover)
    assert "shoulder_seam" not in library.change_codes(zipped)
    assert "shoulder_seam" in library.change_codes(pullover) and "shoulder_seam" in library.change_codes(classic)
    assert library.change_codes({"shot": {"garment": {"catalogue": "no-such-style"}}}) == []

    with pytest.raises(SystemExit, match="error: shoulder_seam needs the style's shoulder, which is not confirmed"):
        repair_prompt("shoulder_seam", zipped)
    with pytest.raises(SystemExit, match="error: zip needs the style's zip, which is not confirmed"):
        repair_prompt("zip", pullover)

    # the kind's repair_codes decide, in their order
    kind = _patched(monkeypatch, repair_codes=["hands", "rib_width", "drape_too_thin"])
    assert library.change_codes(build_spec(ON_MODEL)) == ["hands", "rib_width"]
    assert kind["repair_codes"] == ["hands", "rib_width", "drape_too_thin"]


class _ReviewBrain:
    """Fails one checklist line with one code; passes the rest."""

    def __init__(self, line_start: str, code: str):
        self.line_start, self.code, self.calls, self.prompts = line_start, code, [], []

    def ask_json(self, task, prompt, schema, images=(), user="owner"):
        from types import SimpleNamespace

        self.calls.append(schema)
        self.prompts.append(prompt)
        texts = schema["properties"]["lines"]["items"]["properties"]["text"]["enum"]
        bad = lambda t: t.startswith(self.line_start)  # noqa: E731
        return SimpleNamespace(data={"lines": [{"text": t, "ok": not bad(t), "code": self.code if bad(t) else None,
                                                "note": "seen"} for t in texts]}, provider="fake", fallback=False)


def _checks_env(monkeypatch, tmp_path, answers: dict, brain) -> tuple[dict, list]:
    from pipeline import ledger
    from studio import review

    spec = build_spec(answers)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    image = garments.ROOT / "out" / "finals" / "zz-test-kind_final.jpg"  # never opened: every check is a fake
    rows = [{"status": "ok", "shot_id": spec["shot"]["shot_id"], "phase": "final",
             "file": f"out/finals/{image.name}", "tier": "standard"}]
    monkeypatch.setattr(ledger, "entries", lambda: rows)
    monkeypatch.setattr(ledger, "record", lambda e: rows.append(e) or e)
    monkeypatch.setattr(qa, "spec_path", lambda shot_id: path)
    monkeypatch.setattr(qa, "colour_check", lambda *a: {"result": "pass", "code": None, "mask_source": "fake"})
    monkeypatch.setattr(qa, "stray_text_check", lambda *a: {"result": "pass", "code": None, "found": [], "stray": []})
    monkeypatch.setattr(review, "get_brain", lambda user, fast=False: brain)
    return review.run_checks(image, spec["shot"]["shot_id"], "owner"), rows


def test_unmet_code_from_the_check_is_never_repaired(monkeypatch, tmp_path):
    # a zip shot: the brain blames a line on shoulder_seam, which needs a confirmed shoulder (the zip's shoulder is
    # unknown, so its checklist has no shoulder line since plan 5 Task 7: the rib line carries the fault here)
    brain = _ReviewBrain("Rib cuffs", "shoulder_seam")
    r, rows = _checks_env(monkeypatch, tmp_path, ZIP, brain)
    (line,) = [x for x in r["visual"]["lines"] if x["text"].startswith("Rib cuffs")]
    assert line["ok"] is False and line["code"] is None  # the fault stands; its code is dropped
    assert "shoulder_seam" in [c for alt in brain.calls[0]["properties"]["lines"]["items"]["properties"]["code"]
                               ["anyOf"] for c in alt.get("enum", [])]  # the brain's list stays kind-wide
    assert r["codes"] == [] and r["complete"] is False and (r["next"], r["next_code"]) == ("flag", None)
    assert [e["next"] for e in rows if e.get("event") == "qa"] == ["flag"]

    # the same fault on an oversized shot keeps its code and is repaired
    r, _ = _checks_env(monkeypatch, tmp_path, OVERSIZED, _ReviewBrain("Shoulder seam", "shoulder_seam"))
    assert r["codes"] == ["shoulder_seam"] and (r["next"], r["next_code"]) == ("repair", "shoulder_seam")


def test_unmet_code_gets_its_own_plain_reason(monkeypatch, tmp_path):
    """A known code whose `needs` the style lacks is not "a fault that matches no known reason code": the review says
    the flag does not apply to this style. A fault with no code at all keeps the old words."""
    from studio import review

    brain = _ReviewBrain("Rib cuffs", "shoulder_seam")
    r, _ = _checks_env(monkeypatch, tmp_path, ZIP, brain)  # the zip's shoulder is not confirmed
    assert r["reason"] == review.NOT_FOR_STYLE == "The AI flagged something that doesn't apply to this style."
    assert r["complete"] is False and r["next"] == "flag" and r["codes"] == []
    brain = _ReviewBrain("Rib cuffs", "no_such_code")
    r, _ = _checks_env(monkeypatch, tmp_path, ZIP, brain)  # an unknown code: dropped by the brain task
    assert r["reason"] == "The AI visual review found a fault that matches no known reason code."
    both = {"lines": [{"ok": False, "code": None, "unmet_code": "zip"}, {"ok": False, "code": None}]}
    assert review._incomplete({"result": "pass"}, both) == (
        "The AI visual review found a fault that matches no known reason code.")  # one line has no code at all


def test_run_checks_asks_in_the_kind_words(monkeypatch, tmp_path):
    """The live path passes the shot's kind: a hoodie's review prompt names the hoodie and offers the kind's codes."""
    brain = _ReviewBrain("zz no line", "hands")
    _checks_env(monkeypatch, tmp_path, OVERSIZED, brain)
    (prompt,) = brain.prompts
    assert prompt.startswith("Look at this hoodie image and judge each checklist line")
    assert "not against what hoodies usually look like" in prompt
    assert prompt.endswith("Reason codes: " + ", ".join(kinds()["hoodie"]["repair_codes"]))


def test_kind_scope_reaches_only_its_kind(monkeypatch, tmp_path):
    from pipeline import specs

    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"rules": [{"status": "active", "applies_to": "hoodie",
                                            "prompt_text": "The hem sits level all the way around the body."}]}),
                     encoding="utf-8")
    monkeypatch.setattr(compiler, "RULES_PATH", rules)
    paragraph = compiler.compile_spec(build_spec(OVERSIZED)).prompts["paragraph"]
    assert "The hem sits level all the way around the body." in paragraph
    assert specs.longest_prompt_words("hoodie") == specs.longest_prompt_words("all") > 0
    assert specs.longest_prompt_words("hoodie") >= specs.longest_prompt_words("zip")
    rules.write_text(json.dumps({"rules": [{"status": "active", "applies_to": "tee",
                                            "prompt_text": "The hem sits level all the way around the body."}]}),
                     encoding="utf-8")
    assert "The hem sits level" not in compiler.compile_spec(build_spec(OVERSIZED)).prompts["paragraph"]
    # the tee half: a hoodie rule reaches no tee, jacket or jersey; a tee rule reaches the tees only
    rule = {"status": "active", "applies_to": "hoodie", "prompt_text": "The hem sits level all the way around the body."}
    rules.write_text(json.dumps({"rules": [rule]}), encoding="utf-8")
    for cid, fabric in (("tee-boxy", "heavyweight-jersey"), ("jacket-work", "cotton-canvas"),
                        ("jersey-rugby", "rugby-knit")):
        answers = {"catalogue": cid, "colour": "washed-black", "fabric": fabric, "recipe": "packshot-front",
                   "decoration": "none"}
        assert "The hem sits level" not in compiler.compile_spec(build_spec(answers)).prompts["paragraph"], cid
        rules.write_text(json.dumps({"rules": [{**rule, "applies_to": kind_of(load_catalogue(cid))["id"]}]}),
                         encoding="utf-8")
        assert "The hem sits level" in compiler.compile_spec(build_spec(answers)).prompts["paragraph"], cid
        rules.write_text(json.dumps({"rules": [rule]}), encoding="utf-8")


def _qa_cli(monkeypatch, tmp_path, answers: dict, *fail: str) -> tuple[int, list[str], list]:
    import dotenv

    from pipeline import ledger

    spec = build_spec(answers)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    image = garments.ROOT / "out" / "finals" / "zz-test-cli_final.jpg"
    rows = [{"status": "ok", "shot_id": spec["shot"]["shot_id"], "phase": "final", "file": f"out/finals/{image.name}"}]
    calls = []
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(ledger, "entries", lambda: rows)
    monkeypatch.setattr(ledger, "record", lambda e: rows.append(e) or e)
    monkeypatch.setattr(qa, "spec_path", lambda shot_id: path)
    monkeypatch.setattr(qa, "colour_check", lambda *a: calls.append("colour") or pytest.fail("colour check ran"))
    monkeypatch.setattr(qa.shutil, "move", lambda src, dest: pytest.fail("moved"))
    code = qa.main([str(image), "--fail", *fail])
    return code, rows[1:], calls


def test_qa_cli_refuses_codes_of_another_kind(monkeypatch, tmp_path, capsys):
    _patched(monkeypatch, repair_codes=[c for c in kinds()["hoodie"]["repair_codes"] if c != "zip"])
    code, recorded, calls = _qa_cli(monkeypatch, tmp_path, ZIP, "zip")
    assert code == 2 and recorded == [] and calls == []
    assert capsys.readouterr().out.splitlines() == ["error: reason codes not used for this garment: ['zip']"]


def test_qa_cli_refuses_unmet_codes(monkeypatch, tmp_path, capsys):
    code, recorded, calls = _qa_cli(monkeypatch, tmp_path, ZIP, "rib_width", "shoulder_seam")
    assert code == 2 and recorded == [] and calls == []
    assert capsys.readouterr().out.splitlines() == ["error: reason codes not used for this garment: ['shoulder_seam']"]
    code, recorded, calls = _qa_cli(monkeypatch, tmp_path, ZIP, "nope")
    assert code == 2 and recorded == [] and calls == []
    assert capsys.readouterr().out.splitlines() == ["error: unknown reason codes ['nope']"]


def test_code_words_from_data():
    from studio import library

    assert library.code_words("drawcord_shape") == "the drawcords"
    assert library.code_words("zz_new") == "zz new" and library.code_words(None) is None
    assert library.change_label("drawcord_shape") == "Fix the drawcords"
    assert not hasattr(library, "CODE_WORDS")
    words = {c: r["words"] for c, r in _brand("repairs.json")["codes"].items()}
    assert {c: words[c] for c in _snapshot()["code_words"]} == _snapshot()["code_words"]  # as library.CODE_WORDS had them
    assert all(isinstance(w, str) and w for w in words.values())  # and every later code has its words too


def test_article_is_public():
    assert garments.article("oversized") == "an" and garments.article("85mm") == "an"
    assert garments.article("50mm") == "a" and garments.article("hoodie") == "a"
    assert not hasattr(compiler, "_a") and not hasattr(logo, "_a")
