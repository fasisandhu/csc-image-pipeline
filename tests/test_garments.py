"""Garment kinds (plan 5): every catalogue names a kind, and brand/garment_kinds.json holds each kind's wording."""
from __future__ import annotations

import json

import pytest

from pipeline import compile as compiler
from pipeline import garments, logo, qa
from pipeline.garments import CATALOGUE_DIR, CompileError, catalogues, kind_of, kinds, load_catalogue

KIND_KEYS = {"label", "noun", "plural", "fabric_fallback", "texture", "construction_keys", "checklist_tags",
             "repair_codes", "negatives", "ref_roles", "segment", "logo", "creases", "alt_weight", "recipes", "brain",
             "drawing"}
SEGMENT_KEYS = {"subject", "worn", "parts", "worn_excludes"}
LOGO_KEYS = {"scale_measure", "scale_words", "assumed_cm", "panel", "occluders", "front_placements"}
RECIPE_IDS = ("packshot-front", "packshot-back", "on-model-front", "on-model-back", "flat-lay")


def _brand(name: str) -> dict:
    return json.loads((garments.ROOT / "brand" / name).read_text(encoding="utf-8"))


def test_every_catalogue_has_a_known_kind():
    paths = sorted(CATALOGUE_DIR.glob("*.json"))
    assert paths
    for path in paths:
        assert kind_of(load_catalogue(path.stem))["id"] == "hoodie", path.name


def test_unknown_kind_refused():
    with pytest.raises(CompileError, match="unknown garment kind"):
        kind_of({"id": "x", "kind": "cape"})
    with pytest.raises(CompileError, match="unknown garment kind"):
        kind_of({"id": "x"})  # no kind at all


def test_unknown_catalogue_refused():
    with pytest.raises(CompileError, match="unknown catalogue entry 'no-such-style'"):
        load_catalogue("no-such-style")
    with pytest.raises(CompileError, match="unknown catalogue entry"):
        load_catalogue("../brand/brand")  # an id is a file name in catalogue/, never a path


def test_kind_schema():
    repair_codes = _brand("repairs.json")["codes"]
    recipes = _brand("recipes.json")["recipes"]
    assert kinds()
    for kid, kind in kinds().items():
        assert KIND_KEYS <= set(kind), kid
        assert SEGMENT_KEYS <= set(kind["segment"]), kid
        assert LOGO_KEYS <= set(kind["logo"]), kid
        assert {"anchor", "layout"} <= set(kind["ref_roles"]), kid
        assert "rule_example" in kind["brain"], kid
        assert all(code in repair_codes for code in kind["repair_codes"]), kid
        assert all(rid in recipes for rid in kind["recipes"]), kid


def test_hoodie_kind_equals_todays_code():
    # Scaffolding: Task 2 deletes the ref_roles, segment, negatives and must_show assertions, and Task 3 the
    # assumed_cm and front_placements ones, each when its constant leaves the code. The snapshot keeps the values.
    from studio import worker

    hoodie = kinds()["hoodie"]
    assert hoodie["ref_roles"]["anchor"] == compiler.REF_ROLES["anchor"]
    assert hoodie["ref_roles"]["layout"] == compiler.REF_ROLES["layout"]
    seg = hoodie["segment"]
    assert f"{seg['worn']}, {seg['parts']}; fabric only, excluding {seg['worn_excludes']}" == qa.GARMENT_TARGET
    assert hoodie["negatives"] == _brand("qa_checklist.json")["negatives"]
    assert hoodie["logo"]["assumed_cm"] == logo.ASSUMED_CHEST_WIDTH_CM
    assert hoodie["logo"]["front_placements"] == list(worker.FRONT_PLACEMENTS)
    recipes = _brand("recipes.json")["recipes"]
    for rid in RECIPE_IDS:
        assert hoodie["recipes"][rid]["must_show"] == recipes[rid]["must_show"], rid


def test_catalogues_ordered_by_kind():
    assert list(catalogues()) == ["pullover-classic", "pullover-oversized", "zip"]


def test_kinds_and_catalogues_read_their_paths_on_every_call(monkeypatch, tmp_path):
    (tmp_path / "kinds.json").write_text(json.dumps({"kinds": {"b": {}, "a": {}}}), encoding="utf-8")
    folder = tmp_path / "catalogue"
    folder.mkdir()
    for name, kind in (("x-one", "a"), ("w-two", "b"), ("y-three", "a")):
        (folder / f"{name}.json").write_text(json.dumps({"id": name, "kind": kind}), encoding="utf-8")
    monkeypatch.setattr(garments, "KINDS_PATH", tmp_path / "kinds.json")
    monkeypatch.setattr(garments, "CATALOGUE_DIR", folder)
    assert list(kinds()) == ["b", "a"]  # file order
    assert list(catalogues()) == ["w-two", "x-one", "y-three"]  # kind order, then file name
    assert garments.kind_for_spec({"shot": {"garment": {"catalogue": "y-three"}}}) == {"id": "a"}


def test_compile_names_still_importable():
    assert compiler.CompileError is CompileError
    assert compiler.is_missing is garments.is_missing
    assert compiler.is_missing("TODO: later") and compiler.is_missing(None) and not compiler.is_missing("set-in")
