# CSC Studio: Beyond Hoodies Implementation Plan (plan 5)

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** The pipeline and the studio stop assuming every garment is a hoodie.
- Each catalogue style names its garment kind (`hoodie`, `tee` or `jacket`).
- A new data file holds what differs per kind. Code reads the kind, and no hoodie word is left in Python or JS.
- The catalogue gains the website's boxy pullover hoodie, three jackets (varsity, work jacket, bomber) and three tees (boxy, graphic, long sleeve).
- Puff print and sublimation become techniques.
- Every existing hoodie prompt, check, repair, shot id and anchor name stays exactly as it is today.

**Architecture:**
- **Kind data.**
  - A new `brand/garment_kinds.json` holds per kind: nouns, construction keys, checklist tags, repair codes, recipe parts, vision wording, reference-image roles, negatives, logo-scale reference, alt-text wording and the page drawing.
  - A new `pipeline/garments.py` is the one reader of the catalogue and kind files. It also owns the weight model (GSM, or a named fabric option) and, from Task 7, the technique file `brand/techniques.json`.
  - `compile`, `specs`, `qa`, `logo`, `repair`, `finish`, `studio/*` and the page read through it.
- **Safety net.** A snapshot of every hoodie string the system produces is captured before any refactor, and every later task must keep it green.

**Tech Stack:** Python 3.13 (`.venv`), FastAPI 0.163.0, Alpine 3.14.1 (vendored), Pillow, opencv-python, google-genai (vision adapter), pytest 8.4.2, httpx 0.28.1. No new dependency.

**Spec:** there is no separate design doc for this plan. It argues from three sources:
- the owner's goal and the controller's rulings (listed below under "Calls made in planning");
- `CLAUDE.md` (money, security, non-negotiables, prompt rules);
- `docs/superpowers/specs/2026-11-15-studio-dashboard-design.md` ("Anti-goals": facts come only from `catalogue/` and `brand/`, never invented).

The website facts were read from the raw HTML of `https://cutsewclub.com/products/hoodies`, `/t-shirts` and `/jackets` on 2026-12-02. Every website value in this plan is quoted from those pages.

## Global Constraints

- **Plan 1–4 constraints still apply:**
  - 127.0.0.1 only;
  - exact pins;
  - no `alert`/`confirm`/`prompt`; `x-text` only, no `x-html`;
  - keys and credentials never in the browser, DB, logs or API responses;
  - no retry loops: two failures stop;
  - existing CLIs, the plugin and the tests keep working;
  - client work never reaches a tracked path.
- **Money (CLAUDE.md):**
  - $9.00/month Gemini cap;
  - ask before any run estimated above $1.00;
  - every paid or vision call goes through `ledger.logged_call`;
  - Cloudflare stops at 9,500 neurons a day.
- **Facts.** Garment facts come only from `catalogue/`, `brand/`, the owner's CLAUDE.md and the owner's website.
  - Anything those don't state is stored as `"TODO: confirm with the factory"`. It is left out of every prompt, never written into one and never guessed.
  - Values used before the factory confirms them are listed in the file's `_confirm`.
- **Hoodie behaviour unchanged, word for word.**
  - `tests/snapshots/hoodie.json` is written once, in Task 1 Step 2, from the code at `9566d2e`. It is never regenerated or edited afterwards.
  - Later tasks may change only how `tests/test_hoodie_snapshot.py` obtains a string (arguments, fakes), never an expected value.
  - One named exception, decided in planning (Task 4): the full-zip's `shoulder_seam` repair. Its shoulder is TODO, so today it renders "TODO: set-in or dropped shoulder seams", which breaks the no-TODO rule. From Task 4 that code is not offered for the zip, and the test removes `shoulder_seam` from the expected `change_codes` of zip shots through an explicit `EXCEPTIONS` table in the test, never by editing the file.
- **Existing tests.**
  - All 642 existing tests stay green (1 skipped today).
  - An existing test is edited only where it asserts hoodie wording or a hoodie-only enumeration that moved to data, and then only so it reads the data. Each such edit is named in its task.
- **No hoodie word in code.**
  - The words are: `hoodie(s)`, `hood(s)`, `drawcord(s)`, `kangaroo`, `fleece`, `aglet(s)` and `pullover(s)`, as whole words, case-insensitive.
  - They must not appear in any `pipeline/**/*.py` or `studio/**/*.py` from Task 4, nor in `studio/static/app.js` or `studio/static/index.html` from Task 8, comments and docstrings included.
  - Reason-code ids such as `drawcord_shape` are data ids and do not match, because the regex needs a word boundary and `_` is a word character.
  - `tests/test_no_garment_words.py` enforces this.
- **Process:**
  - commits carry **no** Co-Authored-By or other attribution lines;
  - commits are signed automatically: never bypass signing (no `--no-gpg-sign`, no `-c`);
  - never run `git config`;
  - Python is `.venv/bin/python`; run the suite with `.venv/bin/python -m pytest -q`.

## Calls made in planning

**Controller rulings (binding):**

1. **Goal.** The owner said "We are planning for other garments like jackets also, so don't restrict the pipeline to hoodies only", and asked us to go ahead without further questions.
2. **Source of facts.** The owner's website is an acceptable fact source. Anything it doesn't state stays a TODO marked "confirm with the factory".
3. **Scope.**
   - In: the kind model; the hoodie kind (3 styles plus the boxy pullover); the jacket kind (varsity, work jacket, bomber); the tee kind (boxy, graphic, long sleeve); puff print and sublimation.
   - Out, for plan 6: bottoms (trousers, shorts) and sets (tracksuits, team kits). They need waist and leg logo geometry. The kind model leaves room for them: `logo.scale_measure` is per kind.
4. **Kinds as data.**
   - Every catalogue gets a `kind`, and `brand/garment_kinds.json` holds the per-kind wording.
   - Recipes and the checklist stay shared files, filtered by kind.
   - All three kinds scale logos by chest width in plan 5.
5. **Weight.**
   - GSM kinds keep `gsm`; kinds without GSM use the catalogue's named fabric options.
   - The shot id and the anchor name use a weight token: the GSM, or the fabric option id.
   - Existing hoodie ids, anchor names, approved records and ledger lookups are unchanged.
6. **Unconfirmed facts.**
   - Unknown facts are left out of prompts.
   - The builder shows "Some details aren't confirmed with the factory yet; images show only what's confirmed." on styles with unconfirmed facts, and those styles stay usable.
   - Tee and jacket max sizes copy CLAUDE.md's general values (left chest 9, centre chest 22, full back 30 cm), marked `_confirm`. Sleeve stays TODO.
7. **Hoodie snapshot.** Hoodie behaviour stays unchanged word for word, pinned by snapshot tests.
8. **Techniques.**
   - Puff print is a raised screen-print ink with its own prompt wording and a composite preset.
   - Sublimation is for tees only. It is never composited; a fault goes to a person.
9. **Boxy hoodie.** `catalogue/pullover-boxy.json` comes from the site. Classic is kept.
10. **Washes deferred.** Garment-dyed and vintage washes go to a later plan, because colour QA against one hex doesn't fit them.
11. **Page drawings.** Simple SVG drawings for a jacket, a tee and the boxy hoodie.
12. **Text.**
    - CLAUDE.md's business and catalogue sections are made garment-neutral; the owner's other wording is kept.
    - The guide pages, plugin skills and `plugin.json` are updated.
13. **Live demo** under the owner's standing go-ahead, at most about $0.60 (Task 9).

**Calls made in this plan (owner can overturn):**

> Call: **tees use a fabric option, not GSM.** The ruling keeps GSM for tees, but none of the three site pages states a tee GSM. The t-shirts page lists only "Heavyweight cotton jersey | Dense and structured, so a boxy shape keeps its line." and "Your weight | Tell us the hand you want…".
> - Tees get one fabric option, `heavyweight-jersey`. "Garment-dyed jersey" is a wash, so it is deferred.
> - When the factory confirms a GSM, the tee files switch to `gsm_options`. That changes tee shot ids, which only the Task 9 demo will have used.

> Call: **the varsity's centre chest stays TODO**: "TODO: snap front splits the chest; confirm with the factory". This follows `zip.json`, whose centre chest is TODO because the zip splits the chest. The site's "snap front" splits it the same way. The other jackets take 22 cm, marked `_confirm`, per the ruling.

> Call: **two-colour details are deferred with the washes.** Colour QA measures one hex. The varsity's "contrast sleeves" and the graphic tee's "vintage wash" are recorded under the file's `deferred` and never prompted. "Striped rib trims" are kept: they are a small area, and the robust median trims 10%.

> Call: **the jackets page's fourth style, "Coach", has no description**, so it is not added.

> Call: **puff print and sublimation on the site.**
> - The site lists "Embroidery, screen print, puff print or sublimation" on all three pages. Puff print goes on every style, hoodies included.
> - Sublimation stays tees-only, per the ruling, although the site lists it for hoodies and jackets too.
> - "3D puff embroidery" stays a hoodie technique only. The tee and jacket pages don't list it.

> Call: **puff print's prompt wording is "raised puff print"** (see Task 7: a longer phrase would push the longest hoodie prompt past the 190-word guard).

> Call: **a new composite preset `puff_print`**: `{"fold": 0.7, "texture": 0.4, "bevel": 18.0, "shadow": 0.35, "shadow_px": 4, "thread": 0.0}`. It is raised like `3d_puff`, with no stitch texture, and it is not yet checked by eye. Task 9's tee shot exercises puff print.

> Call: **longer, style-neutral purpose lines for tee and jacket recipes.** A tee or jacket has about 35 fewer confirmed construction words than a hoodie. A flat lay with the hoodie's purpose line comes to about 100 words, under CLAUDE.md's 120.
> - Tee and jacket recipe parts carry longer purpose lines, with layout and framing words only. A garment fact is never added for length.
> - If any combination is still outside 120–190 words, the executor stops and reports the combination and its count.

> Call: **tees and jackets use the hoodie's 60 cm assumed chest width for logo scale.** It is stored as the kind's `logo.assumed_cm`, marked `_confirm`. Verify already reports `chest_cm_assumed`.

> Call: **`brand/recipes.json` keeps generic text with `{garment}` and `{texture}` placeholders.**
> - The hoodie-only `must_show` lists and the on-model-front pose move into each kind's `recipes`.
> - A kind's `purpose`, `must_show` or `pose` overrides the recipe's own.

