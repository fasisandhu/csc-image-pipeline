"""QA: garment mask, colour check against the spec hex, QA records and the next action.

Claude reviews each render visually against the checklist; this script adds the colour
measurement, records the verdict with reason codes, moves failures to out/reject/ and
says what happens next (finish, repair, regenerate or flag) under the CLAUDE.md limits.

    python -m pipeline.qa <image>                          # colour check + checklist, records nothing
    python -m pipeline.qa <image> --visual pass            # record a verdict
    python -m pipeline.qa <image> --fail drawcord_shape --note "round cords"
"""
from __future__ import annotations

import argparse
import json
import shutil
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

from . import garments, ledger
from .colour import de2000, hex_to_rgb, lab_to_srgb, rgb_to_hex, robust_median_lab, srgb_to_lab
from .compile import CLIENT_PROMPTS_DIR, PROMPTS_DIR, CompileError, compile_file, load_json, resolve_colour
from .providers import ProviderError

ROOT = ledger.ROOT
MASK_CACHE = ROOT / "out" / "cache" / "masks"


def rel(path: str | Path) -> str:
    path = Path(path).resolve()
    return path.relative_to(ROOT).as_posix() if path.is_relative_to(ROOT) else str(path)


def load_rgb(path: str | Path) -> np.ndarray:
    return np.asarray(Image.open(path).convert("RGB"))


def spec_path(shot_id: str) -> Path:
    """specs/<id>.json (hand-written, tracked) else out/specs/<id>.json (written by the studio worker)."""
    hand, dash = ROOT / "specs" / f"{shot_id}.json", ROOT / "out" / "specs" / f"{shot_id}.json"
    for p in (hand, dash):
        if p.exists():
            return p
    raise FileNotFoundError(f"no spec for shot {shot_id!r}: looked in {rel(hand)} and {rel(dash)}")


def _largest_component(mask: np.ndarray) -> np.ndarray:
    n, labels, stats, _ = cv2.connectedComponentsWithStats(mask, connectivity=8)
    if n <= 1:
        return mask
    biggest = 1 + int(np.argmax(stats[1:, cv2.CC_STAT_AREA]))
    return np.where(labels == biggest, 255, 0).astype(np.uint8)


def packshot_mask(rgb: np.ndarray, threshold: float = 12.0) -> np.ndarray:
    """Garment on a plain studio background. A colour-difference seed from the border background,
    refined with GrabCut so soft floor shadows and vignetting fall back to background."""
    scale = 0.25
    small = cv2.resize(rgb, None, fx=scale, fy=scale, interpolation=cv2.INTER_AREA)
    lab = srgb_to_lab(small)
    border = np.concatenate([lab[:8].reshape(-1, 3), lab[-8:].reshape(-1, 3),
                             lab[:, :8].reshape(-1, 3), lab[:, -8:].reshape(-1, 3)])
    diff = np.linalg.norm(lab - np.median(border, axis=0), axis=-1)
    seed = np.where(diff > threshold, 255, 0).astype(np.uint8)
    seed = _largest_component(cv2.morphologyEx(seed, cv2.MORPH_OPEN, np.ones((5, 5), np.uint8)))

    gc = np.full(seed.shape, cv2.GC_PR_BGD, np.uint8)
    gc[seed > 0] = cv2.GC_PR_FGD
    gc[cv2.erode(seed, np.ones((25, 25), np.uint8)) > 0] = cv2.GC_FGD
    gc[:6, :] = gc[-6:, :] = cv2.GC_BGD
    gc[:, :6] = gc[:, -6:] = cv2.GC_BGD
    bgd, fgd = np.zeros((1, 65), np.float64), np.zeros((1, 65), np.float64)
    cv2.grabCut(cv2.cvtColor(small, cv2.COLOR_RGB2BGR), gc, None, bgd, fgd, 5, cv2.GC_INIT_WITH_MASK)
    mask = np.where((gc == cv2.GC_FGD) | (gc == cv2.GC_PR_FGD), 255, 0).astype(np.uint8)
    mask = _largest_component(cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((7, 7), np.uint8)))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(mask, contours, -1, 255, thickness=cv2.FILLED)
    return cv2.resize(mask, (rgb.shape[1], rgb.shape[0]), interpolation=cv2.INTER_NEAREST)


