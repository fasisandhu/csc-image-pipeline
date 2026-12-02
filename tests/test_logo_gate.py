"""The one logo rule (pipeline.logo.gate) the studio and the CLI share, and the strict logo.verify.

In-memory ledger and a temporary specs folder: no paid calls, nothing written to out/log.jsonl. Images are small real
files under out/finals (git-ignored) with zz-test names, removed afterwards together with their out/export folders.
"""
import json
import shutil
import sys
import uuid
from pathlib import Path
from types import SimpleNamespace

import dotenv
import numpy as np
import pytest
from PIL import Image

from pipeline import finish, ledger, logo, qa, repair
from pipeline.providers import vision as vision_mod
from pipeline.providers.vision import VisionResult
from pipeline.specs import build_spec

ROOT = Path(__file__).resolve().parents[1]
PLAIN = {"purpose": "website", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
         "recipe": "packshot-front", "decoration": "none"}
DECORATED = {**PLAIN, "decoration": "design", "design": "oakmere-athletic", "technique": "3D puff embroidery",
             "placement": "centre chest", "size_cm": 22}
INK = (0xED, 0xE6, 0xD6)  # oakmere-athletic's first ink colour, #EDE6D6
SELF = object()  # env.derived: the variant's own file


@pytest.fixture
def env(monkeypatch, tmp_path):
    rows: list[dict] = []

    def record(e):
        rows.append({"ts": ledger.now().isoformat(timespec="seconds"), **ledger.tags(), **e})
        return rows[-1]
    monkeypatch.setattr(ledger, "entries", lambda: rows)
    monkeypatch.setattr(ledger, "record", record)
    specs = tmp_path / "specs"
    specs.mkdir()
    real_spec_path = qa.spec_path

    def spec_path(shot_id):
        p = specs / f"{shot_id}.json"
        return p if p.exists() else real_spec_path(shot_id)
    monkeypatch.setattr(qa, "spec_path", spec_path)
    monkeypatch.setattr(finish, "spec_path", spec_path)
    s = SimpleNamespace(rows=rows, record=record, made=[], sids=[])

    def image(name: str, size=(40, 50), colour=(90, 90, 60), suffix=".jpg") -> Path:
        path = ROOT / "out" / "finals" / f"{name}{suffix}"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", size, colour).save(path)
        s.made.append(path)
        return path
    s.image = image

    def shot(answers=DECORATED, size=(40, 50), colour=(90, 90, 60), suffix=".jpg", artwork=None):
        """A logged final render of a new shot, with its spec in the temporary specs folder."""
        sid = f"zz-test-{uuid.uuid4().hex[:8]}"
        spec = build_spec(answers)
        spec["shot"]["shot_id"] = spec["set"]["set_id"] = sid
        if artwork:
            spec["shot"]["decoration"][0]["artwork"] = artwork
        (specs / f"{sid}.json").write_text(json.dumps(spec), encoding="utf-8")
        path = image(f"{sid}_final", size, colour, suffix)
        file = path.relative_to(ROOT).as_posix()
        record({"shot_id": sid, "tier": "premium", "provider": "gemini", "model": "gemini-3-pro-image",
                "phase": "final", "status": "ok", "file": file, "cost_usd": 0.134, "size": "2K", "aspect": "4:5"})
        s.sids.append(sid)
        return SimpleNamespace(sid=sid, spec=spec, path=path, file=file)
    s.shot = shot

    def derived(src, suffix: str, **fields) -> SimpleNamespace:
        """A variant of `src` (a shot namespace or a derived one), logged with these fields; SELF is its own file."""
        path = image(f"{Path(src.file).stem}_{suffix}")
        file = path.relative_to(ROOT).as_posix()
        fields = {k: file if v is SELF else v for k, v in fields.items()}
        record({"shot_id": src.sid, "provider": "local", "status": "ok", "file": file, "cost_usd": 0.0, **fields})
        return SimpleNamespace(sid=src.sid, spec=src.spec, path=path, file=file)
    s.derived = derived
    s.events = lambda kind: [r for r in rows if r.get("event") == kind]

    yield s
    for p in s.made:
        p.unlink(missing_ok=True)
    for sid in s.sids:
        shutil.rmtree(ROOT / "out" / "export" / sid, ignore_errors=True)


