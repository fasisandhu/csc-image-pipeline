"""Dashboard answers -> shot spec (CLAUDE.md shape). Facts come from brand/ and catalogue/.

Recipes (brand/recipes.json) hold shot types and scenes; the compiler expands the spec. A recipe's text is generic,
with {garment} and {texture} placeholders; the style's garment kind (brand/garment_kinds.json) fills them and supplies
its own must-show parts and pose (recipe_for).
"""
from __future__ import annotations

import hashlib
import json
import re

from .compile import ROOT, CompileError, compile_spec, is_missing, load_json, ref_roles, resolve_colour
from .designs import all_designs, design_for
from .garments import (catalogues, fill_words, kind_of, load_catalogue, part_confirmed, technique, weight_key,
                       weight_options, weight_token, weight_value)

NO_TEXT, NO_OTHER_TEXT = "text or logos", "any other text or logos"
ANY_SHOULDER = "the shoulder seams"  # a recipe's style-neutral item, made exact by the catalogue's shoulder
SHOT_KEYS = ("catalogue", "colour", "recipe", "decoration")  # plus the style's weight key (gsm or fabric)
MODEL_KEYS = ("cast", "scene")
DESIGN_KEYS = ("design", "technique", "placement", "size_cm")
KIND_PARTS = ("purpose", "must_show", "pose")  # the recipe fields a garment kind may override


def load_recipes() -> dict:
    data = load_json("brand/recipes.json")
    return {"recipes": data["recipes"], "scenes": data["scenes"]}


def recipe_for(recipe_id: str, kind: dict) -> dict:
    """A recipe as a garment kind sees it: the kind's purpose, must_show and pose (brand/garment_kinds.json recipes)
    override the recipe's own, and {garment} and {texture} become the kind's words in every text field. An unknown
    recipe raises CompileError."""
    recipes = load_recipes()["recipes"]
    if recipe_id not in recipes:
        raise CompileError(f"unknown recipe {recipe_id!r}")
    parts = (kind.get("recipes") or {}).get(recipe_id) or {}
    recipe = {**recipes[recipe_id], **{k: parts[k] for k in KIND_PARTS if k in parts}}
    for key in ("purpose", "lighting", "background", "pose"):
        if isinstance(recipe.get(key), str):
            recipe[key] = fill_words(recipe[key], kind)
    for key in ("must_show", "avoid"):
        recipe[key] = [fill_words(x, kind) for x in recipe.get(key) or []]
    return recipe


def colour_id(colour: str | dict) -> str:
    """A palette id as is; a custom colour as "<slug of its name>-<hex, lower case, no #>" (just the hex
    when the name leaves no slug), so two custom colours with one name never share an id or an anchor."""
    if isinstance(colour, str):
        return colour
    slug = re.sub(r"[^a-z0-9]+", "-", colour["name"].lower()).strip("-")
    hex6 = colour["hex"].lstrip("#").lower()
    return f"{slug}-{hex6}" if slug else hex6


def find_anchor(catalogue: str, colour: str | dict, token: str | int) -> str | None:
    """The approved reference packshot of a style, colour and weight token (garments.weight_token: the GSM, or the
    fabric option id), as a repo-relative path; None while there is none."""
    rel = f"refs/anchors/{catalogue}_{colour_id(colour)}_{token}_front.png"
    return rel if (ROOT / rel).exists() else None


def _decorated(answers: dict) -> bool:
    return answers.get("decoration") == "design"


def _avoid(items: list[str], decorated: bool) -> list[str]:
    """A decorated shot carries its design: it avoids only other text or logos."""
    return [NO_OTHER_TEXT if decorated and x == NO_TEXT else x for x in items]


def _must_show(recipe: dict, cat: dict, kind: dict) -> list[str]:
    """The recipe's must-show items plus the catalogue's shoulder seams ("dropped shoulder seams"), in place of a
    generic "the shoulder seams" item, so a final draws the style's own shoulder (final review I1b). Nothing is
    added while the shoulder is unset (TODO), or on a recipe whose framing leaves the shoulders out.

    An item the kind ties to a construction part (brand/garment_kinds.json must_show_parts: "the front closure" ->
    closure) is left out while the style has that part unconfirmed (garments.part_confirmed), as prompt_gaps leaves
    the part itself out: asking to see it would invite the model to invent one, and the check would look for it."""
    parts = kind.get("must_show_parts") or {}
    must = [m for m in recipe["must_show"] if m not in parts or part_confirmed(cat, parts[m])]
    shoulder = cat.get("shoulder")
    if is_missing(shoulder) or not recipe.get("shows_shoulders", True):
        return must
    seams = f"{shoulder} shoulder seams"
    return [seams if m == ANY_SHOULDER else m for m in must] if ANY_SHOULDER in must else must + [seams]


