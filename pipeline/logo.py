"""Logo step: rasterise artwork, verify a generated logo, composite the real artwork as the fallback.

    python -m pipeline.logo rasterize                      # brand/designs/*.svg -> brand/designs/png/
    python -m pipeline.logo verify <image>                 # text (vision OCR), outline IoU, ink colour
    python -m pipeline.logo composite <image> --design kilnworks-kw --placement "left chest" \
        --size-cm 8 --preset flat_embroidery

Verification never trusts the generator: text must match exactly, the outline must overlap the
artwork, and ink colours must be close. Anything else is repaired once, then composited from the
real file, when that file is vector: raster artwork (a client's PNG or JPG, or an SVG or PDF with a
picture inside) is never composited, and the shot goes to a person. Nor is a technique with no composite preset
(brand/techniques.json: sublimation is dyed into the fabric).
"""
from __future__ import annotations

import argparse
import io
import json
import os
import re
import unicodedata
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import artwork, designs, garments, ledger
from .colour import de2000, hex_to_rgb, lab_to_srgb, robust_median_lab, srgb_to_lab
from .compile import is_missing, load_json
from .designs import design_for, is_client, is_raster, rgba_png

ROOT = ledger.ROOT
PNG_DIR = ROOT / "brand" / "designs" / "png"
LINEAGE_STEPS = 20  # how far made_from_composite follows source links

# Why gate() refuses an image's logo (the studio shows its own words; the CLI prints these)
NOT_LOGGED = "This image is not in out/log.jsonl, so its logo cannot be cleared."
NOT_CHECKED = "The logo on this image has not been checked."
NOT_PASSED = "The logo on this image did not pass its check."
# Raster artwork (a PNG or JPG, or an SVG or PDF with a picture inside) is never placed from the file: CLAUDE.md
# composites only from the real vector file. composite refuses it, and a composite of it never clears the gate.
RASTER_NEVER_PLACED = ("This logo is raster artwork; it is never placed from the file. "
                       "Ask the client for a vector file (SVG or PDF).")
# A vector client file with live text is never placed from the file either (owner's ruling, final review M3): resvg
# would draw the text in a font on this PC, which is not the client's logo.
LIVE_TEXT_NEVER_PLACED = ("This logo uses live text, so it can't be placed from the file without changing its font. "
                          "Ask the client for a file with outlined text.")
# A client logo is placed or cleared only once a person confirmed it (designs.design_for finds it).
NOT_CONFIRMED = designs.NOT_CONFIRMED
# A composite clears only as the shot's own design placed on a plain render (final review I1): never another design
# (another client's, or an older upload of the same client), and never over an AI logo it may not fully cover.
DIFFERENT_DESIGN = "This composite uses a different logo from the shot's own design."
NOT_PLAIN = "A logo can only be placed on a plain packshot, not on a render that already has an AI logo."
SOURCE_UNKNOWN = ("The image this logo was placed on is not in out/log.jsonl with its spec, so it can't be shown to "
                  "be a plain packshot.")
# Trade and copyright marks are never part of a logo's text: removed before folding (NFKD would make ™ read "TM").
MARKS = re.compile("[™℠®©]")  # ™ ℠ ® ©


class LogoError(ValueError):
    """The logo step cannot run on this input (e.g. artwork with no design record). Nothing was spent."""


# --- artwork ------------------------------------------------------------------------------

def rasterize(svg: Path) -> tuple[Path, Path]:
    """Our own sample designs (trusted files, rendered in-process). Client uploads go through pipeline.artwork."""
    import resvg_py

    PNG_DIR.mkdir(parents=True, exist_ok=True)
    data = bytes(resvg_py.svg_to_bytes(svg_path=str(svg), width=artwork.RASTER_WIDTH))
    rgba = Image.open(io.BytesIO(data)).convert("RGBA")
    rgba = rgba.crop(rgba.getbbox())  # size_cm applies to the visible artwork, not the SVG canvas
    out = PNG_DIR / f"{svg.stem}.png"
    rgba.save(out)
    ref = PNG_DIR / f"{svg.stem}_ref.png"
    artwork.ref_image(rgba).save(ref)
    return out, ref


