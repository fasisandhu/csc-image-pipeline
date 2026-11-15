"""Sample design lookups (brand/designs/designs.json) and their raster paths."""
from __future__ import annotations

import json
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
CLIENTS_DIR = ROOT / "clients"  # client artwork and its registry: git-ignored, never committed
CLIENT_ID_PREFIX = "client-"


def is_client(artwork: str) -> bool:
    """Whether the artwork is a client's: a path under clients/ (relative, however spelled, or absolute), or a design id
    (or file name) starting with "client-". A client's files, words and prompts stay in git-ignored places."""
    if not artwork:
        return False
    posix = PurePosixPath(artwork.replace("\\", "/"))
    if posix.name.startswith(CLIENT_ID_PREFIX):
        return True
    if Path(artwork).is_absolute():
        try:
            return Path(artwork).resolve().is_relative_to(CLIENTS_DIR.resolve())
        except (OSError, ValueError):
            return False
    return bool(posix.parts) and posix.parts[0] == "clients"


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
