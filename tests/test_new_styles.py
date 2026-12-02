"""Plan 5, Task 6: the boxy pullover, the three tees, the three jackets and the three jerseys (soccer, rugby and
basketball), all from cutsewclub.com. Every new style compiles inside the word range with no unconfirmed fact in a
prompt, no hoodie part reaches a tee, jacket or jersey, and ids and anchors never collide."""
from __future__ import annotations

import json
import re
from pathlib import Path
from types import SimpleNamespace

import pytest

from pipeline import compile as compiler
from pipeline import garments, logo, qa, repair
from pipeline.compile import WORD_RANGE, compile_spec, load_json
from pipeline.garments import (UNCONFIRMED_NOTE, catalogues, kind_of, kinds, load_catalogue, prompt_gaps, style_info,
                               weight_key, weight_options)
from pipeline.specs import build_spec, load_recipes, shot_id_for
from studio import library
from studio.tasks import visual_review

from test_app import client, isolated  # noqa: F401  (fixtures)

RULE_FREE_MAX = 190
NEW_STYLES = ("pullover-boxy", "tee-boxy", "tee-graphic", "tee-long-sleeve", "jacket-varsity", "jacket-work",
              "jacket-bomber", "jersey-soccer", "jersey-rugby", "jersey-basketball")
OTHER_KINDS = ("tee", "jacket", "jersey")
TECHNIQUES = {"flat embroidery", "3D puff embroidery", "screen print", "puff print", "sublimation"}
HOODIE_WORDS = re.compile(r"(?i)\b(hoodies?|hoods?|drawcords?|kangaroo|fleece|aglets?|pullovers?)\b")
HOODIE_CODES = {"drawcord_shape", "drawcord_count", "rib_width", "pocket_shape", "hood_shape", "zip"}
LEAK = re.compile(r"TODO|confirm", re.I)
POCKET = re.compile(r"(?i)\bpockets?\b")


def _num(v) -> bool:
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def _words(text) -> int:
    return len(str(text or "").split())


def combos(only: tuple[str, ...] | None = None):
    """Answers for every recipe x weight x {plain, each placement with a numeric maximum} x scene of every catalogue
    (or the named ones), with the longest cast description, palette colour name, design text and technique."""
    data = load_recipes()
    cast_kit, palette = load_json("brand/cast.json")["cast"], load_json("brand/palette.json")["colours"]
    cast = max(cast_kit, key=lambda k: _words(cast_kit[k]["description"]))
    colour = max(palette, key=lambda k: _words(palette[k]["name"]))
    designs = load_json("brand/designs/designs.json")["designs"]
    design = max(designs, key=lambda d: _words(d.get("text")))["id"]
    for cid, cat in catalogues().items():
        if only is not None and cid not in only:
            continue
        # the technique whose prompt wording (brand/techniques.json) is longest, as specs.longest_answers picks it
        technique = max(cat["decoration_types"], key=lambda t: _words(garments.technique(t)["prompt"]))
        for rid, recipe in data["recipes"].items():
            for option in weight_options(cat):
                base = {"catalogue": cid, "colour": colour, weight_key(cat): option["value"], "recipe": rid}
                decos = [] if recipe.get("requires_decoration") else [{"decoration": "none"}]
                decos += [{"decoration": "design", "design": design, "technique": technique, "placement": p,
                           "size_cm": cat["decoration_placements"][p]["max_cm"]}
                          for p in recipe["placements"]
                          if _num(cat["decoration_placements"].get(p, {}).get("max_cm"))]
                for deco in decos:
                    for scene in (load_recipes()["scenes"] if recipe["model"] else [None]):
                        extra = {"cast": cast, "scene": scene} if recipe["model"] else {}
                        yield {**base, **deco, **extra}


def _kind_cats(*kind_ids: str) -> tuple[str, ...]:
    return tuple(cid for cid, cat in catalogues().items() if cat["kind"] in kind_ids)