MEASURED = {"size_cm_est": 21.6, "ink_de": 1.8}  # what a found decoration's check measured


def verify_event(file: str, sid: str, codes=(), found=True, placements=("centre chest",), measured=MEASURED) -> dict:
    """A logo_verify ledger event as logo.verify records it, one decoration per placement. A found decoration carries
    its measurements (`measured`); one not found has none."""
    decos = [{"placement": p, "found": found, "codes": list(codes), **(measured if found else {})} for p in placements]
    return {"event": "logo_verify", "file": file, "shot_id": sid,
            "result": "fail" if codes or not found else "pass", "decorations": decos}


def qa_event(file: str, sid: str) -> dict:
    return {"event": "qa", "shot_id": sid, "file": file, "result": "pass", "reason_codes": []}


# --- the gate ----------------------------------------------------------------------------------------------------
def test_gate_leaves_undecorated_shots_alone(env):
    s = env.shot(PLAIN)
    assert logo.gate(s.path, s.spec) is None
    assert logo.gate(ROOT / "out" / "finals" / "zz-test-never-logged.jpg", s.spec) is None  # nothing to clear


PASS, FAIL, QA = "verify pass", "verify fail logo_text", "qa"


@pytest.mark.parametrize("events, expected, two", [
    ([], logo.NOT_CHECKED, False),
    ([PASS], None, False),
    ([PASS, QA], None, False),
    ([FAIL], logo.NOT_PASSED, False),
    ([PASS, QA, QA], logo.NOT_CHECKED, False),  # the newest check stopped before the logo (a budget stop)
    ([FAIL, PASS], None, False),
    ([PASS], logo.NOT_PASSED, True),  # one decoration found of two rendered
    ([QA], logo.NOT_CHECKED, False),
    ([FAIL, QA], logo.NOT_PASSED, False),
])
def test_gate_newest_check_decides(env, events, expected, two):
    s = env.shot()
    spec = s.spec
    if two:
        spec = json.loads(json.dumps(spec))
        spec["shot"]["decoration"].append({**spec["shot"]["decoration"][0], "placement": "left chest", "size_cm": 9})
    for e in events:
        if e == QA:
            env.record(qa_event(s.file, s.sid))
        else:
            env.record(verify_event(s.file, s.sid, codes=() if e == PASS else ["logo_text"]))
    with ledger.snapshot():
        assert logo.gate(s.path, spec) == expected


def test_gate_reads_events_of_this_file_only(env):
    """A check of another image, or of the same image after a move to out/reject (same file name), is matched by
    file name."""
    s, other = env.shot(), env.shot()
    env.record(verify_event(other.file, other.sid))
    assert logo.gate(s.path, s.spec) == logo.NOT_CHECKED
    env.record(verify_event(s.file, s.sid))
    moved = f"out/reject/{s.path.name}"
    env.record({"event": "moved", "file": s.file, "moved_to": moved})
    assert logo.gate(ROOT / moved, s.spec) is None


@pytest.mark.parametrize("measured", [
    {"size_cm_est": None, "ink_de": 1.8},  # no torso panel to scale from
    {"size_cm_est": 21.6, "ink_de": None},  # no ink pixels, or no ink colours to compare with
    {"size_cm_est": None, "ink_de": None},
    {},                                     # a check from before verify recorded its measurements
    {"ink_de": 1.8},
])
def test_gate_refuses_a_pass_that_measured_nothing(env, measured):
    """A found decoration with no reason code still fails the gate when its size or ink was never measured: an old
    check that passed without measuring anything does not clear a logo. A newer, measured pass does."""
    s = env.shot()
    env.record(verify_event(s.file, s.sid, measured=measured))
    assert env.events("logo_verify")[-1]["result"] == "pass"
    with ledger.snapshot():
        assert logo.gate(s.path, s.spec) == logo.NOT_PASSED
    env.record(verify_event(s.file, s.sid))
    with ledger.snapshot():
        assert logo.gate(s.path, s.spec) is None


