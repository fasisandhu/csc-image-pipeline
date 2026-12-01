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