> Call: **checklist and repair filtering is all data.**
> - Items tagged `when: "hoodie"`, `"pullover"`, `"zip"`, `"gsm"`, `"fabric"` or a construction tag apply when the kind, the catalogue's `checklist_tags` or the weight mode supplies that tag.
> - Repair codes apply per kind (`repair_codes`). A code with `needs: "<key>"` applies only when the style has that part confirmed, as a construction key or a top-level field such as `shoulder`.
> - `needs` is set on: `drawcord_shape` and `drawcord_count` (`drawcords`), `rib_width` (`cuffs_hem`), `shoulder_seam` (`shoulder`), `pocket_shape` (`pockets`), `hood_shape` (`hood`) and `zip` (`zip`), plus Task 6's new codes.
> - It is enforced everywhere a code can enter: `change_codes`, the check chain (a visual line's unmet code becomes no code, so a person looks), `qa --fail` and `repair_prompt`.
> - The visual-review code list stays kind-wide, so a hoodie's review prompt is unchanged.

> Call: **two rulings conflict on the full-zip.** "Hoodie behaviour unchanged, word for word" and "unknown fields are left out of prompts, never written as TODO" cannot both hold for `repair_prompt("shoulder_seam", <zip spec>)`, which today renders "Change only the shoulder seams: TODO: set-in or dropped shoulder seams matching the fit" (checked on `9566d2e`).
> - The no-TODO rule wins: `shoulder_seam` needs a confirmed shoulder.
> - This is the snapshot's one named exception.
> - The plain words for each code move from `studio/library.py` into `brand/repairs.json` (`words`).

> Call: **brain prompts.**
> - `visual_review` and `draft_rule` name the shot's kind, so a hoodie's wording is unchanged.
> - `read_brief` runs before a style is known. It now reads "Read this garment image request…".
> - `visual_review` offers the brain only the kind's reason codes. `python -m pipeline.qa --fail` refuses a code that the shot's kind doesn't use.

> Call: **a prompt rule can be scoped to one kind** (`hoodie`, `tee`, `jacket`), between the image-kind scopes and the style ids.
> - "all", "packshot" and "on_model" still reach every kind.
> - The one active rule on this Mac is scoped `pullover-oversized`.

> Call: **builder options with no style chosen.**
> - Techniques and weights are what any style offers (union). That way a brief naming "3D puff" isn't dropped before its style is read, and pass 2 judges it with the style.
> - Placements keep today's "every style" rule.
> - Before a style is picked, the GSM section shows (as today) and the fabric section is hidden.
> - An answer for the other weight (a leftover `fabric` on a hoodie, or `gsm` on a jacket) is dropped, never refused, and never enters the shot id.

> Call: **`pipeline/smoke.py`'s fixed provider-test prompts move to `pipeline/smoke_prompts.json`** unchanged, so the no-hoodie-words rule holds for Python.

> Call: **the style options are ordered by kind** (hoodie, tee, jacket, in `garment_kinds.json` order), then by file name.

> Call: **the bomber reference packshot is approved in the demo only if its checks pass with no fault.** The new anchor PNG under `refs/anchors/` is left uncommitted for the owner to keep or replace.

## Review Focus

1. **A hoodie prompt, check, repair, vision prompt, alt text, shot id or anchor changes by a single word.** Expected: identical to `9566d2e`.
   - Task 1 `test_hoodie_strings_unchanged` and `test_real_ids_and_anchors_unchanged`, re-run at the end of every task.
2. **A tee or jacket is offered or judged with a hoodie part** (drawcords, hood, kangaroo pocket, fleece) in a prompt, checklist, negative, segmentation target, repair code, change list or visual-review code list. Expected: none.
   - Task 6 `test_no_hoodie_parts_reach_other_kinds`.
3. **A jacket or tee shot id or anchor name collides with a hoodie one, or an answer for the other weight changes an id.** Expected: every combination's id is unique, and a leftover answer is ignored.
   - Task 5 `test_weight_token_ids_and_anchors` and `test_other_weight_answer_dropped`;
   - Task 6 `test_shot_ids_unique_across_styles`.
4. **A TODO or unconfirmed fact leaks into a prompt.** Expected: no `TODO`, `confirm` or `_confirm` text in any paragraph, FLUX JSON, checklist, negative or repair prompt, for every style.
   - Task 6 `test_no_todo_reaches_a_prompt`.
5. **Sublimation (or raster artwork) gets composited.** Expected: compile refuses it as a placeholder; the worker sends it to a person with nothing spent; the gate never clears a composite of it; the logo CLI refuses it.
   - Task 7 `test_sublimation_never_composited`;
   - plan 4's raster tests stay green.

---

## File structure

| File | Responsibility |
|---|---|
| `brand/garment_kinds.json` (new) | Per-kind wording and lists (hoodie in Task 1; tee and jacket in Task 6) |
| `brand/techniques.json` (new, Task 7) | Per-technique prompt words, composite preset, "never placed" sentence |
| `pipeline/garments.py` (new) | The one reader of catalogue, kind and technique files; weight model; style notes |
| `catalogue/*.json` | `kind`, `checklist_tags`, `drawing`; 7 new styles |
| `brand/recipes.json`, `brand/qa_checklist.json`, `brand/repairs.json` | Placeholders; `when` tags; `words` and `needs` |
| `pipeline/compile.py`, `specs.py`, `qa.py` | Kind-driven prompt, spec, checklist, negatives, segmentation |
| `pipeline/logo.py`, `repair.py`, `finish.py`, `smoke.py` | Kind-driven vision prompts, logo scale, repair fill, alt text; technique presets and refusals |
| `studio/tasks.py`, `library.py`, `review.py`, `app.py`, `worker.py`, `questions.py` | Brain wording, change codes, rule scopes, weight answers, fabric section, style info |
| `studio/static/index.html`, `app.js` | Drawings from data, new symbols, fabric labels, style note |
| `studio/guide/*.md`, `studio/guide.py`, `plugins/csc-studio/**`, `CLAUDE.md` | Garment-neutral text |
| `tests/test_hoodie_snapshot.py`, `tests/snapshots/hoodie.json` (new) | The safety net |
| `tests/test_garments.py`, `tests/test_no_garment_words.py`, `tests/test_weights.py`, `tests/test_new_styles.py`, `tests/test_techniques.py` (new) | Per-task tests |

---

### Task 1: The kind model and the hoodie snapshot safety net

**Files:**
- Create:
  - `tests/test_hoodie_snapshot.py`, `tests/snapshots/hoodie.json`;
  - `pipeline/garments.py`, `brand/garment_kinds.json`, `tests/test_garments.py`.
- Modify:
  - `catalogue/pullover-classic.json`, `pullover-oversized.json`, `zip.json` (add `"kind": "hoodie"` after `"id"`);
  - `pipeline/compile.py` (import `CompileError` and `is_missing` from `garments`; both names stay importable from `compile`).

**Interfaces:**
- **Produces, in `pipeline/garments.py`:**
  - `ROOT`, `CATALOGUE_DIR = ROOT / "catalogue"`, `KINDS_PATH = ROOT / "brand" / "garment_kinds.json"`. Every later reader uses these, so a test can point them at a temporary folder.
  - `class CompileError(ValueError)` and `is_missing(value) -> bool`, both moved unchanged from `compile.py`.
  - `kinds() -> dict[str, dict]`: the `kinds` object, in file order. It reads the file on every call, with no cache.
  - `load_catalogue(cat_id: str) -> dict`. A missing file raises `CompileError(f"unknown catalogue entry {cat_id!r}")`, the message compile uses today.
  - `catalogues() -> dict[str, dict]`: id to entry. Ordered by the kind's position in `kinds()`, then by file name.
  - `kind_of(cat: dict) -> dict`: the kind entry plus `"id"`. A missing or unknown kind raises `CompileError(f"catalogue {cat.get('id')!r}: unknown garment kind {cat.get('kind')!r}")`.
  - `kind_for_spec(spec: dict) -> dict`: `kind_of(load_catalogue(spec["shot"]["garment"]["catalogue"]))`.
- **Produces, `brand/garment_kinds.json`:** `{"_note": …, "kinds": {"hoodie": {…}}}`.
  - Every value below is copied **verbatim** from the code line named, so Tasks 2–4 can read it in place of that line.

  | Field | Hoodie value |
  |---|---|
  | `label` / `noun` / `plural` | `"Hoodies"` / `"hoodie"` / `"hoodies"` |
  | `fabric_fallback` | `compile.py:149` `"cotton-rich fleece"` |
  | `texture` | `"fleece"` |
  | `construction_keys` | `["zip", "hood", "drawcords", "pockets", "cuffs_hem", "seams"]` (zip first, as `compile.py:162-164` inserts it) |
  | `checklist_tags` | `["hoodie"]` |
  | `repair_codes` | the 18 codes of `brand/repairs.json`, in file order |
  | `negatives` | `brand/qa_checklist.json` `negatives`, all 4, in order |
  | `ref_roles.anchor`, `ref_roles.layout` | `compile.py:38`, `compile.py:42-43` |
  | `segment.subject` | `"the hoodie"` |
  | `segment.worn` | `"the hoodie the person is wearing"` |
  | `segment.parts` | `qa.py:29-30` `_PARTS` |
  | `segment.worn_excludes` | `"skin, hands, face, hair, trousers and background"` |
  | `logo.scale_measure` / `logo.scale_words` / `logo.assumed_cm` | `"chest_width"` / `"chest width"` / `60` (`logo.py:34`) |
  | `logo.panel` | `"the torso panel between the two armhole seams, excluding sleeves and hood"` (`logo.py:380-381`) |
  | `logo.occluders` | `"each drawcord with its aglet, or hands"` (`logo.py:382`) |
  | `logo.front_placements` | `["left chest", "centre chest"]` (`worker.py:76`) |
  | `creases` | `compile.py:243` `"Natural creases at the elbows and pocket."` |
  | `alt_weight` | `{"gsm": "{gsm} GSM heavyweight fleece"}` (`finish.py:182`) |
  | `recipes` | see below |
  | `brain.rule_example` | `"The hood stands up in a full, rounded shape."` (`tasks.py:205`) |
  | `drawing` | `"#h-classic"` |

  - **`recipes` for the hoodie**, copied from today's `brand/recipes.json`:
    - `must_show` for `packshot-front`, `packshot-back`, `on-model-front`, `on-model-back` and `flat-lay`;
    - `pose` for `on-model-front` (`"standing, one hand in a front pocket"`).

  > Call: the hoodie entry is complete in Task 1, as data only. Tasks 2–4 swap code for reads, and the snapshot proves nothing moved.

- [ ] **Step 1: Write the snapshot test** `tests/test_hoodie_snapshot.py`.
  - **`capture(monkeypatch, tmp_path) -> dict`.** Built only from public functions that exist at `9566d2e`, run under the autouse `isolated_prompt_rules` (empty rules), with a fake ledger:
    - `ledger.find` returns `{"shot_id": sid, "file": …}` for the zz-test images;
    - `ledger.logged_call` runs the call;
    - `ledger.record` is a no-op;
    - `qa.spec_path` returns a temp spec;
    - `qa.MASK_CACHE` points to `tmp_path`.

    Its keys:

    | Key | Value |
    |---|---|
    | `compiled[name]` | `{paragraph, flux_json, negatives, qa, refs, warnings, word_count, tier}` of `compile_file` for the 3 tracked `specs/*.json`, and of `compile_spec(build_spec(a))` for every answer set in `ANSWERS` |
    | `specs[name]` | `build_spec(a)` for every `ANSWERS` entry (pins shot ids, anchor refs, must_show, avoid, pose) |
    | `with_rules` | the oversized `packshot-front` 450 washed-black shot, compiled with a temp rules file holding one active `"all"` rule and one active `"pullover-oversized"` rule |
    | `repair[code]` | `repair_prompt(code, spec)` for every code with `fix == "repair"`. Logo codes run on the decorated spec (oversized, washed-black, 450, `packshot-front`, `oakmere-athletic` 3D puff, centre chest, 22 cm). The others run on that spec and on the plain oversized washed-black 450 `packshot-front` spec. Zip specs are left out, because of the named exception. |
    | `alt_text[name]` | `finish.alt_text(specs[name])` |
    | `segment` | the `target` a fake `GeminiVision.segment` receives from `qa.garment_mask(img, True)` and `(img, False)` |
    | `locate` | the `target` a fake `locate_and_read` receives from `logo.verify(img)`; it returns no box |
    | `geometry` | the prompt a fake `_ask` receives from `logo.placement_geometry(img, "left chest")`; it returns a valid centre and torso box |
    | `visual_review` | the prompt a fake brain receives from `studio.tasks.visual_review(img, compiled["ovs-wblack-450-anchor-front"]["qa"], brain)` |
    | `change_codes[name]` | `studio.library.change_codes(specs[name])` |
    | `code_words` | `{code: studio.library.code_words(code)}` |
    | `anchors` | `find_anchor("pullover-oversized", "olive", 380)` and `(…, "washed-black", 450)` |
    | `smoke` | `pipeline.smoke.DRAFT_PROMPT`, `REF_PROMPT`, `FINAL_PROMPT` |

  - **`ANSWERS`**, each tagged with a readable name:
    - every recipe × the 3 hoodie catalogues, at GSM 450, plain where allowed, with cast `"Maya"` and scene `"warm-studio"` on on-model recipes;
    - the same at 320 and 380 for `packshot-front`;
    - one decorated set per valid placement with a numeric max: design `oakmere-athletic`, `3D puff embroidery`, size = max;
    - `kilnworks-kw` flat embroidery at left chest, 8 cm;
    - `midnight-orchard` screen print on `packshot-back` at full back, 30 cm;
    - custom colour `{"name": "Dusty Teal", "hex": "#1F6F78"}`;
    - the four real studio answers from `out/studio.db`, copied as literals:
      - `pullover-oversized` olive 380 `packshot-front`, plain;
      - `on-model-front` Maya, `studio-grey`, plain;
      - `on-model-front` Maya, `warm-studio`, plain;
      - `on-model-back` Maya, `concrete-daylight`, `static-bloom` screen print, full back, 30 cm.
  - **`test_hoodie_strings_unchanged`**: `capture(...)` equals `json.loads(tests/snapshots/hoodie.json)`, compared key by key so a failure names the key.
    - With `CSC_WRITE_SNAPSHOT=1` it writes the file instead and skips.
    - A missing file fails with "snapshot missing: run Task 1 Step 2".
  - **`test_real_ids_and_anchors_unchanged`:**
    - `shot_id_for({"catalogue": "pullover-oversized", "colour": "olive", "gsm": 380, "recipe": "packshot-front", "decoration": "none"}) == "pullover-oversized-olive-380-packshot-front-e83fb1b7"` (in `out/log.jsonl`, `anchor_approved` on 2026-11-15);
    - the on-model-front Maya `studio-grey` answers give `"pullover-oversized-olive-380-on-model-front-53d2a2fc"`;
    - `find_anchor` returns `refs/anchors/pullover-oversized_olive_380_front.png` and `refs/anchors/pullover-oversized_washed-black_450_front.png` (both tracked files);
    - `studio.library.anchor_name(build_spec(<the olive 380 packshot answers>)) == "pullover-oversized_olive_380_front.png"`.
- [ ] **Step 2: Capture before any refactor.** Use a clean tree at `9566d2e`, with only the new test file added.
  1. Run `CSC_WRITE_SNAPSHOT=1 .venv/bin/python -m pytest tests/test_hoodie_snapshot.py -q` to write `tests/snapshots/hoodie.json`.
  2. Run it again without the variable. Expected: 2 passed.
  3. Open the file and check two things:
     - `compiled["ovs-wblack-450-maya-front"]["word_count"] == 204`: 223 minus the live rule's 19 words, proving the isolated rules were used;
     - no paragraph contains "The shoulder seam is a dropped shoulder".
- [ ] **Step 3: Commit the net alone.** `git add tests/test_hoodie_snapshot.py tests/snapshots/hoodie.json`, then `git commit -m "test: snapshot every hoodie string before plan 5"`.
- [ ] **Step 4: Write the failing tests** in `tests/test_garments.py`.
  - `test_every_catalogue_has_a_known_kind`: for each file in `CATALOGUE_DIR`, `kind_of(load_catalogue(id))["id"] == "hoodie"`.
  - `test_unknown_kind_refused`: `kind_of({"id": "x", "kind": "cape"})` raises `CompileError` matching "unknown garment kind".
  - `test_kind_schema`: every kind has the keys in the table above. Every `repair_codes` entry exists in `brand/repairs.json`. Every `recipes` key exists in `brand/recipes.json`.
  - `test_hoodie_kind_equals_todays_code`:
    - `ref_roles` equal `compile.REF_ROLES["anchor"]` and `["layout"]`;
    - `f"{worn}, {parts}; fabric only, excluding {worn_excludes}" == qa.GARMENT_TARGET`;
    - `negatives == qa_checklist["negatives"]`;
    - `logo.assumed_cm == logo.ASSUMED_CHEST_WIDTH_CM`;
    - `front_placements == list(worker.FRONT_PLACEMENTS)`;
    - `recipes[rid]["must_show"] == recipes.json[rid]["must_show"]` for the five recipes.

    This test is scaffolding. Task 2 deletes the `ref_roles`, segment, negatives and `must_show` assertions, and Task 3 deletes the `assumed_cm` and `front_placements` ones, each when its constant is removed. The snapshot then holds the same values.
  - `test_catalogues_ordered_by_kind`: `list(catalogues()) == ["pullover-classic", "pullover-oversized", "zip"]`.
- [ ] **Step 5: Run them.** `.venv/bin/python -m pytest tests/test_garments.py -q`. Expected: FAIL (no module `pipeline.garments`).
- [ ] **Step 6: Implement** the interfaces above.
- [ ] **Step 7: Run the full suite.** `.venv/bin/python -m pytest -q`. Expected: all pass (642 + new; 1 skipped).
- [ ] **Step 8: Commit.** `feat: garment kinds as data (hoodie), catalogue kind field`.

### Task 2: Compile, specs and qa read the kind

**Files:**
- Modify:
  - `pipeline/compile.py`, `pipeline/specs.py`, `pipeline/qa.py`, `pipeline/garments.py`;
  - `brand/recipes.json`, `brand/qa_checklist.json`;
  - `catalogue/pullover-classic.json`, `pullover-oversized.json` (`"checklist_tags": ["pullover"]`), `zip.json` (`"checklist_tags": ["zip"]`);
  - `tests/test_specs.py` (only `test_layout_role_takes_only_framing_and_pose`: `REF_ROLES["layout"]` becomes `kinds()["hoodie"]["ref_roles"]["layout"]`).
- Test: `tests/test_garments.py` (add).

**Interfaces:**
- **Consumes:** Task 1's `garments` functions.
- **Produces, in `pipeline/garments.py`:**
  - `construction_parts(cat: dict, kind: dict) -> list[str]`. For each key in `kind["construction_keys"]`:
    - a string that is not `is_missing` is used as is;
    - a dict uses `type`, plus `f", {finish} finish"` when `finish` is not missing (today's zip rule);
    - anything else is skipped.
  - `checklist_tags(cat: dict, kind: dict) -> set[str]`: `kind["checklist_tags"]` plus `cat.get("checklist_tags", [])` plus `{"gsm"}` when the catalogue has `gsm_options`, else `{"fabric"}`.
  - `fill_words(text: str, kind: dict) -> str`: replaces `{garment}` with `kind["noun"]` and `{texture}` with `kind["texture"]`, with `str.replace` (other braces untouched).
  - `kind_for_image(image) -> dict`, in this order:
    1. `ledger.find(image)`;
    2. `qa.spec_path(shot_id)`;
    3. `kind_for_spec`.

    Lazy imports. An unlogged image or a missing spec raises `CompileError(f"{Path(image).name}: no logged shot to tell its garment kind")`.
- **`pipeline/compile.py`:**
  - `REF_ROLES` keeps only the generic `cast` and `artwork`.
  - `ref_roles(kind: dict) -> dict` merges in the kind's `anchor` and `layout`; `_ref_role(path, kind)` uses it.
  - Construction comes from `construction_parts`. The fabric is `cat["fabric"]`, else `kind["fabric_fallback"]`; when both are missing, the weight phrase is just "N GSM".
  - The creases line is `kind["creases"]`.
  - `active = {"always"} | checklist_tags(cat, kind)`, plus `model`, `decoration` and `logo` as today.
  - `negatives = avoid + kind["negatives"]`.
  - Catalogue reads go through `garments.load_catalogue`.
- **`pipeline/specs.py`:**
  - `recipe_for(recipe_id: str, kind: dict) -> dict`: the recipe with the kind's `purpose`, `must_show` and `pose` overriding, and `fill_words` applied to `purpose`, `lighting`, `background`, `pose` and every `must_show` and `avoid` item.
  - `build_spec` and `_facts` use it.
  - The anchor ref's role is `ref_roles(kind)["anchor"]`.
  - `longest_answers` iterates `garments.catalogues()`.
- **`pipeline/qa.py`:**
  - `segment_target(kind: dict, on_model: bool) -> str`:
    - on-model: `f"{worn}, {parts}; fabric only, excluding {worn_excludes}"`;
    - packshot: `f"{subject}, {parts}; fabric only, excluding the background and the floor shadow"`.
  - `garment_mask` calls `kind_for_image(image)` only after the cache check, so a cached mask still costs nothing and needs no ledger. Its other callers (`finish.py:112`, `:116`, `:119`, `:129`: colour correction) pass logged renders, whose spec is found; `finish`'s corrected output is checked from the same cache.
  - `GARMENT_TARGET`, `PACKSHOT_TARGET` and `_PARTS` are removed.
- **Data:**
  - **`brand/recipes.json`:**
    - every "hoodie" in a `purpose` becomes `{garment}`;
    - "showing the fleece texture" becomes "showing the {texture} texture";
    - in `decoration-closeup`, "the surrounding fleece" becomes "the surrounding {texture}", and "the fleece texture around it" becomes "the {texture} texture around it";
    - the `must_show` lists of the five recipes the hoodie kind now supplies are removed;
    - `on-model-front.pose` becomes `"standing relaxed, arms at the sides"` (the hoodie kind overrides it);
    - `_note` describes the placeholders and kind parts.
  - **`brand/qa_checklist.json`:**
    - `drawcords`, `rib` and `hood` get `when: "hoodie"`; `drape` gets `when: "gsm"`;
    - `pocket` stays `"pullover"`; `zip` and `split_pockets` stay `"zip"`;
    - `negatives` is removed;
    - `_note` lists the tags.

  > Call: today's order is kept (items filtered in file order), so the hoodie checklist reads identically.

- [ ] **Step 1: Write the failing tests** in `tests/test_garments.py`.
  - `test_compile_reads_the_kind`. Monkeypatch `garments.kinds` to a copy of the hoodie kind with:
    - `creases` "ZZ creases.";
    - `negatives` `["zz neg"]`;
    - `fabric_fallback` "zz cloth";
    - `ref_roles.anchor` "zz role".

    The oversized packshot then compiles with "ZZ creases." on a model, `negatives[-1] == "zz neg"`, "450 GSM zz cloth", and the anchor ref role "zz role".
  - `test_recipe_parts_come_from_the_kind`: with the patched kind's `recipes["packshot-front"]["must_show"] = ["zz part"]` and `noun "zzgarment"`, the spec's `must_show` starts with "zz part" and its purpose contains "zzgarment".
  - `test_checklist_tags_filter_items`: with the patched kind's `checklist_tags = []`, the oversized checklist has no "Two drawcords" line but still has "Kangaroo pocket…" (catalogue tag `pullover`) and "Drape matches 450 GSM…" (`gsm`).
  - `test_segment_target_from_kind`: `segment_target(kinds()["hoodie"], True)` equals the snapshot's `segment.on_model`.
  - `test_kind_for_image_needs_a_logged_shot`: an unlogged path raises `CompileError` matching "no logged shot".
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement**, then delete the obsolete constants.
- [ ] **Step 4: Run the full suite.** Expected: all pass, `test_hoodie_strings_unchanged` included. Update the capture plumbing only if a fake needs a new argument.
- [ ] **Step 5: Commit.** `refactor: compile, specs and qa read the garment kind`.

### Task 3: Logo, repair, finish and worker read the kind

**Files:**
- Create: `pipeline/smoke_prompts.json`.
- Modify:
  - `pipeline/logo.py`, `pipeline/repair.py`, `pipeline/finish.py`, `pipeline/smoke.py`, `pipeline/garments.py`;
  - `studio/worker.py`;
  - `brand/repairs.json` (`logo_size` only).
- Test: `tests/test_garments.py` (add).

**Interfaces:**
- **Consumes:** Task 2's `kind_for_image`, `kind_for_spec`.
- **Produces, in `pipeline/garments.py`:**
  - `logo_scale(cat: dict, kind: dict) -> tuple[float, bool]`: `(cm, assumed)`. It reads `cat["measurements_cm"]["M"][kind["logo"]["scale_measure"]]` when that is a number, else `(kind["logo"]["assumed_cm"], True)`.
  - `construction_fill(cat: dict, kind: dict) -> dict[str, str]`: each confirmed string construction value, by key, for repair templates (`{collar}`, `{trims}`, `{cuffs}`).
- **`pipeline/logo.py`:**
  - `locate_target(kind: dict, deco: dict) -> str` = `f"the {deco['type']} logo or graphic on the {deco['placement']} of the {kind['noun']}"`.
  - `geometry_prompt(kind: dict, placement: str) -> str`: today's prompt, built from `_a(noun)`, `noun`, `logo.panel` and `logo.occluders`.
  - `placement_geometry(image, placement)` keeps its signature, because tests fake it with `(image, placement)`. It finds the kind with `kind_for_image`.
  - `verify` and `composite` use `logo_scale`. The ledger fields keep their names (`chest_cm`, `chest_cm_assumed`), because old records are read with them.
  - `ASSUMED_CHEST_WIDTH_CM` and `_chest_cm` are removed. The CLI warning reads `f"warn  {scale_words} not in catalogue; assumed {cm} cm for scale"`.
  - The docstring and comment at today's `logo.py:372` and `:467` name "anything hanging in front of the fabric" instead of naming parts.
- **`pipeline/repair.py`:**
  - `fill` gains `scale_words`, `torso_share` (from `logo_scale`) and `construction_fill`.
  - In `brand/repairs.json`, `logo_size` reads "… about {torso_share}% of the {scale_words}, …", which renders word for word as today for a hoodie.
  - The usage docstring example becomes `--reason rib_width`.
- **`pipeline/finish.py`:** `alt_text` uses `kind["alt_weight"]["gsm"].format(gsm=g["gsm"])`. The fabric mode is added in Task 5.
- **`studio/worker.py`:** `front_packshot` reads `kind_for_spec(spec)["logo"]["front_placements"]`, and `FRONT_PLACEMENTS` is removed.
- **`pipeline/smoke.py`:** reads `DRAFT_PROMPT`, `REF_PROMPT` and `FINAL_PROMPT` from `smoke_prompts.json`, with the text unchanged.

- [ ] **Step 1: Write the failing tests.**
  - `test_logo_prompts_read_the_kind`: with a patched kind (`noun "zzgarment"`, `logo.panel "zz panel"`, `logo.occluders "zz things"`):
    - `locate_target` ends "of the zzgarment";
    - `geometry_prompt` starts "This is a zzgarment." and contains "zz panel" and "such as zz things".
  - `test_logo_scale_reads_the_kind`:
    - the oversized style gives `(60.0, False)` (catalogue value);
    - classic gives `(60.0, True)` (kind assumed);
    - a patched kind with `assumed_cm 55` makes classic `(55.0, True)`;
    - `repair_prompt("logo_size", <classic 9 cm spec>)` contains "about 15% of the chest width".
  - `test_alt_text_and_front_placements_read_the_kind`:
    - patched `alt_weight.gsm` "{gsm} zz" gives "… in 450 zz";
    - patched `front_placements ["left chest"]` makes `worker.front_packshot` False for a centre-chest packshot.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: all pass, the snapshot included (`geometry`, `locate`, `repair`, `alt_text`, `smoke`).
- [ ] **Step 5: Commit.** `refactor: logo, repair, finish and worker read the garment kind`.

### Task 4: Studio follows the kind (brain wording, change codes, rule scopes, copy)

**Files:**
- Create: `tests/test_no_garment_words.py`.
- Modify:
  - `studio/tasks.py`, `studio/library.py`, `studio/review.py`, `studio/app.py` (`_draft`);
  - `pipeline/qa.py` (CLI `--fail`), `pipeline/compile.py` (rule scopes), `pipeline/specs.py` (`longest_prompt_words`), `pipeline/repair.py` (`needs`), `pipeline/garments.py` (`code_applies`);
  - `tests/test_hoodie_snapshot.py` (the named `EXCEPTIONS` table only);
  - `brand/repairs.json` (`words` on every code; `"needs": "zip"` on `zip`);
  - `studio/questions/images.json` (copy);
  - `studio/guide/rules.md` (one sentence).
- Test: `tests/test_tasks.py`, `tests/test_garments.py` (add).

**Interfaces:**
- **`studio/tasks.py`:**
  - `read_brief`'s prompt opens `"Read this garment image request and fill in only what the text states or clearly implies. "`; the rest is unchanged.
  - **`visual_review(image, checklist, brain, user="owner", kind: dict | None = None)`:**
    - with a kind: `noun`/`plural` in the two sentences (identical for a hoodie), and `codes = kind["repair_codes"]`;
    - with `None`: "garment"/"garments" and every code, as today. `tests/test_review.py`'s `code_enum == CODES` stays unchanged.
  - **`draft_rule(note, brain, user="owner", about="", kind: dict | None = None)`:**
    - "AI-generated {noun} image", and the example rule is `kind["brain"]["rule_example"]`;
    - with `None`: "garment" and the hoodie-free example "The fabric lies in smooth, even folds.";
    - the scope line adds `"one kind of garment: hoodie, tee or jacket"` (ids from `kinds()`), before the style ids.
  - `rule_scopes()` returns `["all", "packshot", "on_model", *kind ids, *style ids]`, style ids from `garments.catalogues()`.
- **`studio/review.py`:** `run_checks` passes `kind=garments.kind_for_spec(spec)`. **`studio/app.py`:** `_draft` passes the job spec's kind.
- **Scopes elsewhere:**
  - `pipeline/compile.py`: `scopes` adds `kind["id"]`.
  - `pipeline/specs.py` `longest_prompt_words.reached` also matches `scope == kind_of(catalogue)["id"]`.
  - `studio/library.py` `scope_options` labels a kind scope with its `label` ("Hoodies").
- **`brand/repairs.json`:**
  - every code gets `"words"`, copied from `library.CODE_WORDS`;
  - `needs` as listed in the Call: `drawcord_shape` and `drawcord_count` get `drawcords`, `rib_width` gets `cuffs_hem`, `shoulder_seam` gets `shoulder`, `pocket_shape` gets `pockets`, `hood_shape` gets `hood` and `zip` gets `zip`.
- **`pipeline/garments.py`:** `code_applies(code: str, rule: dict, cat: dict) -> bool` is False when `rule` has a `needs` whose value (`cat["construction"][needs]`, else `cat[needs]`) `is_missing`.
- **Where `code_applies` is enforced:**
  - `studio/review.py` `run_checks`: a visual line with `ok False` and an unmet code keeps `ok False`, with `code None`.
  - `pipeline/qa.py` CLI: `--fail` refuses unmet codes with the same message as other-kind codes.
  - `pipeline/repair.py` `repair_prompt`: raises `SystemExit(f"error: {code} needs the style's {needs}, which is not confirmed")` before formatting.
- **`studio/library.py`:**
  - `CODE_WORDS` is removed. `code_words(code)` reads `words`, falling back as today (`code.replace("_", " ")`).
  - `change_codes(spec)` keeps the codes that are:
    1. in the kind's `repair_codes`;
    2. `fix == "repair"`;
    3. not `logo_*` without a rendered design, nor `hands` without a model;
    4. `code_applies`.
  - The result keeps `repair_codes` order, which equals today's file order for a hoodie.
- **`pipeline/qa.py` CLI:** a `--fail` code that exists but is not in the shot's kind prints `error: reason codes not used for this garment: [...]` and returns 2.
- **`studio/questions/images.json` copy:**

  | Section | Field | New text |
  |---|---|---|
  | `catalogue` | title | "Garment and style" |
  | `catalogue` | hint | "Pick the garment and its style" |
  | `catalogue` | tip | "Hoodies, tees and jackets, each in a few starting styles from our website. A style with a note has details the factory hasn't confirmed yet; its images show only what's confirmed." |
  | `gsm` | hint | "Changes how the fleece hangs in the picture" (tip unchanged: GSM is a hoodie-only choice) |
  | `recipe` | tip | "the hoodie on its own" becomes "the garment on its own" |
  | `decoration` | hint, tip | "on the hoodie" becomes "on the garment"; "Plain shows the hoodie" becomes "Plain shows the garment" |
  | `technique` | tip | "stands up from the fleece" becomes "stands up from the fabric" |

- **`studio/guide/rules.md`:** add "A rule can also apply to one kind of garment: hoodies, tees or jackets." The existing sentence "all images, packshots, on-model, or one style" stays word for word (`tests/test_guide.py:192`).
- **`tests/test_no_garment_words.py`:**
  - `WORDS = re.compile(r"(?i)\b(hoodies?|hoods?|drawcords?|kangaroo|fleece|aglets?|pullovers?)\b")`;
  - `test_no_garment_words_in_python`: every `*.py` under `pipeline/` and `studio/` (not `__pycache__`) has no match. The failure lists `file:line: text`.

- [ ] **Step 1: Write the failing tests.**
  - `test_visual_review_names_the_kind_and_its_codes`, with a fake brain:
    - with the hoodie kind, the prompt equals the snapshot's `visual_review` (pass `kind` in the capture: plumbing);
    - with a patched kind (`noun "zz"`, `repair_codes ["hands"]`), the prompt starts "Look at this zz image", and the schema's code enum is `["hands"]`.
  - `test_read_brief_and_draft_rule_wording`:
    - the brief prompt starts "Read this garment image request";
    - `draft_rule` with the hoodie kind contains "AI-generated hoodie image" and "The hood stands up in a full, rounded shape.";
    - its scope enum includes `"hoodie"`.
  - `test_change_codes_follow_kind_and_needs`:
    - for every hoodie spec in the snapshot, equal to `snapshot["change_codes"]`;
    - `zip` (now `needs: "zip"`) is in the list for a zip spec and not for a pullover spec, as today;
    - `shoulder_seam` is absent for zip specs (the named exception) and present for classic and oversized;
    - `repair_prompt("shoulder_seam", <zip spec>)` raises "needs the style's shoulder";
    - in `run_checks` with a fake brain failing the shoulder line with `shoulder_seam` on a zip shot, the code is dropped and nothing is repaired.
  - `test_code_words_from_data`: `code_words("drawcord_shape") == "the drawcords"`; `code_words("zz_new") == "zz new"`.
  - `test_kind_scope_reaches_only_its_kind`: an active rule `applies_to: "hoodie"` reaches the oversized paragraph. (Task 6 adds the tee half of this test.)
  - `test_qa_cli_refuses_codes_of_another_kind`: with a patched hoodie kind lacking `zip`, `main([img, "--fail", "zip"])` returns 2 and prints "not used for this garment", with nothing recorded.
  - `test_no_garment_words_in_python`.
- [ ] **Step 2: Run them.** Expected: FAIL (the grep lists the remaining hits).
- [ ] **Step 3: Implement.** Clear every grep hit in comments and docstrings too.
- [ ] **Step 4: Run the full suite.** Expected: all pass. `tests/test_review_api.py`'s "the drawcords" / "Fix the drawcords" assertions now read from data unchanged.
- [ ] **Step 5: Commit.** `refactor: studio brain wording, change codes and rule scopes follow the garment kind`.

### Task 5: The weight model: GSM or a named fabric

**Files:**
- Create: `tests/test_weights.py`.
- Modify:
  - `pipeline/garments.py`, `pipeline/compile.py`, `pipeline/specs.py`, `pipeline/finish.py`;
  - `studio/app.py` (`_normal`, `checked`, `usable`, `needs_anchor`, `anchor_answers`, the `approve_anchor` docstring);
  - `studio/worker.py` (`anchor_source`), `studio/library.py` (`anchor_name`), `studio/tasks.py` (`_finish`), `studio/questions.py`;
  - `studio/questions/images.json` (new `fabric` section).

**Interfaces:**
- **A catalogue has exactly one of these:**
  - `gsm_options: [int]` with `weight_look: {"<gsm>": "<verb phrase>"}` (today's);
  - `fabric_options: [{"id", "name", "look"}]`, where `id` matches `^[a-z][a-z0-9-]*$` (no `_`, never all digits) and `look` is a noun phrase.

  The spec garment and the answers carry `gsm` (int) or `fabric` (option id).
- **`pipeline/garments.py`:**
  - `weight_key(cat) -> "gsm" | "fabric"`. Neither, or both, raises `CompileError(f"catalogue {id!r}: give gsm_options or fabric_options, not both")`.
  - `weight_options(cat) -> list[dict]`:
    - GSM: `[{"id": "450", "value": 450, "label": "450 GSM", "look": weight_look["450"]}]`;
    - fabric: `[{"id": f["id"], "value": f["id"], "label": f["name"], "look": f["look"]}]`.
  - `weight_value(cat, garment: dict) -> int | str`. The key must be present and offered, else `CompileError`: `f"{v} GSM not offered for {id}"` (today's words) or `f"fabric {v!r} not offered for {id}"`. A spec with both keys is refused with "give gsm or fabric, not both".
  - `weight_token(cat, garment) -> str`: `str(int(gsm))` or the fabric id.
- **`pipeline/compile.py`:**
  - GSM: today's words.
  - Fabric:
    - the garment sentence reads "in {name}";
    - the look sentence is `_sentence(f"The fabric is {look}")`;
    - the FLUX JSON reads `f"{style}, {name}, {fit}; fabric is {look}; …"`;
    - checklist fill adds `fabric_name` and `fabric_look`.
- **`pipeline/specs.py`:**
  - `find_anchor(catalogue: str, colour, token: str | int) -> str | None` builds `refs/anchors/{catalogue}_{colour_id}_{token}_front.png`.
  - `shot_id_for` uses `weight_token`.
  - `_facts` keys are `catalogue`, `colour`, `weight_key(cat)`, `recipe`, `decoration` (plus the model and design keys as today). Only the chosen style's weight key ever enters the hash; `kind` never does.
  - `build_spec` writes `{weight_key: value}` in the garment.
  - `longest_answers` takes the weight option with the longest `look`.
- **`pipeline/finish.py`:** `alt_text` formats `kind["alt_weight"][weight_key]` with `gsm=` or `fabric=<name>`.
- **`studio/app.py`:** `checked` and `usable` first drop the answer for the weight the chosen style does not use (`drop_other_weight(answers) -> dict`). `_normal` makes `gsm` an int when present; `needs_anchor` and `anchor_answers` use the style's weight key.
- **`studio/worker.py`:** `anchor_source` compares `(catalogue, colour_id, weight_token)` on both sides. A stored hoodie spec with only `garment.gsm` matches as today.
- **`studio/library.py`:** `anchor_name` uses `weight_token`. **`studio/tasks.py`:** `_finish` is unchanged (`gsm` only); `fabric` is a string.
- **`studio/questions.py`:**
  - sources `gsm` and `fabric` come from `weight_options` of the chosen style;
  - with no style chosen, they are the union over styles of that weight, first-seen order; `technique` with no style is the union too (Call);
  - `_visible` understands `"catalogue.weight"`: the chosen style's `weight_key`, or `"gsm"` when no style is chosen;
  - `_catalogues` uses `garments.catalogues()`.
- **`studio/questions/images.json`:**
  - `gsm` gets `"show_if": {"catalogue.weight": "gsm"}`;
  - a new section after it: `{"id": "fabric", "title": "Fabric", "hint": "The fabric this style is made in", "kind": "choice", "source": "fabric", "required": true, "show_if": {"catalogue.weight": "fabric"}, "tip": "Some styles come in a named fabric instead of a GSM weight. Each fabric's description comes from our product pages."}`.

- [ ] **Step 1: Write the failing tests** in `tests/test_weights.py`.
  - **The `fabric_style` fixture:**
    - points `garments.CATALOGUE_DIR` at `tmp_path/"catalogue"`, holding copies of the three real files plus `zz-canvas.json`;
    - `zz-canvas.json` has kind `zz`, `style_name "ZZ Canvas Coat"`, `fabric_options [{"id": "zz-canvas", "name": "zz canvas", "look": "heavy zz canvas"}]`, fit, shoulder `"set-in"`, construction `{"collar": "zz collar"}`, the hoodie placements, decoration types and labels;
    - points `garments.KINDS_PATH` at a temp file with the hoodie kind plus `zz` (a copy of hoodie with `noun "zzjacket"`, `construction_keys ["collar"]`, `checklist_tags []`, `alt_weight {"fabric": "{fabric}"}`, `recipes` of the hoodie minus hoodie words).
  - `test_weight_token_ids_and_anchors` (Review Focus 3):
    - `shot_id_for` zz-canvas olive packshot-front starts `"zz-canvas-olive-zz-canvas-packshot-front-"`;
    - `find_anchor("zz-canvas", "olive", "zz-canvas")` looks for `refs/anchors/zz-canvas_olive_zz-canvas_front.png`;
    - every hoodie id in the snapshot is unchanged (call `shot_id_for` on the snapshot answers);
    - `anchor_name` for the olive 380 spec is still `"pullover-oversized_olive_380_front.png"`.
  - `test_fabric_prompt_words`:
    - the zz paragraph contains "zz canvas coat in zz canvas" and "The fabric is heavy zz canvas.", and no "GSM";
    - the checklist has no "Drape matches" line (no `gsm` tag);
    - `alt_text` gives "Olive zz canvas coat in zz canvas".
  - `test_weight_value_refusals`:
    - `{"gsm": 999}` gives "999 GSM not offered";
    - `{"fabric": "silk"}` on zz gives "fabric 'silk' not offered";
    - both keys give "give gsm or fabric, not both";
    - a hoodie with only `fabric` is refused.
  - `test_other_weight_answer_dropped` (Review Focus 3):
    - `usable({...zz answers, "gsm": 450})` has no `gsm`;
    - `checked` accepts it;
    - `shot_id_for` with and without a leftover `gsm` is equal;
    - a hoodie with a leftover `fabric` keeps its snapshot id.
  - `test_fabric_section_follows_style`:
    - no style: `gsm` visible with `["320", "380", "450"]`, `fabric` hidden;
    - zz chosen: `gsm` hidden, `fabric` visible with option `("zz-canvas", "zz canvas", sub "heavy zz canvas")`;
    - `missing` lists `fabric`, not `gsm`.
  - `test_anchor_source_matches_by_token`: a ledger `anchor_approved` for a stored hoodie spec with `garment.gsm = 380` is found for an olive 380 decorated packshot. A zz spec finds its own and never the hoodie's.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: all pass. `tests/test_questions.py::test_gsm_and_placements_without_catalogue_use_common_options` passes unchanged, because the union over GSM styles is 320/380/450.
- [ ] **Step 5: Commit.** `feat: weight is GSM or a named fabric; ids and anchors keep their hoodie names`.

### Task 6: New catalogue data: boxy hoodie, three tees, three jackets

> **Amendment (owner, 2026-12-02): add sportswear jerseys in this task.** A fourth new kind, `jersey`, with three styles from cutsewclub.com's sportswear page:
> - **soccer jersey**: sublimated;
> - **rugby jersey**: knit or sublimated polyester, cotton-twill collar;
> - **basketball jersey**: mesh, sleeveless. (Review note, Task 8: "sleeveless" was not on the site, so the catalogue marks the sleeves TODO and offers no sleeve placement until the factory confirms.)
>
> Use only the site's words; everything else stays TODO `_confirm`.
> - Jerseys are tops, so the chest logo scale and the shared placements work as for tees. The basketball jersey has no sleeves, so it gets no sleeve placement.
> - The `jersey` kind entry needs its own:
>   - checklist items and repair codes (collar shape, panel or mesh texture where the site states it; no hood, drawcord or kangaroo pocket);
>   - recipe parts;
>   - negatives;
>   - segmentation wording;
>   - a drawing in Task 8.
> - Team names and numbers are not on the site, so they are out of scope.
> - Jersey shorts and full kits stay in plan 6 with the other bottoms and sets.

**Files:**
- Create:
  - `catalogue/pullover-boxy.json`, `tee-boxy.json`, `tee-graphic.json`, `tee-long-sleeve.json`, `jacket-varsity.json`, `jacket-work.json`, `jacket-bomber.json`;
  - `tests/test_new_styles.py`.
- Modify:
  - `brand/garment_kinds.json` (add `tee` and `jacket`);
  - `brand/qa_checklist.json` and `brand/repairs.json` (append items and codes);
  - the three hoodie catalogues (`"drawing"` on oversized `"#h-over"` and zip `"#h-zip"`);
  - `pipeline/garments.py`, `studio/questions.py`, `studio/app.py` (`/api/questions`, `/api/preview`).

**Interfaces:**
- **Produces, in `pipeline/garments.py`:**
  - `prompt_gaps(cat: dict) -> list[str]`: the names of prompt facts left out:
    - `fit` or `shoulder` when missing;
    - each `kind.construction_keys` value that is a string starting "TODO";
    - a weight look that is missing.

    `None` means "not part of this style" and is not a gap.
  - `style_info(cat: dict) -> dict` = `{"kind": kind id, "drawing": cat.get("drawing") or kind["drawing"], "note": UNCONFIRMED_NOTE if prompt_gaps(cat) else None}`.
  - `UNCONFIRMED_NOTE = "Some details aren't confirmed with the factory yet; images show only what's confirmed."`
- **Studio:**
  - `/api/questions` adds `"styles": {id: style_info(cat)}` for every catalogue;
  - `/api/preview` adds `"style_note"`;
  - catalogue options keep `Option(id, style_name)`, ordered by `garments.catalogues()`.
- **Common to every new file:**
  - `"moq": 30`;
  - `"colours"`: the hoodie line;
  - `"source"`: the product page URL;
  - `"size_range": "TODO: confirm with the factory"`;
  - `"measurements_cm": {"M": {"chest_width": "TODO", "body_length": "TODO", "sleeve_length": "TODO"}}`;
  - `"labels": {"neck": {"type": "woven", "size_cm": [5, 2]}, "hang_tag": {"spec": "TODO: confirm with the factory"}}`;
  - `"decoration_placements"`:
    - hoodie: as `pullover-oversized`;
    - tees and jackets: `left chest 9`, `centre chest 22`, `full back 30`, `sleeve "TODO: confirm with the factory"`, with `_confirm` gaining "max sizes copied from CLAUDE.md's general placements" and "neck label size: the hoodie value".
- **New styles** (fit and construction text quoted from the site; `—` means the key is absent):

  | File | `kind` | `style_name` | `fit` | `shoulder` | Weight | `construction` | `checklist_tags` | `deferred` / special |
  |---|---|---|---|---|---|---|---|---|
  | `pullover-boxy` | hoodie | Boxy Pullover Hoodie | "Cropped, boxy body with dropped shoulders." | dropped | `gsm_options [320,380,450]`, `weight_look` as oversized | hood "thick double-layer hood with centre seam"; drawcords, cuffs_hem and seams as oversized; pockets "TODO: kangaroo or split; confirm with the factory"; zip null | `[]` | `drawing "#h-boxy"`; `_confirm ["pockets"]` |
  | `tee-boxy` | tee | Boxy Tee | "Square, slightly cropped body with dropped shoulders." | dropped | `fabric_options [heavyweight-jersey]` | collar "thick rib collar"; cuffs null; seams "double-needle seams" | `["rib_collar"]` | — |
  | `tee-graphic` | tee | Graphic Tee | "Oversized fit made for big front or back prints." | "TODO: confirm with the factory" | same | as boxy tee | `["rib_collar"]` | `deferred ["vintage wash: washes come in a later plan"]` |
  | `tee-long-sleeve` | tee | Long Sleeve Tee | "Relaxed body with long sleeves gathered into rib cuffs." | TODO | same | collar as above; cuffs "rib cuffs"; seams as above | `["rib_collar", "rib_cuffs"]` | — |
  | `jacket-varsity` | jacket | Varsity Jacket | TODO | TODO | `[{"id": "melton-wool", "name": "melton wool", "look": "dense, felted wool"}]` | closure "snap front"; collar TODO; padding TODO; trims "striped rib trims"; pockets TODO; seams "double-needle seams" | `["snap_front", "rib_trims"]` | `deferred ["contrast sleeves: two-colour garments come in a later plan"]`; centre chest `"TODO: snap front splits the chest; confirm with the factory"` |
  | `jacket-work` | jacket | Work Jacket | TODO | TODO | `[{"id": "cotton-canvas", "name": "washed cotton canvas", "look": "heavy duck canvas, washed to soften and fade"}]` | closure TODO; collar "corduroy collar"; padding TODO; trims TODO; pockets "patch pockets"; seams as above | `["corduroy_collar", "patch_pockets"]` | — |
  | `jacket-bomber` | jacket | Bomber Jacket | TODO | TODO | `[{"id": "nylon-twill", "name": "nylon twill", "look": "smooth, matte nylon"}]` | closure TODO; collar TODO; padding "lightly padded"; trims "rib trims"; pockets "sleeve zip pocket"; seams as above | `["rib_trims"]` | — |

  - The tee fabric option is `{"id": "heavyweight-jersey", "name": "heavyweight cotton jersey", "look": "dense and structured, so a boxy shape keeps its line"}`.
  - `decoration_types`: tees and jackets get `["flat embroidery", "screen print"]`; Task 7 adds puff print and sublimation. The boxy hoodie gets the hoodie three.
- **Kinds `tee` and `jacket`:**

  | Field | `tee` | `jacket` |
  |---|---|---|
  | `label` / `noun` / `plural` | Tees / tee / tees | Jackets / jacket / jackets |
  | `fabric_fallback` / `texture` | null / "jersey" | null / "fabric" |
  | `construction_keys` | `["collar", "cuffs", "seams"]` | `["closure", "collar", "padding", "trims", "pockets", "seams"]` |
  | `checklist_tags` | `[]` | `[]` |
  | `repair_codes` | shoulder_seam, collar_shape, cuff_width, hands, unintended_text, logo_text, logo_shape, logo_colour, logo_size, drape_too_thin, face, framing, colour_wrong, colour_drift | as tee, with trim_width in place of cuff_width |
  | `negatives` | "unintended text, letters or logos", "extra or fused fingers" | same |
  | `ref_roles.anchor` | "the exact garment; match colour, collar and hem" | "the exact garment; match colour, collar, trims and front closure" |
  | `ref_roles.layout` | the hoodie's, with "drawcords" replaced by "the collar" | the hoodie's, with "drawcords" replaced by "the collar, the front closure" |
  | `segment.subject` / `worn` | "the T-shirt" / "the T-shirt the person is wearing" | "the jacket" / "the jacket the person is wearing" |
  | `segment.parts` | "each part as a separate entry: (1) body including collar, (2) left sleeve including any cuff, (3) right sleeve including any cuff" | "each part as a separate entry: (1) body including collar, (2) left sleeve including cuff, (3) right sleeve including cuff" |
  | `segment.worn_excludes` | "skin, hands, face, hair, trousers and background" | "skin, hands, face, hair, any garment worn under the jacket, trousers and background" |
  | `logo` | `chest_width`, "chest width", 60, panel "the torso panel between the two armhole seams, excluding sleeves and collar", occluders "hands", front `["left chest", "centre chest"]` | same |
  | `creases` | "Natural creases at the waist and where the sleeves meet the body." | "Natural creases at the elbows and waist." |
  | `alt_weight` | `{"fabric": "{fabric}"}` | same |
  | `brain.rule_example` | "The collar lies flat in an even, rounded line." | "The collar lies flat and even on both sides." |
  | `drawing` | "#t-tee" | "#j-jacket" |
  | `_confirm` | `["logo.assumed_cm: the hoodie working value; replace with the factory's chest width"]` | same |

  - **`recipes.purpose`**: "X" is "tee" or "jacket"; the jacket's differences are in brackets.
    - `packshot-front`: "Front ghost-mannequin packshot of a single X for the product page, body shape filled out, laid straight and symmetrical so the collar, both sleeves and the hem read clearly, with the whole shape easy to read at a glance". Jacket: "…so the collar, the front closure, both cuffs and the hem read clearly…".
    - `packshot-back`: "Back ghost-mannequin packshot of a single X for the product page, body shape filled out, laid straight and symmetrical so the back panel, the collar and the hem read clearly, with the whole shape easy to read at a glance".
    - `flat-lay`: "Flat lay of a single X for the product page, laid straight and symmetrical on the surface, the sleeves relaxed at the sides and the collar and hem lying flat, with the whole shape easy to read at a glance". Jacket: "…on the surface, the front closed, the sleeves relaxed…".
    - `on-model-front`: "On-model front view for the product page, showing how the X sits on the body at the shoulders, chest and hem, with the fit and the fall of the fabric easy to read".
    - `on-model-back`: "On-model back view for the product page, showing how the X sits across the shoulders and back and falls at the hem, with the fit and the fall of the fabric easy to read".
  - **`recipes.must_show`:**

    | Recipe | Tee | Jacket |
    |---|---|---|
    | packshot-front | ["the collar", "the sleeve ends and hem"] | ["the front closure", "the collar", "the cuffs and hem"] |
    | packshot-back | ["the full back panel", "the collar"] | same |
    | on-model-front | ["the shoulder seams", "the collar"] | ["the shoulder seams", "the front closure"] |
    | on-model-back | ["the full back panel"] | ["the full back panel", "the collar"] |
    | flat-lay | as packshot-front | as packshot-front |

- **Appended checklist items** (`id`, `when`, `text`):
  - `rib_collar`, `rib_collar`, "Thick rib collar, even width, distinct from the body";
  - `rib_cuffs`, `rib_cuffs`, "Rib cuffs at the end of each long sleeve, even width";
  - `rib_trims`, `rib_trims`, "Rib trims even width, distinct from the body";
  - `snap_front`, `snap_front`, "Snap front: snaps in one straight line, evenly spaced";
  - `corduroy_collar`, `corduroy_collar`, "Collar in corduroy, distinct from the canvas body";
  - `patch_pockets`, `patch_pockets`, "Patch pockets symmetrical and sewn flat";
  - `fabric_look`, `fabric`, "Fabric matches {fabric_name}: {fabric_look}".
- **Appended repair codes:**
  - `collar_shape` (`needs: "collar"`, words "the collar"): "the collar: {collar}, even in width and symmetrical on both sides";
  - `cuff_width` (`needs: "cuffs"`, words "the cuffs"): "the cuffs: {cuffs}, even in width on both sleeves";
  - `trim_width` (`needs: "trims"`, words "the trims"): "the trims: {trims}, even in width and distinct from the body".

  All three are `fix: "repair"`.

- [ ] **Step 1: Write the failing tests** in `tests/test_new_styles.py`. Generate every combination over **all** catalogues with a combos helper like `tests/test_specs.py`'s: every recipe × every weight × plain and each numeric-max placement, longest cast, longest palette name, longest design text, longest technique.
  - `test_catalogue_schema`:
    - every file passes `kind_of` and `weight_key`;
    - every fabric id matches `^[a-z][a-z0-9-]*$`;
    - every kind construction key is present in `construction` (string, dict or null);
    - every `decoration_types` entry is one of the five technique names;
    - every new file has `source`;
    - every tee and jacket `_confirm` names the copied max sizes.
  - `test_every_style_inside_word_range`: every combination compiles at 120–190 words before rules. **If it fails, stop and report the combination and its count. Do not add garment facts for length.**
  - `test_no_todo_reaches_a_prompt` (Review Focus 4): no `TODO`, `confirm` or `deferred` text, and no word of a `deferred` entry ("contrast", "vintage"), in any paragraph, FLUX JSON, checklist, negative, or `repair_prompt` of every `change_codes` code.
  - `test_every_review_code_builds_or_is_refused`: for every style and every code in its kind's `repair_codes` with `fix == "repair"`, `repair_prompt` either builds with no `TODO` and no `{`, or `code_applies` is False and it raises the "needs the style's" error. Examples: `cuff_width` on `tee-boxy`, `collar_shape` on `jacket-bomber`, `trim_width` on `jacket-work` and `pocket_shape` on `pullover-boxy` all raise.
  - `test_no_hoodie_parts_reach_other_kinds` (Review Focus 2): for every tee and jacket combination, the garment-words regex from `test_no_garment_words.py` finds nothing in:
    - the paragraph, FLUX JSON, checklist and negatives;
    - `segment_target`, `locate_target` and `geometry_prompt`;
    - `change_codes` and the `visual_review` code enum (with a fake brain).
  - `test_shot_ids_unique_across_styles` (Review Focus 3): ids across every combination are unique, and so are anchor names across (catalogue, palette colour, weight).
  - `test_style_notes`:
    - `note` is None for `pullover-classic`, `pullover-oversized` and `tee-boxy`;
    - it is `UNCONFIRMED_NOTE` for `zip`, `pullover-boxy`, `tee-graphic`, `tee-long-sleeve` and all three jackets;
    - `/api/questions` returns `styles` with `drawing` `"#h-over"` for oversized and `"#j-jacket"` for the bomber;
    - `/api/preview` for a bomber gives `style_note == UNCONFIRMED_NOTE`.
  - `test_new_styles_from_the_site`:
    - `tee-boxy` paragraph contains "boxy tee in heavyweight cotton jersey: square, slightly cropped body with dropped shoulders" and "thick rib collar";
    - the bomber paragraph contains "bomber jacket in nylon twill", "The fabric is smooth, matte nylon." and "lightly padded; rib trims; sleeve zip pocket";
    - the varsity's `centre chest` is offered disabled with reason "max size not set yet".
  - `test_new_kind_checks_and_repairs`:
    - the long-sleeve checklist has "Thick rib collar…", "Rib cuffs…" and "Fabric matches heavyweight cotton jersey: …", and no "Drape matches";
    - `change_codes(tee-boxy plain packshot)` contains `collar_shape`, not `cuff_width` (cuffs null) or `drawcord_shape`;
    - `repair_prompt("collar_shape", tee spec)` contains "the collar: thick rib collar, even in width".
  - Add the tee half to Task 4's `test_kind_scope_reaches_only_its_kind`: the `"hoodie"` rule does not reach any tee or jacket paragraph.
- [ ] **Step 2: Run them.** Expected: FAIL (files missing).
- [ ] **Step 3: Write the data and `prompt_gaps`/`style_info`.**
- [ ] **Step 4: Run the full suite.** Expected: all pass. If `tests/test_specs.py::test_every_combination_inside_word_range`'s last line fails because a new style now holds the longest prompt, change only that line to `assert max(specs_mod.longest_prompt_words(c) for c in CATALOGUES) == max(counts)`, and say so in the commit body. `CATALOGUES` and `combos` stay as they are. The hoodie is expected to stay the longest, because tees and jackets have about 35 fewer construction words.
- [ ] **Step 5: Commit.** `feat: boxy pullover, three tees and three jackets from the website`.

### Task 7: Puff print and sublimation

> **Amendment (owner, 2026-12-02):** sublimation is allowed on the three jerseys as well as the three tees. It is still never composited. Puff print applies to jerseys as to every style.

**Files:**
- Create: `brand/techniques.json`, `tests/test_techniques.py`.
- Modify:
  - `pipeline/garments.py`, `pipeline/compile.py`, `pipeline/logo.py`;
  - `studio/worker.py`;
  - every `catalogue/*.json` (`decoration_types`);
  - `studio/questions/images.json` (technique tip).

**Interfaces:**
- **`brand/techniques.json`:**

  | Technique | `preset` | `prompt` | `placed_note` |
  |---|---|---|---|
  | screen print | `"print"` | `"screen print"` | null |
  | flat embroidery | `"flat_embroidery"` | `"flat embroidery"` | null |
  | 3D puff embroidery | `"3d_puff"` | `"3D puff embroidery"` | null |
  | puff print | `"puff_print"` | `"raised puff print"` | null |
  | sublimation | null | `"dye-sublimated print"` | `"Sublimation is dyed into the fabric, so it can't be placed from the file."` |

  > Call: a technique's `prompt` replaces its name in the decoration sentence, and is at most as many words as "3D puff embroidery" (3). Under empty rules the longest dashboard prompt is already 190 words at `9566d2e`, the test's rule-free maximum, so any longer wording (such as "puff print (raised, soft-touch ink with a 3D finish)") would break the 190-word guard and shrink `clients.text_room()` (33 today). "Raised puff print" carries the site's "Raised, soft-touch ink" in the words that fit.

- **`pipeline/garments.py`:**
  - `TECHNIQUES_PATH`;
  - `technique(name: str) -> dict`: an unknown name raises `CompileError(f"decoration type {name!r} not offered")`;
  - `placed_note(name: str) -> str | None`: None for unknown names, so old ledger records still read.
- **`pipeline/compile.py`:**
  - The decoration sentence uses `technique(type)["prompt"]` where it used `type`. The three existing techniques' prompts equal their names, so the snapshot is unchanged.
  - `specs.longest_answers` picks the technique with the most words in its `prompt`.
  - A technique with a `placed_note` in a non-`generate_and_verify` decoration raises `CompileError(placed_note + " It must be rendered and verified (generate_and_verify).")`.
- **`pipeline/logo.py`:**
  - `PRESETS["puff_print"]` = the Call's values.
  - `TECHNIQUE_PRESET` is removed. `preset_for(technique: str) -> str` returns the file's preset, `"print"` for an unknown name (today's fallback), and raises `LogoError(placed_note)` when the preset is null.
  - `technique_refusal(decorations: list[dict]) -> str | None` gives the first rendered decoration's `placed_note`.
  - `_composite_refusal` checks it first, so a ledgered composite of such a shot never clears `gate`.
  - The CLI composite checks it with the existing refusals, before any work.
- **`studio/worker.py`:**
  - `_placement` returns `(technique_refusal(rendered) + " Please look.", None)` before the anchor lookup, after the raster check;
  - `_composite` uses `logo.preset_for`.
- **Catalogues:**
  - add `"puff print"` to every style's `decoration_types`;
  - add `"sublimation"` to the three tees only.
- **Technique tip:** "Screen print lies flat on the fabric. Puff print is a raised, soft-touch ink. Flat embroidery is stitched thread. 3D puff embroidery is raised stitching that stands up from the fabric. Sublimation dyes the design into the fabric, on tees only."

- [ ] **Step 1: Write the failing tests** in `tests/test_techniques.py`.
  - `test_puff_print_prompt_and_preset`:
    - a tee-boxy left-chest puff-print paragraph contains "is raised puff print of the logo shown in Image";
    - `longest_prompt_words("all") == 190` (its value at `9566d2e` under empty rules) and `clients.text_room() == 33`;
    - `preset_for("puff print") == "puff_print"`;
    - the worker's `_composite`, with `logo.composite` patched to capture its arguments, passes `"puff_print"`;
    - the hoodie snapshot is unchanged.
  - `test_sublimation_only_on_tees`:
    - `/api/questions` technique options include "sublimation" for `tee-graphic` and not for `pullover-oversized` or `jacket-bomber`;
    - with no style chosen it is offered (union), and `checked` with `jacket-bomber` + sublimation raises "invalid answer for technique".
  - `test_sublimation_never_composited` (Review Focus 5):
    1. `compile_spec` with sublimation `placeholder_then_composite` raises the exact message.
    2. `Worker._decide` on a sublimation shot's `composite` returns `("needs_person", "Sublimation is dyed into the fabric, so it can't be placed from the file. Please look.", None)`. A fake vision is called 0 times, and no step is queued.
    3. A ledgered composite entry for a sublimation shot gives `gate(...) == placed_note`.
    4. `logo` CLI `composite <img> --as-shot <sublimation shot>` exits with `error: Sublimation is dyed…`, with no file written.
  - `test_existing_techniques_unchanged`: `preset_for` equals today's map for the three old names, and `preset_for("zz") == "print"`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Run the full suite.** Expected: all pass. Task 6's word-range test still passes with the new techniques.
- [ ] **Step 5: Commit.** `feat: puff print (raised ink, own preset) and sublimation (tees, never composited)`.

### Task 8: Page drawings and builder copy; guide, skills, plugin.json and CLAUDE.md

> **Amendment (owner, 2026-12-02):** add a jersey drawing, and mention sportswear jerseys wherever the copy lists the garment kinds.

**Files:**
- Modify:
  - `studio/static/index.html`, `studio/static/app.js`;
  - `tests/test_no_garment_words.py` (add the two files);
  - `studio/guide/make-a-website-image.md`, `review-and-approve.md`, `use-a-clients-logo.md`;
  - `studio/guide.py` (`values`);
  - `plugins/csc-studio/skills/plan-shots/SKILL.md`, `generate-shots/SKILL.md`, `qa-and-repair/SKILL.md`, `verify-logos/SKILL.md`;
  - `plugins/csc-studio/.claude-plugin/plugin.json`;
  - `CLAUDE.md`;
  - `tests/test_guide.py` (add).
- Create: `tests/test_drawings_page.py`.

**Interfaces and content:**
- **`index.html`:**
  - Three new `<symbol viewBox="0 0 100 100">` drawings in the style of `#h-classic`: one filled silhouette path plus 1–3 light strokes (`rgba(255,255,255,.3–.55)`).
    - `h-boxy`: hood, wide cropped body, dropped shoulders, pocket outline;
    - `t-tee`: short sleeves, no hood, a rib-collar arc;
    - `j-jacket`: long sleeves, a collar, a centre-front line, hem and cuff bands.
  - Every `$store.studio.hoodie(...)` becomes `$store.studio.drawing(...)`.
  - The style tile shows `x-text="$store.studio.styleNote(o.id)"` under the label when there is a note.
  - The summary panel shows `preview.style_note` like `production_note`.
  - The brief placeholder becomes "e.g. navy bomber, plain, product photo".
  - Comments carry no garment words.
- **`app.js`:**
  - `HOODIES` is removed.
  - `this.styles` is stored from every `/api/questions` response.
  - `drawing(id)` returns `{ href: (this.styles[id] || {}).drawing || '#h-classic' }`, and `styleNote(id)` returns `(this.styles[id] || {}).note || ''`.
  - `ROW_LABELS.fabric = 'Fabric'`; `'fabric'` is added to `CHIP_LOWER`; `NEW_REASONS.fabric = 'because of the style you picked'`.
  - Comments are renamed ("garment drawings").
- **`studio/guide.py`:** `values()` adds `"garments.styles"`, built from `catalogues()` grouped by kind label: "Hoodies (Boxy Pullover Hoodie, …), Tees (…) and Jackets (…)".
- **Guide text:**
  - **make-a-website-image:** a "Garments" paragraph: "Studio makes {{garments.styles}}. A style with a note under it has details the factory hasn't confirmed yet; its images show only what's confirmed. Jackets and tees pick a named fabric instead of a GSM weight."
  - **review-and-approve line 12:** "an AI looks at the garment's own details (on a hoodie the drawcords, cuffs and hem, shoulder seams, pocket, hood and drape; on a tee the collar and cuffs; on a jacket the collar, trims and front closure) and, on a model, the hands."
  - **review-and-approve line 19:** "**A detail wrong** (such as the drawcords, collar, cuffs, pocket, hood, trims, hands or stray text): …", with the rest unchanged.
  - **review-and-approve line 41:** "…so colour, rib and hood match across the set" becomes "…so colour and construction match across the set".
  - **use-a-clients-logo line 3:** "on the hoodie" becomes "on the garment".
  - **read-the-checks:** add "Sublimation is dyed into the fabric, so it is never placed from the file: a fault goes to a person."
- **Skills:**
  - **plan-shots:**
    - the table row reads `garment.catalogue`, `gsm` or `fabric` from `catalogue/<id>.json` (`gsm_options` or `fabric_options`);
    - the anchor match is "catalogue, colour and weight (GSM or fabric)";
    - add "Each style's `kind` (`brand/garment_kinds.json`) supplies the recipe parts and checks; never write hoodie parts into a tee or jacket spec."
  - **generate-shots:** the anchor name is `refs/anchors/<catalogue>_<colour>_<gsm or fabric id>_<view>.png`.
  - **qa-and-repair:** the close crops are "the garment's own parts (drawcords and pocket on a hoodie; collar and cuffs on a tee; collar, closure and trims on a jacket)"; line 36 reads "cannot see construction details".
  - **verify-logos line 41:** "anything hanging in front of the fabric (drawcords, hands)".
- **`plugin.json` description:** "Cut Sew Club studio: spec, generate, QA, logo-verify, finish and export garment images (hoodies, tees, jackets) under the brand kit and budget rules. Image pipeline first; ads, social, SEO and leads to follow."
- **CLAUDE.md** (business and catalogue sections only; the owner's other wording and every rule are unchanged):
  - **Line 7:** "We make private-label heavyweight hoodies for US customers:" becomes "We make private-label heavyweight streetwear for US customers. The website lists seven lines (hoodies, tees, team sportswear, jackets, tracksuits, baggy trousers, shorts); the image pipeline covers hoodies, tees and jackets so far:".
  - **Styles:** "Hoodies: boxy pullover, pullover (classic and oversized fit) and full-zip. Tees: boxy, graphic and long sleeve. Jackets: varsity, work jacket and bomber."
  - **Fabric:** "Hoodies: 320, 380 and 450 GSM cotton-rich fleece. Tees: heavyweight cotton jersey. Jackets: melton wool (varsity), washed cotton canvas (work jacket), nylon twill (bomber)."
  - **Decoration:** add "puff print" and "sublimation (tees)".
  - **Custom-first:** "GSM" becomes "GSM or fabric".
  - **Repo structure:**
    - list the 10 catalogue files;
    - add `brand/garment_kinds.json` ("per-kind wording: nouns, parts, checks, repairs, vision words, drawing") and `brand/techniques.json` ("technique words and composite presets");
    - add `pipeline/garments.py` ("catalogue, kind, weight and technique reader").
  - **"Each `catalogue/*.json` holds":**
    - add "a `kind` (hoodie, tee or jacket)";
    - "GSM options" becomes "GSM options (hoodies) or named fabric options (tees, jackets)";
    - the construction line is prefixed "for hoodies:", with "for tees and jackets: what the website states (collar, cuffs, trims, closure, pockets)" after it;
    - add "facts the website and factory haven't confirmed stay TODO and are never prompted".
  - **Shot spec example:** `"gsm": 450` gains `(or "fabric": "<fabric option id>" for a style without GSM)`.

- [ ] **Step 1: Write the failing tests.**
  - `tests/test_drawings_page.py`:
    - `test_symbols_and_drawing_from_data`: index.html has `<symbol id="h-boxy"`, `id="t-tee"`, `id="j-jacket"` and `$store.studio.drawing(`, and no `hoodie(`; app.js has `drawing(id)` and `styleNote(id)`, and no `HOODIES`;
    - `test_fabric_labels`: app.js has `fabric: 'Fabric'`.
  - `tests/test_no_garment_words.py`: add `test_no_garment_words_in_page`, which covers `app.js` and `index.html`.
  - `tests/test_guide.py`:
    - `test_garments_listed_from_the_catalogue`: make-a-website-image renders with "Bomber Jacket" and "Boxy Tee"; monkeypatched `catalogues()` changes it; no `{{` left;
    - `test_skills_and_plugin_are_garment_neutral`: plugin.json has "hoodies, tees, jackets"; generate-shots has `<gsm or fabric id>`; plan-shots has `fabric_options`.
- [ ] **Step 2: Run them.** Expected: FAIL.
- [ ] **Step 3: Implement.**
- [ ] **Step 4: Browser walkthrough** (Playwright, stubbed paid routes, no paid calls; screenshot each):
  1. Style tiles show each drawing and the note on the bomber.
  2. Picking the bomber shows Fabric and hides Fabric weight.
  3. Switching back to Oversized shows Fabric weight again, with the leftover fabric dropped.
  4. The summary shows the style note.
- [ ] **Step 5: Run the full suite.** Expected: all pass.
- [ ] **Step 6: Commit.** `docs: garment drawings, builder copy, guide, skills, plugin and CLAUDE.md beyond hoodies`.

### Task 9: Live demo (about $0.60 at most)

**Files:** none tracked, except, if approved, `refs/anchors/jacket-bomber_navy_nylon-twill_front.png`, which is left uncommitted.

- [ ] **Step 1: Before anything is spent:**
  - run `.venv/bin/python -m pipeline.ledger` and note the month's Gemini spend;
  - list the active prompt rules with their `applies_to`. Today there is one, scoped `pullover-oversized`. Report any rule scoped `all`, `packshot`, `on_model`, `tee` or `jacket`, because it would reach these shots.
  - Note: the Claude brain on this Mac falls back to Gemini (the owner's Claude token is refused by its organisation). That is acceptable, and the brain's vision calls are ledgered.
- [ ] **Step 2: Start the studio** with `.venv/bin/python -m studio`.
  - **Stop rule:**
    - stop and report if any preview's single-run estimate exceeds $1.00;
    - stop the studio (Ctrl+C; interrupted steps are never re-run) when the demo's spend reaches $0.50.
  > Call: the $0.50 stop keeps the demo under $0.60. Expected spend is about $0.27: $0.101 + $0.134 for the two finals, plus about 2–3 cents of checks each. A premium shot's automatic chain can in principle reach about $1.2 within the CLAUDE.md limits.
- [ ] **Step 3: Bomber reference packshot** (standard tier):
  1. Website sample, Bomber Jacket, Navy, Fabric "nylon twill", Packshot front, Plain.
  2. Check the preview: standard, about $0.10, the style note shown, and a prompt with no TODO and no hoodie word.
  3. Approve & create.
  4. If the checks pass with no fault, "Approve as reference packshot", and report the new `refs/anchors/jacket-bomber_navy_nylon-twill_front.png` (uncommitted). Otherwise leave it in Review and report its checks.
- [ ] **Step 4: Boxy tee with a sample design** (premium, logo checked):
  1. Website sample, Boxy Tee, Cream, heavyweight cotton jersey, Packshot front, Design `kilnworks-kw-light` (for light garments), Technique "puff print", Left chest, 8 cm.
  2. Check the preview: premium, about $0.13, and "raised puff print" in the prompt.
  3. Approve & create.
  4. **Expected end states:**
     - **ready**, with the logo cleared;
     - **needs a person**: either a fault after its one repair, or a size-only logo fault, which goes to logo placement and stops at "No approved reference packshot to place the real logo on." (there is no tee anchor), at no extra cost.

     Do not approve or export unless Review shows Approve.
- [ ] **Step 5: Afterwards:**
  - run `.venv/bin/python -m pipeline.ledger` again;
  - run `git status --porcelain`: only the optional anchor may be new;
  - run the full suite: all pass.
- [ ] **Step 6: Report:**
  - screenshots of each step;
  - the real cost per keeper from the ledger, before and after;
  - each check's result, including colour ΔE, the logo check (text, IoU, ink, size, and `chest_cm_assumed: true` for the tee), and the visual review lines;
  - whether the brain fell back to Gemini;
  - how the puff-print render looked against the preset.

## Out of scope (later plans)

- **Plan 6:** bottoms (wide-leg sweatpants, parachute cargos, carpenter pants, mesh, fleece and nylon cargo shorts) and sets (retro nylon, tricot and fleece tracksuits; soccer, rugby and basketball kits — their jerseys are in plan 5, their shorts and full kits here). They need waist and leg logo geometry and their own `logo.scale_measure`.
- **Washes and two-colour garments:** garment-dyed and vintage washed hoodies, the graphic tee's vintage wash, garment-dyed jersey, the varsity's contrast sleeves. Colour QA needs more than one hex.
- **The jackets page's Coach jacket** (no description on the site); tonal embroidery as a named technique; lining choice (lined or unlined).
- **Factory confirmations:** tee GSM; jacket fits, shoulders, closures and collars; every TODO max size; chest widths per style.

## Self-review

- **Spec coverage:**

  | Ruling | Task |
  |---|---|
  | Kind model, `kind` field, `garment_kinds.json`, code reads the kind, grep test | 1, 2, 3, 4, 8 |
  | Hoodie kind incl. boxy pullover | 1, 6 |
  | Jacket and tee kinds and styles from the site | 6 |
  | Weight token for GSM or fabric; hoodie ids and anchors unchanged | 1, 5 |
  | Unconfirmed facts left out; builder note; `_confirm` max sizes; sleeve TODO | 6, 8 |
  | Hoodie behaviour word for word (snapshots, test-edit rule) | 1, then every task |
  | Puff print (wording, preset) and sublimation (tees, never composited) | 7 |
  | Washes deferred | Out of scope; `deferred` in Task 6 |
  | Page drawings | 8 |
  | CLAUDE.md, guide, skills, plugin.json | 8 (rules.md in 4) |
  | Live demo, ledger before and after, $1 stop, Gemini fallback noted | 9 |
  | Process notes | Global Constraints |

- **Types:** these names are spelled the same in every task that uses them:
  - `kinds`, `load_catalogue`, `catalogues`, `kind_of`, `kind_for_spec`, `kind_for_image`;
  - `construction_parts`, `checklist_tags`, `fill_words`, `logo_scale`, `construction_fill`, `code_applies`;
  - `weight_key`, `weight_options`, `weight_value`, `weight_token`;
  - `prompt_gaps`, `style_info`, `UNCONFIRMED_NOTE`;
  - `technique`, `placed_note`;
  - `recipe_for`, `ref_roles`, `segment_target`, `locate_target`, `geometry_prompt`, `preset_for`, `technique_refusal`, `drop_other_weight`.

  `find_anchor`'s third parameter is the weight token in Task 5; it is an int GSM before that, which stringifies the same way.
- **Review Focus:** each of the five lines has its test in its owning task (1, 6, 5 and 6, 6, 7).
- **Existing tests touched, and why:**
  - `tests/test_specs.py` `REF_ROLES["layout"]` (Task 2: wording moved to data);
  - possibly `CATALOGUES` in `test_every_combination_inside_word_range` (Task 6: enumeration that moved to data; only if its last assert fails).
  - `test_review.py`'s `CODES` and `test_guide.py:192` stay untouched by design.
