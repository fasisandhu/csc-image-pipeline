import pytest

from studio.tasks import read_brief


class FakeBrain:
    def __init__(self, data):
        self.data, self.calls = data, []

    def ask_json(self, task, prompt, schema, images=(), user="owner"):
        self.calls.append((task, prompt, schema, user))
        return type("R", (), {"data": self.data, "provider": "fake", "fallback": False})()


def run(data, answers=None):
    return read_brief("anything", FakeBrain(data), answers)


def test_valid_answers_kept():
    r = run({"colour": "olive", "decoration": "design", "placement": "full back"})
    assert r["answers"] == {"colour": "olive", "decoration": "design", "placement": "full back"}
    assert r["provider"] == "fake" and r["fallback"] is False


def test_invented_values_dropped():
    assert run({"colour": "#123456", "gsm": "500", "cast": "Zara"})["answers"] == {}


def test_unknown_colour_becomes_hint():
    r = run({"colour": None, "colour_word": "teal"})
    assert "colour" not in r["answers"] and r["colour_hint"] == "teal" and "colour" in r["unknown"]


@pytest.mark.parametrize("word, hint", [
    ("teal", "teal"),
    ("  dark green ", "dark green"),
    ("blue-grey", "blue-grey"),
    ("Payne's grey", "Payne's grey"),
    ("Payne’s grey", "Payne’s grey"),
    ("a" * 40, "a" * 40),
    ("a" * 41, None),
    ("teal/../../.env", None),
    ("GEMINI_API_KEY=abc", None),
    ("teal 2", None),
    ("", None),
])
def test_colour_hint_is_plain_words_only(word, hint):
    """Defence in depth: the free-text hint reaches the browser, so only a short plain colour word passes."""
    assert run({"colour": None, "colour_word": word})["colour_hint"] == hint


def test_existing_answers_win():
    assert run({"gsm": "380"}, {"gsm": 450})["answers"] == {"gsm": 450}


def test_dependent_values_kept_together():
    r = run({"decoration": "design", "placement": "full back", "recipe": "on-model-back"})
    assert r["answers"] == {"decoration": "design", "placement": "full back", "recipe": "on-model-back"}


def test_placement_dropped_when_recipe_cannot_show_it():
    r = run({"recipe": "packshot-front", "placement": "full back"})
    assert r["answers"] == {"recipe": "packshot-front"}


def test_non_scalar_values_dropped_without_error():
    r = run({"colour": ["olive"], "gsm": {"a": 1}, "cast": "Amir"})
    assert "colour" not in r["answers"] and "gsm" not in r["answers"]


def test_numbers_become_int():
    r = run({"gsm": "380", "decoration": "design", "placement": "full back", "size_cm": "30"})
    assert r["answers"]["gsm"] == 380 and r["answers"]["size_cm"] == 30
    assert isinstance(r["answers"]["gsm"], int) and isinstance(r["answers"]["size_cm"], int)


def test_schema_and_prompt_cover_hidden_sections():
    b = FakeBrain({})
    read_brief("olive hoodie", b)
    task, prompt, schema, user = b.calls[0]
    assert task == "read_brief" and user == "owner"
    assert schema["additionalProperties"] is False
    assert set(schema["required"]) == set(schema["properties"])
    assert {"placement", "size_cm", "colour", "colour_word"} <= set(schema["properties"])
    assert "full back" in prompt and "olive hoodie" in prompt


def test_validation_repeats_until_nothing_changes(monkeypatch):
    """A value accepted only because of one that is then dropped goes too (as app.usable does)."""
    from studio import tasks

    real = tasks.valid_value

    def valid(sid, value, answers):
        # stand-in for a view-aware size limit: with no placement, a front packshot shows at most 22 cm
        if sid == "size_cm" and answers.get("recipe") == "packshot-front" and "placement" not in answers:
            return value <= 22
        return real(sid, value, answers)

    monkeypatch.setattr(tasks, "valid_value", valid)
    r = run({"recipe": "packshot-front", "decoration": "design", "placement": "full back", "size_cm": 30})
    # full back is not visible from the front, so the 30 cm it allowed is dropped with it
    assert r["answers"] == {"recipe": "packshot-front", "decoration": "design"}
    r = run({"recipe": "packshot-front", "decoration": "design", "placement": "full back", "size_cm": 20})
    assert r["answers"] == {"recipe": "packshot-front", "decoration": "design", "size_cm": 20}


