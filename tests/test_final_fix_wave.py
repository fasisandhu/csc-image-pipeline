"""Plan 5's final fix wave: the live demo's findings (D1-D3), the final review's minors (R1-R6) and the parked minors
(P1-P8). Hoodie strings stay pinned by tests/test_hoodie_snapshot.py; nothing here is paid."""
from __future__ import annotations

import re

from pipeline.compile import WORD_RANGE, compile_spec, load_json
from pipeline.garments import catalogues, kind_of, kinds, load_catalogue, weight_key, weight_options
from pipeline.specs import build_spec

from test_app import client, isolated  # noqa: F401  (fixtures)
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


# --- D2: a must-show line that names a part the style hasn't confirmed is left out --------------------------------
def _shows(spec: dict) -> tuple[list[str], str, list[str]]:
    c = compile_spec(spec)
    return spec["shot"]["must_show"], c.prompts["paragraph"], c.qa


def test_must_show_leaves_out_unconfirmed_parts():
    parts = kinds()["jacket"]["must_show_parts"]
    assert parts == {"the front closure": "closure", "the collar": "collar"}
    for recipe in ("packshot-front", "on-model-front", "flat-lay"):
        must, paragraph, qa = _shows(_plain("jacket-bomber", recipe))  # closure and collar: TODO
        assert "the front closure" not in must and "the collar" not in must, recipe
        assert "Shows: the front closure" not in qa and "Shows: the collar" not in qa, recipe
        visible = re.search(r"Clearly visible: [^.]*\.", paragraph)
        assert visible and "closure" not in visible.group() and "collar" not in visible.group(), recipe
    must, _, qa = _shows(_plain("jacket-varsity"))  # snap front confirmed; collar TODO
    assert "the front closure" in must and "Shows: the front closure" in qa and "the collar" not in must
    must, _, qa = _shows(_plain("jacket-work"))  # corduroy collar confirmed; closure TODO
    assert "the collar" in must and "Shows: the collar" in qa and "the front closure" not in must
    assert "the cuffs and hem" in _plain("jacket-work")["shot"]["must_show"]  # not tied to a part: every jacket has them


def test_no_must_show_line_names_an_unconfirmed_part():
    from pipeline.garments import part_confirmed

    for a in combos():
        cat = load_catalogue(a["catalogue"])
        parts = kind_of(cat).get("must_show_parts") or {}
        for item in build_spec(a)["shot"]["must_show"]:
            assert item not in parts or part_confirmed(cat, parts[item]), (a, item)


# --- D3: the tile note and the preview's catalogue warning agree -------------------------------------------------
def test_style_note_and_catalogue_warning_agree(client):
    from pipeline.garments import style_info
    from studio.notes import CATALOGUE_NOTE

    seen = {True: [], False: []}
    for cid, cat in catalogues().items():
        answers = {"purpose": "website", "catalogue": cid, "colour": "navy",
                   weight_key(cat): weight_options(cat)[0]["value"], "recipe": "packshot-front", "decoration": "none"}
        r = client.post("/api/preview", json={"answers": answers})
        assert r.status_code == 200, (cid, r.text)
        body = r.json()
        note = style_info(cat)["note"]
        assert body["style_note"] == note, cid
        assert (CATALOGUE_NOTE in body["warnings"]) == (note is not None), cid
        seen[note is not None].append(cid)
    assert "tee-boxy" in seen[False] and "jacket-bomber" in seen[True]  # both cases are exercised


def test_working_values_still_named_in_the_preview(client):
    """A style with `_confirm` working values (a copied max size, a fit wording) says so at style level: true whether
    or not a given shot uses one, and never at odds with the style note, which only says gaps are left out."""
    from studio.notes import WORKING_NOTE

    for cid, cat in catalogues().items():
        answers = {"purpose": "website", "catalogue": cid, "colour": "navy",
                   weight_key(cat): weight_options(cat)[0]["value"], "recipe": "packshot-front", "decoration": "none"}
        body = client.post("/api/preview", json={"answers": answers}).json()
        assert (WORKING_NOTE in body["warnings"]) == bool(cat.get("_confirm")), cid


# --- R1: a hand-typed repair code of another kind is refused before anything is formatted ------------------------
def test_repair_refuses_a_code_of_another_kind():
    import pytest

    from pipeline import repair

    for cid in ("jacket-work", "jacket-bomber"):
        with pytest.raises(SystemExit, match=r"^error: pocket_shape is not used for jackets"):
            repair.repair_prompt("pocket_shape", _plain(cid))
    with pytest.raises(SystemExit, match=r"^error: drawcord_shape is not used for tees"):
        repair.repair_prompt("drawcord_shape", _plain("tee-boxy"))
    for cid, cat in catalogues().items():  # every refusal names the kind; no out-of-kind code builds a prompt
        kind = kind_of(cat)
        for code, rule in load_json("brand/repairs.json")["codes"].items():
            if rule["fix"] == "repair" and code not in kind["repair_codes"]:
                with pytest.raises(SystemExit, match=f"not used for {kind['plural']}"):
                    repair.repair_prompt(code, _plain(cid))


