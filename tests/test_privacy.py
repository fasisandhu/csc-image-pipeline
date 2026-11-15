"""Privacy: every shape of folder path is masked before text reaches the browser, and client work lands only in
git-ignored places (the repo is public): client prompts go to out/prompts/, and a client spec is refused under specs/.

No paid calls. Files written under out/prompts (git-ignored) have zz-test names and are removed afterwards.
"""
import json
import re
import shutil
import subprocess
import uuid
from pathlib import Path

import pytest

from pipeline import compile as compiler
from pipeline import ledger, qa
from pipeline.compile import CompileError, compile_file, compile_spec, write
from pipeline.designs import is_client
from pipeline.specs import build_spec
from studio import app as app_mod
from studio import db
from studio import worker as worker_mod

ROOT = Path(__file__).resolve().parents[1]
DECORATED = {"purpose": "client", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
             "recipe": "packshot-front", "decoration": "design", "design": "oakmere-athletic",
             "technique": "3D puff embroidery", "placement": "centre chest", "size_cm": 22}
CLIENT_ART = "clients/zz-test-x/client-zz-test-x-0000.svg"
REFUSED = "A spec with a client logo belongs in out/specs/ (git-ignored), never specs/."


# --- path masking ------------------------------------------------------------------------------------------------
PATH_SHAPES = [  # (text, shown); public_text shows the same for the first five
    (r"\\server\share\x.png", "x.png"),
    (r".\out\finals\x.jpg", "x.jpg"),
    (r"C:\Users\John Smith\AppData\x.png", "x.png"),
    ("../secret/x.png", "x.png"),
    ("docs/x.md", "x.md"),
    ("see docs/x.md for cuffs/hem", "see x.md for cuffs/hem"),
    ("cuffs/hem", "cuffs/hem"),
    ("A 1/4 zip", "A 1/4 zip"),
    ("80/20", "80/20"),
    ("and/or", "and/or"),
]


@pytest.mark.parametrize("text, shown", PATH_SHAPES)
def test_public_words_masks_every_path_shape(text, shown):
    assert app_mod.public_words(text) == shown
    if (text, shown) in PATH_SHAPES[:5]:
        assert app_mod.public_text(text) == shown


SAME = object()  # public_text shows what public_words shows


@pytest.mark.parametrize("text, shown, as_text", [
    (r"No such file: C:\Users\John Smith\csc\out\specs\zz.json", "No such file: zz.json", SAME),
    ("No such file: 'C:\\\\Users\\\\John Smith\\\\x.json'", "No such file: 'x.json'", SAME),  # a repr's doubled "\"
    (r"\\nas\Client Work\Acme Co\logo.svg is missing", "logo.svg is missing", SAME),
    ("//nas/Client Work/logo.svg or file://nas/x/y.pdf", "logo.svg or y.pdf", SAME),
    ("~/csc/out/finals/x.jpg and ../../a/b/c.png", "x.jpg and c.png", SAME),
    ("/home/me/csc/x.json then clients/acme-co/client-acme-co-0001.svg", "x.json then client-acme-co-0001.svg", SAME),
    (r"saved d:/Work Space/csc/x.png, see brand/x.png", "saved x.png, see x.png", SAME),
    (r"C:\a\x.png and b\c.png", "x.png and c.png", SAME),  # a word with a dot ends a folder with spaces
    ("file:///C:/Users/John Smith/x.png", "x.png", SAME),
    ("Needs .env and STUDIO_OWNER_CLAUDE_OAUTH_TOKEN", "Needs a settings file and a setting", SAME),
    # a folder never starts with a space; public_text then cuts every slash's folder, as it always has
    (r"C:\a\ and cuffs/hem", " and cuffs/hem", " and hem"),
    # a web address is no path to public_words (public_text cuts its folders, and the "1/" of "1/4.5")
    ("https://cutsewclub.vercel.app/ and 1/4.5 cm", "https://cutsewclub.vercel.app/ and 1/4.5 cm",
     "cutsewclub.vercel.app/ and 4.5 cm"),
    ("http://127.0.0.1:8765/api/files/out/finals/x.jpg", "http://127.0.0.1:8765/api/files/out/finals/x.jpg", "x.jpg"),
])
def test_public_text_masks_what_public_words_masks(text, shown, as_text):
    """public_text (errors, reasons) runs the same path masking before cutting any remaining folder: a folder with a
    space in it ("John Smith") never survives as "John x.png"."""
    assert app_mod.public_words(text) == shown
    assert app_mod.public_text(text) == (shown if as_text is SAME else as_text)