OAKMERE = {"artwork": "brand/designs/oakmere-athletic.svg", "placement": "centre chest"}  # the shot's own design


def test_gate_follows_composite_lineage(env):
    s = env.shot()
    env.record(verify_event(s.file, s.sid, codes=["logo_text"]))
    assert logo.gate(s.path, s.spec) == logo.NOT_PASSED
    anchor = env.shot(PLAIN)  # the approved plain packshot the real logo goes onto

    # a studio composite onto the anchor is its own root, logged under the logo shot; its colour correction is made
    # from it
    comp = env.derived(s, "logo-oakmere-athletic-s1", phase="finish", op="composite", source=anchor.file, root=SELF,
                       composite=OAKMERE)
    cc = env.derived(comp, "cc", phase="finish", op="colour_correct", source=comp.file, root=comp.file)
    for img in (comp, cc):
        assert logo.made_from_composite(ledger.find(img.path)) is True
        assert logo.gate(img.path, s.spec) is None

    # an AI repair redrew the composite: its logo needs its own passing check
    redrawn = env.derived(comp, "repair1", phase="repair", source=comp.file, root=comp.file, repair_of=comp.file)
    assert logo.made_from_composite(ledger.find(redrawn.path)) is False
    assert logo.gate(redrawn.path, s.spec) == logo.NOT_CHECKED
    env.record(verify_event(redrawn.file, redrawn.sid))
    assert logo.gate(redrawn.path, s.spec) is None

    # a colour correction of a plain render is no composite: it needs its own check too
    plain_cc = env.derived(s, "cc", phase="finish", op="colour_correct", source=s.file, root=s.file)
    assert logo.made_from_composite(ledger.find(plain_cc.path)) is False
    assert logo.gate(plain_cc.path, s.spec) == logo.NOT_CHECKED

    # a CLI composite (--as-shot, not its own root) onto a repair of the plain anchor: the Nov 1 Oakmere case
    g = env.shot()
    a = env.shot(PLAIN)
    a_r1 = env.derived(a, "repair1", phase="repair", root=a.file, repair_of=a.file)
    cli = env.derived(a_r1, "logo-oakmere-athletic", phase="finish", op="composite", source=a_r1.file, root=a.file,
                      shot_id=g.sid, composite=OAKMERE)
    assert repair.repairs_made(a.file)  # the old studio rule refused this one
    assert logo.gate(cli.path, g.spec) is None

    # final review I1, probe 1: the real logo placed over the shot's own failed render (its AI logo came out 14.6 cm
    # against 8 cm, so the AI lettering may stay visible around it), directly or through a colour correction
    own = env.derived(s, "logo-own", phase="finish", op="composite", source=s.file, root=s.file, composite=OAKMERE)
    own_cc = env.derived(s, "cc2", phase="finish", op="colour_correct", source=s.file, root=s.file)
    on_cc = env.derived(own_cc, "logo-on-cc", phase="finish", op="composite", source=own_cc.file, root=SELF,
                        composite=OAKMERE)
    for img in (own, on_cc):
        assert logo.gate(img.path, s.spec) == logo.NOT_PLAIN

    # probe 2: another confirmed vector design placed on a plain render, logged under the logo shot
    other = env.derived(s, "logo-kilnworks-kw", phase="finish", op="composite", source=anchor.file, root=SELF,
                        composite={"artwork": "brand/designs/kilnworks-kw.svg", "placement": "centre chest"})
    assert logo.gate(other.path, s.spec) == logo.DIFFERENT_DESIGN

    # a broken loop in the links ends; an unlogged file is refused
    loop = env.derived(s, "loop", phase="finish", op="colour_correct", source=SELF)
    assert logo.made_from_composite(ledger.find(loop.path)) is False
    assert logo.gate(ROOT / "out" / "finals" / "zz-test-never-logged.jpg", s.spec) == logo.NOT_LOGGED