def backdrop_distance(rgb: np.ndarray) -> np.ndarray:
    """ΔE76 of every 4th pixel (quarter resolution) from the plain studio backdrop, sampled at the image border."""
    lab = srgb_to_lab(rgb[::4, ::4])
    border = np.concatenate([lab[:6].reshape(-1, 3), lab[-6:].reshape(-1, 3),
                             lab[:, :6].reshape(-1, 3), lab[:, -6:].reshape(-1, 3)])
    return np.linalg.norm(lab - np.median(border, axis=0), axis=-1)


def polygon_mask(shape: tuple[int, int], polygons: list[list[list[int]]]) -> np.ndarray:
    """Union of polygons, each filled on its own so overlapping parts never cancel out."""
    mask = np.zeros(shape, np.uint8)
    for poly in polygons:
        if len(poly) >= 3:
            part = np.zeros(shape, np.uint8)
            cv2.fillPoly(part, [np.array(poly, np.int32)], 255)
            mask = np.maximum(mask, part)
    return mask


BACKDROP_DE = 10.0  # ΔE76 from the backdrop under which a pixel is backdrop, for a garment well away from its colour
BACKDROP_FLOOR = 4.0  # a garment's median ΔE76 under which it can't be told from the border: the outline is trusted
OUTLINE_EDGE = 0.03  # share of the image's shorter side kept clear of the outline's edge when reading the garment


def trim_outline(parts: np.ndarray, rgb: np.ndarray) -> np.ndarray:
    """The vision outline minus the backdrop it overshoots onto or encloses. A pixel is backdrop when it sits closer to
    the backdrop than halfway to the garment's median colour (read away from the outline's edge), and never when it is
    BACKDROP_DE or more from it. So a dark garment is trimmed at BACKDROP_DE, and a light one (cream, white), whose
    whole body can sit within BACKDROP_DE of a light studio backdrop, keeps its inside. A garment under BACKDROP_FLOOR
    from the border colour keeps its whole outline: the border is the garment itself (a decoration close-up filled
    with fabric) or matches it, and nothing can be cut by colour."""
    dist = backdrop_distance(rgb)
    k = max(1, int(min(parts.shape) * OUTLINE_EDGE))
    core = cv2.erode(parts, cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (2 * k + 1, 2 * k + 1)))[::4, ::4] > 0
    garment = core if core.any() else parts[::4, ::4] > 0
    keep = np.full(dist.shape, 255, np.uint8)
    if garment.any():
        garment_de = float(np.median(dist[garment]))
        if garment_de >= BACKDROP_FLOOR:
            keep = np.where(dist > min(BACKDROP_DE, garment_de / 2), 255, 0).astype(np.uint8)
    keep = cv2.resize(keep, (parts.shape[1], parts.shape[0]), interpolation=cv2.INTER_NEAREST)
    return cv2.morphologyEx(cv2.bitwise_and(parts, keep), cv2.MORPH_OPEN, np.ones((9, 9), np.uint8))


def mask_cache(image: str | Path) -> Path:
    """Where an image's vision outline is cached: the polygons, the paid part, so a re-check is free and the mask is
    always cut by the current trim_outline."""
    return MASK_CACHE / f"{Path(image).stem}.json"


def segment_target(kind: dict, on_model: bool) -> str:
    """What vision segmentation is asked to outline: the garment kind's parts, worn or as a packshot (brand/
    garment_kinds.json segment)."""
    seg = kind["segment"]
    if on_model:
        return f"{seg['worn']}, {seg['parts']}; fabric only, excluding {seg['worn_excludes']}"
    return f"{seg['subject']}, {seg['parts']}; fabric only, excluding the background and the floor shadow"