def _texts(c, spec) -> list[str]:
    """Everything a person or a model reads for one shot."""
    return [c.prompts["paragraph"], c.prompts["flux_json"], *c.qa, *c.negatives]


def _spec(cid: str, recipe="on-model-front", **more) -> dict:
    """A decorated on-model shot (every logo code and the hands code are in play) of the style's first weight."""
    cat = load_catalogue(cid)
    answers = {"catalogue": cid, "colour": "washed-black", weight_key(cat): weight_options(cat)[0]["value"],
               "recipe": recipe, "decoration": "design", "design": "oakmere-athletic",
               "technique": cat["decoration_types"][0], "placement": "left chest", "size_cm": 9,
               "cast": "Maya", "scene": "warm-studio", **more}
    return build_spec(answers)


# --- the data -----------------------------------------------------------------------------------------------------
def test_catalogue_schema():
    new = set(NEW_STYLES)
    assert new <= set(catalogues())
    for cid, cat in catalogues().items():
        kind = kind_of(cat)  # a known kind
        weight_key(cat)
        for option in weight_options(cat):  # weight_options checks each fabric id, name and look
            if weight_key(cat) == "fabric":
                assert re.fullmatch(r"[a-z][a-z0-9-]*", option["id"]) and option["label"] and option["look"], cid
        for key in kind["construction_keys"]:
            assert key in (cat.get("construction") or {}), (cid, key)
            value = cat["construction"][key]
            assert value is None or isinstance(value, (str, dict)), (cid, key)
        assert set(cat["decoration_types"]) <= TECHNIQUES, cid
        if cid in new:
            assert cat["source"].startswith("https://cutsewclub.com/products/"), cid
            assert cat["moq"] == 30 and cat["labels"]["neck"] == {"type": "woven", "size_cm": [5, 2]}, cid
            assert cat["size_range"] == "TODO: confirm with the factory", cid
            assert set(cat["measurements_cm"]["M"]) >= {"chest_width", "body_length"}, cid
        if cat["kind"] in OTHER_KINDS:
            confirm = " ".join(cat["_confirm"])
            assert "max sizes" in confirm and "CLAUDE.md" in confirm and "neck label size: the hoodie value" in confirm, cid
            assert kind["alt_weight"] == {"fabric": "{fabric}"} and weight_key(cat) == "fabric", cid
    for name in OTHER_KINDS:
        assert kinds()[name]["logo"]["assumed_cm"] == 60 and "logo.assumed_cm" in " ".join(kinds()[name]["_confirm"])
    basketball = load_catalogue("jersey-basketball")
    assert "sleeve" not in basketball["decoration_placements"]  # sleeveless: no sleeve placement
    assert "sleeve" in load_catalogue("jersey-soccer")["decoration_placements"]
    assert load_catalogue("jacket-varsity")["decoration_placements"]["centre chest"]["max_cm"] == (
        "TODO: snap front splits the chest; confirm with the factory")


def test_every_style_inside_word_range():
    """120-190 words before any rule, for every style. A style that cannot reach 120 without a garment fact nobody
    confirmed is reported, never padded with a fact."""
    counts, outside = [], []
    for a in combos():
        c = compile_spec(build_spec(a))
        counts.append(c.word_count)
        if not WORD_RANGE[0] <= c.word_count <= RULE_FREE_MAX:
            outside.append((c.word_count, a))
    assert len(counts) > 400 and not outside, outside[:5]


