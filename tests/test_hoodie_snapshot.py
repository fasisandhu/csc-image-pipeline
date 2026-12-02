"""The hoodie safety net (plan 5): every hoodie string the pipeline produces today, pinned word for word.

tests/snapshots/hoodie.json was written once, from the code at 9566d2e, before garment kinds moved hoodie wording into
data. It is never regenerated or edited: a later task may change only how capture() obtains a string (arguments,
fakes), never an expected value. Every enumeration below (styles, recipes, codes, placements) is a literal, so a style
or code added later never changes what this test compares.

    CSC_WRITE_SNAPSHOT=1 .venv/bin/python -m pytest tests/test_hoodie_snapshot.py -q   # Task 1 Step 2 only

Nothing here is paid: the ledger, the vision adapter and the brain are fakes, and images live in tmp_path.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from pipeline import compile as compiler
from pipeline import finish, garments, ledger, logo, qa
from pipeline.compile import ROOT, compile_file, compile_spec
from pipeline.providers.vision import VisionResult
from pipeline.repair import repair_prompt
from pipeline.specs import build_spec, find_anchor, shot_id_for

SNAPSHOT = Path(__file__).parent / "snapshots" / "hoodie.json"

CATALOGUES = ("pullover-classic", "pullover-oversized", "zip")
RECIPES = ("packshot-front", "packshot-back", "on-model-front", "on-model-back", "decoration-closeup", "flat-lay")
MODEL_RECIPES = ("on-model-front", "on-model-back")
PLAIN_RECIPES = ("packshot-front", "packshot-back", "on-model-front", "on-model-back", "flat-lay")
# recipe placements (brand/recipes.json) and each style's numeric max (catalogue/): sleeve is TODO everywhere, and the
# zip's centre chest is TODO
RECIPE_PLACEMENTS = {
    "packshot-front": ("left chest", "centre chest", "sleeve"),
    "packshot-back": ("full back", "sleeve"),
    "on-model-front": ("left chest", "centre chest", "sleeve"),
    "on-model-back": ("full back", "sleeve"),
    "decoration-closeup": ("left chest", "centre chest", "full back", "sleeve"),
    "flat-lay": ("left chest", "centre chest", "sleeve"),
}
MAX_CM = {
    "pullover-classic": {"left chest": 9, "centre chest": 22, "full back": 30},
    "pullover-oversized": {"left chest": 9, "centre chest": 22, "full back": 30},
    "zip": {"left chest": 9, "full back": 30},
}
SHORT = {"pullover-classic": "cls", "pullover-oversized": "ovs", "zip": "zip"}
SPEC_FILES = ("ovs-wblack-450-anchor-front", "ovs-wblack-450-maya-front", "ovs-wblack-450-oakmere-puff-front")
REPAIR_FIX_CODES = ("drawcord_shape", "drawcord_count", "rib_width", "shoulder_seam", "pocket_shape", "hood_shape",
                    "zip", "hands", "unintended_text", "logo_text", "logo_shape", "logo_colour", "logo_size")
ALL_CODES = REPAIR_FIX_CODES + ("drape_too_thin", "face", "framing", "colour_wrong", "colour_drift")
COLOUR = "washed-black"


def _base(cat: str, recipe: str, gsm: int = 450, colour=COLOUR) -> dict:
    a = {"catalogue": cat, "colour": colour, "gsm": gsm, "recipe": recipe}
    if recipe in MODEL_RECIPES:
        a.update(cast="Maya", scene="warm-studio")
    return a


def _design(design: str, technique: str, placement: str, size_cm) -> dict:
    return {"decoration": "design", "design": design, "technique": technique, "placement": placement,
            "size_cm": size_cm}


def _answers() -> list[tuple[str, dict]]:
    out = []
    for cat in CATALOGUES:
        for recipe in PLAIN_RECIPES:
            out.append((f"{SHORT[cat]}-450-{recipe}-plain", {**_base(cat, recipe), "decoration": "none"}))
        for gsm in (320, 380):
            out.append((f"{SHORT[cat]}-{gsm}-packshot-front-plain",
                        {**_base(cat, "packshot-front", gsm), "decoration": "none"}))
        for recipe in RECIPES:
            for place in RECIPE_PLACEMENTS[recipe]:
                if place in MAX_CM[cat]:
                    out.append((f"{SHORT[cat]}-450-{recipe}-{place.replace(' ', '-')}-oakmere",
                                {**_base(cat, recipe),
                                 **_design("oakmere-athletic", "3D puff embroidery", place, MAX_CM[cat][place])}))
    out += [
        ("ovs-450-packshot-front-kilnworks-flat-left-chest",
         {**_base("pullover-oversized", "packshot-front"), **_design("kilnworks-kw", "flat embroidery", "left chest", 8)}),
        ("ovs-450-packshot-back-midnight-print-full-back",
         {**_base("pullover-oversized", "packshot-back"),
          **_design("midnight-orchard", "screen print", "full back", 30)}),
        ("ovs-450-packshot-front-dusty-teal-plain",
         {**_base("pullover-oversized", "packshot-front", colour={"name": "Dusty Teal", "hex": "#1F6F78"}),
          "decoration": "none"}),
        # the four real studio answers (out/studio.db jobs 3 to 5, 6, 2 and 1), copied as literals
        ("studio-olive-380-packshot-front",
         {"purpose": "website", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
          "recipe": "packshot-front", "decoration": "none"}),
        ("studio-olive-380-on-model-front-studio-grey",
         {"purpose": "website", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
          "recipe": "on-model-front", "cast": "Maya", "scene": "studio-grey", "decoration": "none"}),
        ("studio-olive-380-on-model-front-warm-studio",
         {"purpose": "website", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
          "recipe": "on-model-front", "cast": "Maya", "scene": "warm-studio", "decoration": "none"}),
        ("studio-olive-380-on-model-back-static-bloom",
         {"purpose": "website", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
          "recipe": "on-model-back", "cast": "Maya", "scene": "concrete-daylight", "decoration": "design",
          "design": "static-bloom", "technique": "screen print", "placement": "full back", "size_cm": 30}),
    ]
    return out


ANSWERS = _answers()
OLIVE_PACKSHOT = dict(ANSWERS)["studio-olive-380-packshot-front"]
OLIVE_MAYA_GREY = dict(ANSWERS)["studio-olive-380-on-model-front-studio-grey"]
PLAIN = {**_base("pullover-oversized", "packshot-front"), "decoration": "none"}
DECORATED = {**_base("pullover-oversized", "packshot-front"),
             **_design("oakmere-athletic", "3D puff embroidery", "centre chest", 22)}
ZIP_PLAIN = {**_base("zip", "packshot-front"), "decoration": "none"}
ZIP_DECORATED = {**_base("zip", "packshot-front"), **_design("oakmere-athletic", "3D puff embroidery", "left chest", 9)}
LAYOUT_SKETCH = "refs/anchors/pullover-oversized_olive_380_front.png"  # any tracked image: only its role is pinned
RULES = [
    {"status": "active", "applies_to": "all", "prompt_text": "The garment hangs straight and evenly on both sides."},
    {"status": "active", "applies_to": "pullover-oversized",
     "prompt_text": "The hem sits level all the way around the body."},
]


def _compiled(c) -> dict:
    return {"paragraph": c.prompts["paragraph"], "flux_json": c.prompts["flux_json"], "negatives": c.negatives,
            "qa": c.qa, "refs": c.refs, "warnings": c.warnings, "word_count": c.word_count, "tier": c.tier}


class _FakeVision:
    """Records the target or prompt each call receives; spends nothing."""
    name, model = "gemini", "fake-vision"
    seen: dict = {}

    def estimate(self) -> dict:
        return {"cost_usd": 0.0}

    def segment(self, image, target):
        _FakeVision.seen.setdefault("segment", []).append(target)
        return VisionResult([], 0.0, {})

    def locate_and_read(self, image, target):
        _FakeVision.seen.setdefault("locate", []).append(target)
        return VisionResult([], 0.0, {})  # no box: verify stops before the geometry call

    def _ask(self, image, prompt):
        _FakeVision.seen.setdefault("ask", []).append(prompt)
        data = {"centre": [500, 400], "torso_box": [300, 250, 800, 750], "occluders": []}
        return data, 0.0, {}, (100, 100)


class _FakeBrain:
    def __init__(self):
        self.prompts = []

    def ask_json(self, task, prompt, schema, images=None, user="owner"):
        self.prompts.append(prompt)
        return SimpleNamespace(data={"lines": []}, provider="fake", fallback=False)


def _image(folder: Path, name: str) -> Path:
    path = folder / f"{name}.png"
    rgb = np.full((100, 100, 3), 230, np.uint8)
    rgb[20:80, 25:75] = 40
    Image.fromarray(rgb).save(path)
    return path


def capture(monkeypatch, tmp_path) -> dict:
    """Every hoodie string, from public functions that exist at 9566d2e, as JSON values."""
    from studio import library, tasks
    import pipeline.providers.vision as vision_mod
    import pipeline.smoke as smoke

    names = [n for n, _ in ANSWERS]
    assert len(names) == len(set(names)), "ANSWERS names must be unique"
    snap: dict = {}

    compiled = {name: _compiled(compile_file(ROOT / "specs" / f"{name}.json")) for name in SPEC_FILES}
    specs = {}
    for name, a in ANSWERS:
        specs[name] = build_spec(a)
        compiled[name] = _compiled(compile_spec(specs[name]))
    compiled["layout-sketch-ovs-450-packshot-front"] = _compiled(compile_spec(build_spec(PLAIN), [LAYOUT_SKETCH]))
    snap["compiled"], snap["specs"] = compiled, specs

    rules = tmp_path / "snapshot_rules.json"
    rules.write_text(json.dumps({"rules": RULES}), encoding="utf-8")
    with monkeypatch.context() as m:
        m.setattr(compiler, "RULES_PATH", rules)
        snap["with_rules"] = _compiled(compile_spec(build_spec(PLAIN)))

    plain, decorated = build_spec(PLAIN), build_spec(DECORATED)
    # the zip repair needs a zip style (brand/repairs.json "needs": "zip", plan 5 Task 4): it is taken on zip specs,
    # which give the same strings the oversized specs gave at 9566d2e (checked in the Task 1 review)
    zip_specs = {"plain": build_spec(ZIP_PLAIN), "decorated": build_spec(ZIP_DECORATED)}
    snap["repair"] = {}
    for code in REPAIR_FIX_CODES:
        on_plain, on_decorated = (zip_specs["plain"], zip_specs["decorated"]) if code == "zip" else (plain, decorated)
        runs = {"decorated": repair_prompt(code, on_decorated)}
        if not code.startswith("logo_"):
            runs["plain"] = repair_prompt(code, on_plain)
        snap["repair"][code] = runs

    snap["alt_text"] = {name: finish.alt_text(specs[name]) for name in names}

    # vision and brain prompts, through fakes
    spec_file = tmp_path / "snapshot_spec.json"
    spec_file.write_text(json.dumps(decorated), encoding="utf-8")
    shots = {}

    def find(file):
        name = Path(file).name
        return {"shot_id": shots[name], "file": f"out/finals/{name}"} if name in shots else None

    monkeypatch.setattr(ledger, "find", find)
    monkeypatch.setattr(ledger, "logged_call", lambda base, estimate, fn: fn())
    monkeypatch.setattr(ledger, "record", lambda entry: entry)
    monkeypatch.setattr(qa, "spec_path", lambda shot_id: spec_file)
    monkeypatch.setattr(qa, "MASK_CACHE", tmp_path / "masks")
    monkeypatch.setattr(vision_mod, "GeminiVision", _FakeVision)
    _FakeVision.seen = {}

    worn, packshot, verified, placed = (_image(tmp_path, f"zz-test-{n}") for n in ("worn", "packshot", "logo", "geo"))
    for img in (worn, packshot, verified, placed):
        shots[img.name] = decorated["shot"]["shot_id"]
    qa.garment_mask(worn, True)
    qa.garment_mask(packshot, False)
    assert len(_FakeVision.seen["segment"]) == 2, "a cached mask skipped the segment call"
    snap["segment"] = {"on_model": _FakeVision.seen["segment"][0], "packshot": _FakeVision.seen["segment"][1]}
    logo.verify(verified)
    snap["locate"] = _FakeVision.seen["locate"]
    logo.placement_geometry(placed, "left chest")
    snap["geometry"] = _FakeVision.seen["ask"]
    brain = _FakeBrain()
    tasks.visual_review(placed, compiled["ovs-wblack-450-anchor-front"]["qa"], brain,
                        kind=garments.kind_for_spec(decorated))
    snap["visual_review"] = brain.prompts

    snap["change_codes"] = {name: library.change_codes(specs[name]) for name in names}
    snap["code_words"] = {code: library.code_words(code) for code in ALL_CODES}
    snap["anchors"] = [find_anchor("pullover-oversized", "olive", 380),
                       find_anchor("pullover-oversized", "washed-black", 450)]
    snap["smoke"] = {"DRAFT_PROMPT": smoke.DRAFT_PROMPT, "REF_PROMPT": smoke.REF_PROMPT,
                     "FINAL_PROMPT": smoke.FINAL_PROMPT}
    return json.loads(json.dumps(snap, ensure_ascii=False))  # tuples become lists, as in the file


# The plan's named exceptions, both from the full-zip's TODO shoulder. Applied to the expected value here; the snapshot
# file is never edited. (key, entry) -> the expected value, given the file's.
# 1. (plan 5, Task 4) shoulder_seam is not offered on a zip shot (it would render "TODO: set-in or dropped").
# 2. (plan 5, Task 7, controller's ruling on F1) an unknown shoulder is left out of the QA checklist, so a zip shot's
#    checklist no longer has UNKNOWN_SHOULDER; every other compiled field and line is unchanged.
ZIP_NAMES = tuple(name for name, a in ANSWERS if a["catalogue"] == "zip")
UNKNOWN_SHOULDER = "Shoulder seam matches the fit (unknown)"
EXCEPTIONS = {
    **{("change_codes", name): (lambda want: [c for c in want if c != "shoulder_seam"]) for name in ZIP_NAMES},
    **{("compiled", name): (lambda want: {**want, "qa": [q for q in want["qa"] if q != UNKNOWN_SHOULDER]})
       for name in ZIP_NAMES},
}


def test_hoodie_strings_unchanged(monkeypatch, tmp_path):
    got = capture(monkeypatch, tmp_path)
    if os.environ.get("CSC_WRITE_SNAPSHOT") == "1":
        SNAPSHOT.parent.mkdir(parents=True, exist_ok=True)
        SNAPSHOT.write_text(json.dumps(got, indent=2, sort_keys=True, ensure_ascii=False) + "\n", encoding="utf-8")
        pytest.skip(f"wrote {SNAPSHOT.name}")
    if not SNAPSHOT.exists():
        pytest.fail("snapshot missing: run Task 1 Step 2")
    want = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert sorted(got) == sorted(want), "snapshot keys differ"
    for key in want:
        if isinstance(want[key], dict) and isinstance(got[key], dict):
            assert sorted(got[key]) == sorted(want[key]), f"{key}: entries differ"
            for sub in want[key]:
                expected = EXCEPTIONS.get((key, sub), lambda w: w)(want[key][sub])
                assert got[key][sub] == expected, f"{key}[{sub!r}] changed"
        else:
            assert got[key] == want[key], f"{key} changed"


def test_the_named_exception_is_exactly_one_code():
    """The EXCEPTIONS table removes shoulder_seam from the zip shots' change codes and nothing else; the file keeps it."""
    want = json.loads(SNAPSHOT.read_text(encoding="utf-8"))["change_codes"]
    assert ZIP_NAMES and {k for k in EXCEPTIONS if k[0] == "change_codes"} == {("change_codes", n) for n in ZIP_NAMES}
    for name in ZIP_NAMES:
        assert "shoulder_seam" in want[name], name
        assert [c for c in want[name] if c not in EXCEPTIONS[("change_codes", name)](want[name])] == ["shoulder_seam"]