def garment_mask(image: str | Path, on_model: bool) -> tuple[np.ndarray, str]:
    """Binary garment mask (uint8 0/255) from Gemini vision segmentation, its outline cached per image so
    re-checks are free. Packshots fall back to free background subtraction if the budget blocks it.
    An uncached image must be a logged render: its shot's garment kind names the parts to outline."""
    image = Path(image)
    rgb = load_rgb(image)
    cached = mask_cache(image)
    if cached.exists():
        polygons = json.loads(cached.read_text(encoding="utf-8"))["polygons"]
        return trim_outline(polygon_mask(rgb.shape[:2], polygons), rgb), "vision (cached)"
    from .garments import kind_for_image
    from .providers.vision import GeminiVision

    target = segment_target(kind_for_image(image), on_model)
    vision = GeminiVision()
    try:
        res = ledger.logged_call(
            {"event": "vision", "purpose": "garment_mask", "provider": vision.name, "model": vision.model,
             "tier": "qa", "image": rel(image)},
            vision.estimate(),
            lambda: vision.segment(image, target),
        )
    except ledger.BudgetError:
        if on_model:
            raise
        return packshot_mask(rgb), "background (budget fallback)"
    polygons = [[[int(x), int(y)] for x, y in i["polygon"]] for i in res.data if i.get("polygon")]
    if polygons:  # vision found nothing: the next check asks again rather than reading an empty outline for good
        MASK_CACHE.mkdir(parents=True, exist_ok=True)
        cached.write_text(json.dumps({"polygons": polygons}), encoding="utf-8")
    return trim_outline(polygon_mask(rgb.shape[:2], polygons), rgb), "vision"


def inner(mask: np.ndarray, frac: float = 0.012) -> np.ndarray:
    """Erode so seams and edges against the background do not pollute the measurement."""
    k = max(3, int(min(mask.shape) * frac))
    return cv2.erode(mask, np.ones((k, k), np.uint8))


def measure(rgb: np.ndarray, mask: np.ndarray, trim: float) -> np.ndarray:
    lab = srgb_to_lab(rgb[inner(mask) > 0])
    return robust_median_lab(lab, trim)


def colour_check(image: str | Path, target_hex: str, on_model: bool) -> dict:
    cfg = load_json("brand/qa_checklist.json")["colour"]
    rgb = load_rgb(image)
    mask, source = garment_mask(image, on_model)
    if (mask > 0).mean() < 0.02:
        return {"result": "error", "reason": "garment mask too small", "mask_source": source}
    lab = measure(rgb, mask, cfg["trim_percent"])
    target = srgb_to_lab(np.array(hex_to_rgb(target_hex), float))
    de = de2000(lab, target)
    code = None if de <= cfg["tolerance"] else "colour_drift" if de <= cfg["drift_max"] else "colour_wrong"
    return {
        "result": "pass" if code is None else "fail", "code": code, "de2000": round(de, 2),
        "measured_hex": rgb_to_hex(lab_to_srgb(lab)), "target_hex": target_hex,
        "dL": round(lab[0] - target[0], 1), "da": round(lab[1] - target[1], 1), "db": round(lab[2] - target[2], 1),
        "mask_source": source, "mask_fraction": round(float((mask > 0).mean()), 3),
    }


def allowed_texts(spec: dict) -> list[str]:
    """Text the shot may legitimately show: each decoration design's text plus the neck label."""
    from .designs import design_for

    shot = spec["shot"]
    out = []
    for d in shot.get("decoration", []):
        design = design_for(d.get("artwork", ""))
        if design and design.get("text"):
            out.append(design["text"])
    neck = (shot.get("labels") or {}).get("neck")
    if neck:
        out.append(neck)
    return out


