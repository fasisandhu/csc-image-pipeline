---
name: qa-and-repair
description: Use when a Cut Sew Club render (final, repair or finished variant) needs checking against its garment QA checklist, or when a QA failure needs repairing, regenerating or flagging.
---

# QA and repair

Every render gets a recorded verdict before anyone sees it. You do the visual checklist; the script measures colour, applies the repair limits and moves failures to `out/reject/`.

Run from the workspace root with the project venv's Python (`PY=.venv/Scripts/python` on Windows, `.venv/bin/python` elsewhere).

## Loop

1. `$PY -m pipeline.qa <image>` prints the colour result (ΔE2000 vs the spec hex) and the shot's checklist. Nothing is recorded yet.
2. **Look at the image yourself**, at full size plus close crops of the garment's own parts that its checklist names (such as drawcords and pocket on a hoodie, the collar on a tee, the trims on a jacket or the mesh on a basketball jersey), the hands, the face and any logo. Tick each checklist line honestly.
3. Record the verdict:
   - all lines pass: `$PY -m pipeline.qa <image> --visual pass`
   - any line fails: `$PY -m pipeline.qa <image> --fail <code> [<code> ...] --note "<what you saw>"`

   Use only the codes `pipeline.qa` accepts for the shot's garment kind: its kind's `repair_codes` in `brand/garment_kinds.json`, minus any code whose part the style hasn't confirmed. `pipeline.qa` and `pipeline.repair` refuse any other code before spending. The colour code is added automatically.
4. Do what the printed `next:` says:

| next | Do |
|---|---|
| `approve` | add to the contact sheet (finish-and-export) |
| `finish colour_drift` | `$PY -m pipeline.finish colour <image>`, then QA the `_cc` file |
| `repair <code>` | `$PY -m pipeline.repair <image> --reason <code>`, then QA the new file. For `repair logo_size` as the only fault on a logo that can be composited, use verify-logos to composite instead |
| `composite <code>` | logo failed after one repair: use verify-logos to composite |
| `person (<code>)` | logo failed after one repair, and its technique (sublimation) is never placed from a file: stop; show the user; they decide |
| `regenerate` | new final with `pipeline.generate` (generate-shots) |
| `flag` | stop; show the user the shot's history; they decide |

The limits (two repairs per render, two regenerations per shot, one repair for logos) are counted from `out/log.jsonl`. Do not reset them by renaming files or editing the log.

## Common mistakes

- Passing a render because the colour passed. The script cannot see construction details, hands or faces; you can.
- Several fixes in one repair. One code per repair; QA again after each.
- Judging colour from a crop of the lit side. Trust the whole-garment measurement; if it looks wrong, draw the garment outline vision returned (polygons in `out/cache/masks/<image stem>.json`; the mask is cut from it on every check) over the image and see what was measured.
- A shot with a logo: also run verify-logos before the verdict.