def _scale(spec: dict) -> tuple[float, bool]:
    """(cm, assumed) for the shot's style: garments.logo_scale of its catalogue entry and garment kind."""
    cat = garments.load_catalogue(spec["shot"]["garment"]["catalogue"])
    return garments.logo_scale(cat, garments.kind_of(cat))


# --- verification -------------------------------------------------------------------------

def normalise_text(text: str) -> str:
    """Letters A-Z and digits only, upper case, accents folded first ("Café" reads as "CAFE", full-width letters as
    plain ones): case, spaces, punctuation and the marks ™ ℠ ® © never fail a text check."""
    folded = "".join(c for c in unicodedata.normalize("NFKD", MARKS.sub("", text)) if not unicodedata.combining(c))
    return re.sub(r"[^A-Z0-9]", "", folded.upper())


def outline_iou(crop_rgb: np.ndarray, art_alpha: np.ndarray) -> tuple[float, np.ndarray]:
    """IoU between the decoration's ink (Otsu on lightness, best polarity) and the artwork alpha.
    The artwork is fitted into the crop at a few uniform scales and aligned with a rigid (rotation +
    translation) ECC step only, so a different shape cannot be warped into a match.
    Returns the IoU and the ink mask in crop coordinates (for colour sampling)."""
    h, w = crop_rgb.shape[:2]
    gray = cv2.GaussianBlur(cv2.cvtColor(crop_rgb, cv2.COLOR_RGB2GRAY), (5, 5), 0)
    _, ink = cv2.threshold(gray, 0, 1, cv2.THRESH_BINARY + cv2.THRESH_OTSU)
    ah, aw = art_alpha.shape
    fit = min(w / aw, h / ah)
    best = (0.0, ink)  # (iou, ink mask in crop coordinates)
    for scale in (0.85, 0.92, 1.0):
        art = cv2.resize(art_alpha, (max(1, int(aw * fit * scale)), max(1, int(ah * fit * scale))), interpolation=cv2.INTER_AREA)
        canvas = np.zeros((h, w), np.uint8)
        y0, x0 = (h - art.shape[0]) // 2, (w - art.shape[1]) // 2
        canvas[y0:y0 + art.shape[0], x0:x0 + art.shape[1]] = art
        target = (canvas > 128).astype(np.uint8)
        for cand in (ink, 1 - ink):
            warp = np.eye(2, 3, dtype=np.float32)
            try:
                _, warp = cv2.findTransformECC(cv2.GaussianBlur(target.astype(np.float32), (0, 0), 3),
                                               cv2.GaussianBlur(cand.astype(np.float32), (0, 0), 3),
                                               warp, cv2.MOTION_EUCLIDEAN,
                                               (cv2.TERM_CRITERIA_EPS | cv2.TERM_CRITERIA_COUNT, 100, 1e-5), None, 5)
                aligned = cv2.warpAffine(cand, warp, (w, h), flags=cv2.INTER_NEAREST + cv2.WARP_INVERSE_MAP)
            except cv2.error:
                aligned = cand
            union = np.logical_or(aligned, target).sum()
            iou = float(np.logical_and(aligned, target).sum() / union) if union else 0.0
            if iou > best[0]:
                best = (iou, cand)
    return best


def rendered_decorations(spec: dict) -> list[dict]:
    """The shot's decorations the model renders itself (generate_and_verify): the ones whose logo is verified."""
    decorations = (spec.get("shot") or {}).get("decoration") or []
    return [d for d in decorations if d.get("render_mode") == "generate_and_verify"]


def locate_target(kind: dict, deco: dict) -> str:
    """What the vision call is asked to find and read: one decoration, on the garment kind's noun."""
    return f"the {deco['type']} logo or graphic on the {deco['placement']} of the {kind['noun']}"