def stray_text_check(image: str | Path, allowed: list[str]) -> dict:
    """Read all text in the render; flag any that is not the shot's own artwork or neck label."""
    from .logo import normalise_text
    from .providers.vision import GeminiVision

    image = Path(image)
    vision = GeminiVision()
    res = ledger.logged_call(
        {"event": "vision", "purpose": "stray_text", "provider": vision.name, "model": vision.model,
         "tier": "qa", "image": rel(image)},
        vision.estimate(),
        lambda: vision.read_all_text(image),
    )
    found = [i["text"] for i in res.data]
    norm_allowed = [normalise_text(a) for a in allowed]
    stray = []
    for t in found:
        n = normalise_text(t)
        if n and not any(n in a for a in norm_allowed):
            stray.append(t)
    return {"result": "fail" if stray else "pass", "code": "unintended_text" if stray else None,
            "found": found, "stray": stray}


def regenerations_used(shot_id: str | None) -> int:
    """New images already made for a shot: its logged finals after the first, however they were made."""
    finals = [e for e in ledger.entries() if e.get("status") == "ok" and e.get("shot_id") == shot_id and e.get("phase") == "final"]
    return max(0, len(finals) - 1)


def next_action(entry: dict, codes: list[str]) -> tuple[str, str | None]:
    """(action, code): approve | finish | repair | composite | regenerate | flag, following the CLAUDE.md limits."""
    rules = load_json("brand/repairs.json")
    limits = rules["limits"]
    if not codes:
        return "approve", None
    fixes = {c: rules["codes"].get(c, {"fix": "regenerate"})["fix"] for c in codes}
    root = entry.get("root") or entry.get("file")
    repairs = [e for e in ledger.entries() if e.get("status") == "ok" and e.get("phase") == "repair" and e.get("root") == root]

    def regenerate_or_flag() -> tuple[str, str | None]:
        regens = regenerations_used(entry.get("shot_id"))
        return ("regenerate", None) if regens < limits["regenerations_per_shot"] else ("flag", None)

    if any(f == "regenerate" for f in fixes.values()):
        return regenerate_or_flag()
    repair_codes = [c for c, f in fixes.items() if f == "repair"]
    if any(c.startswith("logo_") for c in repair_codes) and repairs:
        return "composite", next(c for c in repair_codes if c.startswith("logo_"))  # logo: repair once, then composite
    if repair_codes:
        if len(repairs) < limits["repairs_per_render"]:
            return "repair", repair_codes[0]  # one change per repair
        return regenerate_or_flag()
    return "finish", next(c for c, f in fixes.items() if f == "finish")


def record_qa(entry: dict, image: str | Path, codes: list[str], colour: dict, note: str, action: str,
              code: str | None, result: str | None = None, **extra) -> dict:
    """The ledger `qa` event, shared by this CLI and the studio checks (which add `by` and their results)."""
    return ledger.record({"event": "qa", "shot_id": entry["shot_id"], "file": rel(image),
                          "result": result or ("pass" if not codes else "fail"), "reason_codes": codes,
                          "colour": colour, "note": note, "next": action, "next_code": code, **extra})


REJECT_ACTIONS = ("repair", "regenerate", "flag", "composite")  # a render judged bad leaves out/finals


def move_to_reject(image: Path, rel_image: str | None = None) -> Path:
    """Move a render judged bad to out/reject/ and log the move, so ledger.find keeps its root and the
    repair and regeneration limits count it. Shared by this CLI and the studio's review chain."""
    rel_image = rel_image or rel(image)
    dest = ROOT / "out" / "reject" / image.name
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.move(image, dest)
    ledger.record({"event": "moved", "file": rel_image, "moved_to": dest.relative_to(ROOT).as_posix()})
    return dest


def checklist(shot_id: str) -> list[str]:
    """The shot's QA checklist: from its compiled prompts/<id>.json, else out/prompts/<id>.json (a client shot's),
    else compiled from its spec now."""
    for folder in (PROMPTS_DIR, CLIENT_PROMPTS_DIR):
        compiled = folder / f"{shot_id}.json"
        if compiled.exists():
            return json.loads(compiled.read_text(encoding="utf-8"))["qa"]
    return compile_file(spec_path(shot_id)).qa


