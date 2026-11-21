"""Client logos as the browser sees them: the upload tip, the production note and each logo's public view.

A public view never names the client's own files (the artwork, its PNG, the original upload) or the registry: only
the PNG previews the files route serves (app.servable allows those two names alone). Every fact in it comes from
pipeline.clients' registry entry; nothing is guessed.
"""
from __future__ import annotations

from pipeline.artwork import MAX_UPLOAD_BYTES, MIN_PPI, sharp_up_to_cm

PRODUCTION_NOTE = "Production check not set up yet: the factory's limits aren't recorded."
TEXT_NOTE = "We couldn't read the text; type what the logo says, or tick “This logo has no text”."
MAX_MB = MAX_UPLOAD_BYTES // (1024 * 1024)
LIMITS = {"max_mb": MAX_MB, "min_ppi": MIN_PPI}


def upload_tip() -> str:
    return (f"Upload the client's logo as SVG, PDF, PNG or JPG, up to {MAX_MB} MB. We read its text for you to check. "
            "A vector file (SVG or PDF) is best: a PNG or JPG can't be placed from the file if the image model gets "
            "it wrong.")


def public_logo(entry: dict) -> dict:
    """One registry entry for the browser: who and what, its warnings in plain words, and its PNG previews (as the
    files route serves them, else None)."""
    from .app import public_words  # lazy: app imports this module
    from .library import served

    raster = bool(entry.get("raster"))
    pdf = entry.get("source_type") == "pdf"
    width = entry.get("width_px")
    return {
        "id": entry["id"],
        "client": entry.get("client"),
        "source_type": entry.get("source_type"),
        "raster": raster,
        "status": entry.get("status"),
        "text": entry.get("text"),
        "has_text": entry.get("has_text"),
        "proposed_text": entry.get("proposed_text") or "",
        "colours": list(entry.get("colours") or []),
        "for_garments": entry.get("for_garments"),
        "warnings": [public_words(w) for w in entry.get("warnings") or []],
        "preview": served(entry.get("ref_png")),
        "pdf_page": served(entry.get("pdf_page")) if pdf else None,
        "needs_preview_check": pdf and entry.get("status") != "confirmed",
        "sharp_up_to_cm": round(sharp_up_to_cm(int(width)), 1) if raster and width else None,
        "production": PRODUCTION_NOTE,
        "uploaded_by": entry.get("uploaded_by"),
        "uploaded_at": entry.get("uploaded_at"),
    }


def newest_first(entries: list[dict]) -> list[dict]:
    """Newest upload first; uploads in the same second keep their registry order, later first."""
    return sorted(reversed(entries), key=lambda e: e.get("uploaded_at") or "", reverse=True)
