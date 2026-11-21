"""Privacy: every shape of folder path is masked before text reaches the browser (rule text with a narrower filter, so
its prose survives), and client work lands only in git-ignored places (the repo is public): client prompts go to
out/prompts/, and a client spec is refused under specs/.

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
from pipeline import designs, finish, ledger, qa
from pipeline.compile import CompileError, compile_file, compile_spec, write
from pipeline.designs import is_client
from pipeline.specs import build_spec
from studio import app as app_mod
from studio import db, library
from studio import worker as worker_mod

ROOT = Path(__file__).resolve().parents[1]
DECORATED = {"purpose": "client", "catalogue": "pullover-oversized", "colour": "olive", "gsm": 380,
             "recipe": "packshot-front", "decoration": "design", "design": "oakmere-athletic",
             "technique": "3D puff embroidery", "placement": "centre chest", "size_cm": 22}
CLIENT_ART = "clients/zz-test-x/client-zz-test-x-0000.svg"
CLIENT_ENTRY = {"id": "client-zz-test-x-0000", "client": "ZZ Test X", "client_slug": "zz-test-x", "file": CLIENT_ART,
                "png": "clients/zz-test-x/client-zz-test-x-0000.png",
                "ref_png": "clients/zz-test-x/client-zz-test-x-0000_ref.png", "raster": False,
                "colours": ["#1F2A44"], "status": "confirmed", "text": "ZZ TEST", "has_text": True}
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
UNPINNED = object()  # a known limit of public_text (see below): its output is not pinned


@pytest.mark.parametrize("text, shown, as_text", [
    (r"No such file: C:\Users\John Smith\csc\out\specs\zz.json", "No such file: zz.json", SAME),
    ("No such file: 'C:\\\\Users\\\\John Smith\\\\x.json'", "No such file: 'x.json'", SAME),  # a repr's doubled "\"
    (r"\\nas\Client Work\Acme Co\logo.svg is missing", "logo.svg is missing", SAME),
    ("//nas/Client Work/logo.svg or file://nas/x/y.pdf", "logo.svg or y.pdf", SAME),
    ("~/csc/out/finals/x.jpg and ../../a/b/c.png", "x.jpg and c.png", SAME),
    ("/home/me/csc/x.json then clients/acme-co/client-acme-co-0001.svg", "x.json then client-acme-co-0001.svg", SAME),
    (r"saved d:/Work Space/csc/x.png, see brand/x.png", "saved x.png, see x.png", SAME),
    (r"C:\a\x.png and b\c.png", "x.png and c.png", SAME),  # a file name ends a folder with spaces
    ("file:///C:/Users/John Smith/x.png", "x.png", SAME),
    ("Needs .env and STUDIO_OWNER_CLAUDE_OAUTH_TOKEN", "Needs a settings file and a setting", SAME),
    # a folder name with spaces may hold a dotted word that is no file name (fix round 1, #1)
    (r"C:\Clients\Acme Co. Ltd\logo.svg", "logo.svg", SAME),
    (r"C:\Users\Ali\OneDrive - Cut Sew Club Pvt. Ltd\csc\out\finals\x.png", "x.png", SAME),
    ("'C:\\\\Users\\\\J. Smith\\\\x.json'", "'x.json'", SAME),
    (r"C:\Users\john\My Docs v1.2\x.png", "x.png", SAME),
    # a drive right after a colon, or with no slash after it (#4); a Windows device path (#9)
    (r"path:C:\x\secret\y.png", "path:y.png", SAME),
    (r"file:C:\x\y.png", "y.png", SAME),
    (r"D:Acme\x.png", "x.png", SAME),
    (r"\\?\C:\Users\Acme Co\x.png", "x.png", SAME),
    (r"\\.\C:\Users\Acme Co\x.png and \\?\UNC\nas\Client Work\y.svg", "x.png and y.svg", SAME),
    ("Option A: cotton/poly", "Option A: cotton/poly", UNPINNED),  # a letter and a colon in prose is no drive
    # A folder never starts with a space. public_text cuts every slash's folder after public_words, as
    # file_names_only always has ("cuffs/hem" -> "hem", "1/4.5" -> "4.5", a web address's folders): the studio's own
    # messages hold no prose with slashes, so that output is a known limit, not pinned here.
    (r"C:\a\ and cuffs/hem", " and cuffs/hem", UNPINNED),
    ("https://cutsewclub.vercel.app/ and 1/4.5 cm", "https://cutsewclub.vercel.app/ and 1/4.5 cm", UNPINNED),
    ("http://127.0.0.1:8765/api/files/out/finals/x.jpg", "http://127.0.0.1:8765/api/files/out/finals/x.jpg", UNPINNED),
])
def test_public_text_masks_what_public_words_masks(text, shown, as_text):
    """public_text (errors, reasons) runs the same path masking before cutting any remaining folder: a folder with a
    space in it ("John Smith", "Acme Co. Ltd") never survives as "John x.png"."""
    assert app_mod.public_words(text) == shown
    if as_text is SAME:
        assert app_mod.public_text(text) == shown
    for word in ("Smith", "Acme", "Ali", "Pvt", "secret", "Docs", "Client Work", "nas"):  # no folder survives either
        if word in text and word not in shown:
            assert word not in app_mod.public_text(text), word


# --- rule text: a narrow filter, so prose with slashes survives (fix round 1, #5) ---------------------------------
@pytest.mark.parametrize("text, shown", [
    ("e.g./i.e.", "e.g./i.e."),
    ("a.m./p.m.", "a.m./p.m."),
    ("cotton/poly.blend", "cotton/poly.blend"),
    ("S/M/L.XL", "S/M/L.XL"),
    ("for clients/brands", "for clients/brands"),
    ("cuffs/hem", "cuffs/hem"),
    ("A 1/4 zip", "A 1/4 zip"),
    ("1/4.5 cm", "1/4.5 cm"),
    ("Option A:cotton/poly and docs/x.md", "Option A:cotton/poly and docs/x.md"),
    ("out/finals/x.jpg", "x.jpg"),
    ("see ./refs/anchors/a.png and brand/x.json", "see a.png and x.json"),
    (r"C:\Users\Acme Co. Ltd\x.png", "x.png"),
    (r"path:C:\x\y.png or \\?\C:\a b\z.png", "path:y.png or z.png"),
    (r"\\nas\Client Work\x.png and ~/csc/y.png", "x.png and y.png"),
    ("/home/me/csc/log.jsonl but /or not", "log.jsonl but /or not"),
    ("needs STUDIO_OWNER_CLAUDE_OAUTH_TOKEN in .env", "needs a setting in a settings file"),
])
def test_rule_text_keeps_prose_and_masks_paths(text, shown):
    """A rule's note and sentence go back to the server as the page shows them (Switch on), so they lose only setting
    names, absolute paths and repo paths ending in a file name; every other slash and dot stays."""
    assert app_mod.public_rule_words(text) == shown
    rule = library.public_rule(0, {"status": "pending", "note": text, "prompt_text": text})
    assert (rule["note"], rule["prompt_text"]) == (shown, shown)


# --- client work stays out of git --------------------------------------------------------------------------------
IGNORED = ["clients/zz/x.svg", "clients/designs.json", "out/prompts/x.json", "out/specs/x.json", "out/log.jsonl",
           "out/studio.db", "out/export/s/i/x.webp", "out/finals/x.jpg", "out/reject/x.jpg", "brand/prompt_rules.json"]


def test_client_work_lands_only_in_ignored_places():
    git = shutil.which("git")
    if git is None:
        pytest.skip("git is not on PATH")
    for path in IGNORED:
        got = subprocess.run([git, "check-ignore", "-q", path], cwd=ROOT, capture_output=True)
        if got.returncode == 128:  # not a git work tree (an exported copy): nothing to check against
            pytest.skip("not a git checkout")
        assert got.returncode == 0, f"{path} is not git-ignored"
    assert worker_mod.SPEC_DIR == ROOT / "out" / "specs"
    assert ledger.LOG == ROOT / "out" / "log.jsonl"
    assert db.DB_PATH == ROOT / "out" / "studio.db"
    assert compiler.CLIENT_PROMPTS_DIR == ROOT / "out" / "prompts"


def test_is_client():
    for art in (CLIENT_ART, "clients\\zz\\x.png", "./clients/zz/x.pdf", "client-zz-test-x-0000",
                str(ROOT / "clients" / "zz" / "x.svg"), "Clients/x.svg", "out/../clients/x.svg",
                "brand/../clients/zz/x.png", "CLIENTS\\x.svg"):
        assert is_client(art), art
    for art in ("brand/designs/oakmere-athletic.svg", "oakmere-athletic", "brand/logo/placeholder.svg", "",
                "brand/designs/clients.svg", "clients-old.svg", "out/clients/x.svg", "clients/../brand/x.svg"):
        assert not is_client(art), art


@pytest.fixture(autouse=True)
def confirmed_client_logo(isolated_client_registry):
    """CLIENT_ART is a confirmed client logo in the conftest's temporary registry (compile refuses an unconfirmed one)."""
    isolated_client_registry.write_text(json.dumps({"designs": [CLIENT_ENTRY]}), encoding="utf-8")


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


