"""Review and Library show client artwork (studio.library.client_logo, the raster flag, unmeasured logo words).

The test_review_api env (fake brain, in-memory ledger, temporary database and specs folder): no paid calls. Client
logos go in the conftest's isolated registry; their files under clients/zz-test-*, removed by client_folders.
"""
import uuid
from contextlib import closing

import pytest

from pipeline import clients
from studio import db, library
from studio.worker import NEEDS_VECTOR, Worker

from test_clients import VECTOR_SVG, png_logo
from test_review_api import CAPTIONS, DECORATED, check, client, env, job, logo_result, post, steps  # noqa: F401  (fixtures)


@pytest.fixture(autouse=True)
def _client_files(client_folders):
    """Every test here uploads client logos: their clients/zz-test-* folders are removed afterwards."""
    yield


def client_design(raster: bool = False, text: str | None = "NORTHBANK") -> tuple[str, dict]:
    """A confirmed client logo (a vector SVG, or a transparent PNG: raster artwork); its client name and entry."""
    who = f"ZZ Test {uuid.uuid4().hex[:8]}"
    data, filename = (png_logo(), "logo.png") if raster else (VECTOR_SVG, "logo.svg")
    e = clients.upload(data, filename, who, "owner")
    return who, clients.confirm(e["id"], text, "owner")


def mockup(design_id: str) -> dict:
    return {"purpose": "client", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
            "recipe": "packshot-front", "decoration": "design", "design": design_id,
            "technique": "screen print", "placement": "left chest", "size_cm": 9}


def logo_check(codes=(), nxt="approve", code=None, unmeasured=()):
    """A check whose logo verification found the left-chest logo with these codes (none: it passed)."""
    measured = {"size_cm_est": None if "size" in unmeasured else 8.8,
                "ink_de": None if "ink" in unmeasured else 1.6}
    logo = {"result": "fail" if codes else "pass",
            "decorations": [{"placement": "left chest", "found": True, "codes": list(codes),
                             "unmeasured": list(unmeasured), **measured}]}
    return {**check(list(codes), nxt, code), "logo": logo}


def test_review_item_names_the_client_logo(env, client):
    who, design = client_design()
    j = env.final(mockup(design["id"]), result=logo_check())
    item = client.get(f"/api/reviews/{j.id}").json()
    assert item["client_logo"] == {"client": who, "raster": False, "has_text": True}
    assert item["caption"] == CAPTIONS["concept_render"] and item["actions"]["approve"] is True
    for private in (design["file"], design["id"], "NORTHBANK", "clients/"):  # no file, id or logo text
        assert private not in str(item["client_logo"])

    sample = env.final(DECORATED, result=check())
    assert client.get(f"/api/reviews/{sample.id}").json()["client_logo"] is None
    with closing(db.connect()) as conn:
        assert library.client_logo(db.get_job(conn, sample.id)["spec"]) is None


def test_raster_logo_flag_asks_for_a_vector_file(env, client):
    """A raster client logo fails its check, is repaired once and fails again: the worker hands it to a person with
    the NEEDS_VECTOR reason (never a composite), and Review shows that reason with no Approve."""
    who, design = client_design(raster=True, text=None)
    j = env.final(mockup(design["id"]), review="checking")
    (first,) = steps(j.id)
    with closing(db.connect()) as conn:
        db.set_step(conn, first["id"], "done", output=j.file, cost_usd=0.01,
                    result=logo_check(["logo_shape"], "repair", "logo_shape"))
    env.record({"event": "logo_verify", "file": j.file, "shot_id": j.sid, "result": "fail",
                "decorations": logo_check(["logo_shape"])["logo"]["decorations"]})
    fixed = env.image("finals", f"{j.sid}_repair1")
    env.record({"shot_id": j.sid, "tier": "premium", "provider": "gemini", "model": "gemini-3-pro-image",
                "phase": "repair", "status": "ok", "file": fixed, "root": j.file, "reason_code": "logo_shape",
                "cost_usd": 0.134})
    env.step(j.id, "repair", j.file, fixed, code="logo_shape", cost=0.134)
    again = logo_check(["logo_shape"], "composite", "logo_shape")
    env.step(j.id, "check", fixed, fixed, result=again, cost=0.01)
    with closing(db.connect()) as conn:
        last = db.steps_for(conn, j.id)[-1]
        state, reason, then = Worker(db.connect)._decide(conn, last, db.get_job(conn, j.id), again)
        assert (state, reason, then) == ("needs_person", NEEDS_VECTOR, None)
        db.set_review(conn, j.id, state, reason=reason)

    item = client.get(f"/api/reviews/{j.id}").json()
    assert item["review"] == "needs_person" and item["reason"] == NEEDS_VECTOR
    assert item["actions"]["approve"] is False and item["actions"]["anchor"] is False
    assert item["actions"]["reject"] is True and item["logo_note"] == library.LOGO_NOT_CLEARED
    assert item["client_logo"] == {"client": who, "raster": True, "has_text": False}
    assert item["caption"] == CAPTIONS["concept_render"]
    assert [s["kind"] for s in steps(j.id)] == ["check", "repair", "check"]  # no composite step
    r = post(client, j.id, "approve", {"note": "looks fine"})
    assert r.status_code == 409 and job(j.id)["review"] == "needs_person"


def test_library_item_marks_client_and_raster(env, client):
    who, design = client_design(raster=True, text=None)
    j = env.final(mockup(design["id"]), result=logo_check())  # its logo passed verification
    assert post(client, j.id, "approve").status_code == 200
    r = client.get("/api/library")
    assert r.status_code == 200, r.text
    (item,) = [i for i in r.json()["items"] if i["id"] == j.id]
    assert item["client_logo"] == {"client": who, "raster": True, "has_text": False}
    assert item["client_logo"]["raster"] is True and item["caption"] == CAPTIONS["concept_render"]
    assert item["purpose"] == "client"
    assert design["file"] not in r.text and design["png"] not in r.text  # never a client file path

    sample = env.final(DECORATED, result=logo_result())  # a sample design, verified
    assert post(client, sample.id, "approve").status_code == 200
    (plain,) = [i for i in client.get("/api/library").json()["items"] if i["id"] == sample.id]
    assert plain["client_logo"] is None


def test_unmeasured_logo_words(env, client):
    who, design = client_design()
    j = env.final(mockup(design["id"]), review="needs_person", reason="please look",
                  result=logo_check(["logo_size"], "flag", unmeasured=["size"]))
    item = client.get(f"/api/reviews/{j.id}").json()
    assert item["checks"]["logo"] == [{"placement": "left chest", "ok": False, "box": None,
                                       "words": "The logo needs a look: the logo size; its size could not be measured"}]
    assert item["actions"]["approve"] is False

    both = {"placement": "left chest", "found": True, "codes": ["logo_size", "logo_colour"],
            "unmeasured": ["size", "ink"], "size_cm_est": None, "ink_de": None}
    (words,) = library._logo_words({"decorations": [both]})
    assert words["words"] == ("The logo needs a look: the logo size, the logo colours; "
                              "its size and colours could not be measured")
