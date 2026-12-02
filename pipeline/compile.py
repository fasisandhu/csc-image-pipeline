"""Shot spec -> provider prompts, negative list and QA checklist.

Facts come only from catalogue/ and brand/. Values that are missing or start with "TODO"
are left out of the prompt and reported as warnings, never invented.

    python -m pipeline.compile specs/<shot>.json [...]   # writes prompts/<shot_id>.json and .md

A shot with a client's logo is kept out of the tracked folders (the repo is public): its prompts go to out/prompts/,
and its spec belongs in out/specs/, never specs/. So do the prompts of any shot whose paragraph uses a prompt rule drafted
from a client shot's rejection note (the note may name the client). A client logo nobody confirmed is never compiled.
"""
from __future__ import annotations

import json
import os
import re
import sys
import threading
from dataclasses import asdict, dataclass, field
from pathlib import Path

from .designs import NOT_CONFIRMED, design_for, is_client, is_raster, ref_png
from .garments import (CompileError, article, checklist_tags, construction_parts, has_pockets, is_missing, kind_of,
                       load_catalogue, placed_note, technique, weight_key, weight_option, when_active)

ROOT = Path(__file__).resolve().parent.parent
SPECS_DIR = ROOT / "specs"                      # hand-written specs (tracked): never a client's
PROMPTS_DIR = ROOT / "prompts"                  # compiled prompts (tracked)
CLIENT_PROMPTS_DIR = ROOT / "out" / "prompts"   # a client shot's compiled prompts (git-ignored)
CLIENT_SPEC_REFUSED = "A spec with a client logo belongs in out/specs/ (git-ignored), never specs/."
# Raster artwork is never composited (CLAUDE.md: only from the real vector file), so it can't be left for later.
RASTER_PLACEHOLDER = ("A raster client logo can't be placed later; it must be rendered and verified "
                      "(generate_and_verify).")
# A technique with a placed_note (brand/techniques.json: sublimation is dyed into the fabric) is never placed later
# either: the compiler refuses it as a placeholder with its note and this.
RENDER_AND_VERIFY = "It must be rendered and verified (generate_and_verify)."

WORD_RANGE = (120, 220)
# Rejection notes become rules here (finish.record_verdict); a person switches each on. Only status "active" rules
# whose applies_to matches the shot ("all", "packshot" or "on_model", its garment kind's id, or the catalogue id) reach
# a prompt.
RULES_PATH = ROOT / "brand" / "prompt_rules.json"

# Reference roles every kind shares. The anchor and layout roles name garment parts, so each kind holds its own
# (brand/garment_kinds.json ref_roles); a layout sketch's garment is a fast draft's guess, so its role takes only the
# sketch's framing and pose (final review I1a).
REF_ROLES = {
    "cast": "the exact person; match face, hair, skin tone and build",
    "artwork": "the logo artwork; reproduce its shapes, colours and any text exactly",
}


@dataclass
class Compiled:
    shot_id: str
    tier: str
    size: str
    aspect: str
    refs: list[dict]
    prompts: dict  # keyed by adapter prompt_format: "paragraph", "flux_json"
    negatives: list[str]
    qa: list[str]
    warnings: list[str] = field(default_factory=list)
    word_count: int = 0
    client: bool = False  # client artwork, or a rule from a client shot (client_rule): written only to out/prompts/


def load_json(rel: str | Path) -> dict:
    return json.loads((ROOT / rel).read_text(encoding="utf-8"))


def load_rules() -> dict:
    """brand/prompt_rules.json ({"rules": [...]}); no file yet means no rules."""
    if not RULES_PATH.exists():
        return {"rules": []}
    return json.loads(RULES_PATH.read_text(encoding="utf-8"))


