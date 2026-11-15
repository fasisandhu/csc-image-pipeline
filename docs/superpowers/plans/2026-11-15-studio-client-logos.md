# CSC Studio: Client Logo Upload Implementation Plan (plan 4)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** A person uploads a client's logo (SVG, PDF, PNG or JPG) in the builder's design section, confirms the text Studio read from it, and makes a client mockup with it. The logo is verified like a sample design. When it fails, a vector logo is composited from the real file; a raster logo is flagged with "ask the client for a vector file". The command line enforces the same logo rule as the studio, and nothing about a client reaches git.

**Architecture:**
- **Pipeline package.** New `pipeline/artwork.py` (pure file and pixel work: sniff, sanitise, convert, clean, colours, tone) and `pipeline/clients.py` (the `clients/designs.json` registry, intake, text proposal, confirmation, and a CLI). `pipeline/designs.py` reads both registries, so compile, verify, repair, composite and the stray-text scan pick client logos up unchanged.
- **One logo rule.** `logo.gate` reads the ledger's `qa` and `logo_verify` events. `finish` (CLI approve and export) and the studio both call it.
- **Studio.** Upload, list and confirm routes in `studio/app.py`, with views in `studio/client_logos.py`. Client logos join the existing design section as options. The page gets an "Upload a logo" tile and panel. Review and Library show the client and the raster flag.

**Tech Stack:** Python 3.13 (`.venv`), FastAPI 0.163.0, python-multipart 0.0.33 (new pin), pymupdf 2.1 (new; AGPL-3.0, acceptable for this internal, non-distributed tool), resvg_py 0.5.0, Pillow 13.0.0, opencv-python 5.0.0.93, google-genai 2.34.0 (vision adapter), Alpine 3.14.1 (vendored), pytest 8.4.2, httpx 0.28.1.

**Spec:** `docs/superpowers/specs/2026-11-15-studio-dashboard-design.md`:
- Goal 4a and build step 4;
- "Client logo upload";
- the anti-goals;
- "How to use guide" ("Each build step updates its own guide pages").

Carry-overs from plan 3's final review are Tasks 1 and 2.

## Global Constraints

- **Plan 1–3 constraints still apply:**
  - 127.0.0.1 only;
  - exact pins;
  - no `alert`/`confirm`/`prompt`; `x-text` only, no `x-html`;
  - keys and credentials never in the browser, DB, logs or API responses;
  - no retry loops: two failures stop;
  - existing CLIs, the plugin and the tests keep working.
- **CLAUDE.md logo rule:** "Client logos are never published unverified. Every logo either passes verification or is composited from the real vector file." Raster artwork (PNG, JPG, or a PDF that is only a picture) is never composited.
- **Budget:**
  - $9.00/month Gemini cap; a run estimated over $1.00 asks first (either user confirms);
  - every vision call (the text proposal too) goes through `ledger.logged_call` with its cost.
- **Captions:** every AI image keeps its caption; client mockups included.
- **Client files and words stay private.**
  - Uploads live only under `clients/` (git-ignored). They are never committed or logged in full.
  - They are sent nowhere except the model calls that need them: the text read, the generation reference image, and the checks.
  - Nothing about a client (name, file, text, notes) is written to a tracked path.
- **Facts.**
  - Only two things are typed for a client logo: the client name (a label) and the text, confirmed or corrected from the vision read.
  - Colours and tone come from the pixels.
  - Factory production limits are never guessed. The page says: "Production check not set up yet: the factory's limits aren't recorded."
- **Serving.**
  - The browser gets only PNG previews of client artwork. A raw uploaded SVG or PDF is never served.
  - `/api/files` stays the only file route.

## Calls made in planning (controller rulings)

1. **Storage:**
   - files go in `clients/<client-slug>/`;
   - the registry is `clients/designs.json`, with the brand fields plus `source_type` (`svg`, `pdf` or `png`), `client`, `uploaded_by` and `uploaded_at`;
   - ids start with `client-`;
   - `design_for` and the logo code read both registries.
2. **Intake safety:**
   - 10 MB maximum per file;
   - the type is sniffed from magic bytes, and the extension must agree;
   - SVG is parsed safely: `<script>`, `<foreignObject>`, `on*` attributes and external or `file:` hrefs are stripped, and a file that is not well-formed is refused;
   - previews are PNG only;
   - client files are reachable only through `servable()`, extended for client previews alone.
3. **PDF** goes through PyMuPDF:
   - page 1 becomes SVG plus a PNG preview;
   - more than one page is a warning;
   - a page 1 that is only an embedded image is raster artwork;
   - the user confirms that the preview matches.
4. **PNG/JPG:**
   - existing transparency is kept;
   - otherwise a uniform background is removed by a flood fill from the corners, when the four corners agree;
   - otherwise the warning "We couldn't remove the background; ask the client for a transparent PNG or a vector file.";
   - a warning below 150 px per inch at the chosen size;
   - it is "raster artwork" and never composited;
   - when it fails after one repair, the shot is flagged and the page asks for a vector file.
5. **Text:**
   - a Gemini vision read proposes the text, with its cost ledgered;
   - the user confirms or corrects it;
   - "This logo has no text" is allowed, and verification then relies on shape, ink and size.
6. **Client name:** typed when uploading; stored as typed and as a slug; empty or overlong names are refused.
7. **Production feasibility:** the fixed sentence above.
8. **New dependencies:** `pymupdf` and `python-multipart`, added to `requirements.txt` and to CLAUDE.md's requirements line.
9. **Tier:** a shot with a client logo is premium. `build_spec` already sets `premium` for every decorated shot (`pipeline/specs.py`); Task 5 pins it with a test.
10. **Guide:** a "Use a client's logo" page with placeholders for its numbers, and a "?" tip on the upload tile.
11. **Live demo** under the owner's standing go-ahead; at most $0.80 expected (Task 8).

## Review Focus

1. **A malicious or tricky SVG** (`<script>`, `<foreignObject>`, `onload`, `<image href="file:///C:/…">`, `http:` hrefs, CSS `url(http…)` and `@import`, a DOCTYPE entity bomb): stored stripped or refused. Nothing outside the file is ever read, and the raw file is never served. Tests:
   - Task 3: `test_svg_is_sanitised`, `test_svg_with_doctype_or_broken_xml_is_refused`;
   - Task 5: `test_only_previews_are_served`.
2. **A PDF that is really a scanned image** (a full-page picture under an invisible OCR text layer): raster artwork, never composited, even though it has text. Tests:
   - Task 3: `test_scanned_pdf_is_raster_artwork`;
   - Task 4: `test_raster_client_logo_never_composited`.
3. **A client name with path characters or a reserved name** (`../../brand`, `a/b\c`, `CON`, `///`, 41 characters): the folder is always one safe slug directly inside `clients/`; an empty or overlong name is refused. Test: Task 4 `test_client_name_slug_and_refusals`.
4. **An upload or text correction while a shot using that logo is mid-chain:** a confirmed logo never changes. A correction is a new upload with a new id, so the running chain verifies against the text and file it was made with. Tests:
   - Task 4: `test_confirmed_design_is_frozen`;
   - Task 5: `test_confirm_rules`.
5. **A transparent PNG with a halo** (a semi-transparent white fringe), or the anti-aliased edge a background fill leaves: ink colours and tone come from solid ink only. The logo is not greyed out for the wrong garments, and it does not fail its ink check on the fringe. Test: Task 3 `test_halo_fringe_ignored_by_colours_and_tone`.

---

## File structure