def test_composite_clears_only_its_own_design_on_a_plain_render(env):
    """Final review I1: what was placed is the shot's own design (each rendered one), on a render shown to be plain."""
    s = env.shot()
    anchor = env.shot(PLAIN)
    by_id = env.derived(s, "logo-by-id", phase="finish", op="composite", source=anchor.file, root=SELF,
                        composite={"artwork": "oakmere-athletic"})  # the same design, named by its id
    assert logo.gate(by_id.path, s.spec) is None
    blank = env.derived(s, "logo-blank", phase="finish", op="composite", source=anchor.file, root=SELF)
    assert logo.gate(blank.path, s.spec) == logo.DIFFERENT_DESIGN  # what it placed was never recorded

    # two rendered designs: one composite can't be both
    two = json.loads(json.dumps(s.spec))
    two["shot"]["decoration"].append({**two["shot"]["decoration"][0], "artwork": "brand/designs/kilnworks-kw.svg",
                                      "placement": "left chest", "size_cm": 9})
    good = env.derived(s, "logo-good", phase="finish", op="composite", source=anchor.file, root=SELF,
                       composite=OAKMERE)
    assert logo.gate(good.path, s.spec) is None and logo.gate(good.path, two) == logo.DIFFERENT_DESIGN

    # a source that is unlogged, has no spec, or already carries a composite is not shown to be plain
    unlogged = env.derived(s, "logo-unlogged", phase="finish", op="composite", root=SELF, composite=OAKMERE,
                           source="out/finals/zz-test-never-logged.jpg")
    assert logo.gate(unlogged.path, s.spec) == logo.SOURCE_UNKNOWN
    nospec = env.derived(SimpleNamespace(sid="zz-test-no-spec", file=anchor.file, spec=None), "nospec",
                         phase="final")
    gone = env.derived(s, "logo-gone", phase="finish", op="composite", source=nospec.file, root=SELF,
                       composite=OAKMERE)
    assert logo.gate(gone.path, s.spec) == logo.SOURCE_UNKNOWN
    on_anchor = env.derived(anchor, "logo-kilnworks-kw", phase="finish", op="composite", source=anchor.file,
                            root=SELF, composite={"artwork": "brand/designs/kilnworks-kw.svg"})
    twice = env.derived(s, "logo-twice", phase="finish", op="composite", source=on_anchor.file, root=SELF,
                        composite=OAKMERE)
    assert logo.gate(twice.path, s.spec) == logo.NOT_PLAIN


def test_studio_composite_onto_the_anchor_still_clears(env, monkeypatch):
    """The worker's own composite (the shot's design onto the approved anchor in out/finals) clears the gate."""
    from studio.worker import Worker

    s = env.shot()
    anchor = env.shot(PLAIN, size=(400, 500), colour=(30, 30, 30))
    monkeypatch.setattr(logo, "placement_geometry", lambda image, placement: {
        "centre": [200, 200], "torso_box": [60, 100, 340, 480], "occluders": []})
    out = Worker()._composite({"id": 9001, "input": anchor.file}, {"spec": s.spec})
    env.made.append(ROOT / out.output)
    entry = ledger.find(ROOT / out.output)
    assert entry["op"] == "composite" and entry["shot_id"] == s.sid and entry["source"] == anchor.file
    assert logo.gate(ROOT / out.output, s.spec) is None