def _number(v):
    """450 for "450", 450.0 or 450; other values unchanged."""
    if isinstance(v, str) and re.fullmatch(r"\d+(\.\d+)?", v.strip()):
        v = float(v)
    return int(v) if isinstance(v, float) and v.is_integer() else v


def _weight_key(answers: dict) -> str:
    """The chosen style's weight key; "gsm" for an unknown style, as before named fabrics."""
    try:
        return weight_key(load_catalogue(answers.get("catalogue")))
    except CompileError:
        return "gsm"


def _facts(answers: dict) -> dict:
    """The fact-bearing answers this shot uses, one spelling each: the style's own weight only (gsm or fabric), cast
    and scene only with a model, design fields only when decorated, so a hidden or left-over answer never changes the
    id. The garment kind never enters it."""
    try:
        recipe = recipe_for(answers.get("recipe"), kind_of(load_catalogue(answers.get("catalogue"))))
    except CompileError:  # an unknown recipe or style: the raw recipe, as before garment kinds
        recipe = load_recipes()["recipes"].get(answers.get("recipe")) or {}
    keys = list(SHOT_KEYS) + [_weight_key(answers)]
    if recipe.get("model", True):
        keys += MODEL_KEYS
    if _decorated(answers):
        keys += DESIGN_KEYS
    out = {k: answers[k] for k in keys if k in answers}
    for k in ("gsm", "size_cm"):
        if k in out:
            out[k] = _number(out[k])
    if isinstance(out.get("colour"), dict):
        out["colour"] = {"name": out["colour"].get("name"), "hex": str(out["colour"].get("hex", "")).lower()}
    return out


def _token(answers: dict) -> str:
    """The weight's part of the id: garments.weight_token of the chosen style; the GSM as before for an unknown
    style."""
    try:
        cat = load_catalogue(answers.get("catalogue"))
    except CompileError:
        return str(_number(answers["gsm"]))
    return weight_token(cat, answers)