def verify(image: Path) -> dict:
    """Verify each rendered decoration: text read by vision (exact, unless the design has no text), outline IoU,
    ink colour and size. A measurement that could not be made fails: no torso panel to scale from ("size",
    logo_size), no ink pixels or no ink colours to compare with ("ink", logo_colour). Raises LogoError before any
    vision call when a decoration's artwork has no design record, and garments.CompileError when the shot's garment
    kind cannot be told (its catalogue entry or kind is unknown). Records one `logo_verify` ledger event."""
    from .providers.vision import GeminiVision
    from .qa import load_rgb, rel, spec_path

    entry = ledger.find(image)
    spec = json.loads(spec_path(entry["shot_id"]).read_text(encoding="utf-8"))
    kind = garments.kind_for_spec(spec)
    decos = rendered_decorations(spec)
    designs = [design_for(d["artwork"]) for d in decos]
    for deco, design in zip(decos, designs):
        if design is None:
            raise LogoError(f"no design record for {Path(deco['artwork']).name}")
    cfg = load_json("brand/qa_checklist.json")["logo"]
    rgb = load_rgb(image)
    vision = GeminiVision()
    results = []
    for deco, design in zip(decos, designs):
        res = ledger.logged_call(
            {"event": "vision", "purpose": "logo_locate_read", "provider": vision.name, "model": vision.model,
             "tier": "qa", "image": rel(image)},
            vision.estimate(),
            lambda: vision.locate_and_read(image, locate_target(kind, deco)),
        )
        if not res.data or "box" not in res.data[0]:
            results.append({"placement": deco["placement"], "found": False, "codes": ["logo_shape"]})
            continue
        hit = res.data[0]
        x0, y0, x1, y1 = hit["box"]
        px, py = int((x1 - x0) * 0.06), int((y1 - y0) * 0.06)
        x0, y0, x1, y1 = max(0, x0 - px), max(0, y0 - py), min(rgb.shape[1], x1 + px), min(rgb.shape[0], y1 + py)
        crop = rgb[y0:y1, x0:x1]

        expected = design.get("text", "")
        text_ok = (not expected) or normalise_text(hit.get("text", "")) == normalise_text(expected)
        alpha = np.asarray(Image.open(ROOT / rgba_png(deco["artwork"])).convert("RGBA"))[..., 3]
        iou, ink = outline_iou(crop, alpha)
        ink_px = crop[ink > 0]
        ink_de = None
        if len(ink_px) and design.get("colours"):
            ink_lab = robust_median_lab(srgb_to_lab(ink_px), 10)
            ink_de = min(de2000(ink_lab, srgb_to_lab(np.array(hex_to_rgb(c), float))) for c in design["colours"])
        # size: logo width against the torso panel, whose real width comes from the catalogue (the kind's assumed
        # width still measures; a torso panel the vision call did not find does not)
        geo = placement_geometry(image, deco["placement"])
        torso_px = abs(geo["torso_box"][2] - geo["torso_box"][0])
        chest_cm, chest_assumed = _scale(spec)
        est_cm = (hit["box"][2] - hit["box"][0]) / torso_px * chest_cm if torso_px else None
        unmeasured = [part for part, missing in (("size", est_cm is None), ("ink", ink_de is None)) if missing]
        codes = []
        if est_cm is None or not deco["size_cm"] * cfg["size_low"] <= est_cm <= deco["size_cm"] * cfg["size_high"]:
            codes.append("logo_size")
        if not text_ok:
            codes.append("logo_text")
        if iou < cfg["min_iou"]:
            codes.append("logo_shape")
        if ink_de is None or ink_de > cfg["max_ink_de"]:
            codes.append("logo_colour")
        results.append({"placement": deco["placement"], "found": True, "box": [x0, y0, x1, y1],
                        "text_read": hit.get("text", ""), "text_expected": expected, "text_ok": text_ok,
                        "iou": round(iou, 3), "ink_de": None if ink_de is None else round(ink_de, 2),
                        "size_cm_est": None if est_cm is None else round(est_cm, 1), "size_cm_spec": deco["size_cm"],
                        "chest_cm": chest_cm, "chest_cm_assumed": chest_assumed, "unmeasured": unmeasured,
                        "codes": codes})
    verdict = {"result": "pass" if results and not any(r["codes"] for r in results) else "fail", "decorations": results}
    ledger.record({"event": "logo_verify", "file": rel(image), "shot_id": entry["shot_id"], **verdict})
    return verdict


# --- the logo gate (one rule for the studio and the CLI) ----------------------------------------------------------