def save_rules(doc: dict) -> None:
    """Write brand/prompt_rules.json whole: a temporary file next to it, then a replace, so no reader sees half."""
    tmp = RULES_PATH.with_name(f"{RULES_PATH.name}.{os.getpid()}.{threading.get_ident()}.tmp")
    try:
        tmp.write_text(json.dumps(doc, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        os.replace(tmp, RULES_PATH)
    finally:
        tmp.unlink(missing_ok=True)


def _sentence(text: str) -> str:
    text = text.strip().rstrip(".")
    return text[:1].upper() + text[1:] + "." if text else ""


def _join(items: list[str], sep: str = ", ") -> str:
    items = [i for i in items if i]
    return items[0] if len(items) == 1 else sep.join(items[:-1]) + sep.rstrip() + " and " + items[-1]


def _lower_first(text: str) -> str:
    return text[:1].lower() + text[1:]


def resolve_colour(colour: str | dict) -> dict:
    """Colour is free choice: a brand/palette.json id, or a custom {"name", "hex"}."""
    if isinstance(colour, str):
        palette = load_json("brand/palette.json")["colours"]
        if colour not in palette:
            raise CompileError(f"colour {colour!r} not in brand/palette.json; use a palette id or {{\"name\", \"hex\"}}")
        return palette[colour]
    if not colour.get("name") or not re.fullmatch(r"#[0-9A-Fa-f]{6}", colour.get("hex") or ""):
        raise CompileError(f"custom colour needs a name and a #RRGGBB hex, got {colour!r}")
    return colour


def ref_roles(kind: dict) -> dict:
    """The shared reference roles plus the kind's anchor and layout roles."""
    return {**REF_ROLES, "anchor": kind["ref_roles"]["anchor"], "layout": kind["ref_roles"]["layout"]}


def _ref_role(path: str, kind: dict) -> str:
    roles = ref_roles(kind)
    if path.startswith("refs/anchors/"):
        return roles["anchor"]
    if path.startswith("refs/cast/"):
        return roles["cast"]
    return roles["layout"]


def compile_spec(spec: dict, layout_refs: list[str] = ()) -> Compiled:
    """layout_refs: picked drafts attached to a final as layout sketches."""
    brand = load_json("brand/brand.json")
    cast_kit = load_json("brand/cast.json")["cast"]
    checklist = load_json("brand/qa_checklist.json")
    s, shot = spec["set"], spec["shot"]
    warn: list[str] = []

    # --- garment, from catalogue ---------------------------------------------------------
    g = shot["garment"]
    cat = load_catalogue(g["catalogue"])
    kind = kind_of(cat)
    roles = ref_roles(kind)
    colour = resolve_colour(g["colour"])
    by_gsm = weight_key(cat) == "gsm"
    option = weight_option(cat, g)  # the GSM or named fabric the style offers; anything else is refused
    if by_gsm:
        weight_look = cat["weight_look"][str(g["gsm"])]
        fabric = next((f for f in (cat.get("fabric"), kind.get("fabric_fallback")) if not is_missing(f)), "")
        weight = f"{g['gsm']} GSM {fabric}" if fabric else f"{g['gsm']} GSM"
        look_sentence, flux_look = f"The fabric {weight_look}", f"fabric {weight_look}"
    else:  # a named fabric: its name is the weight, its look a noun phrase
        weight, weight_look = option["label"], option["look"]
        look_sentence, flux_look = f"The fabric is {weight_look}", f"fabric is {weight_look}"

    for key in ("fit", "shoulder"):
        if is_missing(cat.get(key)):
            warn.append(f"catalogue {cat['id']}: {key} missing")
    for note in cat.get("_confirm", []):
        warn.append(f"catalogue {cat['id']}: unconfirmed {note}")
    hex_ = colour["hex"]
    colour_text = f"{colour['name']} ({hex_})"

    construction = construction_parts(cat, kind)
    fit = "" if is_missing(cat.get("fit")) else _lower_first(cat["fit"].rstrip("."))
    shoulder = "" if is_missing(cat.get("shoulder")) else cat["shoulder"]
    if shoulder and "shoulder" not in fit.lower():
        fit = f"{fit}, {shoulder} shoulder" if fit else f"{shoulder} shoulder"

    garment_text = " ".join(filter(None, [
        _sentence(f"The garment is {article(cat['style_name'])} {cat['style_name'].lower()} in {weight}" + (f": {fit}" if fit else "")),
        _sentence(look_sentence),
        _sentence(f"The colour is {colour_text}"),
        _sentence("Construction: " + (" and ".join(construction) if len(construction) == 2 else _join(construction, "; ")))
        if construction else "",
        _sentence(kind.get("hardware") or ""),  # a kind's plain-hardware sentence (jackets); none for the others
    ]))

    # --- references (order = image numbering) --------------------------------------------
    refs: list[dict] = []

    def add_ref(path: str, role: str) -> None:
        if not (ROOT / path).exists():
            warn.append(f"reference {path} not found (not yet approved?), skipped")
            return
        if all(r["path"] != path for r in refs):
            refs.append({"path": path, "role": role})

    for r in s.get("reference_images", []):
        path, role = (r["path"], r.get("role")) if isinstance(r, dict) else (r, None)
        add_ref(path, role or _ref_role(path, kind))
    for path in layout_refs:
        add_ref(Path(path).as_posix(), roles["layout"])

    # --- decoration and labels -----------------------------------------------------------
    deco_text, has_logo = [], False
    for d in shot.get("decoration", []):
        if is_client(d.get("artwork") or "") and design_for(d["artwork"]) is None:  # pending, or no entry at all
            raise CompileError(NOT_CONFIRMED)
        if d.get("render_mode") != "generate_and_verify" and is_raster(d.get("artwork") or ""):
            raise CompileError(RASTER_PLACEHOLDER)
        note = placed_note(d.get("type"))
        if note and d.get("render_mode") != "generate_and_verify":  # e.g. sublimation: dyed in, never placed later
            raise CompileError(f"{note} {RENDER_AND_VERIFY}")
        place = cat["decoration_placements"].get(d["placement"])
        if place is None:
            raise CompileError(f"placement {d['placement']!r} not offered for {cat['id']}")
        if d["type"] not in cat["decoration_types"]:
            raise CompileError(f"decoration type {d['type']!r} not offered")
        wording = technique(d["type"])["prompt"]  # brand/techniques.json: "puff print" reads "raised puff print"
        if is_missing(place["max_cm"]):
            warn.append(f"{d['placement']}: max size not set in catalogue, size unchecked")
        elif d["size_cm"] > place["max_cm"]:
            raise CompileError(f"{d['placement']} {d['size_cm']} cm exceeds max {place['max_cm']} cm")
        if d.get("render_mode") == "generate_and_verify":
            has_logo = True
            ref = ref_png(d["artwork"])
            add_ref(ref, roles["artwork"])
            n = next((i + 1 for i, r in enumerate(refs) if r["path"] == ref), None)
            source = f"the logo shown in Image {n}" if n else "the logo artwork"
            text = (design_for(d["artwork"]) or {}).get("text")
            deco_text.append(_sentence(f"At the {d['placement']}, about {d['size_cm']} cm wide, is {wording} of {source}, reproduced exactly"
                                       + (f", reading \"{text}\" spelled exactly" if text else "")))
        else:
            deco_text.append(_sentence(
                f"The {d['placement']} is a clean, flat, plain area about {d['size_cm']} cm wide, ready for {wording} added later"
            ))
    if not shot.get("decoration"):
        deco_text.append("The garment is plain and unbranded.")
    neck = shot.get("labels", {}).get("neck")
    if neck:
        w, h = cat["labels"]["neck"]["size_cm"]
        deco_text.append(_sentence(f"Inside the neck sits a {w} by {h} cm woven label {neck}"))

    # --- model ---------------------------------------------------------------------------
    m = shot.get("model", {})
    model_text, cast_desc = "", ""
    if m.get("present"):
        member = cast_kit.get(m["cast"])
        if member is None:
            raise CompileError(f"unknown cast member {m['cast']!r}")
        cast_desc = member["description"]
        if not is_missing(member.get("reference_sheet")):
            add_ref(member["reference_sheet"], roles["cast"])
        else:
            warn.append(f"cast {m['cast']}: no approved reference sheet yet, face consistency relies on the description")
        model_text = " ".join([
            _sentence(f"Worn by a model ({cast_desc}), {m['pose']}"),
            kind["creases"],
        ])

    # --- camera, light, style ------------------------------------------------------------
    cam = shot["camera"]
    camera_text = _sentence(f"Camera: {cam['angle']}, {cam['lens']} lens, {cam['framing']}")
    scopes = {"all", kind["id"], cat["id"], "on_model" if m.get("present") else "packshot"}
    used = [r for r in load_rules()["rules"]
            if r.get("status") == "active" and r.get("applies_to") in scopes and r.get("prompt_text")]
    rule_text = " ".join(_sentence(r["prompt_text"]) for r in used)
    style_block = s.get("style_block") or brand["style_block"]
    if style_block != brand["style_block"]:
        warn.append("set style_block differs from brand/brand.json")
    ref_text = " ".join(f"Image {i + 1} is {r['role']}." for i, r in enumerate(refs))

    paragraph = " ".join(filter(None, [
        _sentence(shot["purpose"]),
        garment_text,
        " ".join(deco_text),
        model_text,
        _sentence(f"Clearly visible: {_join(shot['must_show'])}") if shot.get("must_show") else "",
        camera_text,
        _sentence(shot["lighting"]),
        _sentence(shot["background"]),
        rule_text,
        _sentence(f"Style: {style_block}"),
        ref_text,
    ]))
    words = len(paragraph.split()) - len(ref_text.split())  # reference-role lines do not count toward the limit
    if not WORD_RANGE[0] <= words <= WORD_RANGE[1]:
        warn.append(f"paragraph prompt is {words} words, outside {WORD_RANGE[0]}-{WORD_RANGE[1]}")

    flux = {
        "subject": shot["purpose"] + (f"; worn by {cast_desc}, {m['pose']}" if cast_desc else ""),
        "garment": f"{cat['style_name'].lower()}, {weight}, {fit}; {flux_look}; "
                   f"colour {colour_text}" + "".join(f"; {part}" for part in construction),
        "decoration": " ".join(deco_text),
        "scene": shot["background"],
        "camera": f"{cam['angle']}, {cam['lens']}, {cam['framing']}",
        "lighting": shot["lighting"],
        "style": style_block,
    }

    # --- QA checklist --------------------------------------------------------------------
    active = {"always"} | checklist_tags(cat, kind)
    if has_pockets(cat, kind):
        active.add("pockets")
    if shoulder:  # a confirmed shoulder: its line names it; an unknown one is never written into the checklist
        active.add("shoulder")
    if m.get("present"):
        active.add("model")
    if shot.get("decoration"):
        active.add("decoration")
    if has_logo:
        active.add("logo")
    weight_fill = ({"gsm": g["gsm"], "weight_look": weight_look} if by_gsm
                   else {"fabric_name": option["label"], "fabric_look": option["look"]})
    fill = {"shoulder": shoulder, **weight_fill,
            "colour_name": colour["name"], "colour_hex": hex_, "cast": m.get("cast", "")}
    qa = [i["text"].format(**fill) for i in checklist["items"] if when_active(i["when"], active)]
    qa += [f"Shows: {x}" for x in shot.get("must_show", [])]
    qa += [f"Free of: {x}" for x in shot.get("avoid", [])]

    return Compiled(
        shot_id=shot["shot_id"],
        tier=shot["tier"],
        size=s.get("resolution", "2K"),
        aspect=s.get("aspect_ratio", "4:5"),
        refs=refs,
        prompts={"paragraph": paragraph, "flux_json": json.dumps(flux, ensure_ascii=False)},
        negatives=list(shot.get("avoid", [])) + kind["negatives"],
        qa=qa,
        warnings=warn,
        word_count=words,
        client=has_client_artwork(spec) or any(client_rule(r) for r in used),
    )


def client_rule(rule: dict) -> bool:
    """Whether a prompt rule came from a client shot's rejection (its note, and so its sentence, may name the client):
    marked "client" by finish.record_verdict, or, for a rule from before that mark, a shot id holding a client
    design id ("-client-")."""
    return rule.get("client") is True or "-client-" in str(rule.get("from_shot") or "")


def has_client_artwork(spec: dict) -> bool:
    """Whether any decoration's artwork is a client's (designs.is_client)."""
    return any(is_client(d.get("artwork") or "") for d in (spec.get("shot") or {}).get("decoration") or [])


def compile_file(path: str | Path, layout_refs: list[str] = ()) -> Compiled:
    """Compile a spec file. A client's spec inside the tracked specs/ folder is refused (CompileError)."""
    spec = json.loads(Path(path).read_text(encoding="utf-8"))
    if has_client_artwork(spec) and Path(path).resolve().is_relative_to(SPECS_DIR.resolve()):
        raise CompileError(CLIENT_SPEC_REFUSED)
    return compile_spec(spec, layout_refs)


def write(c: Compiled) -> Path:
    """Write <shot_id>.json and .md to prompts/, or to the git-ignored out/prompts/ for a client shot."""
    out = CLIENT_PROMPTS_DIR if c.client else PROMPTS_DIR
    out.mkdir(parents=True, exist_ok=True)
    (out / f"{c.shot_id}.json").write_text(json.dumps(asdict(c), indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    flux = json.dumps(json.loads(c.prompts["flux_json"]), indent=2, ensure_ascii=False)
    md = [
        f"# {c.shot_id}", "", f"Tier **{c.tier}**, {c.size}, {c.aspect}", "",
        f"## Nano Banana prompt ({c.word_count} words)", "", c.prompts["paragraph"], "",
        "## FLUX.2 klein prompt", "", "```json", flux, "```", "",
        "## References", "", *([f"{i + 1}. `{r['path']}`: {r['role']}" for i, r in enumerate(c.refs)] or ["(none)"]), "",
        "## QA checklist", "", *[f"- [ ] {q}" for q in c.qa], "",
        "## Negatives", "", *[f"- {n}" for n in c.negatives], "",
        "## Warnings", "", *([f"- {w}" for w in c.warnings] or ["(none)"]), "",
    ]
    md_path = out / f"{c.shot_id}.md"
    md_path.write_text("\n".join(md), encoding="utf-8")
    return md_path


if __name__ == "__main__":
    for p in sys.argv[1:]:
        c = compile_file(p)
        print(f"{c.shot_id}: {c.word_count} words, {len(c.refs)} refs, {len(c.warnings)} warnings -> {write(c).relative_to(ROOT)}")