def test_qa_and_repair_skill_names_the_kind_codes():
    from pathlib import Path

    skill = (Path(__file__).resolve().parents[1] / "plugins/csc-studio/skills/qa-and-repair/SKILL.md").read_text()
    assert "Codes are the keys of `codes` in `brand/repairs.json`" not in skill
    assert "the codes `pipeline.qa` accepts for the shot's garment kind" in skill
    assert "| `person (<code>)` |" in skill  # the qa CLI's "next: person (logo_text)" (P2)
    assert "collar, closure and trims on a jacket" not in skill  # a jacket's closure may be unconfirmed (D2)


# --- R4: one bad catalogue file never breaks the builder for every style ------------------------------------------
def test_a_bad_catalogue_file_is_skipped_and_named(client, monkeypatch, tmp_path, caplog):
    import json
    import logging
    import shutil

    from pipeline import garments
    from studio import questions

    real = garments.CATALOGUE_DIR
    for path in real.glob("*.json"):
        shutil.copy(path, tmp_path / path.name)
    work = json.loads((real / "jacket-work.json").read_text(encoding="utf-8"))
    bad = {
        "zz-no-kind": {k: v for k, v in work.items() if k != "kind"},
        "zz-odd-kind": {**work, "kind": "cape"},
        "zz-no-weight": {k: v for k, v in work.items() if k != "fabric_options"},
    }
    for cid, cat in bad.items():
        (tmp_path / f"{cid}.json").write_text(json.dumps({**cat, "id": cid}), encoding="utf-8")
    monkeypatch.setattr(garments, "CATALOGUE_DIR", tmp_path)
    monkeypatch.setattr(questions, "_WARNED", set())

    with caplog.at_level(logging.WARNING):
        for answers in ({}, {"catalogue": "pullover-oversized"}, {"catalogue": "jacket-work"}):
            r = client.post("/api/questions", json={"answers": answers})
            assert r.status_code == 200, r.text
            body = r.json()
            assert set(body["styles"]) == {p.stem for p in real.glob("*.json")}, answers
            options = next(s for s in body["sections"] if s["id"] == "catalogue")["options"]
            assert not {o["id"] for o in options} & set(bad), answers
    warned = [rec.getMessage() for rec in caplog.records if rec.levelno == logging.WARNING]
    for cid in bad:  # each named once, by its file, on the server's console
        assert sum(f"catalogue/{cid}.json" in m for m in warned) == 1, (cid, warned)
    r = client.post("/api/questions", json={"answers": {"catalogue": "zz-no-kind"}})
    assert r.status_code == 200 and r.json()["styles"].get("zz-no-kind") is None  # a bad style's answer is dropped


# --- R5: a jersey's failed fabric line has a remake code, as a tee's has -----------------------------------------
def test_jersey_fabric_code_routes_like_the_tee_one(monkeypatch):
    from pipeline import garments, ledger, qa
    from studio import library

    rules = load_json("brand/repairs.json")["codes"]
    assert rules["fabric_look"] == {"fix": "regenerate", "words": "the fabric look"}
    assert "fabric_look" in kinds()["jersey"]["repair_codes"] and "drape_too_thin" in kinds()["tee"]["repair_codes"]
    assert "fabric_look" not in kinds()["hoodie"]["repair_codes"]  # hoodies keep their own codes
    for cid in ("jersey-soccer", "jersey-rugby", "jersey-basketball"):
        cat = load_catalogue(cid)
        assert garments.code_applies("fabric_look", rules["fabric_look"], cat), cid
        assert qa.codes_not_used(_plain(cid), ["fabric_look"]) == [], cid
        assert "fabric_look" not in library.change_codes(_plain(cid)), cid  # a new image, not a repair
    entry = {"shot_id": "zz-test-none", "file": "out/finals/zz-test-none.png"}
    for used, want in ((0, "regenerate"), (2, "flag")):  # a new image while the shot has some left, then a person
        finals = [{"status": "ok", "shot_id": "zz-test-none", "phase": "final"}] * (used + 1)
        monkeypatch.setattr(ledger, "entries", lambda: finals)
        assert qa.next_action(entry, ["fabric_look"]) == qa.next_action(entry, ["drape_too_thin"]) == (want, None)
    assert library.code_words("fabric_look") == "the fabric look"