def test_composite_scales_from_the_kind(env, monkeypatch, capsys):
    """composite scales by the image's own style: a catalogue chest width, else the kind's assumed width. The ledger
    fields keep their names, and the CLI warns, in the kind's words, only when the width was assumed."""
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(logo, "placement_geometry", lambda image, placement: {
        "centre": [200, 200], "torso_box": [60, 100, 340, 480], "occluders": []})
    art = "brand/designs/oakmere-athletic.svg"
    oversized = env.shot(PLAIN, size=(400, 500), colour=(30, 30, 30))
    classic = env.shot({**PLAIN, "catalogue": "pullover-classic"}, size=(400, 500), colour=(30, 30, 30))
    _, info = logo.composite(oversized.path, art, "centre chest", 22, "3d_puff")
    assert (info["chest_cm"], info["chest_cm_assumed"], info["px_per_cm"]) == (60.0, False, 4.67)
    assert type(info["chest_cm"]) is float
    _, info = logo.composite(classic.path, art, "centre chest", 22, "3d_puff")
    assert (info["chest_cm"], info["chest_cm_assumed"]) == (60.0, True) and type(info["chest_cm"]) is float
    assert list(info) == ["artwork", "placement", "size_cm", "preset", "px_per_cm", "chest_cm", "chest_cm_assumed",
                          "centre", "torso_box", "occluders"]

    for shot, warned in ((oversized, False), (classic, True)):
        monkeypatch.setattr(sys, "argv", ["pipeline.logo", "composite", str(shot.path), "--design", "oakmere-athletic",
                                          "--placement", "centre chest", "--size-cm", "22", "--preset", "3d_puff"])
        assert logo.main() == 0
        out = capsys.readouterr().out.splitlines()
        env.made.append(ROOT / env.rows[-1]["file"])
        warning = "warn  chest width not in catalogue; assumed 60.0 cm for scale"
        assert (warning in out) is warned, out

    unlogged = env.image("zz-test-unlogged", size=(400, 500))  # no ledger entry: no garment kind to scale by
    with pytest.raises(logo.LogoError, match="no logged shot"):
        logo.composite(unlogged, art, "centre chest", 22, "3d_puff")


def test_cli_composite_refuses_before_any_work(env, monkeypatch):
    """`python -m pipeline.logo composite` checks the gate's composite rule first: no vision call, nothing logged."""
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(logo, "placement_geometry", lambda *a: pytest.fail("vision called"))
    s = env.shot()
    anchor = env.shot(PLAIN)
    cases = [
        ([str(s.path), "--design", "oakmere-athletic"], logo.NOT_PLAIN),  # onto the logo shot's own render
        ([str(s.path), "--design", "oakmere-athletic", "--as-shot", s.sid], logo.NOT_PLAIN),
        ([str(anchor.path), "--design", "kilnworks-kw", "--as-shot", s.sid], logo.DIFFERENT_DESIGN),
    ]
    for args, reason in cases:
        monkeypatch.setattr(sys, "argv", ["pipeline.logo", "composite", *args, "--placement", "centre chest",
                                          "--size-cm", "22", "--preset", "3d_puff"])
        with pytest.raises(SystemExit) as e:
            logo.main()
        assert str(e.value) == f"error: {reason}", args
    assert not [r for r in env.rows if r.get("op") == "composite"]


# --- the CLI: approve and export ---------------------------------------------------------------------------------
def test_cli_refuses_an_uncleared_logo(env):
    s = env.shot(size=(820, 1025))
    env.record(verify_event(s.file, s.sid, codes=["logo_text"]))
    with pytest.raises(finish.LogoNotCleared, match="did not pass its check") as e:
        finish.record_verdict(s.path, "approved", "")
    assert isinstance(e.value, SystemExit) and str(e.value) == f"error: {s.path.name}: {logo.NOT_PASSED}"
    assert not env.events("approved")

    env.record({"event": "approved", "file": s.file, "shot_id": s.sid, "by": "user", "note": "before plan 4"})
    for pdf in (False, True):
        with pytest.raises(finish.LogoNotCleared, match="did not pass its check"):
            finish.export(s.path, pdf)
    assert not (ROOT / "out" / "export" / s.sid).exists() and not env.events("exported")

    assert finish.record_verdict(s.path, "rejected", "logo misspelled") == 0
    assert env.events("rejected")[-1]["note"] == "logo misspelled"

    never = env.shot(size=(820, 1025))  # approved, but its logo was never checked
    env.record({"event": "approved", "file": never.file, "shot_id": never.sid, "by": "user", "note": ""})
    with pytest.raises(finish.LogoNotCleared, match="has not been checked"):
        finish.export(never.path)
    assert not (ROOT / "out" / "export" / never.sid).exists()


