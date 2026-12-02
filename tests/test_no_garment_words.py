"""Plan 5: no hoodie word in the pipeline's or the studio's Python, comments and docstrings included. A garment's words
live in brand/ and catalogue/ (brand/garment_kinds.json for a kind's own). Reason-code ids such as drawcord_shape are
data ids and do not match: "_" is a word character, so the word boundary never falls inside one."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WORDS = re.compile(r"(?i)\b(hoodies?|hoods?|drawcords?|kangaroo|fleece|aglets?|pullovers?)\b")


def _python_files() -> list[Path]:
    return sorted(p for folder in ("pipeline", "studio") for p in (ROOT / folder).rglob("*.py")
                  if "__pycache__" not in p.parts)


def test_no_garment_words_in_python():
    files = _python_files()
    assert len(files) > 20  # the walk found the code
    hits = [f"{p.relative_to(ROOT).as_posix()}:{n}: {line.strip()}"
            for p in files for n, line in enumerate(p.read_text(encoding="utf-8").splitlines(), 1)
            if WORDS.search(line)]
    assert not hits, "garment words in Python:\n" + "\n".join(hits)


def test_no_garment_words_in_page():
    """No hoodie word in the builder page's code, comments or copy. The copy may still name another garment in an
    example: the brief box's placeholder reads "e.g. navy bomber, plain, product photo", which is not garment-neutral
    but holds no hoodie word, so this test lets it through."""
    hits = [f"studio/static/{name}:{n}: {line.strip()}"
            for name in ("app.js", "index.html")
            for n, line in enumerate((ROOT / "studio" / "static" / name).read_text(encoding="utf-8").splitlines(), 1)
            if WORDS.search(line)]
    assert not hits, "garment words in the page:\n" + "\n".join(hits)


def test_the_pattern_matches_words_not_ids():
    for text in ("Hoodie", "hoods", "the Drawcords", "kangaroo", "FLEECE", "aglet", "pullovers"):
        assert WORDS.search(text), text
    for text in ("drawcord_shape", "hood_shape", "hoodie_x", "childhood"):
        assert not WORDS.search(text), text
