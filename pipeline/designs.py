"""Sample design lookups (brand/designs/designs.json) and their raster paths."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
CLIENTS_DIR = ROOT / "clients"  # client artwork and its registry: git-ignored, never committed
CLIENT_ID_PREFIX = "client-"


def is_client(artwork: str) -> bool:
    """Whether the artwork is a client's: a design id (or file name) starting with "client-", or a path that resolves
    under clients/, from the repo root or absolute, however spelled ("./clients/x", "out/../clients/x", "Clients\\x";
    letter case is ignored, as Windows and git there do). A client's files, words and prompts stay in git-ignored
    places."""
    if not artwork:
        return False
    posix = artwork.replace("\\", "/")
    if PurePosixPath(posix).name.startswith(CLIENT_ID_PREFIX):
        return True
    try:
        parts = [p.casefold() for p in (ROOT / posix).resolve().parts]  # an absolute artwork replaces ROOT
        under = [p.casefold() for p in CLIENTS_DIR.resolve().parts]
    except (OSError, ValueError, RuntimeError):
        return False
    return len(parts) > len(under) and parts[:len(under)] == under


def design_for(artwork: str) -> dict | None:
    path = ROOT / "brand" / "designs" / "designs.json"
    if not path.exists():
        return None
    designs = json.loads(path.read_text(encoding="utf-8"))["designs"]
    return next((d for d in designs if d["file"] == Path(artwork).as_posix() or d["id"] == artwork), None)


def rgba_png(artwork: str) -> str:
    """Transparent raster of the artwork: ground truth for compositing and outline checks."""
    p = Path(artwork)
    return p.as_posix() if p.suffix.lower() == ".png" else (Path("brand/designs/png") / f"{p.stem}.png").as_posix()


def ref_png(artwork: str) -> str:
    """Artwork flattened on a contrasting grey, used as a generator reference image (no SVG input)."""
    p = Path(artwork)
    return p.as_posix() if p.suffix.lower() == ".png" else (Path("brand/designs/png") / f"{p.stem}_ref.png").as_posix()