# --- final fix wave: unconfirmed client logos never compile (M1); client rules stay out of git (I2) ---------------
def test_unconfirmed_client_logo_never_compiles(isolated_client_registry):
    """The CLI never spends on a logo nobody confirmed: compile refuses it in either render mode."""
    pending = {**CLIENT_ENTRY, "status": "pending", "text": None, "has_text": None}
    for registry in ([pending], []):  # pending, or no registry entry at all
        isolated_client_registry.write_text(json.dumps({"designs": registry}), encoding="utf-8")
        for mode in ("generate_and_verify", "placeholder_then_composite"):
            for artwork in (CLIENT_ART, CLIENT_ENTRY["id"]):
                spec = client_spec()
                spec["shot"]["decoration"][0].update(render_mode=mode, artwork=artwork)
                with pytest.raises(CompileError) as err:
                    compile_spec(spec)
                assert str(err.value) == designs.NOT_CONFIRMED == "This client logo isn't confirmed yet; confirm its text first."
    isolated_client_registry.write_text(json.dumps({"designs": [CLIENT_ENTRY]}), encoding="utf-8")
    assert compile_spec(client_spec()).client is True  # once confirmed it compiles


def _tracked_prompts() -> dict:
    folder = ROOT / "prompts"
    return {p.name: p.stat().st_mtime_ns for p in folder.iterdir()} if folder.exists() else {}