def test_no_todo_reaches_a_prompt():
    """Review Focus 4: no TODO, "confirm" or deferred text in any paragraph, FLUX JSON, checklist, negative or repair
    prompt of any new style."""
    for a in combos(NEW_STYLES):
        spec = build_spec(a)
        c = compile_spec(spec)
        cat = load_catalogue(a["catalogue"])
        terms = {d.split()[0].lower() for d in cat.get("deferred", [])}  # "contrast" (sleeves), "vintage" (wash)
        texts = _texts(c, spec)
        for code in library.change_codes(spec):
            prompt, _ = repair.repair_prompt(code, spec)
            assert "{" not in prompt, (a, code, prompt)
            texts.append(prompt)
        style_block = load_json("brand/brand.json")["style_block"]  # its "soft natural contrast" is the brand's own
        for text in texts:
            assert not LEAK.search(text), (a, text)
            text = text.replace(style_block, "")
            for term in terms:
                assert not re.search(rf"(?i)\b{re.escape(term)}\b", text), (a, term, text)


def test_every_review_code_builds_or_is_refused():
    for cid, cat in catalogues().items():
        kind = kind_of(cat)
        spec = _spec(cid)
        rules = load_json("brand/repairs.json")["codes"]
        for code in kind["repair_codes"]:
            rule = rules[code]
            if rule["fix"] != "repair":
                continue
            if garments.code_applies(code, rule, cat):
                prompt, _ = repair.repair_prompt(code, spec)
                assert not LEAK.search(prompt) and "{" not in prompt, (cid, code, prompt)
            else:
                with pytest.raises(SystemExit, match=r"needs the style's"):
                    repair.repair_prompt(code, spec)
    for cid, code in (("tee-boxy", "cuff_width"), ("jacket-bomber", "collar_shape"), ("jacket-work", "trim_width"),
                      ("pullover-boxy", "pocket_shape"), ("tee-graphic", "shoulder_seam"),
                      ("jersey-soccer", "collar_shape"), ("jersey-rugby", "mesh_texture"),
                      ("jersey-basketball", "collar_shape")):
        with pytest.raises(SystemExit, match=r"needs the style's"):
            repair.repair_prompt(code, _spec(cid))
    assert "the collar: thick rib collar, even in width" in repair.repair_prompt("collar_shape", _spec("tee-boxy"))[0]
    assert "the cuffs: rib cuffs, even in width" in repair.repair_prompt("cuff_width", _spec("tee-long-sleeve"))[0]
    assert "the trims: rib trims, even in width" in repair.repair_prompt("trim_width", _spec("jacket-bomber"))[0]
    assert "the collar: corduroy collar" in repair.repair_prompt("collar_shape", _spec("jacket-work"))[0]
    assert "cotton-twill collar" in repair.repair_prompt("collar_shape", _spec("jersey-rugby"))[0]
    assert "open-hole mesh" in repair.repair_prompt("mesh_texture", _spec("jersey-basketball"))[0]


class _CodeBrain:
    """Records the schema and prompt of a visual review; judges nothing."""

    def __init__(self):
        self.schema = self.prompt = None

    def ask_json(self, task, prompt, schema, images=(), user="owner"):
        self.schema, self.prompt = schema, prompt
        return SimpleNamespace(data={"lines": []}, provider="fake", fallback=False)