def codes_not_used(spec: dict, codes: list[str]) -> list[str]:
    """The known reason codes among `codes` that this shot's garment does not use: not in its kind's repair_codes, or
    needing a part its style does not have confirmed (garments.code_applies). Raises CompileError when the kind
    cannot be told."""
    rules = load_json("brand/repairs.json")["codes"]
    cat = garments.load_catalogue(spec["shot"]["garment"]["catalogue"])
    kind = garments.kind_of(cat)
    return [c for c in codes if c not in kind["repair_codes"] or not garments.code_applies(c, rules[c], cat)]


def main(argv: list[str] | None = None) -> int:
    from dotenv import load_dotenv

    load_dotenv(ROOT / ".env")
    ap = argparse.ArgumentParser()
    ap.add_argument("image")
    ap.add_argument("--visual", choices=["pass"], help="Claude's visual checklist verdict")
    ap.add_argument("--fail", nargs="*", default=[], help="reason codes from brand/repairs.json")
    ap.add_argument("--note", default="")
    args = ap.parse_args(argv)

    image = Path(args.image).resolve()
    entry = ledger.find(image)
    if entry is None or not entry.get("shot_id"):
        print("error: image not in out/log.jsonl with a shot_id")
        return 2
    spec = json.loads(spec_path(entry["shot_id"]).read_text(encoding="utf-8"))
    # the given codes are checked before anything is measured, so a refused code spends nothing
    unknown = [c for c in args.fail if c not in load_json("brand/repairs.json")["codes"]]
    if unknown:
        print(f"error: unknown reason codes {unknown}")
        return 2
    try:
        unused = codes_not_used(spec, args.fail) if args.fail else []
    except CompileError as e:  # no garment kind to judge the codes by: nothing was spent
        print(f"error: {e}")
        return 2
    if unused:
        print(f"error: reason codes not used for this garment: {unused}")
        return 2
    on_model = bool(spec["shot"].get("model", {}).get("present"))
    target = resolve_colour(spec["shot"]["garment"]["colour"])["hex"]

    try:
        colour = colour_check(image, target, on_model)
    except (ProviderError, ledger.BudgetError) as e:
        print(f"error: {e}")
        return 1
    except CompileError as e:  # no garment kind to outline (e.g. its catalogue entry is gone): nothing was spent
        print(f"error: {e}")
        return 2
    print(f"colour  {colour['result']}  dE2000 {colour.get('de2000')}  measured {colour.get('measured_hex')} "
          f"vs {target}  (dL {colour.get('dL')}, da {colour.get('da')}, db {colour.get('db')}; mask: {colour['mask_source']})")
    try:
        stray = stray_text_check(image, allowed_texts(spec))
    except (ProviderError, ledger.BudgetError) as e:
        print(f"stray text: error {e}")
    else:
        print("stray text: pass" if stray["result"] == "pass" else f"stray text: FAIL {stray['stray']}")
    if not args.visual and not args.fail:
        print("\nChecklist for visual review:")
        for q in checklist(entry["shot_id"]):
            print(f"  [ ] {q}")
        print("\nRecord with --visual pass or --fail <codes>.")
        return 0

    codes = list(args.fail) + ([colour["code"]] if colour.get("code") else [])
    action, code = next_action(entry, codes)
    rel_image = rel(image)
    record_qa(entry, image, codes, colour, args.note, action, code)
    # a logo whose technique is never placed from the file (sublimation) can't be composited: a person decides. The
    # record keeps the chain's own action, as the studio's checks record it; only what this CLI tells you differs.
    from .logo import technique_refusal  # lazy: logo imports this module

    never_placed = technique_refusal(spec["shot"].get("decoration") or []) if action == "composite" else None
    shown = f"person ({code})" if never_placed else f"{action}{' ' + code if code else ''}"
    print(f"verdict {'pass' if not codes else 'fail'}  codes {codes or '-'}  next: {shown}")

    if action in REJECT_ACTIONS:
        dest = move_to_reject(image, rel_image)
        print(f"moved   -> {dest.relative_to(ROOT).as_posix()}")
    if action == "flag":
        print("FLAG    two repairs and two regenerations used; needs the user's decision")
    if never_placed:
        print(f"PERSON  The logo did not pass its check. {never_placed} A person decides.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
