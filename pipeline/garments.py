"""Garment kinds: every catalogue entry names a kind, and brand/garment_kinds.json holds each kind's wording (its
reference roles, segmentation target, logo geometry, checklist tags, repair codes and recipe overrides).

A style's weight is a GSM (gsm_options with weight_look) or a named fabric option (fabric_options); weight_key,
weight_options, weight_value and weight_token are the one reading of it. A shot id and an anchor file name carry its
token: the GSM number, or the fabric option id.

A decoration technique's wording, composite preset and placed note come from brand/techniques.json (technique,
placed_note).

Readers use CATALOGUE_DIR, KINDS_PATH and TECHNIQUES_PATH at call time, so a test can point them at a temporary
folder. Nothing is cached: an edited file counts on the next call.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOGUE_DIR = ROOT / "catalogue"
KINDS_PATH = ROOT / "brand" / "garment_kinds.json"
TECHNIQUES_PATH = ROOT / "brand" / "techniques.json"
_CATALOGUE_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]*")  # a file name in catalogue/, never a path


class CompileError(ValueError):
    """The spec contradicts the catalogue or brand kit."""


def is_missing(value) -> bool:
    return value is None or value == "" or (isinstance(value, str) and value.strip().upper().startswith("TODO"))


def article(phrase: str) -> str:
    """Indefinite article for a phrase: "an oversized", "an 85mm", "a 50mm"."""
    w = phrase.strip().lower()
    return "an" if w[:1] in "aeiou" or w.startswith(("8", "11", "18")) else "a"


def kinds() -> dict[str, dict]:
    """The `kinds` object of brand/garment_kinds.json, in file order."""
    return json.loads(KINDS_PATH.read_text(encoding="utf-8"))["kinds"]


def _techniques() -> dict[str, dict]:
    return json.loads(TECHNIQUES_PATH.read_text(encoding="utf-8"))["techniques"]


def technique(name: str) -> dict:
    """A decoration technique's brand/techniques.json entry ({"preset", "prompt", "placed_note"}). An unknown name
    raises CompileError."""
    known = _techniques()
    if not isinstance(name, str) or name not in known:
        raise CompileError(f"decoration type {name!r} not offered")
    return known[name]


def placed_note(name: str) -> str | None:
    """Why a technique is never placed from the file (sublimation is dyed into the fabric), else None. An unknown name
    gives None, so an old ledger record still reads."""
    entry = _techniques().get(name) if isinstance(name, str) else None
    return (entry or {}).get("placed_note") or None


def load_catalogue(cat_id: str) -> dict:
    """catalogue/<cat_id>.json. An unknown id raises CompileError."""
    path = CATALOGUE_DIR / f"{cat_id}.json"
    if not isinstance(cat_id, str) or not _CATALOGUE_ID.fullmatch(cat_id) or not path.is_file():
        raise CompileError(f"unknown catalogue entry {cat_id!r}")
    return json.loads(path.read_text(encoding="utf-8"))


def catalogues() -> dict[str, dict]:
    """Every catalogue entry by id, ordered by its kind's position in kinds(), then by file name. An entry whose kind
    is unknown comes last (kind_of refuses it wherever it is used)."""
    order = {kid: i for i, kid in enumerate(kinds())}

    def rank(cat: dict) -> int:
        kid = cat.get("kind")
        return order.get(kid, len(order)) if isinstance(kid, str) else len(order)

    entries = [(path.stem, json.loads(path.read_text(encoding="utf-8")))
               for path in sorted(CATALOGUE_DIR.glob("*.json"))]
    entries.sort(key=lambda e: (rank(e[1]), e[0]))
    return dict(entries)


def kind_of(cat: dict) -> dict:
    """The catalogue entry's kind: its brand/garment_kinds.json entry plus "id". A missing or unknown kind raises
    CompileError."""
    kid, known = cat.get("kind"), kinds()
    if not isinstance(kid, str) or kid not in known:
        raise CompileError(f"catalogue {cat.get('id')!r}: unknown garment kind {cat.get('kind')!r}")
    return {**known[kid], "id": kid}


def kind_for_spec(spec: dict) -> dict:
    """The kind of a shot spec's garment."""
    return kind_of(load_catalogue(spec["shot"]["garment"]["catalogue"]))


def construction_parts(cat: dict, kind: dict) -> list[str]:
    """The catalogue's confirmed construction parts, in the kind's construction_keys order. A string part is used as
    is; a dict part (a zip) gives its type, plus ", <finish> finish" when the finish is set. A missing or TODO part,
    or a dict part whose type is TODO, is left out."""
    con = cat.get("construction") or {}
    parts = []
    for key in kind["construction_keys"]:
        value = con.get(key)
        if isinstance(value, str) and not is_missing(value):
            parts.append(value)
        elif isinstance(value, dict) and not is_missing(value.get("type")):
            finish = value.get("finish")
            parts.append(value["type"] + ("" if is_missing(finish) else f", {finish} finish"))
    return parts