def test_no_hoodie_parts_reach_other_kinds():
    """Review Focus 2: a tee, jacket or jersey never gets a hoodie word in a prompt, checklist, negative, segmentation
    target, vision prompt, change list or review code list. A tee or jersey, with no confirmed pockets, never names a
    pocket either."""
    for a in combos(_kind_cats(*OTHER_KINDS)):
        spec = build_spec(a)
        c = compile_spec(spec)
        cat = load_catalogue(a["catalogue"])
        kind = kind_of(cat)
        texts = _texts(c, spec)
        for on_model in (True, False):
            texts.append(qa.segment_target(kind, on_model))
        for d in spec["shot"]["decoration"]:
            texts += [logo.locate_target(kind, d), logo.geometry_prompt(kind, d["placement"])]
        codes = library.change_codes(spec)
        assert not HOODIE_CODES & set(codes), (a, codes)
        for text in texts:
            assert not HOODIE_WORDS.search(text), (a, text)
            if kind["id"] in ("tee", "jersey"):
                assert not POCKET.search(text), (a, text)
        if kind["id"] in ("tee", "jersey") and spec["shot"]["model"]["present"]:
            assert "Hands correct (five fingers)" in c.qa and not any("fused into pockets" in q for q in c.qa), a
    for cid in _kind_cats(*OTHER_KINDS):
        kind = kind_of(load_catalogue(cid))
        brain = _CodeBrain()
        visual_review(Path("zz-test.png"), ["Colour matches"], brain, kind=kind)
        enum = [x for alt in brain.schema["properties"]["lines"]["items"]["properties"]["code"]["anyOf"]
                for x in alt.get("enum", [])]
        assert enum == kind["repair_codes"] and not HOODIE_CODES & set(enum), cid
        assert not HOODIE_WORDS.search(brain.prompt), cid
        if kind["id"] in ("tee", "jersey"):  # a hands repair names no pocket either
            assert not POCKET.search(repair.repair_prompt("hands", _spec(cid))[0]), cid
    # the hoodies keep their pocket wording
    assert "not fused into pockets" in " ".join(compile_spec(_spec("pullover-oversized")).qa)
    assert "clearly separate from the pocket" in repair.repair_prompt("hands", _spec("pullover-oversized"))[0]


def test_shot_ids_unique_across_styles():
    """Review Focus 3: no two shots, and no two anchor packshots, share an id or a file name."""
    ids = {}
    for a in combos():
        sid = shot_id_for(a)
        assert sid not in ids, (a, ids.get(sid))
        ids[sid] = a
    anchors = {}
    palette = load_json("brand/palette.json")["colours"]
    for cid, cat in catalogues().items():
        for colour in palette:
            for option in weight_options(cat):
                spec = build_spec({"catalogue": cid, "colour": colour, weight_key(cat): option["value"],
                                   "recipe": "packshot-front", "decoration": "none"})
                name = library.anchor_name(spec)
                assert name not in anchors, (name, cid)
                anchors[name] = cid
    assert len(anchors) == sum(len(weight_options(c)) for c in catalogues().values()) * len(palette)
    assert "pullover-oversized_washed-black_450_front.png" in anchors  # hoodie names are as they were


def test_style_notes(client):
    for cid in ("pullover-classic", "pullover-oversized", "tee-boxy"):
        assert prompt_gaps(load_catalogue(cid)) == [] and style_info(load_catalogue(cid))["note"] is None, cid
    for cid in ("zip", "pullover-boxy", "tee-graphic", "tee-long-sleeve", "jacket-varsity", "jacket-work",
                "jacket-bomber", "jersey-soccer", "jersey-rugby", "jersey-basketball"):
        assert prompt_gaps(load_catalogue(cid)) and style_info(load_catalogue(cid))["note"] == UNCONFIRMED_NOTE, cid
    assert "pockets" in prompt_gaps(load_catalogue("pullover-boxy"))  # a TODO part is a gap
    assert "cuffs" not in prompt_gaps(load_catalogue("tee-boxy"))  # a null part is not part of the style
    assert UNCONFIRMED_NOTE == "Some details aren't confirmed with the factory yet; images show only what's confirmed."
    assert style_info(load_catalogue("jacket-bomber")) == {"kind": "jacket", "drawing": "#j-jacket",
                                                           "note": UNCONFIRMED_NOTE}
    assert style_info(load_catalogue("pullover-classic"))["drawing"] == "#h-classic"  # the kind's own
    r = client.post("/api/questions", json={"answers": {}})
    assert r.status_code == 200, r.text
    styles = r.json()["styles"]
    assert list(styles) == list(catalogues()) and styles["pullover-oversized"]["drawing"] == "#h-over"
    assert styles["zip"]["drawing"] == "#h-zip" and styles["pullover-boxy"]["drawing"] == "#h-boxy"
    assert styles["jacket-bomber"]["drawing"] == "#j-jacket" and styles["tee-boxy"]["note"] is None
    assert styles["jersey-soccer"]["kind"] == "jersey"
    bomber = {"purpose": "website", "catalogue": "jacket-bomber", "colour": "olive", "fabric": "nylon-twill",
              "recipe": "packshot-front", "decoration": "none"}
    r = client.post("/api/preview", json={"answers": bomber})
    assert r.status_code == 200, r.text
    assert r.json()["style_note"] == UNCONFIRMED_NOTE
    r = client.post("/api/preview", json={"answers": {**bomber, "catalogue": "tee-boxy", "fabric": "heavyweight-jersey"}})
    assert r.status_code == 200, r.text
    assert r.json()["style_note"] is None