| File | Responsibility |
|---|---|
| `pipeline/logo.py` | `gate` (the one logo rule), `made_from_composite`, strict `verify`, raster refusal in `composite` |
| `pipeline/finish.py` | CLI approve and export call the gate; export folder per image |
| `pipeline/artwork.py` (new) | Sniff, `clean_svg`, `read_pdf`, `clean_raster`, `rasterize_svg`, `ref_image`, `ink_colours`, `garment_tone`, ppi |
| `pipeline/clients.py` (new) | Registry I/O, `client_slug`, `upload`, `propose_text`, `confirm`, `text_room`, `resolution_note`, CLI |
| `pipeline/designs.py` | Both registries: `design_for`, `all_designs`, `is_client`, `is_raster`, `rgba_png`, `ref_png` |
| `pipeline/compile.py`, `pipeline/qa.py` | Client prompts go to `out/prompts/`; client specs are refused under `specs/`; `placeholder_then_composite` is refused for raster |
| `studio/client_logos.py` (new) | Public views of client logos, the upload tip, `PRODUCTION_NOTE` |
| `studio/app.py` | Upload, list and confirm routes; `servable` for previews; path masking |
| `studio/questions.py`, `studio/questions/images.json` | Client logos as design options, only for client mockups |
| `studio/library.py`, `studio/worker.py` | Logo gate wrapper; client and raster fields; `NEEDS_VECTOR` |
| `studio/static/*` | Upload tile and panel, client badges |
| `studio/guide/use-a-clients-logo.md` (new), `studio/guide.py` | Guide page and its placeholders |

---

### Task 1: One logo rule for the studio and the CLI; an unmeasured check fails

**Files:**
- Modify:
  - `pipeline/logo.py`;
  - `pipeline/finish.py`;
  - `studio/library.py` (`logo_cleared`, `review_item`);
  - `studio/app.py` (`_logo_refused`, `export_image`);
  - `tests/test_review_api.py` (fixture only).
- Create: `tests/test_logo_gate.py`.

**Interfaces:**
- **Produces in `pipeline/logo.py`:**
  - The reason strings:
    - `NOT_LOGGED = "This image is not in out/log.jsonl, so its logo cannot be cleared."`
    - `NOT_CHECKED = "The logo on this image has not been checked."`
    - `NOT_PASSED = "The logo on this image did not pass its check."`
  - `class LogoError(ValueError)`.
  - `made_from_composite(entry: dict) -> bool`: follow `entry` back through `source` links, at most 20 steps.
    - An entry with `op == "composite"` is True.
    - An entry with `phase == "repair"` (an AI redraw), or one with no `source`, is False.
    - It walks through `phase == "finish"` entries only.
    - This replaces the studio's `repairs_made(root)` test. That test wrongly refuses a CLI composite (not `own_root`) whose source render was repaired before compositing; the approved Nov 1 Oakmere composite is one.
  - `gate(image: str | Path, spec: dict) -> str | None`: None when the image's logo may be approved or exported, else the reason. Callers making several lookups wrap it in `ledger.snapshot()`.
    1. No `generate_and_verify` decoration: None.
    2. `ledger.find(image)` is None: `NOT_LOGGED`.
    3. `made_from_composite(entry)`: None.
    4. Find the newest check, among `qa` and `logo_verify` events with the image's file name, in log order:
       - newest is a `logo_verify`: that is the check;
       - newest is a `qa`: the check is the `logo_verify` just before it, with no other `qa` in between;
       - otherwise, or with no events: `NOT_CHECKED`.
    5. The check's `decorations` must number exactly the rendered decorations, each `found` with empty `codes`: None. Otherwise `NOT_PASSED`.
  - `verify(image)` is stricter, for brand and client designs alike.
    - Before any vision call: a rendered decoration whose artwork has no `design_for` record raises `LogoError(f"no design record for {Path(artwork).name}")`. Nothing is spent.
    - Each decoration result gains `"unmeasured": list[str]`:
      - `"size"` when the torso panel width is 0; it adds `logo_size`;
      - `"ink"` when there are no ink pixels or the design has no `colours`; it adds `logo_colour`.
    - A design with confirmed `text == ""` skips the text check, as today.
    - The CLI turns a `LogoError` into `SystemExit(f"error: {e}")`.
- **Produces in `pipeline/finish.py`:** `class LogoNotCleared(SystemExit)`, message `f"error: {image.name}: {reason}"`.
  - `record_verdict(image, "approved", …)` raises it before recording. Rejections are unchanged.
  - `export(image, pdf)` checks the gate first for a logged render, before the approval check and before writing anything. A failed logo is refused with its own reason, approved or not; an unlogged image still gets "no approval record".
- **Produces in `studio/library.py`:** `logo_cleared(spec: dict, latest: str | None) -> bool` = `latest is not None and logo.gate(ROOT / latest, spec) is None`. The `steps` parameter is gone; update its 3 call sites.
- `studio/app.py` `export_image` maps `finish.LogoNotCleared` to 409 `LOGO_NOT_CLEARED`. The studio's words are unchanged.

> Call: the same strict `verify` applies to brand sample designs. All ten have text and colours, so only a failed measurement changes their result.
> Call: an assumed chest width (catalogue `TODO`, reported as `chest_cm_assumed`) still counts as measured. Only a torso panel the vision call did not find is unmeasured.
> Call: the gate follows the studio's "newest check" meaning. A newer check that stopped before the logo (a budget stop) does not clear an older pass.
> Call: `export` runs the gate before the approval check, so the CLI's refusal names the logo even for an image that was approved before this plan.

- [ ] **Step 1: Write the failing tests** in `tests/test_logo_gate.py`. Use an in-memory ledger (monkeypatch `ledger.entries` and `ledger.record`), specs from `build_spec(DECORATED)` with `qa.spec_path` and `finish.spec_path` patched, and small zz-test images under `out/finals`.
  - `test_gate_leaves_undecorated_shots_alone`: `gate(img, plain_spec) is None` with no events.
  - `test_gate_newest_check_decides`, parametrised `(events, expected)`:

    | Events | Expected |
    |---|---|
    | none | `NOT_CHECKED` |
    | `[verify pass]` | `None` |
    | `[verify pass, qa]` | `None` |
    | `[verify fail logo_text]` | `NOT_PASSED` |
    | `[verify pass, qa, qa]` | `NOT_CHECKED` |
    | `[verify fail, verify pass]` | `None` |
    | `[verify pass finding 1 decoration]` on a two-decoration spec | `NOT_PASSED` |

  - `test_gate_follows_composite_lineage`, with these cases:
    - a studio composite (own root) gives None, and so does its `_cc`;
    - a repair whose `source` is the composite gives `NOT_CHECKED`; with its own passing `logo_verify` it gives None;
    - a CLI composite whose source had one logged repair (`repairs_made(root)` non-empty) gives None;
    - an unlogged file gives `NOT_LOGGED`.
  - `test_cli_refuses_an_uncleared_logo`:
    - `record_verdict(img, "approved", "")` raises `LogoNotCleared` matching "did not pass its check", and no `approved` row is written;
    - with an `approved` row recorded directly, `export(img)` raises the same, `out/export/<sid>` does not exist, and no `exported` row is written;
    - `record_verdict(img, "rejected", "logo misspelled")` still works.
  - `test_cli_approves_and_exports_a_cleared_logo`: with a passing verify, approve, then export, writes `out/export/<sid>/…`.
  - `test_verify_counts_unmeasured_as_failed`. Use a fake `GeminiVision` whose `locate_and_read` returns a box and the right text, and patch `logo.placement_geometry`.
    - A zero-width `torso_box` gives `"logo_size" in codes`, `unmeasured == ["size"]` and `result == "fail"`.
    - With `logo.outline_iou` patched to return `(0.9, zeros)`: `"logo_colour" in codes` and `unmeasured == ["ink"]`.
  - `test_verify_needs_a_design_record_and_spends_nothing`: artwork `brand/designs/nope.svg` raises `LogoError`; the fake vision was called 0 times and there are no `vision` rows.
  - In `tests/test_review_api.py`, `env.final` and `env.step` record `{"event": "logo_verify", "file": <the check's input>, "shot_id": sid, **result["logo"]}` when a check result has a `logo`, as `logo.verify` does. Every existing logo-gate test there must still pass unchanged.
