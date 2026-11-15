"""finish.export: one folder per exported image, so two approved images of one shot never overwrite each other; and a
render whose spec is gone is a plain error.

In-memory ledger and a temporary specs folder: no paid calls, nothing written to out/log.jsonl. Images are small real
files under out/finals (git-ignored) with zz-test names, removed afterwards together with their out/export folders.
"""
import json
import shutil
import uuid
from pathlib import Path
from types import SimpleNamespace

import pytest
from PIL import Image

from pipeline import finish, ledger, qa
from pipeline.qa import spec_path as real_spec_path
from pipeline.specs import build_spec

ROOT = Path(__file__).resolve().parents[1]
PLAIN = {"purpose": "website", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
         "recipe": "packshot-front", "decoration": "none"}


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
    monkeypatch.setattr(qa, "spec_path", lambda sid: specs / f"{sid}.json")
    monkeypatch.setattr(finish, "spec_path", lambda sid: specs / f"{sid}.json")
    made, sids = [], []

    def render(sid: str, name: str, colour) -> Path:
        path = ROOT / "out" / "finals" / f"{name}.jpg"
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (820, 1025), colour).save(path)
        made.append(path)
        record({"shot_id": sid, "tier": "standard", "provider": "gemini", "model": "gemini-3.1-flash-image",
                "phase": "final", "status": "ok", "file": path.relative_to(ROOT).as_posix(), "cost_usd": 0.101})
        return path

    def shot() -> str:
        sid = f"zz-test-{uuid.uuid4().hex[:8]}"
        spec = build_spec(PLAIN)
        spec["shot"]["shot_id"] = spec["set"]["set_id"] = sid
        (specs / f"{sid}.json").write_text(json.dumps(spec), encoding="utf-8")
        sids.append(sid)
        return sid

    yield SimpleNamespace(rows=rows, render=render, shot=shot)
    for p in made:
        p.unlink(missing_ok=True)
    for sid in sids:
        shutil.rmtree(ROOT / "out" / "export" / sid, ignore_errors=True)


def test_two_approved_images_of_one_shot_export_apart(env):
    """Two approved renders of one shot (a first final and a regeneration, say) each get their own folder: the second
    export never overwrites the first's files, and each exported record names only its own folder's files."""
    sid = env.shot()
    first = env.render(sid, f"{sid}_final", (90, 90, 60))
    second = env.render(sid, f"{sid}_final2", (60, 90, 90))
    for img in (first, second):
        finish.record_verdict(img, "approved", "")

    out1 = finish.export(first, pdf=True)
    web1 = ROOT / "out" / "export" / sid / first.stem / f"{sid}-800.webp"
    assert out1 == web1.parent and web1.is_file()
    before = web1.read_bytes()

    out2 = finish.export(second, pdf=True)
    web2 = ROOT / "out" / "export" / sid / second.stem / f"{sid}-800.webp"
    assert out2 == web2.parent and web2.is_file()
    assert web1.read_bytes() == before and web2.read_bytes() != before

    for out in (out1, out2):  # the file names inside are unchanged
        assert sorted(p.name for p in out.iterdir()) == [
            f"{sid}-400.webp", f"{sid}-800.webp", f"{sid}-approval.pdf", f"{sid}.json"]
    exported = [r for r in env.rows if r.get("event") == "exported"]
    assert [r["file"] for r in exported] == [first.relative_to(ROOT).as_posix(), second.relative_to(ROOT).as_posix()]
    for row, out in zip(exported, (out1, out2)):
        folder = out.relative_to(ROOT).as_posix()
        named = [*row["files"], row["pdf"]]
        assert len(named) == 3 and all(f.startswith(f"{folder}/") for f in named), named
        assert json.loads((out / f"{sid}.json").read_text(encoding="utf-8"))["files"] == row["files"]


def test_a_render_without_a_spec_is_a_plain_error(env, monkeypatch):
    """A logged render whose spec file is gone: approve, export and the finish steps stop with one plain line, never a
    traceback."""
    sid = f"zz-test-{uuid.uuid4().hex[:8]}"  # logged, but its spec was never written
    img = env.render(sid, f"{sid}_final", (90, 90, 60))
    for spec_path in (finish.spec_path, real_spec_path):  # a path to no file, or no spec in specs/ or out/specs/
        monkeypatch.setattr(finish, "spec_path", spec_path)
        for call in (lambda: finish.record_verdict(img, "approved", ""), lambda: finish.export(img),
                     lambda: finish.colour_correct(img), lambda: finish.clean_background(img)):
            with pytest.raises(SystemExit) as e:
                call()
            assert isinstance(e.value, finish.NoSpec) and str(e.value) == f"error: no spec for {sid}"
    assert not [r for r in env.rows if r.get("event") in ("approved", "exported")]
    assert not (ROOT / "out" / "export" / sid).exists()