def test_style_options_follow_the_kind_order(client):
    r = client.post("/api/questions", json={"answers": {}})
    section = next(s for s in r.json()["sections"] if s["id"] == "catalogue")
    assert [o["id"] for o in section["options"]] == list(catalogues())
    assert next(o for o in section["options"] if o["id"] == "tee-boxy")["label"] == "Boxy Tee"


def test_new_styles_from_the_site():
    tee = compile_spec(build_spec({"catalogue": "tee-boxy", "colour": "washed-black", "fabric": "heavyweight-jersey",
                                   "recipe": "packshot-front", "decoration": "none"})).prompts["paragraph"]
    assert ("boxy tee in heavyweight cotton jersey: square, slightly cropped body with dropped shoulders"
            in tee) and "thick rib collar" in tee
    bomber = compile_spec(build_spec({"catalogue": "jacket-bomber", "colour": "olive", "fabric": "nylon-twill",
                                      "recipe": "packshot-front", "decoration": "none"})).prompts["paragraph"]
    assert "bomber jacket in nylon twill" in bomber and "The fabric is smooth, matte nylon." in bomber
    assert "lightly padded; rib trims; sleeve zip pocket" in bomber
    rugby = compile_spec(build_spec({"catalogue": "jersey-rugby", "colour": "olive", "fabric": "rugby-knit",
                                     "recipe": "packshot-front", "decoration": "none"})).prompts["paragraph"]
    assert "rugby jersey in rugby-weight knit" in rugby and "cotton-twill collar" in rugby
    assert "double-stitched seams" in rugby and "The fabric is thick and hard-wearing." in rugby
    soccer = compile_spec(build_spec({"catalogue": "jersey-soccer", "colour": "olive", "fabric": "sublimated-polyester",
                                      "recipe": "packshot-front", "decoration": "none"}))
    assert "soccer jersey in sublimated polyester" in soccer.prompts["paragraph"]
    assert "Construction" not in soccer.prompts["paragraph"]  # nothing confirmed: no empty construction sentence
    assert not json.loads(soccer.prompts["flux_json"])["garment"].endswith(";")
    basketball = compile_spec(build_spec({"catalogue": "jersey-basketball", "colour": "olive",
                                          "fabric": "athletic-mesh", "recipe": "packshot-front",
                                          "decoration": "none"})).prompts["paragraph"]
    assert "breathable, open-hole mesh" in basketball
    assert not re.search(r"(?i)sleeveless|panels|piping|smooth", basketball)  # none of it is on the site
    boxy = compile_spec(build_spec({"catalogue": "pullover-boxy", "colour": "olive", "gsm": 380,
                                    "recipe": "packshot-front", "decoration": "none"})).prompts["paragraph"]
    assert "thick double-layer hood with centre seam" in boxy and "cropped, boxy body with dropped shoulders" in boxy
    assert "kangaroo" not in boxy.lower() and "split" not in boxy.lower()  # pockets: TODO, left out

    from studio.questions import resolve

    varsity = next(s for s in resolve({"catalogue": "jacket-varsity"}) if s.id == "placement")
    centre = next(o for o in varsity.options if o.id == "centre chest")
    assert centre.disabled and centre.reason == "max size not set yet"
    assert not next(o for o in varsity.options if o.id == "left chest").disabled
    basketball_placements = next(s for s in resolve({"catalogue": "jersey-basketball"}) if s.id == "placement")
    assert "sleeve" not in [o.id for o in basketball_placements.options]