- [ ] **Step 2: Run them.** `.venv/Scripts/python -m pytest tests/test_logo_gate.py -v`. Expected: FAIL (`gate` not defined).
- [ ] **Step 3: Implement** the interfaces above.
- [ ] **Step 4: Run the full suite.** `.venv/Scripts/python -m pytest -q`. Expected: all pass, 353 plus the new tests.
- [ ] **Step 5: Commit.** `fix: one logo rule for studio and CLI; an unmeasured logo check fails`.

### Task 2: Export folders per image, every path shape masked, client work kept out of git

**Files:**
- Modify:
  - `pipeline/finish.py` (`export`);
  - `pipeline/designs.py` (`is_client`);
  - `pipeline/compile.py`;
  - `pipeline/qa.py` (`checklist`);
  - `studio/app.py` (`PATH_FOLDERS`, `public_text`);
  - `tests/test_review_api.py` (export paths).
- Create: `tests/test_export.py`, `tests/test_privacy.py`.

**Interfaces:**
- **Export folders.** `finish.export` writes to `out/export/<shot_id>/<image stem>/`. File names inside are unchanged: `<shot_id>-<width>.webp`, `<shot_id>.json`, `<shot_id>-approval.pdf`. The CLI prints the record as today. `library.export_record` already reads the paths from the `exported` event.
  > Call: the file names are kept, so `library._width` and the download names stay as they are.
- **`designs.is_client(artwork: str) -> bool`:** True when the path is under `clients/` or the id starts with `client-`.
- **`compile.py` changes:**
  - `Compiled` gains `client: bool = False`, True when any decoration artwork `is_client`.
  - `write(c)` writes to `ROOT / "out" / "prompts"` when `c.client`, else `prompts/` as today.
  - `SPECS_DIR = ROOT / "specs"`. `compile_file(path)` raises `CompileError("A spec with a client logo belongs in out/specs/ (git-ignored), never specs/.")` for a client spec inside `SPECS_DIR`.