def test_the_second_exception_is_exactly_one_checklist_line():
    """The EXCEPTIONS table removes only the unknown-shoulder line from the zip shots' QA checklists (plan 5 Task 7, F1
    ruling); the file keeps it, every other compiled field is unchanged, and no other entry has an exception."""
    snap = json.loads(SNAPSHOT.read_text(encoding="utf-8"))
    assert set(EXCEPTIONS) == ({("change_codes", n) for n in ZIP_NAMES} | {("compiled", n) for n in ZIP_NAMES})
    for name in ZIP_NAMES:
        want = snap["compiled"][name]
        got = EXCEPTIONS[("compiled", name)](want)
        assert want["qa"].count(UNKNOWN_SHOULDER) == 1, name
        assert got["qa"] == [q for q in want["qa"] if q != UNKNOWN_SHOULDER] and len(got["qa"]) == len(want["qa"]) - 1
        assert {k: v for k, v in got.items() if k != "qa"} == {k: v for k, v in want.items() if k != "qa"}, name
    # the line was the zip's alone: no other pinned string anywhere names an unknown shoulder
    others = json.dumps({k: v for k, v in snap["compiled"].items() if k not in ZIP_NAMES})
    assert UNKNOWN_SHOULDER not in others and UNKNOWN_SHOULDER not in json.dumps(
        {k: v for k, v in snap.items() if k != "compiled"})


def test_real_ids_and_anchors_unchanged():
    from studio import library

    assert shot_id_for({"catalogue": "pullover-oversized", "colour": "olive", "gsm": 380, "recipe": "packshot-front",
                        "decoration": "none"}) == "pullover-oversized-olive-380-packshot-front-e83fb1b7"
    assert shot_id_for(OLIVE_MAYA_GREY) == "pullover-oversized-olive-380-on-model-front-53d2a2fc"
    assert find_anchor("pullover-oversized", "olive", 380) == "refs/anchors/pullover-oversized_olive_380_front.png"
    assert find_anchor("pullover-oversized", "washed-black", 450) == \
        "refs/anchors/pullover-oversized_washed-black_450_front.png"
    assert library.anchor_name(build_spec(OLIVE_PACKSHOT)) == "pullover-oversized_olive_380_front.png"