def test_new_kind_checks_and_repairs():
    answers = {"catalogue": "tee-long-sleeve", "colour": "washed-black", "fabric": "heavyweight-jersey",
               "recipe": "on-model-front", "decoration": "none", "cast": "Maya", "scene": "warm-studio"}
    lines = compile_spec(build_spec(answers)).qa
    assert "Thick rib collar, even width, distinct from the body" in lines
    assert "Rib cuffs at the end of each long sleeve, even width" in lines
    assert ("Fabric matches heavyweight cotton jersey: dense and structured, so a boxy shape keeps its line"
            in lines)
    assert not any(q.startswith("Drape matches") for q in lines)
    assert not any(q.startswith(("Two drawcords", "Rib cuffs and hem", "Hood", "Kangaroo")) for q in lines)
    boxy = {**answers, "catalogue": "tee-boxy", "recipe": "packshot-front"}
    spec = build_spec(boxy)
    codes = library.change_codes(spec)
    assert "collar_shape" in codes and "cuff_width" not in codes and "drawcord_shape" not in codes
    assert "the collar: thick rib collar, even in width" in repair.repair_prompt("collar_shape", spec)[0]
    assert "cuff_width" in library.change_codes(build_spec({**boxy, "catalogue": "tee-long-sleeve"}))
    assert "Rib cuffs at the end" not in " ".join(compile_spec(spec).qa)

    def jacket_lines(cid, fabric):
        return compile_spec(build_spec({**boxy, "catalogue": cid, "fabric": fabric})).qa

    varsity = jacket_lines("jacket-varsity", "melton-wool")
    assert "Snap front: snaps in one straight line, evenly spaced" in varsity
    assert "Rib trims even width, distinct from the body" in varsity
    work = jacket_lines("jacket-work", "cotton-canvas")
    assert "Collar in corduroy, distinct from the canvas body" in work and "Patch pockets symmetrical and sewn flat" in work
    assert "Rib trims even width, distinct from the body" not in work
    bomber = jacket_lines("jacket-bomber", "nylon-twill")
    assert "Rib trims even width, distinct from the body" in bomber and "Snap front" not in " ".join(bomber)
    assert "trim_width" in library.change_codes(build_spec({**boxy, "catalogue": "jacket-bomber", "fabric": "nylon-twill"}))
    assert "collar_shape" not in library.change_codes(
        build_spec({**boxy, "catalogue": "jacket-bomber", "fabric": "nylon-twill"}))  # its collar is not confirmed
    rugby = compile_spec(build_spec({**boxy, "catalogue": "jersey-rugby", "fabric": "rugby-knit"})).qa
    assert "Collar in cotton twill, distinct from the jersey body" in rugby
    basketball = compile_spec(build_spec({**boxy, "catalogue": "jersey-basketball", "fabric": "athletic-mesh"})).qa
    assert "Mesh texture visible across the jersey body" in basketball
    assert not any("Side panels" in q for q in basketball)  # panels belong to the shorts on the site
    assert "Collar in cotton twill, distinct from the jersey body" not in basketball


def test_hoodie_kind_scope_does_not_reach_other_kinds(monkeypatch, tmp_path):
    rules = tmp_path / "rules.json"
    rules.write_text(json.dumps({"rules": [{"status": "active", "applies_to": "hoodie",
                                            "prompt_text": "The hem sits level all the way around the body."}]}),
                     encoding="utf-8")
    monkeypatch.setattr(compiler, "RULES_PATH", rules)
    for cid, cat in catalogues().items():
        answers = {"catalogue": cid, "colour": "washed-black", "recipe": "packshot-front", "decoration": "none",
                   weight_key(cat): weight_options(cat)[0]["value"]}
        reached = "The hem sits level all the way around the body." in compile_spec(build_spec(answers)).prompts["paragraph"]
        assert reached == (cat["kind"] == "hoodie"), cid