def composite_of(entry: dict | None) -> dict | None:
    """The composite entry a render's pixels come from: the composite itself, or the one a finish step (colour
    correction, background clean-up) was made from. None for an AI redraw (a repair) or anything without a source.
    Follows `source` links back through finish entries only, at most LINEAGE_STEPS."""
    for _ in range(LINEAGE_STEPS):
        if entry is None:
            return None
        if entry.get("op") == "composite":
            return entry
        if entry.get("phase") != "finish" or not entry.get("source"):
            return None
        entry = ledger.find(entry["source"])
    return None


def made_from_composite(entry: dict | None) -> bool:
    """Whether a render's pixels are the real artwork placed by `composite` (see composite_of)."""
    return composite_of(entry) is not None


def _live_text(art: str) -> bool:
    """A client file whose cleaned SVG still has live text: marked not compositable at upload, or, for an entry from
    before that mark, carrying the LIVE_TEXT warning."""
    entry = designs.client_entry(art)
    return entry is not None and (entry.get("compositable") is False
                                  or artwork.LIVE_TEXT in (entry.get("warnings") or []))


def placement_refusal(artwork: str) -> str | None:
    """Why this artwork may never be placed from its file (RASTER_NEVER_PLACED, NOT_CONFIRMED,
    LIVE_TEXT_NEVER_PLACED), or None."""
    if is_raster(artwork):
        return RASTER_NEVER_PLACED
    if is_client(artwork) and design_for(artwork) is None:
        return NOT_CONFIRMED
    if _live_text(artwork):
        return LIVE_TEXT_NEVER_PLACED
    return None


def design_key(artwork: str) -> tuple[str, str]:
    """What makes two artworks the same design: its design record's id (a sample design, or a confirmed client logo,
    by id or file), else the artwork's normalised file path."""
    design = design_for(artwork) if artwork else None
    if design is not None:
        return "id", design["id"]
    return "file", os.path.normcase(os.path.normpath(ROOT / (artwork or "").replace("\\", "/")))


def design_refusal(placed: str | None, rendered: list[dict]) -> str | None:
    """DIFFERENT_DESIGN unless the placed artwork is the same design as each rendered decoration, else None."""
    if not placed or any(design_key(placed) != design_key(d.get("artwork") or "") for d in rendered):
        return DIFFERENT_DESIGN
    return None