# --- client work stays out of git --------------------------------------------------------------------------------
IGNORED = ["clients/zz/x.svg", "clients/designs.json", "out/prompts/x.json", "out/specs/x.json", "out/log.jsonl",
           "out/studio.db", "out/export/s/i/x.webp", "out/finals/x.jpg", "out/reject/x.jpg", "brand/prompt_rules.json"]


def test_client_work_lands_only_in_ignored_places():
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not on PATH")
    for path in IGNORED:
        got = subprocess.run([git, "check-ignore", "-q", path], cwd=ROOT, capture_output=True)
        assert got.returncode == 0, f"{path} is not git-ignored"
    assert worker_mod.SPEC_DIR == ROOT / "out" / "specs"
    assert ledger.LOG == ROOT / "out" / "log.jsonl"
    assert db.DB_PATH == ROOT / "out" / "studio.db"
    assert compiler.CLIENT_PROMPTS_DIR == ROOT / "out" / "prompts"


def test_is_client():
    for art in (CLIENT_ART, "clients\\zz\\x.png", "./clients/zz/x.pdf", "client-zz-test-x-0000",
                str(ROOT / "clients" / "zz" / "x.svg")):
        assert is_client(art), art
    for art in ("brand/designs/oakmere-athletic.svg", "oakmere-athletic", "brand/logo/placeholder.svg", "",
                "brand/designs/clients.svg"):
        assert not is_client(art), art


def client_spec() -> dict:
    spec = build_spec(DECORATED)
    sid = f"zz-test-{uuid.uuid4().hex[:8]}"
    spec["shot"]["shot_id"] = spec["set"]["set_id"] = sid
    spec["shot"]["decoration"][0]["artwork"] = CLIENT_ART
    return spec


def test_client_shot_prompt_written_under_out():
    spec = client_spec()
    sid = spec["shot"]["shot_id"]
    c = compile_spec(spec)
    assert c.client is True and compile_spec(build_spec(DECORATED)).client is False
    try:
        md = write(c)
        assert md == ROOT / "out" / "prompts" / f"{sid}.md" and md.is_file()
        assert json.loads((md.with_suffix(".json")).read_text(encoding="utf-8"))["client"] is True
        assert not (ROOT / "prompts" / f"{sid}.json").exists() and not (ROOT / "prompts" / f"{sid}.md").exists()
    finally:
        for folder in (ROOT / "out" / "prompts", ROOT / "prompts"):
            for suffix in (".json", ".md"):
                (folder / f"{sid}{suffix}").unlink(missing_ok=True)


def test_client_spec_refused_in_tracked_specs(monkeypatch, tmp_path):
    monkeypatch.setattr(compiler, "SPECS_DIR", tmp_path / "specs")
    spec = client_spec()
    tracked, elsewhere = tmp_path / "specs" / "x.json", tmp_path / "elsewhere" / "x.json"
    for p in (tracked, elsewhere):
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(spec), encoding="utf-8")
    with pytest.raises(CompileError, match=re.escape(REFUSED)):
        compile_file(tracked)
    with pytest.raises(CompileError, match=re.escape(REFUSED)):  # however the path is spelled
        compile_file(tmp_path / "specs" / ".." / "specs" / "x.json")
    assert compile_file(elsewhere).client is True

    plain = build_spec(DECORATED)  # a sample design's spec belongs in specs/ as before
    tracked.write_text(json.dumps(plain), encoding="utf-8")
    assert compile_file(tracked).client is False


def test_checklist_reads_out_prompts():
    sid = f"zz-test-{uuid.uuid4().hex[:8]}"
    path = ROOT / "out" / "prompts" / f"{sid}.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        path.write_text(json.dumps({"qa": ["zz line one", "zz line two"]}), encoding="utf-8")
        assert qa.checklist(sid) == ["zz line one", "zz line two"]  # no spec anywhere: the compiled file is read
    finally:
        path.unlink(missing_ok=True)