def test_hoodie_catalogue_files_keep_their_drawings():
    assert load_catalogue("pullover-oversized")["drawing"] == "#h-over" and load_catalogue("zip")["drawing"] == "#h-zip"
    assert "drawing" not in load_catalogue("pullover-classic")
    assert load_catalogue("pullover-boxy")["drawing"] == "#h-boxy"
    assert [kinds()[k]["drawing"] for k in ("hoodie", "tee", "jacket", "jersey")] == [
        "#h-classic", "#t-tee", "#j-jacket", "#s-jersey"]


def test_when_tags_and_pockets():
    active = {"always", "model"}
    assert garments.when_active("model", active) and garments.when_active("model+!pockets", active)
    assert not garments.when_active("model+pockets", active) and not garments.when_active("!model", active)
    assert garments.when_active("model+pockets", active | {"pockets"})
    assert not garments.when_active("model+!pockets", active | {"pockets"})
    for cid, want in (("pullover-oversized", True), ("pullover-classic", True), ("zip", True), ("pullover-boxy", True),
                      ("tee-boxy", False), ("jacket-work", True), ("jacket-bomber", True), ("jacket-varsity", True),
                      ("jersey-soccer", False)):
        cat = load_catalogue(cid)
        assert garments.has_pockets(cat, kind_of(cat)) is want, cid


def test_fix_round_one():
    """Sleeves and side panels are not confirmed for the basketball jersey; only the rugby collar is; a pocket of
    unconfirmed type is still a pocket; jersey padding makes no texture claim."""
    bb = load_catalogue("jersey-basketball")
    assert is_todo(bb["construction"]["sleeves"]) and "panels" not in bb["construction"]
    assert "sleeve" not in bb["decoration_placements"] and bb["checklist_tags"] == ["mesh"]
    assert "panel_shape" not in kinds()["jersey"]["repair_codes"]
    jersey = json.dumps(kinds()["jersey"]["recipes"]) + json.dumps(kinds()["jersey"]["segment"]) + json.dumps(
        kinds()["jersey"]["ref_roles"])
    assert "collar" not in jersey and "smooth" not in jersey and "neckline" in jersey
    for cid in ("jersey-soccer", "jersey-rugby", "jersey-basketball"):
        cat = load_catalogue(cid)
        text = " ".join(
            compile_spec(build_spec({"catalogue": cid, "colour": "washed-black", "fabric": weight_options(cat)[0]["id"],
                                     "recipe": r, "decoration": "none", "cast": "Maya", "scene": "warm-studio"})
                         ).prompts["paragraph"] for r in load_recipes()["recipes"] if r != "decoration-closeup")
        assert ("collar" in text) == (cid == "jersey-rugby"), cid
    boxy = compile_spec(_spec("pullover-boxy"))
    assert "Hands correct (five fingers, not fused into pockets)" in boxy.qa
    assert "clearly separate from the pocket" in repair.repair_prompt("hands", _spec("pullover-boxy"))[0]
    for cid in ("jacket-varsity", "jacket-work", "jacket-bomber"):
        assert "Hands correct (five fingers, not fused into pockets)" in compile_spec(_spec(cid)).qa, cid
    for cid in ("tee-boxy", "tee-graphic", "tee-long-sleeve", "jersey-soccer", "jersey-basketball"):
        assert "Hands correct (five fingers)" in compile_spec(_spec(cid)).qa, cid
    assert not garments.has_pockets({"construction": {"pockets": None}}, kinds()["hoodie"])
    assert garments.has_pockets({"construction": {"pockets": "TODO: x"}}, kinds()["hoodie"])


def is_todo(v) -> bool:
    return isinstance(v, str) and v.startswith("TODO")
