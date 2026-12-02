"""Plan 5's final fix wave: the live demo's findings (D1-D3), the final review's minors (R1-R6) and the parked minors
(P1-P8). Hoodie strings stay pinned by tests/test_hoodie_snapshot.py; nothing here is paid."""
from __future__ import annotations

import re

from pipeline.compile import WORD_RANGE, compile_spec
from pipeline.garments import catalogues, kind_of, kinds, load_catalogue, weight_key, weight_options
from pipeline.specs import build_spec

from test_new_styles import combos

HARDWARE = "The jacket's hardware, including any zip pulls, snaps or rivets, is plain and unmarked."
JACKETS = ("jacket-varsity", "jacket-work", "jacket-bomber")


def _plain(cid: str, recipe: str = "packshot-front", **more) -> dict:
    cat = load_catalogue(cid)
    answers = {"catalogue": cid, "colour": "navy", weight_key(cat): weight_options(cat)[0]["value"],
               "recipe": recipe, "decoration": "none", **more}
    if recipe.startswith("on-model"):
        answers.update(cast="Leo", scene="warm-studio")
    return build_spec(answers)


# --- D1: plain, unmarked hardware on jackets -----------------------------------------------------------------------
def test_jacket_prompts_ask_for_plain_hardware():
    assert kinds()["jacket"]["hardware"] == HARDWARE
    seen = set()
    for a in combos(JACKETS):
        c = compile_spec(build_spec(a))
        paragraph = c.prompts["paragraph"]
        assert paragraph.count(HARDWARE) == 1, a
        assert WORD_RANGE[0] <= c.word_count <= WORD_RANGE[1] and not re.search(r"TODO|confirm", paragraph, re.I), a
        seen.add(a["catalogue"])
    assert seen == set(JACKETS)


def test_only_jackets_carry_the_hardware_line():
    for cid, cat in catalogues().items():
        if kind_of(cat)["id"] == "jacket":
            continue
        assert "hardware" not in kind_of(cat), cid
        assert "hardware" not in compile_spec(_plain(cid)).prompts["paragraph"], cid