# --- plan 5 Task 4: the brain names the garment kind ------------------------------------------------------------------
def _snapshot() -> dict:
    import json
    from pathlib import Path

    return json.loads((Path(__file__).parent / "snapshots" / "hoodie.json").read_text(encoding="utf-8"))


def test_visual_review_names_the_kind_and_its_codes(monkeypatch, tmp_path):
    import copy

    from pipeline import garments
    from studio.tasks import visual_review

    snap = _snapshot()
    checklist = snap["compiled"]["ovs-wblack-450-anchor-front"]["qa"]
    hoodie = {**garments.kinds()["hoodie"], "id": "hoodie"}
    brain = FakeBrain({"lines": []})
    visual_review(tmp_path / "zz-test.png", checklist, brain, kind=hoodie)
    assert [c[1] for c in brain.calls] == snap["visual_review"]  # a hoodie's prompt is unchanged, word for word

    zz = copy.deepcopy(hoodie)
    zz.update(noun="zz", plural="zzs", repair_codes=["hands"])
    brain = FakeBrain({"lines": [{"text": checklist[0], "ok": False, "code": "drawcord_shape", "note": "x"}]})
    v = visual_review(tmp_path / "zz-test.png", checklist, brain, kind=zz)
    task, prompt, schema, _ = brain.calls[0]
    assert prompt.startswith("Look at this zz image") and "what zzs usually look like" in prompt
    assert prompt.endswith("Reason codes: hands")
    item = schema["properties"]["lines"]["items"]
    assert [c for alt in item["properties"]["code"]["anyOf"] for c in alt.get("enum", [])] == ["hands"]
    assert v["lines"][0]["ok"] is False and v["lines"][0]["code"] is None  # a code of another kind is dropped

    brain = FakeBrain({"lines": []})  # no kind: the neutral words and every code, as before
    visual_review(tmp_path / "zz-test.png", checklist, brain)
    prompt = brain.calls[0][1]
    assert prompt.startswith("Look at this garment image") and "what garments usually look like" in prompt


def test_read_brief_and_draft_rule_wording():
    from pipeline import garments
    from studio.tasks import draft_rule, rule_scopes

    b = FakeBrain({})
    read_brief("olive hoodie", b)
    assert b.calls[0][1].startswith("Read this garment image request and fill in only what the text states or "
                                    "clearly implies. ")

    hoodie = {**garments.kinds()["hoodie"], "id": "hoodie"}
    b = FakeBrain({"prompt_text": "The hood stands up.", "applies_to": "hoodie"})
    assert draft_rule("hood flat", b, kind=hoodie) == {"prompt_text": "The hood stands up.", "applies_to": "hoodie"}
    _, prompt, schema, _ = b.calls[0]
    assert "AI-generated hoodie image" in prompt and "The hood stands up in a full, rounded shape." in prompt
    kind_ids, style_ids = list(garments.kinds()), list(garments.catalogues())
    kinds_text = kind_ids[0] if len(kind_ids) == 1 else ", ".join(kind_ids[:-1]) + " or " + kind_ids[-1]
    assert f"one kind of garment: {kinds_text}, or one style id: {', '.join(style_ids)}." in prompt
    assert "hoodie" in schema["properties"]["applies_to"]["enum"]
    assert schema["properties"]["applies_to"]["enum"] == rule_scopes() == [
        "all", "packshot", "on_model", *garments.kinds(), *garments.catalogues()]

    b = FakeBrain({"prompt_text": "", "applies_to": "all"})
    draft_rule("too dark", b)  # no kind: neutral words and a garment-neutral example
    prompt = b.calls[0][1]
    assert "AI-generated garment image" in prompt and "The fabric lies in smooth, even folds." in prompt
    assert "hood" not in prompt.replace(f"one kind of garment: {kinds_text}", "")


def test_kind_scope_names():
    from pipeline import garments
    from studio import library, tasks

    kinds = garments.kinds()
    labels = {o["value"]: o["label"] for o in library.scope_options()}
    assert [o["value"] for o in library.scope_options()] == tasks.rule_scopes()
    assert all(labels[k] == kinds[k]["label"] for k in kinds)
    assert labels["hoodie"] == "Hoodies" and labels["pullover-oversized"] == "Oversized Pullover Hoodie"