def shot_id_for(answers: dict) -> str:
    """Readable prefix, the design when decorated, then 8 hex of a sha256 over the fact-bearing answers.
    Different shots never share an id (qa.next_action counts finals per shot_id); the same answers
    always give the same one."""
    sid = f"{answers['catalogue']}-{colour_id(answers['colour'])}-{_token(answers)}-{answers['recipe']}"
    if _decorated(answers):
        sid += f"-{answers['design']}"
    canon = json.dumps(_facts(answers), sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return f"{sid}-{hashlib.sha256(canon.encode('utf-8')).hexdigest()[:8]}"


def build_spec(answers: dict, creative: dict | None = None) -> dict:
    """creative may override pose, and background on on-model shots only."""
    creative = creative or {}
    recipes = load_recipes()
    if answers.get("recipe") not in recipes["recipes"]:
        raise CompileError(f"unknown recipe {answers.get('recipe')!r}")
    cat = load_catalogue(answers.get("catalogue"))
    kind = kind_of(cat)
    recipe = recipe_for(answers["recipe"], kind)
    brand = load_json("brand/brand.json")
    resolve_colour(answers["colour"])  # fail early on an unknown colour

    background, lighting = recipe["background"], recipe["lighting"]
    model = {"present": False, "cast": "", "pose": ""}
    if recipe["model"]:
        if answers.get("scene") not in recipes["scenes"]:
            raise CompileError(f"unknown scene {answers.get('scene')!r}")
        if answers.get("cast") not in load_json("brand/cast.json")["cast"]:
            raise CompileError(f"unknown or missing cast {answers.get('cast')!r}")
        scene = recipes["scenes"][answers["scene"]]
        background = creative.get("background") or scene["background"]
        lighting = scene["lighting"]
        model = {"present": True, "cast": answers["cast"], "pose": creative.get("pose") or recipe["pose"]}

    decoration = []
    if recipe.get("requires_decoration") and not _decorated(answers):
        raise CompileError(f"recipe {answers['recipe']} needs a design: a close-up has nothing to show without one")
    if _decorated(answers):
        design = design_for(answers.get("design") or "")
        if design is None:
            raise CompileError(f"unknown design {answers.get('design')!r}")
        if answers.get("placement") not in recipe["placements"]:
            raise CompileError(f"placement {answers.get('placement')!r} not available on recipe {answers['recipe']}")
        decoration.append({"type": answers["technique"], "artwork": design["file"],
                           "placement": answers["placement"], "size_cm": answers["size_cm"],
                           "render_mode": "generate_and_verify"})

    key = weight_key(cat)
    own = {key: answers[key]} if key in answers else {}  # the style's own weight; a left-over other is dropped
    weight = {key: weight_value(cat, own)}
    anchor = find_anchor(answers["catalogue"], answers["colour"], weight_token(cat, weight))
    refs = [{"path": anchor, "role": ref_roles(kind)["anchor"]}] if anchor else []
    sid = shot_id_for(answers)
    return {
        "set": {"set_id": sid, "style_block": brand["style_block"], "reference_images": refs,
                "aspect_ratio": recipe["aspect"], "resolution": recipe["resolution"]},
        "shot": {
            "shot_id": sid,
            "purpose": recipe["purpose"],
            "tier": "premium" if _decorated(answers) else recipe["tier"],
            "garment": {"catalogue": answers["catalogue"], "colour": answers["colour"], **weight},
            "decoration": decoration,
            "labels": {"neck": "", "hang_tag": ""},
            "camera": dict(recipe["camera"]),
            "lighting": lighting,
            "background": background,
            "model": model,
            "must_show": _must_show(recipe, cat, kind),
            "avoid": _avoid(recipe["avoid"], _decorated(answers)),
        },
    }


def _words(text) -> int:
    return len(str(text or "").split())


def longest_answers() -> list[dict]:
    """Answers for the longest prompt of every recipe x catalogue x decoration (none, or each placement with a set
    maximum size) the dashboard offers. Every other choice is the one with the most words: cast description, palette
    colour name, weight option look (GSM or named fabric), scene, design text (sample or confirmed client logo) and
    technique (by the words its brand/techniques.json prompt puts in the sentence). A prompt's sections add up
    independently, so these are the longest prompts there are (tests/test_specs.py checks this against every
    combination)."""
    data = load_recipes()
    cast_kit, palette = load_json("brand/cast.json")["cast"], load_json("brand/palette.json")["colours"]
    designs = all_designs()  # sample designs and confirmed client logos: a client's text counts too
    cast = max(cast_kit, key=lambda k: _words(cast_kit[k]["description"]))
    colour = max(palette, key=lambda k: _words(palette[k]["name"]))
    design = max(designs, key=lambda d: _words(d.get("text")))["id"]
    scenes = data["scenes"]
    scene = max(scenes, key=lambda k: _words(scenes[k]["background"]) + _words(scenes[k]["lighting"]))
    out = []
    for cat in catalogues().values():
        weight = max(weight_options(cat), key=lambda o: _words(o["look"]))
        longest = max(cat["decoration_types"], key=lambda t: _words(technique(t)["prompt"]))  # its prompt wording
        for rid, recipe in data["recipes"].items():
            base = {"catalogue": cat["id"], "colour": colour, weight_key(cat): weight["value"], "recipe": rid}
            if recipe["model"]:
                base.update(cast=cast, scene=scene)
            decos = [] if recipe.get("requires_decoration") else [{"decoration": "none"}]
            for p in recipe["placements"]:
                mx = cat["decoration_placements"].get(p, {}).get("max_cm")
                if isinstance(mx, (int, float)) and not isinstance(mx, bool):
                    decos.append({"decoration": "design", "design": design, "technique": longest,
                                  "placement": p, "size_cm": mx})
            out += [{**base, **d} for d in decos]
    return out


def longest_prompt_words(scope: str = "all") -> int:
    """The most words (as compile_spec counts them, active prompt rules included) of any dashboard prompt a rule
    with this applies_to reaches: "all", "packshot", "on_model", a garment kind's id or a catalogue id."""
    recipes = load_recipes()["recipes"]

    def reached(a: dict) -> bool:
        model = bool(recipes[a["recipe"]]["model"])
        return (scope in ("all", a["catalogue"]) or scope == ("on_model" if model else "packshot")
                or scope == kind_of(load_catalogue(a["catalogue"]))["id"])
    return max((compile_spec(build_spec(a)).word_count for a in longest_answers() if reached(a)), default=0)