def construction_fill(cat: dict, kind: dict) -> dict[str, str]:
    """Each confirmed string construction part, by its catalogue key, for repair templates ({collar}, {trims},
    {cuffs}): the kind's construction_keys first, then any other part. A missing or TODO part, or a dict part (a zip),
    is left out, so a template that names it fails loudly instead of rendering a TODO."""
    con = cat.get("construction") or {}
    keys = [k for k in kind.get("construction_keys", []) if k in con] + [k for k in con if not k.startswith("_")]
    return {k: con[k] for k in dict.fromkeys(keys) if isinstance(con[k], str) and not is_missing(con[k])}


def logo_scale(cat: dict, kind: dict) -> tuple[float, bool]:
    """(cm, assumed): the width a logo is scaled against. The catalogue's size-M measure named by the kind's
    logo.scale_measure when it is a positive number, else the kind's logo.assumed_cm (assumed True)."""
    logo = kind["logo"]
    value = ((cat.get("measurements_cm") or {}).get("M") or {}).get(logo["scale_measure"])
    if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
        return float(value), False
    return float(logo["assumed_cm"]), True


WEIGHT_KEYS = ("gsm", "fabric")  # the answer and spec garment keys a weight can take
_FABRIC_ID = re.compile(r"[a-z][a-z0-9-]*")  # a fabric option id: no "_", never all digits (it goes into file names)


def weight_key(cat: dict) -> str:
    """"gsm" for a style sold by GSM (gsm_options with weight_look), "fabric" for one sold by named fabric options
    (fabric_options). A catalogue gives exactly one of them; neither or both raises CompileError."""
    has = [key for key, field in (("gsm", "gsm_options"), ("fabric", "fabric_options")) if cat.get(field)]
    if len(has) != 1:
        raise CompileError(f"catalogue {cat.get('id')!r}: give gsm_options or fabric_options, not both")
    return has[0]


def weight_options(cat: dict) -> list[dict]:
    """The style's weights in catalogue order, each {"id", "value", "label", "look"}: a GSM's id is its number as text
    and its value the number; a fabric option's id and value are its id, its label its name. A fabric id that is not
    lower-case letters, digits and hyphens starting with a letter raises CompileError."""
    if weight_key(cat) == "gsm":
        looks = cat.get("weight_look") or {}
        return [{"id": str(g), "value": g, "label": f"{g} GSM", "look": looks.get(str(g), "")}
                for g in cat["gsm_options"]]
    out = []
    for f in cat["fabric_options"]:
        if not isinstance(f.get("id"), str) or not _FABRIC_ID.fullmatch(f["id"]):
            raise CompileError(f"catalogue {cat.get('id')!r}: fabric id {f.get('id')!r} must be lower-case letters, "
                               "digits and hyphens, starting with a letter")
        if not all(isinstance(f.get(k), str) and f[k].strip() for k in ("name", "look")):
            raise CompileError(f"catalogue {cat.get('id')!r}: fabric {f['id']!r} needs a name and a look")
        out.append({"id": f["id"], "value": f["id"], "label": f["name"], "look": f["look"]})
    return out


def weight_value(cat: dict, garment: dict) -> int | str:
    """The garment's weight (a spec garment, or answers): its "gsm" or "fabric", whichever the style is sold by, and
    one the style offers. Both keys, the other key alone, or a weight not offered raise CompileError."""
    if all(k in garment for k in WEIGHT_KEYS):
        raise CompileError("give gsm or fabric, not both")
    key = weight_key(cat)
    if key not in garment:
        raise CompileError(f"give {key} for {cat.get('id')}")
    v = garment[key]
    if key == "gsm":
        if v not in cat["gsm_options"]:
            raise CompileError(f"{v} GSM not offered for {cat.get('id')}")
        return v
    if not isinstance(v, str) or v not in [o["id"] for o in weight_options(cat)]:
        raise CompileError(f"fabric {v!r} not offered for {cat.get('id')}")
    return v


def weight_token(cat: dict, garment: dict) -> str:
    """The weight's part of a shot id and an anchor file name: the GSM as a whole number ("450", from 450, 450.0 or
    "450"), or the fabric option id (only one the style offers). Only the style's own key is read, so a left-over
    answer for the other weight never changes it."""
    key = weight_key(cat)
    if key == "fabric":
        return weight_value(cat, {"fabric": garment.get("fabric")})
    v = garment.get("gsm")
    try:
        if isinstance(v, bool):
            raise ValueError(v)
        return str(int(float(v) if isinstance(v, str) else v))
    except (TypeError, ValueError):
        raise CompileError(f"{v} GSM not offered for {cat.get('id')}") from None


