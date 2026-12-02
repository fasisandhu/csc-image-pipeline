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
        assert kind_of(load_catalogue(path.stem))["id"] == "hoodie", path.name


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
    assert list(catalogues()) == ["pullover-classic", "pullover-oversized", "zip"]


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
    Image.new("L", (4, 4), 255).save(tmp_path / "zz-test-cached.png")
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