def test_cli_approves_and_exports_a_cleared_logo(env):
    s = env.shot(size=(820, 1025))
    env.record(verify_event(s.file, s.sid))
    env.record(qa_event(s.file, s.sid))
    finish.record_verdict(s.path, "approved", "")
    assert env.events("approved")[-1]["file"] == s.file
    out = finish.export(s.path)
    assert out == ROOT / "out" / "export" / s.sid / s.path.stem
    assert sorted(p.name for p in out.iterdir()) == [f"{s.sid}-400.webp", f"{s.sid}-800.webp", f"{s.sid}.json"]
    assert env.events("exported")[-1]["file"] == s.file


def test_cli_unlogged_image_still_needs_approval(env, tmp_path):
    with pytest.raises(SystemExit, match="no approval") as e:
        finish.export(tmp_path / "x.jpg")
    assert not isinstance(e.value, finish.LogoNotCleared)


# --- verify: an unmeasured check fails, a design needs its record ------------------------------------------------
BOX = [290, 300, 510, 400]  # 220 px wide: 22 cm on a 600 px torso of a 60 cm chest


class FakeVision:
    name, model, calls = "fake", "fake-vision", 0

    def __init__(self):
        pass

    def estimate(self):
        return {"cost_usd": 0.0}

    def locate_and_read(self, image, what):
        FakeVision.calls += 1
        return VisionResult([{"box": list(BOX), "text": "Oakmere Athletic"}], 0.001, {"input_tokens": 1})


@pytest.fixture
def vision(monkeypatch):
    FakeVision.calls = 0
    monkeypatch.setattr(vision_mod, "GeminiVision", FakeVision)
    torso = {"box": [100, 200, 700, 900]}
    monkeypatch.setattr(logo, "placement_geometry",
                        lambda image, placement: {"centre": [400, 350], "torso_box": list(torso["box"]),
                                                  "occluders": []})
    return torso


def test_verify_counts_unmeasured_as_failed(env, vision, monkeypatch):
    s = env.shot(size=(800, 1000), colour=INK, suffix=".png")
    monkeypatch.setattr(logo, "outline_iou", lambda crop, alpha: (0.9, np.ones(crop.shape[:2], np.uint8)))
    measured = logo.verify(s.path)
    (d,) = measured["decorations"]
    assert measured["result"] == "pass" and d["codes"] == [] and d["unmeasured"] == []
    assert d["size_cm_est"] == 22.0 and d["ink_de"] < 1

    vision["box"] = [100, 200, 100, 900]  # the torso panel was not found: no scale
    verdict = logo.verify(s.path)
    (d,) = verdict["decorations"]
    assert "logo_size" in d["codes"] and d["unmeasured"] == ["size"] and verdict["result"] == "fail"
    assert d["size_cm_est"] is None

    vision["box"] = [100, 200, 700, 900]
    monkeypatch.setattr(logo, "outline_iou", lambda crop, alpha: (0.9, np.zeros(crop.shape[:2], np.uint8)))
    verdict = logo.verify(s.path)
    (d,) = verdict["decorations"]
    assert "logo_colour" in d["codes"] and d["unmeasured"] == ["ink"] and verdict["result"] == "fail"

    monkeypatch.setattr(logo, "outline_iou", lambda crop, alpha: (0.9, np.ones(crop.shape[:2], np.uint8)))
    real_design_for = logo.design_for
    monkeypatch.setattr(logo, "design_for", lambda artwork: {**real_design_for(artwork), "colours": []})
    verdict = logo.verify(s.path)  # a design with no ink colours cannot have its ink measured
    (d,) = verdict["decorations"]
    assert d["codes"] == ["logo_colour"] and d["unmeasured"] == ["ink"] and verdict["result"] == "fail"

    # the gate reads the newest verdict: a fail
    assert [e["result"] for e in env.events("logo_verify")] == ["pass", "fail", "fail", "fail"]
    assert logo.gate(s.path, s.spec) == logo.NOT_PASSED


