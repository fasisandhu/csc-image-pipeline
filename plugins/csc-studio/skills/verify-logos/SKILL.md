---
name: verify-logos
description: Use when a Cut Sew Club render contains a logo, wordmark, printed or embroidered design, or when a client or sample design must be placed on a garment image.
---

# Verify logos

A logo is never shown unless it passed verification or was composited from the real file. Non-negotiable: no exception for "close enough" or "only a mockup".

Run from the workspace root with the project venv's Python (`PY=.venv/Scripts/python` on Windows, `.venv/bin/python` elsewhere).

## Artwork

- Sample designs: `brand/designs/*.svg`, listed in `designs.json` with their exact `text`. Invented brand names only.
- Client logos: only for client mockups. Add one with `$PY -m pipeline.clients upload <file> --client "<name>"` (SVG, PDF, PNG or JPG; reads its text, about $0.005), then `$PY -m pipeline.clients confirm <id> --text "<exact text>"` (or `--no-text`; a PDF also needs `--preview-matches` after you compared its preview). The Studio builder does the same: Create image, Client mockup, Design, Upload a logo. `$PY -m pipeline.clients list` shows every upload. Files and the registry (`clients/designs.json`) live under `clients/`, git-ignored; a spec with a client logo lives in `out/specs/`. Only a confirmed logo can be used.
- Raster client artwork (a PNG or JPG, an SVG with a picture inside, or a PDF that is not pure vector) is never composited: it must pass verification, or a person asks the client for a vector file.
- After adding or editing an SVG: `$PY -m pipeline.logo rasterize`, then view the PNGs in `brand/designs/png/` for clipped text or wrong fonts.

## Verify a generated logo

```
$PY -m pipeline.logo verify <image>
```

Run `pipeline.logo verify` after any `qa` run you record; a newer recorded `qa` without a logo check makes the gate say not checked.

Checks: text read by vision must match exactly; outline IoU at least `min_iou`; ink colour ΔE at most `max_ink_de`; size within range of the spec's `size_cm` (all in `brand/qa_checklist.json`). Failed checks come back as `logo_text`, `logo_shape`, `logo_colour`, `logo_size`: pass them to `pipeline.qa --fail`. A check that could not be measured counts as failed. Trademark marks (™ ℠ ® ©) are ignored in the text check.

## The gate

`$PY -m pipeline.finish approve` and `export` refuse an image whose logo is not cleared ("did not pass its check", "has not been checked", raster never placed, or a client logo not confirmed). Clear it by verifying, one repair, or a composite of vector artwork; never by editing the log.

## Repair once, then composite

1. First failure: `$PY -m pipeline.repair <image> --reason <logo_code>` (the artwork is attached automatically), then verify again. Exception: if `logo_size` is the only fault and step 2 is possible (vector artwork, a front packshot with a chest logo, an approved plain render to place it on), skip the repair and go straight to step 2. The owner decided this on 2026-12-02: a size-only repair tends to make the logo worse.
2. Second failure, vector artwork only: composite the real artwork onto an approved plain render of the same garment, logged under the logo shot:
   ```
   $PY -m pipeline.logo composite <plain image> --design <id> --as-shot <logo shot_id>
   ```
   `--placement`, `--size-cm` and `--preset` (`print`, `flat_embroidery`, `3d_puff`, `puff_print`) default to the design's suggestion. A sublimation shot is never composited (it is dyed into the fabric): the CLI refuses it, and a person looks.
3. View the composite: anything hanging in front of the fabric (drawcords, hands) should sit in front of the artwork, and the size should look right against the torso. A warning about assumed chest width means the scale is a guess; tell the user.

## Common mistakes

- Accepting a logo whose text reads correctly at thumbnail size without running verify.
- Repairing a logo twice. The rule is one repair, then composite (no repair at all for a size-only fault that can be composited).
- Compositing onto a render that already has a logo on it.
- Compositing raster client artwork: `composite` refuses it, and a composite of it never clears the gate.
