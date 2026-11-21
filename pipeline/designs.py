"""Design lookups in both registries, and their raster paths.

- Sample designs: brand/designs/designs.json (tracked; invented brands).
- Client logos: clients/designs.json (git-ignored; written only by pipeline.clients). A client logo is offered and
  verified only once a person has confirmed it (status "confirmed"); a confirmed entry never changes.
"""
from __future__ import annotations

import json
import threading
from pathlib import Path, PurePosixPath

ROOT = Path(__file__).resolve().parent.parent
BRAND_REGISTRY = ROOT / "brand" / "designs" / "designs.json"
CLIENTS_FOLDER = "clients"  # how the registry spells a client file: clients/<slug>/<name>, wherever CLIENTS_DIR is
CLIENTS_DIR = ROOT / CLIENTS_FOLDER  # client artwork and its registry: git-ignored, never committed
CLIENT_REGISTRY = CLIENTS_DIR / "designs.json"  # {"designs": [...]}; no file means no client logos yet
CLIENT_ID_PREFIX = "client-"
# A client logo is compiled, placed or cleared only once a person confirmed it (design_for finds it).
NOT_CONFIRMED = "This client logo isn't confirmed yet; confirm its text first."
# Reads and pipeline.clients' read-change-write take this one lock, so in this process a read never has the registry
# open while a write replaces it (Windows refuses to replace a file another thread holds open).
REGISTRY_LOCK = threading.RLock()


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
        folders = [[p.casefold() for p in d.resolve().parts] for d in (CLIENTS_DIR, ROOT / CLIENTS_FOLDER)]
    except (OSError, ValueError, RuntimeError):
        return False
    return any(len(parts) > len(under) and parts[:len(under)] == under for under in folders)


def brand_designs() -> list[dict]:
    if not BRAND_REGISTRY.exists():
        return []
    return json.loads(BRAND_REGISTRY.read_text(encoding="utf-8"))["designs"]


def client_registry() -> dict:
    """The whole client registry. It is replaced whole on every write (pipeline.clients), so a read sees one
    version."""
    with REGISTRY_LOCK:
        if not CLIENT_REGISTRY.exists():
            return {"designs": []}
        return json.loads(CLIENT_REGISTRY.read_text(encoding="utf-8"))


def client_designs(confirmed_only: bool = True) -> list[dict]:
    designs = client_registry()["designs"]
    return [d for d in designs if d.get("status") == "confirmed"] if confirmed_only else designs


def all_designs() -> list[dict]:
    """Every design a shot may use: the sample designs, then the confirmed client logos."""
    return brand_designs() + client_designs()


def _matches(design: dict, artwork: str) -> bool:
    return design.get("file") == Path(artwork).as_posix() or design.get("id") == artwork


def client_entry(artwork: str) -> dict | None:
    """The client registry entry for a design id or its artwork file, whatever its status."""
    if not artwork:
        return None
    return next((d for d in client_designs(confirmed_only=False) if _matches(d, artwork)), None)


def design_for(artwork: str) -> dict | None:
    """The design record for a design id or its artwork file: a sample design, or a confirmed client logo."""
    if not artwork:
        return None
    return next((d for d in all_designs() if _matches(d, artwork)), None)


def is_raster(artwork: str) -> bool:
    """Whether the artwork is raster (a PNG or JPG, or an SVG or PDF with a picture inside): never composited. A client
    entry's `raster`, whatever its status; client artwork with no entry can't be shown to be vector, so it counts
    as raster. Sample designs are vector."""
    entry = client_entry(artwork)
    if entry is not None:
        return bool(entry.get("raster", True))
    return is_client(artwork)


def client_path(stored: str) -> str:
    """Where a client file the registry names (clients/<slug>/<name>) is on disk, as a path opened from the repo root:
    the same text while CLIENTS_DIR is the repo's clients/ folder, absolute when it is elsewhere (the tests keep it in
    a temporary folder). A path outside clients/ is returned as it is."""
    try:
        rest = PurePosixPath(stored.replace("\\", "/")).relative_to(CLIENTS_FOLDER)
    except ValueError:
        return stored
    path = CLIENTS_DIR.joinpath(*rest.parts)
    try:
        return path.relative_to(ROOT).as_posix()
    except ValueError:
        return path.as_posix()


def rgba_png(artwork: str) -> str:
    """Transparent raster of the artwork: ground truth for compositing and outline checks."""
    entry = client_entry(artwork)
    if entry is not None:
        return client_path(entry["png"])
    p = Path(artwork)
    return p.as_posix() if p.suffix.lower() == ".png" else (Path("brand/designs/png") / f"{p.stem}.png").as_posix()


def ref_png(artwork: str) -> str:
    """Artwork flattened on a contrasting grey, used as a generator reference image (no SVG input)."""
    entry = client_entry(artwork)
    if entry is not None:
        return client_path(entry["ref_png"])
    p = Path(artwork)
    return p.as_posix() if p.suffix.lower() == ".png" else (Path("brand/designs/png") / f"{p.stem}_ref.png").as_posix()