def test_verify_needs_a_design_record_and_spends_nothing(env, vision, monkeypatch):
    s = env.shot(artwork="brand/designs/nope.svg")
    with pytest.raises(logo.LogoError, match="no design record for nope.svg"):
        logo.verify(s.path)
    assert FakeVision.calls == 0 and not env.events("vision") and not env.events("logo_verify")

    # the CLI says so plainly, without a traceback (and never loads .env here)
    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(sys, "argv", ["pipeline.logo", "verify", str(s.path)])
    with pytest.raises(SystemExit) as e:
        logo.main()
    assert str(e.value) == "error: no design record for nope.svg" and FakeVision.calls == 0


# --- plan 5 Task 4 (F2): the composite CLI tells the kind before it writes; a missing spec says so ------------------
def test_composite_cli_tells_the_kind_before_writing(env, monkeypatch):
    from pipeline import garments

    monkeypatch.setattr(dotenv, "load_dotenv", lambda *a, **k: None)
    monkeypatch.setattr(logo, "placement_geometry", lambda image, placement: {
        "centre": [200, 200], "torso_box": [60, 100, 340, 480], "occluders": []})
    classic = env.shot({**PLAIN, "catalogue": "pullover-classic"}, size=(400, 500), colour=(30, 30, 30))

    def no_kind(spec):  # the lookup the CLI's scale warning needs fails (composite itself scales without it)
        raise garments.CompileError("catalogue 'pullover-classic': unknown garment kind 'zz'")
    monkeypatch.setattr(garments, "kind_for_spec", no_kind)
    monkeypatch.setattr(sys, "argv", ["pipeline.logo", "composite", str(classic.path), "--design", "oakmere-athletic",
                                      "--placement", "centre chest", "--size-cm", "22", "--preset", "3d_puff"])
    with pytest.raises(SystemExit, match="unknown garment kind 'zz'"):
        logo.main()
    out = classic.path.with_name(f"{classic.path.stem}_logo-oakmere-athletic.jpg")
    env.made.append(out)
    assert not out.exists() and not [r for r in env.rows if r.get("op") == "composite"]


def test_composite_names_a_missing_spec(env):
    art = "brand/designs/oakmere-athletic.svg"
    s = env.shot(PLAIN, size=(400, 500))
    nospec = env.derived(SimpleNamespace(sid="zz-test-no-spec", file=s.file, spec=None), "nospec", phase="final")
    with pytest.raises(logo.LogoError) as e:
        logo.composite(nospec.path, art, "centre chest", 22, "3d_puff")
    assert str(e.value) == (f"{nospec.path.name}: the spec of its shot zz-test-no-spec is missing or unreadable, so "
                            "its garment kind can't be told")
    assert "no logged shot" not in str(e.value)
    unlogged = env.image("zz-test-unlogged-f2", size=(400, 500))
    with pytest.raises(logo.LogoError, match="no logged shot"):
        logo.composite(unlogged, art, "centre chest", 22, "3d_puff")


def test_verify_records_the_chest_it_measured_against(env, vision, monkeypatch):
    """Final fix wave R3: each found decoration records the chest width its size was judged against, and whether that
    width is the kind's assumed one, so the Review tab can say so with the number."""
    monkeypatch.setattr(logo, "outline_iou", lambda crop, alpha: (0.9, np.ones(crop.shape[:2], np.uint8)))
    real = env.shot(size=(800, 1000), colour=INK, suffix=".png")  # the oversized pullover: a measured chest
    (d,) = logo.verify(real.path)["decorations"]
    assert (d["chest_cm"], d["chest_cm_assumed"]) == (60.0, False)
    assumed = env.shot({**DECORATED, "catalogue": "pullover-classic"}, size=(800, 1000), colour=INK, suffix=".png")
    (d,) = logo.verify(assumed.path)["decorations"]
    assert (d["chest_cm"], d["chest_cm_assumed"]) == (60.0, True)