def _logged_spec(shot_id: str | None) -> dict | None:
    from .qa import spec_path

    if not shot_id:
        return None
    try:
        return json.loads(spec_path(shot_id).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None


def source_refusal(source: dict | None) -> str | None:
    """Why a render may not take a placed logo, from its ledger entry: unlogged or without a spec (SOURCE_UNKNOWN);
    its shot renders a design itself, or its pixels already carry a composite (NOT_PLAIN). None for a plain render
    (an approved anchor packshot, or a repair or colour correction of one)."""
    spec = _logged_spec((source or {}).get("shot_id"))
    if spec is None:
        return SOURCE_UNKNOWN
    if rendered_decorations(spec) or composite_of(source) is not None:
        return NOT_PLAIN
    return None


def technique_refusal(decorations: list[dict]) -> str | None:
    """The first of these decorations' placed_note (brand/techniques.json): a technique that is never placed from the
    file, such as sublimation, which is dyed into the fabric. None when every technique can be placed."""
    return next(filter(None, (garments.placed_note(d.get("type")) for d in decorations or [])), None)


def _composite_refusal(composite_entry: dict, rendered: list[dict]) -> str | None:
    """Why a composite can't clear, else None: a rendered decoration's technique is never placed from the file
    (technique_refusal); the artwork it placed, or the shot's rendered design, is raster or an unconfirmed client
    logo; it placed another design than each rendered one (DIFFERENT_DESIGN); or the render it was placed on was not
    plain (source_refusal)."""
    refusal = technique_refusal(rendered)
    if refusal:
        return refusal
    placed = (composite_entry.get("composite") or {}).get("artwork")
    for artwork in ([placed] if placed else []) + [d.get("artwork") or "" for d in rendered]:
        reason = placement_refusal(artwork)
        if reason:
            return reason
    source = composite_entry.get("source")
    return design_refusal(placed, rendered) or source_refusal(ledger.find(source) if source else None)


def _newest_check(image: str | Path) -> dict | None:
    """The image's newest logo check: its newest `logo_verify`, or the `logo_verify` its newest `qa` ran (the one just
    before it). None when the newest `qa` ran none, e.g. it stopped before the logo."""
    name = Path(image).name
    found = [e for e in ledger.entries() if e.get("event") in ("qa", "logo_verify")
             and Path(e.get("file", "")).name == name]
    if found and found[-1]["event"] == "logo_verify":
        return found[-1]
    if len(found) >= 2 and found[-2]["event"] == "logo_verify":
        return found[-2]
    return None


def gate(image: str | Path, spec: dict) -> str | None:
    """None when the image's logo may be approved or exported, else the reason (NOT_LOGGED, NOT_CHECKED, NOT_PASSED,
    RASTER_NEVER_PLACED, NOT_CONFIRMED, a technique's placed note). CLAUDE.md: every logo either passes verification
    or is composited from the real vector file. A composite of a shot whose technique is never placed from the file
    (sublimation) never clears, whatever its render mode; otherwise a shot with no design the model renders has
    nothing to clear; a composite clears when it placed
    the shot's own vector design on a plain render (_composite_refusal), and one of raster artwork, of an unconfirmed
    client logo, of another design or onto a render with an AI logo never does; anything else needs its newest check
    to have found every rendered
    design with no reason code and with its size and ink measured (a check from before verify failed an unmeasured
    part can show no code). Wrap several calls in ledger.snapshot()."""
    rendered = rendered_decorations(spec)
    never_placed = technique_refusal((spec.get("shot") or {}).get("decoration") or [])
    if never_placed and composite_of(ledger.find(image)) is not None:
        return never_placed
    if not rendered:
        return None
    entry = ledger.find(image)
    if entry is None:
        return NOT_LOGGED
    placed = composite_of(entry)
    if placed is not None:
        return _composite_refusal(placed, rendered)
    check = _newest_check(image)
    if check is None:
        return NOT_CHECKED
    decos = check.get("decorations") or []
    if len(decos) == len(rendered) and all(decoration_passed(d) for d in decos):
        return None
    return NOT_PASSED


# A found decoration's measurements, and the reason code verify gives when one could not be made.
MEASUREMENTS = {"size_cm_est": "logo_size", "ink_de": "logo_colour"}


def unmeasured_codes(deco: dict) -> list[str]:
    """The reason codes a found decoration's result lacks for a measurement it never made (a check from before verify
    failed those); [] when it measured both, or was not found."""
    if not deco.get("found"):
        return []
    codes = deco.get("codes") or []
    return [code for key, code in MEASUREMENTS.items() if deco.get(key) is None and code not in codes]


def decoration_passed(deco: dict) -> bool:
    """One decoration's result passed (the gate's rule, which the studio's words follow too): found, no reason code,
    and its size and ink difference both measured."""
    return bool(deco.get("found")) and not deco.get("codes") and not unmeasured_codes(deco)


# --- composite ----------------------------------------------------------------------------

PRESETS = {
    "print":           {"fold": 0.85, "texture": 0.6, "bevel": 0.0, "shadow": 0.0, "shadow_px": 0, "thread": 0.0},
    "flat_embroidery": {"fold": 0.6, "texture": 0.2, "bevel": 8.0, "shadow": 0.25, "shadow_px": 2, "thread": 7.0},
    "3d_puff":         {"fold": 0.45, "texture": 0.1, "bevel": 22.0, "shadow": 0.45, "shadow_px": 5, "thread": 5.0},
    # raised like 3d_puff, with no stitch texture (plan 5; not yet checked by eye)
    "puff_print":      {"fold": 0.7, "texture": 0.4, "bevel": 18.0, "shadow": 0.35, "shadow_px": 4, "thread": 0.0},
}


def preset_for(technique: str) -> str:
    """The composite preset of a decoration technique (brand/techniques.json), "print" for a name the file doesn't
    know. A technique that is never placed from the file (no preset) raises LogoError with its placed note."""
    try:
        entry = garments.technique(technique)
    except garments.CompileError:
        return "print"
    if not entry.get("preset"):
        raise LogoError(entry.get("placed_note") or f"{technique} is never placed from the file.")
    return entry["preset"]


def geometry_prompt(kind: dict, placement: str) -> str:
    """The placement-geometry vision prompt, in the garment kind's words (noun, logo.panel, logo.occluders)."""
    noun, logo = kind["noun"], kind["logo"]
    return (
        f"This is {garments.article(noun)} {noun}. Return one JSON object with: "
        f"\"centre\": [y, x], the centre of the {placement} print area (left and right are the wearer's); "
        f"\"torso_box\": [ymin, xmin, ymax, xmax], {logo['panel']}; "
        "\"occluders\": a list of objects that hang or sit in front of the fabric near that print area, "
        f"such as {logo['occluders']}, each as "
        "{\"label\", \"box_2d\": [ymin, xmin, ymax, xmax], \"mask\": polygon of [x, y] points}. "
        "All coordinates normalised to 0-1000."
    )


def placement_geometry(image: Path, placement: str) -> dict:
    """Vision: centre of the placement area, the torso panel box (for scale) and polygons of anything
    hanging in front of the fabric near the print, all in pixels. The garment kind comes from the image's logged
    shot (garments.kind_for_image), before any call: an unlogged image raises CompileError and spends nothing."""
    from .providers.vision import GeminiVision, VisionResult, _looks_yx
    from .qa import rel

    prompt = geometry_prompt(garments.kind_for_image(image), placement)
    vision = GeminiVision()

    def call() -> VisionResult:
        data, cost, units, (w, h) = vision._ask(image, prompt)
        if isinstance(data, list):
            data = data[0] if data else {}
        y, x = data["centre"]
        y0, x0, y1, x1 = data["torso_box"]
        occ = []
        for o in data.get("occluders", []):
            pts = o.get("mask") or []
            if len(pts) < 3:
                continue
            if "box_2d" in o and _looks_yx(pts, o["box_2d"]):
                pts = [[b, a] for a, b in pts]
            occ.append({"label": o.get("label", ""), "polygon": [[round(a * w / 1000), round(b * h / 1000)] for a, b in pts]})
        geo = {"centre": [round(x * w / 1000), round(y * h / 1000)],
               "torso_box": [round(x0 * w / 1000), round(y0 * h / 1000), round(x1 * w / 1000), round(y1 * h / 1000)],
               "occluders": occ}
        return VisionResult(geo, cost, units)

    res = ledger.logged_call(
        {"event": "vision", "purpose": "placement_geometry", "provider": vision.name, "model": vision.model,
         "tier": "qa", "image": rel(image)}, vision.estimate(), call)
    ledger.record({"event": "geometry", "file": rel(image), "placement": placement, **res.data})
    return res.data


def _bevel(alpha: np.ndarray) -> np.ndarray:
    """Shading in [-1, 1] (light from top-left) from a height map that rounds each stroke across
    its full width, so 3D puff reads as raised and flat embroidery as slightly domed."""
    a = (alpha > 0.5).astype(np.uint8)
    dist = cv2.distanceTransform(a, cv2.DIST_L2, 5)
    half = max(2.0, float(np.percentile(dist[a > 0], 90))) if a.any() else 2.0
    height = cv2.GaussianBlur(np.sqrt(np.clip(dist / half, 0, 1)).astype(np.float32), (0, 0), 1.0)
    gy, gx = np.gradient(height)
    return np.clip((-gx - gy) / np.sqrt(2) * half, -1, 1)


def composite(image: Path, artwork: str, placement: str, size_cm: float, preset: str,
              geometry: dict | None = None) -> tuple[np.ndarray, dict]:
    """Place the real artwork on the garment: scale from size_cm, follow folds with a displacement
    map from the fabric, carry the fabric's light and texture, then apply the decoration finish.
    Raster artwork, an unconfirmed client logo, an image without a logged shot, a logged shot whose spec is
    missing or unreadable (no garment kind to scale by) and a shot whose technique is never placed from the file
    (sublimation: technique_refusal) are refused (LogoError) before any pixel is read or anything spent."""
    from .qa import load_rgb

    refusal = placement_refusal(artwork)
    if refusal:
        raise LogoError(refusal)
    p = PRESETS[preset]
    # scale by the image's own style (its logged shot), known before anything is read or spent
    shot_id = (ledger.find(image) or {}).get("shot_id")
    if not shot_id:
        raise LogoError(f"{Path(image).name}: no logged shot to tell its garment kind")
    spec = _logged_spec(shot_id)
    if spec is None:
        raise LogoError(f"{Path(image).name}: the spec of its shot {shot_id} is missing or unreadable, so its garment "
                        "kind can't be told")
    refusal = technique_refusal(spec["shot"].get("decoration") or [])
    if refusal:
        raise LogoError(refusal)
    try:
        chest_cm, chest_assumed = _scale(spec)
    except garments.CompileError as e:
        raise LogoError(str(e)) from None
    rgb = load_rgb(image).astype(np.float32)
    H, W = rgb.shape[:2]
    geo = geometry or placement_geometry(image, placement)
    chest_px = abs(geo["torso_box"][2] - geo["torso_box"][0])
    px_per_cm = chest_px / chest_cm

    art = Image.open(ROOT / rgba_png(artwork)).convert("RGBA")
    tw = max(8, int(size_cm * px_per_cm))
    art = np.asarray(art.resize((tw, max(1, int(art.height * tw / art.width))), Image.LANCZOS)).astype(np.float32)
    ah, aw = art.shape[:2]
    cx, cy = geo["centre"]
    x0, y0 = int(cx - aw / 2), int(cy - ah / 2)

    # artwork on a full-size canvas
    layer = np.zeros((H, W, 4), np.float32)
    sx0, sy0, sx1, sy1 = max(0, -x0), max(0, -y0), min(aw, W - x0), min(ah, H - y0)
    layer[y0 + sy0:y0 + sy1, x0 + sx0:x0 + sx1] = art[sy0:sy1, sx0:sx1]

    # displacement: folds shift the decoration along the fabric's lightness gradient
    lab = srgb_to_lab(rgb)
    L = lab[..., 0].astype(np.float32)
    folds = cv2.GaussianBlur(L, (0, 0), 6) - cv2.GaussianBlur(L, (0, 0), 40)
    gy, gx = np.gradient(cv2.GaussianBlur(folds, (0, 0), 4))
    strength = 0.004 * aw
    mx, my = np.meshgrid(np.arange(W, dtype=np.float32), np.arange(H, dtype=np.float32))
    layer = cv2.remap(layer, mx + gx * strength, my + gy * strength, cv2.INTER_LINEAR)
    alpha = np.clip(layer[..., 3] / 255.0, 0, 1)
    if geo.get("occluders"):  # anything hanging in front of the fabric stays in front of the decoration
        from .qa import polygon_mask
        occ = polygon_mask((H, W), [o["polygon"] for o in geo["occluders"]])
        occ = cv2.GaussianBlur(occ.astype(np.float32) / 255.0, (0, 0), 1.0)  # outlines already run slightly wide
        alpha = alpha * (1 - occ)

    # artwork colour in Lab, carrying the fabric's folds and texture
    art_lab = srgb_to_lab(layer[..., :3])
    region = alpha > 0.01
    base_L = np.median(L[region]) if region.any() else 0
    texture = L - cv2.GaussianBlur(L, (0, 0), 2)
    art_lab[..., 0] += p["fold"] * (cv2.GaussianBlur(L, (0, 0), 3) - base_L) + p["texture"] * texture

    if p["thread"]:  # satin-stitch texture at 45 degrees
        period = max(3.0, aw / 160)
        stripes = np.sin(2 * np.pi * (mx + my) / (period * np.sqrt(2)))
        noise = cv2.GaussianBlur(np.random.default_rng(7).normal(0, 1, (H, W)).astype(np.float32), (0, 0), 0.8)
        art_lab[..., 0] += p["thread"] * (0.7 * stripes + 0.3 * noise)
    if p["bevel"]:
        art_lab[..., 0] += p["bevel"] * _bevel(alpha)

    out = rgb.copy()
    if p["shadow"]:  # soft contact shadow cast down-right onto the fabric
        k = p["shadow_px"] * max(1, W // 1000)
        sh = cv2.GaussianBlur(np.roll(np.roll(alpha, k, axis=0), k, axis=1), (0, 0), k + 1)
        out *= (1 - p["shadow"] * np.clip(sh - alpha, 0, 1))[..., None]
    art_rgb = lab_to_srgb(art_lab).astype(np.float32)
    out = out * (1 - alpha[..., None]) + art_rgb * alpha[..., None]
    info = {"artwork": artwork, "placement": placement, "size_cm": size_cm, "preset": preset,
            "px_per_cm": round(px_per_cm, 2), "chest_cm": chest_cm, "chest_cm_assumed": chest_assumed,
            "centre": geo["centre"], "torso_box": geo["torso_box"], "occluders": len(geo.get("occluders", []))}
    return np.clip(out, 0, 255), info


def as_shot_spec(shot_id: str) -> dict:
    """The spec `--as-shot` logs a composite under: specs/ or out/specs/ (a dashboard final), as qa finds it."""
    from .qa import spec_path

    return json.loads(spec_path(shot_id).read_text(encoding="utf-8"))


def main() -> int:
    try:
        return _run()
    except (LogoError, garments.CompileError) as e:  # nothing was spent: a plain CLI error, no traceback
        raise SystemExit(f"error: {e}") from None


def _run() -> int:
    from dotenv import load_dotenv

    from .finish import _derived, _spec_for
    from .qa import rel

    load_dotenv(ROOT / ".env")
    ap = argparse.ArgumentParser()
    ap.add_argument("op", choices=["rasterize", "verify", "composite"])
    ap.add_argument("image", nargs="?")
    ap.add_argument("--design")
    ap.add_argument("--placement")
    ap.add_argument("--size-cm", type=float)
    ap.add_argument("--preset", choices=list(PRESETS))
    ap.add_argument("--as-shot", help="log the composite under this shot (fallback for a failed logo render)")
    args = ap.parse_args()

    if args.op == "rasterize":
        for svg in sorted((ROOT / "brand" / "designs").glob("*.svg")):
            out, ref = rasterize(svg)
            print(f"{svg.name} -> {rel(out)}, {rel(ref)}")
        return 0
    image = Path(args.image).resolve()
    if args.op == "verify":
        print(json.dumps(verify(image), indent=2))
        return 0
    design = design_for(args.design) or {}
    artwork = design.get("file", args.design)
    placement = args.placement or design.get("suggested", {}).get("placement")
    size_cm = args.size_cm or design.get("suggested", {}).get("size_cm")
    source, spec = _spec_for(image)
    # the words the scale warning uses, from the image's own shot (composite scales by it): told before anything is
    # written, so a kind that can't be told stops here with nothing saved
    scale_words = garments.kind_for_spec(spec)["logo"]["scale_words"]
    entry = source
    if args.as_shot:
        entry = {**entry, "shot_id": args.as_shot, "root": entry.get("root") or entry.get("file")}
        spec = as_shot_spec(args.as_shot)
    # the gate's composite rule, checked before any work: no decoration of the shot is a technique that is never
    # placed from the file (sublimation, whatever its render mode or --preset), the artwork is the shot's own design
    # (the shot the composite is logged under: --as-shot, else the image's own) and the image is a plain render
    rendered = rendered_decorations(spec)
    refusal = (technique_refusal(spec["shot"].get("decoration") or []) or placement_refusal(artwork)
               or (design_refusal(artwork, rendered) if rendered else None) or source_refusal(source))
    if refusal:
        raise LogoError(refusal)
    # no --preset: the finish of the technique the shot (the one logged under) was decorated with, else the design's
    # suggested one
    own = next((d["type"] for d in rendered if d.get("artwork") == artwork), None)
    preset = args.preset or preset_for(own or design.get("suggested", {}).get("technique", ""))
    cat = load_json(Path("catalogue") / f"{spec['shot']['garment']['catalogue']}.json")
    limit = cat["decoration_placements"].get(placement, {}).get("max_cm")
    if not is_missing(limit) and size_cm > limit:
        raise SystemExit(f"error: {placement} max is {limit} cm")
    rgb, info = composite(image, artwork, placement, size_cm, preset)
    out = _derived(image, f"logo-{Path(artwork).stem}", rgb, entry, "composite", {"composite": info})
    if info["chest_cm_assumed"]:
        print(f"warn  {scale_words} not in catalogue; assumed {info['chest_cm']} cm for scale")
    print(f"composited -> {rel(out)}  ({info['preset']}, {info['size_cm']} cm, {info['px_per_cm']} px/cm)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