# --- R6: the work jacket's and bomber's centre chest wait for their front closure, as the varsity's does ---------
UNCONFIRMED_CLOSURE = "TODO: the front closure is not confirmed and may split the chest; confirm with the factory"


def test_jackets_with_an_unconfirmed_closure_offer_no_centre_chest():
    from studio.questions import resolve

    for cid in ("jacket-work", "jacket-bomber"):
        cat = load_catalogue(cid)
        assert cat["construction"]["closure"].startswith("TODO"), cid
        places = cat["decoration_placements"]
        assert places["centre chest"]["max_cm"] == UNCONFIRMED_CLOSURE, cid
        assert (places["left chest"]["max_cm"], places["full back"]["max_cm"]) == (9, 30), cid  # these stay
        assert "centre chest" not in " ".join(cat["_confirm"]), cid  # its max is no longer a copied value
        section = next(s for s in resolve({"catalogue": cid}) if s.id == "placement")
        centre = next(o for o in section.options if o.id == "centre chest")
        assert centre.disabled and centre.reason == "max size not set yet", cid
        assert not next(o for o in section.options if o.id == "left chest").disabled, cid
    assert all(a["placement"] != "centre chest" for a in combos(("jacket-work", "jacket-bomber"))
               if a.get("decoration") == "design")


# --- P2: the qa CLI sends a failed sublimation logo to a person, never to "composite" -----------------------------
def _qa_after_one_repair(monkeypatch, tmp_path, answers: dict, *fail: str) -> list[dict]:
    import json

    import dotenv

    from pipeline import ledger, qa

    spec = build_spec(answers)
    path = tmp_path / "spec.json"
    path.write_text(json.dumps(spec), encoding="utf-8")
    sid, final = spec["shot"]["shot_id"], "out/finals/zz-test-cli_final.jpg"
    image = qa.ROOT / "out" / "finals" / "zz-test-cli_final_repair1.jpg"
    rows = [{"status": "ok", "shot_id": sid, "phase": "final", "file": final},
            {"status": "ok", "shot_id": sid, "phase": "repair", "root": final, "file": f"out/finals/{image.name}"}]
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(ledger, "entries", lambda: rows)
    monkeypatch.setattr(ledger, "record", lambda e: rows.append(e) or e)
    monkeypatch.setattr(qa, "spec_path", lambda shot_id: path)
    monkeypatch.setattr(qa, "colour_check", lambda *a: {"result": "pass", "mask_source": "fake"})
    monkeypatch.setattr(qa, "stray_text_check", lambda *a: {"result": "pass"})
    monkeypatch.setattr(qa.shutil, "move", lambda src, dest: None)
    assert qa.main([str(image), "--fail", *fail]) == 0
    return rows[2:]


SUBLIMATED_TEE = {"catalogue": "tee-graphic", "colour": "washed-black", "fabric": "heavyweight-jersey",
                  "recipe": "packshot-front", "decoration": "design", "design": "oakmere-athletic",
                  "technique": "sublimation", "placement": "centre chest", "size_cm": 22}


def test_qa_cli_sends_a_failed_sublimation_logo_to_a_person(monkeypatch, tmp_path, capsys):
    rows = _qa_after_one_repair(monkeypatch, tmp_path, SUBLIMATED_TEE, "logo_text")
    out = capsys.readouterr().out.splitlines()
    assert "verdict fail  codes ['logo_text']  next: person (logo_text)" in out
    assert ("PERSON  The logo did not pass its check. Sublimation is dyed into the fabric, so it can't be placed "
            "from the file. A person decides.") in out
    assert not any("next: composite" in line for line in out)
    (event,) = [r for r in rows if r.get("event") == "qa"]  # the record is the chain's own, as the studio's
    assert (event["next"], event["next_code"]) == ("composite", "logo_text")

    rows = _qa_after_one_repair(monkeypatch, tmp_path, {**SUBLIMATED_TEE, "technique": "puff print"}, "logo_text")
    out = capsys.readouterr().out.splitlines()
    assert "verdict fail  codes ['logo_text']  next: composite logo_text" in out  # a placeable technique: unchanged
    assert not any(line.startswith("PERSON") for line in out)


def test_jacket_purposes_name_no_part_a_style_may_leave_unconfirmed():
    """A kind-wide purpose sentence is shared by every jacket, so it never names a part that must_show_parts gates
    (the front closure, the collar): a style whose part is TODO would be asked for it anyway (the bomber's invented
    zip hardware in the plan-5 demo). Confirmed parts still reach the prompt through must_show."""
    from pipeline.garments import kinds
    kind = kinds()["jacket"]
    gated = [p.removeprefix("the ") for p in kind["must_show_parts"]]
    for rid, recipe in kind["recipes"].items():
        for word in gated + ["front closed"]:
            assert word not in recipe["purpose"], (rid, word)
