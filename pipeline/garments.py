"""Garment kinds: every catalogue entry names a kind, and brand/garment_kinds.json holds each kind's wording (its
reference roles, segmentation target, logo geometry, checklist tags, repair codes and recipe overrides).

Readers use CATALOGUE_DIR and KINDS_PATH at call time, so a test can point them at a temporary folder. Nothing is
cached: an edited file counts on the next call.
"""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CATALOGUE_DIR = ROOT / "catalogue"
KINDS_PATH = ROOT / "brand" / "garment_kinds.json"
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


def checklist_tags(cat: dict, kind: dict) -> set[str]:
    """The brand/qa_checklist.json "when" tags a style supplies: its kind's, its catalogue's own, and "gsm" for a
    style sold by GSM, else "fabric"."""
    weight = "gsm" if cat.get("gsm_options") else "fabric"
    return set(kind["checklist_tags"]) | set(cat.get("checklist_tags", [])) | {weight}


def code_applies(code: str, rule: dict, cat: dict) -> bool:
    """Whether a brand/repairs.json code (its `rule`) applies to a catalogue style: False when the rule `needs` a part
    the style does not have confirmed. The part is the catalogue's construction key of that name, else its top-level
    field (such as "shoulder"); a missing or TODO value, or a dict part (a zip) whose type is TODO, is unconfirmed.
    A rule without `needs` applies to every style of the kinds that use the code."""
    needs = rule.get("needs")
    if not needs:
        return True
    con = cat.get("construction") or {}
    value = con[needs] if needs in con else cat.get(needs)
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