- **`qa.checklist(shot_id)`** reads `prompts/<id>.json`, then `out/prompts/<id>.json`, then compiles.
- **Path masking.** `PATH_FOLDERS` is extended; `public_text` applies it before `file_names_only`, so it masks at least what `public_words` does.
  - A path starts at any of these (folders cut, the file name kept):
    - a drive (`C:\`, `d:/`);
    - a UNC prefix (`\\server\`);
    - `~/`;
    - one or more `./`, `.\`, `../`, `..\`;
    - a root `/x/`;
    - a repo folder;
    - any relative path whose last part is a file name with an extension (`\.[A-Za-z][A-Za-z0-9]{0,4}\b`).
  - Only drive and UNC paths may have spaces inside folder names.
  > Call: `public_text` (errors, reasons) gets the same masking as `public_words`. Today it would leave "John x.png" from a user folder with a space.
  - Ordinary slashes without a file extension stay.

> Call: client prompts move to `out/prompts/`, and client specs are refused under `specs/`, because `prompts/` and `specs/` are tracked. Today `python -m pipeline.compile` and `pipeline.generate` would write a client's logo text into `prompts/`.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_export.py`:
    - `test_two_approved_images_of_one_shot_export_apart`: two 820 px renders of one shot, both approved, both exported. Both `out/export/<sid>/<stem>/<sid>-800.webp` files exist, the first's bytes are unchanged by the second export, and each `exported` row lists only files in its own folder.
  - `tests/test_review_api.py`: the bases become `f"out/export/{j.sid}/{Path(j.file).stem}/{j.sid}"`.
  - `tests/test_privacy.py`:
    - `test_public_words_masks_every_path_shape`, parametrised; `public_text` gives the same for the first five rows:

      | Input | Output |
      |---|---|
      | `\\server\share\x.png` | `x.png` |
      | `.\out\finals\x.jpg` | `x.jpg` |
      | `C:\Users\John Smith\AppData\x.png` | `x.png` |
      | `../secret/x.png` | `x.png` |
      | `docs/x.md` | `x.md` |
      | `see docs/x.md for cuffs/hem` | `see x.md for cuffs/hem` |
      | `cuffs/hem`, `A 1/4 zip`, `80/20`, `and/or` | unchanged |

      The existing `test_rule_words_keep_slashes_but_not_paths` rows still hold.
    - `test_client_work_lands_only_in_ignored_places`: `git check-ignore -q` (skip if `git` is not on PATH) succeeds for each of these:
      - `clients/zz/x.svg`, `clients/designs.json`;
      - `out/prompts/x.json`, `out/specs/x.json`;
      - `out/log.jsonl`, `out/studio.db`;
      - `out/export/s/i/x.webp`, `out/finals/x.jpg`, `out/reject/x.jpg`;
      - `brand/prompt_rules.json`.

      It also asserts that `worker.SPEC_DIR`, `ledger.LOG` and `db.DB_PATH` point at those places.
    - `test_client_shot_prompt_written_under_out`: a spec whose artwork is `clients/zz-test-x/client-zz-test-x-0000.svg`. `write(compile_spec(spec))` returns a path under `out/prompts/`, and `prompts/<sid>.json` does not exist. Clean up afterwards.
    - `test_client_spec_refused_in_tracked_specs`: with `compiler.SPECS_DIR` monkeypatched to `tmp_path/"specs"`, `compile_file` raises the exact message; the same spec elsewhere compiles.
    - `test_checklist_reads_out_prompts`.
- [ ] **Step 2: Run them.** `.venv/Scripts/python -m pytest tests/test_export.py tests/test_privacy.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit.** `fix: one export folder per image; every path shape masked; client prompts never in tracked folders`.

### Task 3: Artwork intake: SVG, PDF and PNG into clean, measurable artwork

**Files:**
- Create: `pipeline/artwork.py`, `tests/test_artwork.py`.
- Modify:
  - `pipeline/logo.py` (`rasterize` uses `artwork.ref_image` and `artwork.RASTER_WIDTH`);
  - `requirements.txt` (`pymupdf==2.1`);
  - `CLAUDE.md` (add `pymupdf` to the requirements line).

**Interfaces** (all in `pipeline/artwork.py`; no registry, no studio):
- **Constants:**
  - `MAX_UPLOAD_BYTES = 10 * 1024 * 1024`;
  - `MAX_PIXELS = 40_000_000` (Call: refused before decoding, against decompression bombs);
  - `MIN_PPI = 150`;
  - `RASTER_WIDTH = 1200`;
  - `CORNER_TOLERANCE = 12` (per channel, 0–255);
  - `SOLID_ALPHA = 250`;
  - `MIN_SHARE = 0.05`;
  - `MAX_COLOURS = 4`.
- **Errors and warnings.** `class ArtworkError(ValueError)`: its message is plain words for the page.
  - Errors:
    - `TOO_BIG = "This file is over 10 MB. Ask the client for a smaller file or a vector file."` (10 from the constant);
    - `EMPTY = "This file is empty."`;
    - `WRONG_TYPE = "Upload an SVG, PDF, PNG or JPG file."`;
    - `MISMATCH = "This file's contents don't match its name. Ask the client to send it again."`;
    - `BAD_SVG = "This SVG file is damaged or uses features we can't accept. Ask the client for a plain SVG, a PDF or a PNG."`;
    - `PDF_LOCKED = "This PDF is password-protected. Ask the client for an unlocked file."`;
    - `BAD_PDF = "This PDF can't be read. Ask the client to send it again."`;
    - `TOO_MANY_PIXELS = "This image is too large to use. Ask the client for a smaller file or a vector file."`;
    - `NO_ART = "We couldn't find any artwork in this file."`.
  - Warnings:
    - `BG_KEPT = "We couldn't remove the background; ask the client for a transparent PNG or a vector file."`;
    - `BG_REMOVED = "We removed a solid background from this file; check the preview."`;
    - `LIVE_TEXT = "This SVG has live text, drawn with a font on this PC; it may not match the client's font. Ask for a file with outlined text."`;
    - `PDF_PAGES = "This PDF has {n} pages; only page 1 is used."`.
- **`sniff(data: bytes, filename: str) -> str`** returns `"svg" | "pdf" | "png" | "jpeg"`.
  - Size checks come first: empty raises `EMPTY`; over `MAX_UPLOAD_BYTES` raises `TOO_BIG`.
  - Magic bytes:
    - `%PDF-` is a PDF;
    - `\x89PNG\r\n\x1a\n` is a PNG;
    - `\xFF\xD8\xFF` is a JPEG;
    - UTF-8 text (BOM allowed) whose first element after the prolog and comments is `svg` is an SVG.
  - The extension is taken from the last part of the name after `/` or `\`, and must be one of `{svg: .svg, pdf: .pdf, png: .png, jpeg: .jpg/.jpeg}`. A mismatch raises `MISMATCH`; any other type raises `WRONG_TYPE`.
- **`clean_svg(data: bytes) -> tuple[bytes, list[str]]`.**
  - Refused with `BAD_SVG` when the file:
    - has a `<!DOCTYPE` or `<!ENTITY`;
    - is not well-formed (`xml.etree.ElementTree`);
    - has a root that is not `svg`.
  - Removed:
    - `script` and `foreignObject` elements;
    - every attribute whose local name starts with `on`;
    - every `href`/`xlink:href` except `#…` and `data:image/png;base64,…`/`data:image/jpeg;base64,…`;
    - in `style` attributes and `<style>` text, every `@import` and every `url(…)` except `url(#…)`.
  - A `<text>` element adds `LIVE_TEXT`.
  > Call: a DOCTYPE is refused outright instead of adding `defusedxml`.
- **`rasterize_svg(svg_path: Path) -> tuple[Image.Image, list[str]]`:** resvg at `RASTER_WIDTH`, RGBA, cropped to the alpha bbox.
  - When all four corners are opaque and agree, `remove_background` clears them and adds `BG_REMOVED`.
  - Nothing visible raises `NO_ART`.
- **`read_pdf(data: bytes) -> PdfArt`**, a dataclass:

  | Field | Meaning |
  |---|---|
  | `pages: int` | page count |
  | `vector: bool` | page 1 is vector artwork |
  | `svg: bytes \| None` | sanitised SVG of page 1 (vector only) |
  | `raster: bytes \| None` | PNG bytes (raster only) |
  | `page_png: bytes` | the comparison preview |
  | `warnings: list[str]` | warnings so far |

  - Errors: `doc.needs_pass` raises `PDF_LOCKED`; an open error or 0 pages raises `BAD_PDF`; more than one page adds `PDF_PAGES`.
  - The content area is the union of `get_drawings()` rects, text block rects and `get_image_rects()`, padded 2%.
  - **Raster** when an embedded image covers at least 50% of the content area, or there are neither drawings nor text. The largest image on page 1 becomes `pymupdf.Pixmap(doc, xref)` PNG bytes, at its own resolution.
  - **Vector** otherwise: the cropbox is set to the content area, `get_svg_image(text_as_path=True)` runs, and the result goes through `clean_svg`.
  - `page_png` is the cropped page at longest side 1200 px.
  > Call: invisible OCR text cannot make a scan count as vector, because coverage by an image decides first.
- **`clean_raster(data: bytes) -> tuple[Image.Image, list[str]]`:**
  - `Image.open` reads the header only. Width × height over `MAX_PIXELS` raises `TOO_MANY_PIXELS` before decoding.
  - Converted to RGBA. Any alpha below 255 means the transparency is kept.
  - Otherwise `remove_background`; when it returns None, the image stays opaque and `BG_KEPT` is added.
  - Cropped to the bbox of alpha above 0. Empty raises `NO_ART`.
- **`remove_background(rgba: Image.Image) -> Image.Image | None`:**
  - The corners agree when the 5×5 median colours of the four corners are within `CORNER_TOLERANCE` of each other on every channel; otherwise it returns None.
  - Then `cv2.floodFill` runs from each corner (fixed range, lo/up diff `CORNER_TOLERANCE`, 8-connected, mask only), and the filled pixels get alpha 0.
  - The 1-px ring touching the filled area gets alpha `clip(colour distance to the background / (3 × CORNER_TOLERANCE)) × 255`, so no ring of background colour is left.
- **`ref_image(rgba: Image.Image) -> Image.Image`:** the flattening `logo.rasterize` does today (contrasting grey, padded 15%), moved here unchanged.
- **`ink_colours(rgba) -> list[str]`:** pixels with alpha at or above `SOLID_ALPHA`, in Lab.
  - `cv2.kmeans` with k = min(`MAX_COLOURS`, the number of distinct colours).
  - Clusters within ΔE2000 8 of each other are merged; clusters under `MIN_SHARE` are dropped.
  - The result is the hex of each cluster's median, by share, largest first.
- **`garment_tone(rgba) -> "dark" | "light"`:** the garment tone the ink suits. A share-weighted mean L* of solid ink at or above 50 gives `"dark"`.
- **`ppi_at(width_px: int, size_cm: float) -> float`** = `width_px / (size_cm / 2.54)`.
- **`sharp_up_to_cm(width_px: int) -> float`** = `width_px / MIN_PPI * 2.54`.

- [ ] **Step 1: Install and probe.** `.venv/Scripts/python -m pip install pymupdf==2.1`, then check that `Page.get_svg_image`, `get_drawings`, `get_image_rects`, `set_cropbox` and `get_pixmap` exist. If any is missing in 2.1, pin `1.28.2` instead and say so in the commit message.
- [ ] **Step 2: Write the failing tests** in `tests/test_artwork.py`. All inputs are built in the test (PIL, SVG strings, PyMuPDF documents).
  - `test_sniff_types_and_extension_must_agree`:
    - PNG bytes named `x.png` give `"png"`;
    - `C:\fakepath\x.PNG` gives `"png"`;
    - PNG bytes named `x.svg` raise `MISMATCH`;
    - `<html>` named `x.svg` raises `MISMATCH`;
    - GIF bytes raise `WRONG_TYPE`;
    - `b""` raises `EMPTY`;
    - `MAX_UPLOAD_BYTES + 1` bytes raise `TOO_BIG`;
    - `x.jpeg` and `x.jpg` both give `"jpeg"`.
  - `test_svg_is_sanitised` (Review Focus 1). The input holds every item in Review Focus 1, plus `<rect fill="#123456"/>` and `<use href="#a"/>`. The output has:
    - no `script` or `foreignObject`;
    - no attribute starting `on`;
    - no `href` other than `#a`;
    - no `@import`, and no `url(` except `url(#`;
    - the rect kept.
  - `test_svg_with_doctype_or_broken_xml_is_refused`: a billion-laughs DOCTYPE, `<svg><g></svg>` and an `<html>` root each raise `BAD_SVG`.
  - `test_svg_live_text_warns`: `LIVE_TEXT` in the warnings.
  - `test_vector_svg_background_removed`: a full white rect behind a black circle gives corner alpha 0, centre alpha 255, and `BG_REMOVED`.
  - `test_vector_pdf_converts_to_svg`: `draw_rect` filled plus `insert_text` give `vector is True`, `svg` that passes `clean_svg`, `raster is None`, a decodable `page_png`, and `warnings == []`.
  - `test_scanned_pdf_is_raster_artwork` (Review Focus 2): `insert_image` over the page plus `insert_text(render_mode=3)` give `vector is False`, `svg is None`, and `raster` decoding to the inserted image's size.
  - `test_pdf_extra_pages_warn_and_locked_refused`: 2 pages give `"This PDF has 2 pages; only page 1 is used."`; an encrypted PDF raises `PDF_LOCKED`.
  - `test_raster_keeps_transparency`: a transparent-background PNG keeps its alpha and has no warnings.
  - `test_raster_uniform_background_removed`: a white background with a navy anti-aliased disc gives corner alpha 0, centre alpha 255, and at least one edge pixel with 0 < alpha < 255.
  - `test_raster_background_kept_when_corners_disagree`: `warnings == [BG_KEPT]`.
  - `test_halo_fringe_ignored_by_colours_and_tone` (Review Focus 5): a solid `#1F2A44` disc with a 3-px `#FFFFFF` ring at alpha 120 gives `ink_colours == ["#1F2A44"]` and `garment_tone == "light"`.
  - `test_ink_colours_and_tone`: a 70/30 cream `#EDE6D6`/burgundy `#5A1F2B` logo gives `["#EDE6D6", "#5A1F2B"]` and `"dark"`.
  - `test_raster_too_large_refused`: a 10000×5000 mode-1 PNG raises `TOO_MANY_PIXELS`.
  - `test_resolution`: `ppi_at(600, 10.16) == 150.0` and `sharp_up_to_cm(300) == pytest.approx(5.08)`.
  - `test_brand_ref_png_unchanged`: `ref_image(open("brand/designs/png/kilnworks-kw.png"))` equals `kilnworks-kw_ref.png` pixel for pixel.
- [ ] **Step 3: Run them.** `.venv/Scripts/python -m pytest tests/test_artwork.py -v`. Expected: FAIL.
- [ ] **Step 4: Implement.**
- [ ] **Step 5: Run the full suite.** Expected: all pass.
- [ ] **Step 6: Commit.** `feat: artwork intake for SVG, PDF and PNG (sanitise, convert, clean, colours, tone)`.

### Task 4: Client registry, text confirmation and the raster rule

**Files:**
- Create: `pipeline/clients.py`, `tests/test_clients.py`.
- Modify:
  - `pipeline/designs.py`;
  - `pipeline/logo.py` (`composite`, `gate`, `normalise_text`);
  - `pipeline/compile.py`;
  - `pipeline/specs.py` (`longest_answers`);
  - `studio/worker.py` (`_decide`);
  - `tests/conftest.py`.

**Interfaces:**
- **Consumes:** Task 3's `pipeline.artwork`; Task 1's `logo.gate` and `LogoError`; Task 2's `designs.is_client`.
- **`pipeline/designs.py`:**
  - `CLIENTS_DIR = ROOT / "clients"`, `CLIENT_REGISTRY = CLIENTS_DIR / "designs.json"` (`{"designs": [...]}`; no file means none).
  - `brand_designs() -> list[dict]`, `client_designs(confirmed_only: bool = True) -> list[dict]`, `all_designs() -> list[dict]` (brand plus confirmed client).
  - `design_for(artwork)` looks in both registries. A client design is returned only when `status == "confirmed"`.
  - `is_raster(artwork) -> bool` reads the client entry's `raster`, whatever its status.
  - `rgba_png` and `ref_png` return a client entry's `png` / `ref_png`; brand behaviour is unchanged.
- **Client entry** (`clients/designs.json`):

  | Field | Value |
  |---|---|
  | `id` | `client-<slug cut to 20>-<4 hex>`, unique |
  | `client` | the name as typed |
  | `client_slug` | its slug |
  | `brand_name` | same as `client` |
  | `file` | `clients/<slug>/<id>.svg` (vector) or `<id>.png` (raster) |
  | `png`, `ref_png` | `clients/<slug>/<id>.png`, `<id>_ref.png` |
  | `pdf_page` | `<id>_pdfpage.png`, or null |
  | `original` | `<id>-original.<svg\|pdf\|png\|jpg>` |
  | `source_type` | `"svg"`, `"pdf"` or `"png"`; a JPG is `"png"` |
  | `raster` | bool |
  | `width_px`, `height_px` | int |
  | `colours`, `for_garments` | from the pixels |
  | `suggested` | `{}` |
  | `warnings` | list of sentences |
  | `proposed_text` | string or null |
  | `text`, `has_text` | set on confirmation |
  | `status` | `"pending"` or `"confirmed"` |
  | `uploaded_by`, `uploaded_at` | who and when |
  | `confirmed_by`, `confirmed_at` | who and when |

  > Call: `suggested` stays `{}`, because a client logo's placement, technique and size come from the builder's own sections and nothing is guessed.
  > Call: the original bytes are kept as `<id>-original.*` for the later artwork pack. They are never served or rendered.
- **`pipeline/clients.py` limits and errors:**
  - `NAME_MAX = 40`, `SLUG_MAX = 20`, `TEXT_CHARS_MAX = 60`, `TEXT_WORDS_MAX = 8`.
  > Call: the slug is cut to 20 characters and the id carries 4 hex, so a client shot's file names stay well under Windows' 260-character path limit (the shot id contains the design id).
  > Call: the text may have at most `min(8, text_room())` words. Every prompt then stays within 220 words with the active rules, and the rules' room is counted with client text.
  - `RASTER_WARNING = "Raster artwork: if the image model gets it wrong, it can't be placed from the file. A vector file (SVG or PDF) is better."`
  - `NAME_EMPTY = "Type the client's name, using letters or numbers."`
  - `NAME_LONG = "Keep the client name to 40 characters."`
  - `TEXT_EMPTY = "Type what the logo says, or tick “This logo has no text”."`
  - `TEXT_LONG = "Keep the logo text to 60 characters."`
  - `TEXT_WORDS = "This text would make some prompts too long; keep it to {n} words or fewer."`
  - `CONFIRMED = "This logo is already confirmed. Upload the file again to change it."`
  - `PREVIEW_FIRST = "Check that the preview matches the PDF first."`
  - `class AlreadyConfirmed(ArtworkError)`.
- **`pipeline/clients.py` functions:**
  - `client_slug(name: str) -> str`:
    - refuses control characters and empty names (`NAME_EMPTY`), and names over 40 characters (`NAME_LONG`);
    - folds to ASCII with NFKD, lower-cases, joins `[a-z0-9]+` runs with `-`, and cuts to 20;
    - an empty result is `NAME_EMPTY`;
    - a Windows device name (`con`, `prn`, `aux`, `nul`, `com1`–`com9`, `lpt1`–`lpt9`) gets `-client`.
  - `upload(data: bytes, filename: str, client: str, by: str) -> dict`:
    1. sniff the file;
    2. write the original;
    3. handle it by type: SVG goes through `clean_svg` and `rasterize_svg`; PDF through `read_pdf`, then its SVG or raster path, writing `_pdfpage.png`; PNG/JPG through `clean_raster`;
    4. write `<id>.png` and `<id>_ref.png`;
    5. fill colours, tone, size and warnings (plus `RASTER_WARNING` when raster);
    6. append the pending entry last.

    On any error, the id's files are removed and the error is raised again.
    > Call: the registry is written under a `threading.Lock`, with a temp file and `os.replace`. Same-process only; the studio is the one writer in practice.
  - `propose_text(design_id: str) -> str`:
    - runs `GeminiVision.read_all_text` on the `ref_png` through `ledger.logged_call({"event": "vision", "purpose": "client_logo_text", "provider", "model", "tier": "qa", "image": <ref_png>}, …)`;
    - joins the pieces in reading order (box top, then left) with spaces;
    - stores `proposed_text`;
    - lets `ProviderError` and `BudgetError` through, with no retry.
  - `text_room() -> int` = `WORD_RANGE[1] - longest_prompt_words("all") + <most words in any all_designs() text>`.
  - `confirm(design_id: str, text: str | None, by: str, preview_matches: bool = False) -> dict`. `text=None` means no text.
    - An already confirmed design raises `AlreadyConfirmed(CONFIRMED)`.
    - A PDF needs `preview_matches`, else `PREVIEW_FIRST`.
    - The text is stripped: empty gives `TEXT_EMPTY`; over 60 characters gives `TEXT_LONG`; over `min(TEXT_WORDS_MAX, text_room())` words gives `TEXT_WORDS`.
    - It then sets `status`, `text`, `has_text`, `confirmed_by` and `confirmed_at`.
  - `resolution_note(design: dict, size_cm: float) -> str | None`, for raster only, below `MIN_PPI`: `"At {size:g} cm this logo is about {ppi:.0f} pixels per inch; below 150 it may look soft. Ask the client for a bigger file or a vector file."`
  - **CLI** (keeps the plugin working):
    - `python -m pipeline.clients upload <file> --client "<name>"` prints the id, type, warnings and proposed text;
    - `confirm <id> (--text "<text>" | --no-text) [--preview-matches]`;
    - `list`.
- **Other pipeline changes:**
  - `logo.composite` raises `LogoError("This logo is raster artwork; it is never placed from the file. Ask the client for a vector file (SVG or PDF).")` for raster artwork, before any vision call.
  - `logo.gate`: a composite whose `composite.artwork` is raster never clears.
  - `logo.normalise_text` folds accents first (NFKD, combining marks dropped). Brand texts are ASCII, so they are unchanged.
  - `compile_spec` raises `CompileError("A raster client logo can't be placed later; it must be rendered and verified (generate_and_verify).")` for raster artwork with `placeholder_then_composite`.
  - `specs.longest_answers` takes the design with the most text words from `all_designs()`. Rule activation then counts client text too.
- **`studio/worker.py`:**
  - `NEEDS_VECTOR = "This client logo is raster artwork (a PNG or JPG), so it cannot be placed from the file. Ask the client for a vector file (SVG or PDF)."`
  - `_decide` on `composite`, when any rendered design `is_raster`, returns `("needs_person", NEEDS_VECTOR, None)` before the anchor lookup.
- **`tests/conftest.py`:**
  - an autouse `isolated_client_registry` points `designs.CLIENT_REGISTRY` at an empty temp file, so the owner's real uploads never change the suite;
  - a `client_folders` fixture removes `clients/zz-test-*` folders afterwards.

> Call: no delete or replace in this plan. A wrong upload simply stays pending, never offered; the same file uploaded twice is two entries.

- [ ] **Step 1: Write the failing tests** in `tests/test_clients.py`. Use a fake `GeminiVision`, an in-memory ledger, client names `"ZZ Test <hex>"`, and the `client_folders` fixture.
  - `test_client_name_slug_and_refusals` (Review Focus 3):

    | Name | Result |
    |---|---|
    | `"Northbank Coffee Co."` | `"northbank-coffee-co"` |
    | `"../../brand"` | `"brand"` |
    | `"a/b\\c"` | `"a-b-c"` |
    | `"CON"` | `"con-client"` |
    | `"Café Nord"` | `"cafe-nord"` |
    | `""`, `"   "`, `"///"`, `"a\nb"` | `NAME_EMPTY` |
    | `"x" * 41` | `NAME_LONG` |

    Every resulting folder `(CLIENTS_DIR / slug).resolve().parent == CLIENTS_DIR.resolve()`.
  - `test_upload_svg_writes_files_and_pending_entry`:
    - the files `-original.svg`, `.svg`, `.png` and `_ref.png` exist;
    - the entry has `source_type "svg"`, `raster False`, `status "pending"`, `uploaded_by "owner"`;
    - `design_for(id) is None` while pending.
  - `test_upload_png_is_raster_with_ppi`: a 300 px wide logo gives `raster True` and `RASTER_WARNING` in the warnings. `resolution_note(entry, 9)` contains "about 85 pixels per inch"; at 5 cm it is None.
  - `test_upload_pdf_vector_and_scanned`: a vector PDF gives `source_type "pdf"`, `raster False` and an existing `pdf_page`. A scanned PDF gives `raster True` and `file` ending `.png`.
  - `test_failed_upload_leaves_no_files`: `clean_raster` patched to raise leaves no `<id>*` files and no entry.
  - `test_propose_text_logs_vision_cost`: fake pieces `[{"text": "COFFEE CO.", "box": [10, 60, 90, 80]}, {"text": "NORTHBANK", "box": [10, 10, 90, 40]}]` give `"NORTHBANK COFFEE CO."`. The ledger has a `vision` row with purpose `client_logo_text` and `cost_usd`.
  - `test_confirm_text_no_text_and_limits`:
    - confirm with the text gives `has_text True`;
    - `None` gives `text ""` and `has_text False`;
    - 61 characters give `TEXT_LONG`;
    - 9 words give `TEXT_WORDS` with n=8;
    - a PDF without `preview_matches` gives `PREVIEW_FIRST`.
  - `test_confirmed_design_is_frozen` (Review Focus 4):
    - a second confirm raises `AlreadyConfirmed`;
    - re-uploading the same file gives a new id;
    - the first entry's text and its `file` bytes are unchanged;
    - `design_for(first_id)["text"]` is still the first text.
  - `test_design_for_reads_both_registries`: a brand id gives the brand entry; a confirmed client id gives the client entry; `rgba_png` and `ref_png` give its own folder; brand paths are unchanged.
  - `test_raster_client_logo_never_composited` (Review Focus 2):
    - `logo.composite` raises `LogoError` with the fake vision called 0 times;
    - `compile_spec` with `placeholder_then_composite` raises the exact `CompileError`;
    - `Worker._decide` on a raster shot's `composite` gives `("needs_person", NEEDS_VECTOR, None)` with no step queued;
    - a ledgered composite entry of raster artwork does not pass `logo.gate`.
  - `test_text_check_folds_accents`: `normalise_text("Café") == normalise_text("CAFE")`.
  - `test_client_text_counts_in_the_longest_prompt`: a confirmed 5-word client text raises `longest_prompt_words("all")` by exactly 2 over the brand's 3-word maximum.
  - `test_clients_cli_upload_and_confirm`: `main(["upload", …])` then `main(["confirm", id, "--no-text"])` gives `status "confirmed"`.
- [ ] **Step 2: Run them.** `.venv/Scripts/python -m pytest tests/test_clients.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit.** `feat: client logo registry, text confirmation, and raster artwork never composited`.

### Task 5: Studio upload, confirm and list API

**Files:**
- Create: `studio/client_logos.py`, `tests/test_client_api.py`.
- Modify:
  - `studio/app.py`;
  - `studio/questions.py`;
  - `studio/questions/images.json` (design section);
  - `studio/tasks.py` (`read_brief`);
  - `requirements.txt` (`python-multipart==0.0.33`);
  - `CLAUDE.md` (requirements line).

**Interfaces:**
- **Consumes:**
  - Task 4's `clients.upload`, `propose_text`, `confirm`, `resolution_note`, `AlreadyConfirmed`;
  - Task 4's `designs.client_designs` and `designs.is_client`;
  - Task 3's `ArtworkError`, `MAX_UPLOAD_BYTES` and `MIN_PPI`.
- **`studio/client_logos.py`:**
  - `PRODUCTION_NOTE = "Production check not set up yet: the factory's limits aren't recorded."`
  - `TEXT_NOTE = "We couldn't read the text; type what the logo says, or tick “This logo has no text”."`
  - `upload_tip() -> str` gives `"Upload the client's logo as SVG, PDF or PNG, up to {max_mb} MB. We read its text for you to check. A vector file (SVG or PDF) is best: a PNG can't be placed from the file if the image model gets it wrong."`, with `max_mb` from `MAX_UPLOAD_BYTES`.
  - `public_logo(entry: dict) -> dict` returns:
    - `id`, `client`, `source_type`, `raster`, `status`, `text`, `has_text`, `proposed_text`;
    - `colours`, `for_garments`;
    - `warnings` (through `public_words`);
    - `preview` (served `ref_png`) and `pdf_page` (served or None);
    - `needs_preview_check` (PDF), `sharp_up_to_cm` (raster, 1 decimal);
    - `production`, `uploaded_by`, `uploaded_at`.

    It never returns `file`, `png`, `original` or the registry path.
- **Routes** in `studio/app.py`:
  - `POST /api/clients/logos` (`async def`; multipart `file` and `client`), returning 201 `{"logo": public_logo, "text_note": str | None}`.
    - It answers 411 when `Content-Length` is missing, and 413 `{"error": TOO_BIG}` when it is over `MAX_UPLOAD_BYTES + 65536`, both before parsing.
    - It parses with `await request.form(max_files=1, max_fields=1)`, reads at most `MAX_UPLOAD_BYTES + 1` bytes, and answers 413 past the limit.
    - It runs `clients.upload`, then `propose_text`, in `run_in_threadpool`. A `ProviderError` or `BudgetError` from the read gives `text_note = TEXT_NOTE` and `proposed_text ""`, with no retry.
    - `ArtworkError` gives 422 `{"error": message}`.
  - `GET /api/clients/logos` returns `{"logos": [newest first], "limits": {"max_mb": 10, "min_ppi": 150}, "tip": upload_tip(), "production": PRODUCTION_NOTE}`.
  - `POST /api/clients/logos/{id}/confirm` with `{text: str (max 200), no_text: StrictBool, preview_matches: StrictBool}` returns 200 `{"logo": …}`. `AlreadyConfirmed` gives 409; any other `ArtworkError` gives 422; an unknown id gives 404.
  - `POST /api/preview` adds `production_note` (`PRODUCTION_NOTE` for a client design, else None) and, for raster, `clients.resolution_note` in `warnings`.
- **`servable(path)`** also allows exactly `clients/<slug>/<name>`, where `name` fully matches `client-[a-z0-9-]+_(ref|pdfpage)\.png` and the file exists. It never allows any other client file.
- **Questions.** The `designs` source lists confirmed client designs first:
  - each is `Option(id, client, "client logo" or "client logo, raster artwork", disabled, reason)`;
  - the reason is `"client logos are for client mockups only"` when `purpose != "client"`, else the existing tone reason.
  - In `images.json`, the design section's title becomes "Design", and its hint becomes "Sample designs use invented brands; a client mockup can use the client's own logo". The tip says the same, with the tone sentence kept. The decoration option `design` is labelled "Design".
- **`read_brief`** leaves client logo ids out of the field lists, so no client identifier goes to the brain. The person clicks the client logo.
  > Call: the brief never picks a client logo, because the ids contain the client's slug.
  > Call: the text is read inside the upload request (about 5 s, about $0.005), so the person sees it straight away; a failed read does not fail the upload.
  > Call: client logos are offered only for client mockups. A website sample keeps invented brands only (CLAUDE.md).

- [ ] **Step 1: Write the failing tests** in `tests/test_client_api.py`. Use the fake vision, an in-memory ledger, a temp DB, and the `client_folders` fixture.
  - `test_upload_confirm_and_list`:
    - POST an SVG: 201, `status "pending"`, the proposed text;
    - GET lists it;
    - confirm: `status "confirmed"`;
    - `/api/questions` with `purpose: "client"` has the option enabled with sub "client logo";
    - with `purpose: "website"` it is disabled with reason "client logos are for client mockups only".
  - `test_upload_limits`:
    - over the size limit gives 413 and `{"error": TOO_BIG}`, with nothing written under `clients/`;
    - PNG bytes named `.svg` give 422 `MISMATCH`;
    - an empty client gives 422 `NAME_EMPTY`;
    - an `Origin: http://evil.example` header gives 403;
    - a remote client gives 403.
  - `test_only_previews_are_served` (Review Focus 1):
    - `/api/files/clients/<slug>/<id>_ref.png` gives 200 `image/png`;
    - each of these gives 404 `{"error": "image not found"}`:
      - `<id>.svg`, `<id>-original.svg`, `<id>.png`;
      - `clients/designs.json`;
      - `clients/<slug>/%2E%2E/designs.json`;
      - `clients/<slug>/sub/<id>_ref.png`.
  - `test_confirm_rules`: a second confirm gives 409 `CONFIRMED`; a PDF without `preview_matches` gives 422 `PREVIEW_FIRST`; 61 characters give 422; an unknown id gives 404.
  - `test_vision_failure_still_uploads`: a `ProviderError` from the read gives 201, `text_note == TEXT_NOTE` and `proposed_text == ""`. The fake was called once.
  - `test_raster_preview_warns_resolution_and_production`: a confirmed 300 px PNG used at 9 cm left chest gives `warnings` containing "about 85 pixels per inch" and `production_note == PRODUCTION_NOTE`. A sample design gives `production_note is None`.
  - `test_client_logo_shot_is_premium`: `build_spec` with the client design gives tier `premium`; the preview `tier == "premium"`.
  - `test_brief_never_sends_client_logo_ids`: the fake brain's prompt contains no `client-` id.
  - `test_list_never_names_client_files`: the GET body has no `-original`, `.svg`, `designs.json` or `"file"`.
  - `test_client_flow_leaves_git_status_unchanged`: `git status --porcelain --untracked-files=all` is identical before and after these steps (skip without git):
    - upload, confirm and preview;
    - create a final job (fake runner);
    - reject it with a note naming the client.
- [ ] **Step 2: Run them.** `.venv/Scripts/python -m pytest tests/test_client_api.py -v`. Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit.** `feat: client logo upload, confirm and list API; previews only`.

### Task 6: Builder: upload tile, preview and text confirmation

**Files:**
- Modify: `studio/static/index.html`, `studio/static/app.js`, `studio/static/styles.css`.
- Create: `tests/test_upload_page.py`.

**Behaviour** (mockup screen 1, design section tile "⬆ Upload a logo · SVG, PDF or PNG"):
- **Tiles.** In the design view, when `answers.purpose === 'client'`, an "Upload a logo" tile (`id="upload-logo"`) follows the option tiles. Its "?" tip shows `tip` from `GET /api/clients/logos`. Client tiles show their sub line ("client logo", or "client logo, raster artwork").
- **The upload panel** (`id="upload-panel"`, in-page) has:
  - a "Client name" input with `maxlength="40"`;
  - a file input with `accept=".svg,.pdf,.png,.jpg,.jpeg"`;
  - "Upload", sent as `fetch('/api/clients/logos', {method: 'POST', body: formData})` with no Content-Type header set;
  - "Reading the logo…" while it waits;
  - the server's `error`, shown as is.
- **The logo card**, once uploaded:
  - the preview image;
  - for a PDF, the page image beside it, with a required checkbox "The preview matches the PDF";
  - "What the logo says": a text input pre-filled with `proposed_text`, plus a checkbox "This logo has no text";
  - the `text_note`;
  - the warnings list;
  - for raster, a badge "Raster artwork" and "Sharp up to about N cm wide";
  - the production note;
  - "Confirm logo": POST confirm, then `loadQuestions()`, then pick the new option in the design section.
- **Pending uploads** from the list are shown in the panel, to finish confirming them.
- **The summary panel** shows `preview.production_note` when present.
- The page sends no client name or text anywhere but these two routes.

- [ ] **Step 1: Write the failing static tests** in `tests/test_upload_page.py`.
  - `test_upload_tile_markup`: `id="upload-logo"`, `id="upload-panel"`, `accept=".svg,.pdf,.png,.jpg,.jpeg"`, `maxlength="40"`, "This logo has no text", "The preview matches the PDF".
  - `test_upload_uses_form_data_and_no_html_sinks`: app.js has `new FormData`, `'/api/clients/logos'`, `/confirm`. Neither file has `x-html`, `innerHTML`, `alert(`, `confirm(` or `prompt(`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Browser walkthrough** (Playwright, stubbed routes, no paid calls):
  - website vs client purpose;
  - SVG, PDF (with the tick) and PNG (with the raster badge);
  - a refused file type;
  - a failed text read;
  - confirm, then the tile is picked;
  - the summary production note.

  Screenshot each.
- [ ] **Step 5: Run the full suite.** Expected: all pass.
- [ ] **Step 6: Commit.** `feat: builder upload tile, preview and logo text confirmation`.

### Task 7: Review and Library show client artwork

**Files:**
- Modify: `studio/library.py`, `studio/static/index.html`, `app.js`, `styles.css`.
- Create: `tests/test_client_review.py`.

**Interfaces:**
- `library.client_logo(spec: dict) -> dict | None` gives `{"client": str, "raster": bool, "has_text": bool}` for the shot's first rendered client design.
  - `review_item` and `library_item` add it as `client_logo`.
- `_logo_words` adds the unmeasured part when a decoration has it: `"The logo needs a look: the logo size; its size could not be measured"`. The unmeasured words are `{"size": "size", "ink": "colours"}`, joined with "and".
- **Page:**
  - Review and Library show a "Client logo · <client>" badge, plus " · raster artwork" when raster.
  - A needs-a-person item whose reason is `NEEDS_VECTOR` shows that reason. Approve stays hidden, because the logo is not cleared.
  - Captions show as today.

- [ ] **Step 1: Write the failing tests** in `tests/test_client_review.py`. Reuse the `test_review_api` env pattern, with a confirmed client design in the isolated registry.
  - `test_review_item_names_the_client_logo`: `client_logo == {"client": "ZZ Test …", "raster": False, "has_text": True}`; a sample-design item gives None.
  - `test_raster_logo_flag_asks_for_a_vector_file`: check results run logo fail, repair, logo fail again. The item gives `review == "needs_person"`, `reason == NEEDS_VECTOR`, `actions.approve is False`, and `logo_note == LOGO_NOT_CLEARED`. No composite step exists.
  - `test_library_item_marks_client_and_raster`: an approved, verified raster client mockup gives `client_logo.raster is True` and `caption == CAPTIONS["concept_render"]`.
  - `test_unmeasured_logo_words`: the exact sentence above.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement**, then a browser walkthrough with stubs; screenshot each.
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit.** `feat: review and library show client logos and the raster flag`.

### Task 8: Guide, tips, plugin skills, then the live demo

**Files:**
- Create: `studio/guide/use-a-clients-logo.md`.
- Modify:
  - `studio/guide.py` (`PAGES` and `values`);
  - `studio/guide/read-the-checks.md`, `studio/guide/rules.md`;
  - `studio/static/app.js` (`GUIDE_PAGES`);
  - `plugins/csc-studio/skills/verify-logos/SKILL.md`, `finish-and-export/SKILL.md`, `plan-shots/SKILL.md`, `generate-shots/SKILL.md`;
  - `tests/test_guide.py`.

**Content:**
- **`PAGES`** = `("start-here", "make-a-website-image", "use-a-clients-logo", "review-and-approve", "read-the-checks", "rules")`.
- **`values()`** adds:
  - `clients.max_mb` (from `MAX_UPLOAD_BYTES`);
  - `clients.min_ppi` (`MIN_PPI`);
  - `clients.name_max` (`NAME_MAX`).
- **"Use a client's logo"**, in plain steps:
  1. only in a client mockup;
  2. name and file (SVG, PDF, PNG or JPG, up to `{{clients.max_mb}}` MB);
  3. check the text Studio read, or tick no text; for a PDF, tick that the preview matches;
  4. the warnings: background, live text, raster, sharp below `{{clients.min_ppi}}` pixels per inch;
  5. how it is checked: the same checks; anything not measured counts as not passed; one repair; then a vector logo is placed from the file, while a raster logo goes to a person, who asks the client for a vector file;
  6. the production note, word for word;
  7. files stay on this PC in the `clients` folder and never go into git.
- **read-the-checks** adds: "A check that could not be measured counts as not passed." **rules** adds: "A client's raster logo (PNG or JPG) is never placed from the file: ask the client for a vector file."
- **Skills:**
  - **verify-logos:** client logos via `python -m pipeline.clients upload|confirm` or the Studio builder; raster is never composited; the CLI gate.
  - **finish-and-export:** the export folder is `out/export/<shot_id>/<image stem>/`; the CLI now refuses an uncleared logo (remove "The command line does not enforce this yet"); the existing rule-text assertions still hold.
  - **plan-shots** and **generate-shots:**
    - a spec with a client logo lives in `out/specs/`, and its prompts in `out/prompts/`;
    - client logos are only for client mockups;
    - a raster logo is never `placeholder_then_composite`;
    - the client-artwork line points to `clients/designs.json` (confirmed entries only).

- [ ] **Step 1: Write the failing tests** in `tests/test_guide.py`.
  - The pages list and `GUIDE_PAGES` match.
  - `test_client_logo_page_renders`: no `{{`; contains "10 MB", "150 pixels per inch" and `PRODUCTION_NOTE`.
  - `test_client_logo_numbers_follow_the_constants`: monkeypatched `MAX_UPLOAD_BYTES` and `MIN_PPI` change the page.
  - `test_skills_state_the_client_rules`: finish-and-export has `out/export/<shot_id>/<image stem>/` and not "does not enforce this yet"; plan-shots has `out/specs/`; verify-logos has `pipeline.clients` and "never composited".
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: all pass.
- [ ] **Step 5: Commit.** `docs: client logo guide page, tips and plugin skills`.
- [ ] **Step 6: Live demo** (owner's standing go-ahead; expected about $0.40, at most $0.80).
  - **Stop and report** if any single run's estimate exceeds $1. Stop the studio (Ctrl+C; interrupted steps are never re-run) if the demo's spend reaches $0.70.
  > Call: the $0.70 stop keeps the demo under $0.80. The shot's worst case within limits is about $1.21, so the automatic chain is stopped by hand if it heads there.
  - **Ledger.** Run `.venv/Scripts/python -m pipeline.ledger` before and after.

  1. **Make the invented artwork** in `out/demo/northbank/` (git-ignored) with a short scratch script. It reads "NORTHBANK COFFEE CO." with a circle mark, in cream `#EDE6D6` ink. Never use a real brand.
     - a vector PDF (PyMuPDF);
     - an SVG with outlined text (that page's `get_svg_image`);
     - a PNG on a solid navy background (resvg plus PIL).
  2. **Upload all three.** `python -m studio`, then Create image, then Client mockup, then Design, then Upload a logo, for "Northbank Coffee Co." (3 text reads, about $0.015).
     - Confirm the SVG's text.
     - Tick the PDF preview and confirm it.
     - On the PNG, see the raster badge and the background removed, then confirm it.
  3. **Build the shot:**
     - Oversized, olive, 380, Packshot front;
     - the SVG logo, flat embroidery, left chest, 8 cm;
     - check that the preview shows premium at about $0.13, and the production note.

     Use olive 380: it is the only colour with an `anchor_approved` event, so a composite has a source.
  4. **Approve & create.** Watch the checks: verify, or one repair then a composite onto the olive reference packshot. Approve only if Review shows Approve (logo cleared). Then "Export for the website", and check the files are under `out/export/<shot_id>/<image stem>/`.
  5. **The CLI gate.** Run `.venv/Scripts/python -m pipeline.finish export <a render whose logo failed>`. Use this shot's failed first render if there is one, else a ledger image for which `logo.gate` returns `NOT_PASSED`. It must exit with "did not pass its check". `finish approve` on it must refuse the same way.
  6. **Privacy.** `git status --porcelain` shows nothing new outside ignored paths.
  7. **Report:**
     - screenshots of each step;
     - the real cost per keeper from the ledger;
     - the checks' results.

## Out of scope (later plans)

- **The Clients tab and client orders** (build step 5a): the artwork pack, the supplier sheet, the client approval flow.
- **The production feasibility check:** it waits for the factory's numbers.
- **Upload management:** deleting or replacing uploads, and a client filter in the Library.
- **Teammate access.**

## Self-review

- **Spec coverage:**

  | Spec item | Task |
  |---|---|
  | Where, registry | 4, 5 |
  | Text proposal and confirmation | 4, 5, 6 |
  | Colours and tone | 3 |
  | SVG, PDF, PNG table | 3, 4 |
  | Raster flag and "ask for a vector file" | 4, 7 |
  | Production feasibility | 5, 6, 8 |
  | Anti-goals (facts typed, logo rule, keys and paths) | 1, 2, 5 |
  | Guide rule | 8 |
  | Plan-3 carry-overs | 1, 2 |

- **Types:** `gate`, `logo_cleared(spec, latest)`, `LogoNotCleared`, `client_designs`, `is_raster`, `public_logo`, `PRODUCTION_NOTE` and `NEEDS_VECTOR` are spelled the same wherever they are used.
- **Review Focus:** each of the five lines has its test in its owning task.