def test_rule_from_a_client_shot_keeps_every_prompt_using_it_out_of_git(monkeypatch, tmp_path):
    """Final review I2: a client shot's rejection note may name the client. Once its rule is switched on, a website
    shot whose paragraph uses it writes its prompts to out/prompts/, never the tracked prompts/."""
    rows: list[dict] = []
    monkeypatch.setattr(ledger, "entries", lambda: rows)
    monkeypatch.setattr(ledger, "record", lambda e: rows.append(e) or e)
    specs = tmp_path / "specs"
    specs.mkdir()
    monkeypatch.setattr(finish, "spec_path", lambda sid: specs / f"{sid}.json")
    spec = client_spec()
    sid = spec["shot"]["shot_id"]
    (specs / f"{sid}.json").write_text(json.dumps(spec), encoding="utf-8")
    rows.append({"status": "ok", "file": f"out/finals/{sid}_final.jpg", "shot_id": sid, "phase": "final"})

    index = finish.record_verdict(ROOT / "out" / "finals" / f"{sid}_final.jpg", "rejected",
                                  "The ZZ Test Northbank logo is too small.")
    doc = compiler.load_rules()
    rule = doc["rules"][index]
    assert rule["client"] is True and rule["from_shot"] == sid
    public = library.public_rule(index, rule)
    assert "client" not in public and set(public) == set(library.public_rule(0, {"note": "x"}))  # same shape
    rule.update(status="active", applies_to="all", prompt_text="Keep the ZZ Test Northbank logo larger")
    compiler.save_rules(doc)

    website = build_spec({**DECORATED, "purpose": "website"})
    wid = f"zz-test-{uuid.uuid4().hex[:8]}"
    website["shot"]["shot_id"] = website["set"]["set_id"] = wid
    before = _tracked_prompts()
    try:
        c = compile_spec(website)
        assert "ZZ Test Northbank" in c.prompts["paragraph"] and c.client is True
        md = write(c)
        assert md == ROOT / "out" / "prompts" / f"{wid}.md" and md.is_file()
        assert _tracked_prompts() == before
    finally:
        for folder in (ROOT / "out" / "prompts", ROOT / "prompts"):
            for suffix in (".json", ".md"):
                (folder / f"{wid}{suffix}").unlink(missing_ok=True)

    # an older rule with no mark counts by its shot id; a rule from a website shot, or one switched off, does not
    for older, expected in (({"from_shot": f"x-client-zz-test-x-0000-{wid}"}, True),
                            ({"from_shot": "pullover-oversized-olive-380-packshot-front-1a2b3c4d"}, False),
                            ({"from_shot": sid, "client": True, "status": "dismissed"}, False)):
        compiler.save_rules({"rules": [{"status": "active", "applies_to": "all", "prompt_text": "Keep it neat",
                                        **older}]})
        assert compile_spec(website).client is expected, older