def weight_option(cat: dict, garment: dict) -> dict:
    """The weight_options entry of the garment's weight (weight_value checks it first)."""
    value = weight_value(cat, garment)
    return next(o for o in weight_options(cat) if o["value"] == value)


def checklist_tags(cat: dict, kind: dict) -> set[str]:
    """The brand/qa_checklist.json "when" tags a style supplies: its kind's, its catalogue's own, and "gsm" for a
    style sold by GSM, else "fabric"."""
    weight = "gsm" if cat.get("gsm_options") else "fabric"
    return set(kind["checklist_tags"]) | set(cat.get("checklist_tags", [])) | {weight}


def has_pockets(cat: dict, kind: dict) -> bool:
    """Whether the style has pockets: the kind lists pockets among its construction parts and the catalogue gives them,
    even when their type is not confirmed yet (a TODO string still means a pocket exists). A missing or null pocket
    means none. A wording that names pockets (a hands line, a repair) is for such a style only."""
    value = (cat.get("construction") or {}).get("pockets")
    return "pockets" in kind["construction_keys"] and isinstance(value, str) and bool(value.strip())


def when_active(when: str, active: set[str]) -> bool:
    """Whether a brand/qa_checklist.json `when` holds for the active tags: one tag, or several joined with "+" (all must
    hold); a leading "!" means the tag is absent."""
    return all((term[1:] not in active) if term.startswith("!") else (term in active) for term in when.split("+"))


def code_applies(code: str, rule: dict, cat: dict) -> bool:
    """Whether a brand/repairs.json code (its `rule`) applies to a catalogue style: False when the rule `needs` a part
    the style does not have confirmed. The part is the catalogue's construction key of that name, else its top-level
    field (such as "shoulder"); a missing or TODO value, or a dict part (a zip) whose type is TODO, is unconfirmed.
    A rule without `needs` applies to every style of the kinds that use the code."""
    needs = rule.get("needs")
    return part_confirmed(cat, needs) if needs else True


def part_confirmed(cat: dict, part: str) -> bool:
    """Whether a catalogue style has a part confirmed: its construction key of that name, else its top-level field
    (such as "shoulder"). A missing, null or TODO value, or a dict part (a zip) whose type is TODO, is not."""
    con = cat.get("construction") or {}
    value = con[part] if part in con else cat.get(part)
    if isinstance(value, dict):
        value = value.get("type")
    return not is_missing(value)


def fill_words(text: str, kind: dict) -> str:
    """A recipe's {garment} and {texture} placeholders in the kind's words; any other brace is left as it is."""
    return text.replace("{garment}", kind["noun"]).replace("{texture}", kind["texture"])


def kind_for_image(image) -> dict:
    """The kind of a logged render: its ledger entry, then its shot's spec. An unlogged image, or one whose spec is
    gone, raises CompileError."""
    from . import ledger, qa

    refused = CompileError(f"{Path(image).name}: no logged shot to tell its garment kind")
    entry = ledger.find(image)
    if not entry or not entry.get("shot_id"):
        raise refused
    try:
        spec = json.loads(qa.spec_path(entry["shot_id"]).read_text(encoding="utf-8"))
    except FileNotFoundError:
        raise refused from None
    return kind_for_spec(spec)


UNCONFIRMED_NOTE = "Some details aren't confirmed with the factory yet; images show only what's confirmed."


def prompt_gaps(cat: dict) -> list[str]:
    """The names of the prompt facts a style leaves out because the factory has not confirmed them: "fit" or "shoulder"
    when missing, each of the kind's construction parts that is TODO, and "weight" when a weight look is missing. A
    part that is None is not part of this style and is no gap."""
    kind = kind_of(cat)
    gaps = [key for key in ("fit", "shoulder") if is_missing(cat.get(key))]
    con = cat.get("construction") or {}
    for key in kind["construction_keys"]:
        value = con.get(key, "TODO")
        if isinstance(value, dict):
            value = value.get("type")
        if value is not None and is_missing(value):
            gaps.append(key)
    if any(is_missing(o["look"]) for o in weight_options(cat)):
        gaps.append("weight")
    return gaps


def style_info(cat: dict) -> dict:
    """What the builder shows of a style: its kind id, its page drawing (the catalogue's own, else the kind's) and the
    unconfirmed-details note (None when nothing is left out of its prompts)."""
    kind = kind_of(cat)
    return {"kind": kind["id"], "drawing": cat.get("drawing") or kind["drawing"],
            "note": UNCONFIRMED_NOTE if prompt_gaps(cat) else None}
