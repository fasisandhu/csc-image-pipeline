"""The garment mask keeps a light garment whose colour sits close to the studio backdrop.

Live demo, 2026-12-02: a cream boxy tee (#EDE6D6, ΔE76 9.9 from the light grey backdrop) lost its lit upper half to
the background test (fixed threshold 10). The colour check then measured only the shadowed lower half (a false
colour_drift), and the free colour correction brightened patches of the tee. The backdrop test now adapts to the
garment: halfway between the backdrop and the garment's median colour, capped at the old 10, so a dark garment is
trimmed exactly as before.
"""
import json
from types import SimpleNamespace

import numpy as np
import pytest
from PIL import Image

from pipeline import garments, ledger, qa
from pipeline.providers import vision as vision_mod

H, W = 400, 320
BACKDROP = (218, 218, 218)  # light studio grey, L* about 87
CREAM = np.array((237, 230, 214), float)  # palette "Cream" #EDE6D6
NAVY = np.array((31, 42, 68), float)  # palette "Navy" #1F2A44
Y0, Y1, X0, X1 = 60, 340, 60, 260  # the garment, a plain rectangle
GAP = (150, 210, 130, 190)  # y0, y1, x0, x1: backdrop showing through inside the outline (an arm on a hip)


class _FakeVision:
    name, model = "gemini", "fake-vision"
    polygons: list = []
    calls = 0

    def estimate(self):
        return 0.0

    def segment(self, image, target):
        _FakeVision.calls += 1
        return SimpleNamespace(data=[{"polygon": p} for p in _FakeVision.polygons])


def _rect(x0, y0, x1, y1):
    return [[x0, y0], [x1, y0], [x1, y1], [x0, y1]]


def _outline(overshoot):
    o = overshoot
    return [_rect(X0 - o, Y0 - o, X1 + o, Y1 + o)]


def _packshot(tmp_path, colour, name, gap=False):
    """The garment lit from above: full colour at the top, 14% darker at the hem, on a flat backdrop."""
    img = np.full((H, W, 3), BACKDROP, float)
    shade = np.linspace(1.0, 0.86, Y1 - Y0)[:, None, None]
    img[Y0:Y1, X0:X1] = colour * shade
    if gap:
        y0, y1, x0, x1 = GAP
        img[y0:y1, x0:x1] = BACKDROP
    path = tmp_path / f"zz-test-{name}.png"
    Image.fromarray(img.clip(0, 255).astype(np.uint8)).save(path)
    return path


@pytest.fixture
def fake_vision(monkeypatch, tmp_path):
    monkeypatch.setattr(qa, "MASK_CACHE", tmp_path / "masks")
    monkeypatch.setattr(ledger, "logged_call", lambda base, estimate, fn: fn())
    monkeypatch.setattr(garments, "kind_for_image", lambda image: garments.kind_of({"kind": "tee"}))
    monkeypatch.setattr(vision_mod, "GeminiVision", _FakeVision)
    _FakeVision.polygons = _outline(6)
    _FakeVision.calls = 0


def _share(mask, region):
    return (mask[region] > 0).mean()


def _regions(overshoot, gap=False):
    garment = np.zeros((H, W), bool)
    garment[Y0:Y1, X0:X1] = True
    hole = np.zeros((H, W), bool)
    if gap:
        y0, y1, x0, x1 = GAP
        hole[y0:y1, x0:x1] = True
        garment &= ~hole
    ring = np.zeros((H, W), bool)
    o = overshoot
    ring[Y0 - o:Y1 + o, X0 - o:X1 + o] = True
    ring[Y0:Y1, X0:X1] = False
    return garment, ring, hole


@pytest.mark.parametrize("colour,name", [(CREAM, "cream"), (NAVY, "navy")])
@pytest.mark.parametrize("overshoot", [6, 30])  # 30 px is wider than OUTLINE_EDGE (9 px here)
def test_mask_keeps_the_garment_and_trims_the_outline_overshoot(fake_vision, tmp_path, colour, name, overshoot):
    _FakeVision.polygons = _outline(overshoot)
    mask, source = qa.garment_mask(_packshot(tmp_path, colour, f"{name}-{overshoot}"), on_model=False)
    garment, ring, _ = _regions(overshoot)
    assert source == "vision"
    assert _share(mask, garment) > 0.9, f"{name}: the mask lost {1 - _share(mask, garment):.0%} of the garment"
    assert _share(mask, ring) < 0.1, f"{name}: the mask kept {_share(mask, ring):.0%} of the overshoot"


@pytest.mark.parametrize("colour,name", [(CREAM, "cream"), (NAVY, "navy")])
def test_backdrop_enclosed_by_the_outline_is_left_out(fake_vision, tmp_path, colour, name):
    mask, _ = qa.garment_mask(_packshot(tmp_path, colour, f"{name}-gap", gap=True), on_model=False)
    garment, _, hole = _regions(6, gap=True)
    assert _share(mask, garment) > 0.9
    assert _share(mask, hole) < 0.1, f"{name}: the mask kept {_share(mask, hole):.0%} of the enclosed backdrop"


def test_a_cream_garment_outlined_in_two_parts_is_whole(fake_vision, tmp_path):
    """Body and sleeve come back as separate outlines that meet with a hairline gap."""
    _FakeVision.polygons = [_rect(X0 - 6, Y0 - 6, 160, Y1 + 6), _rect(163, Y0 - 6, X1 + 6, Y1 + 6)]
    mask, _ = qa.garment_mask(_packshot(tmp_path, CREAM, "cream-parts"), on_model=False)
    garment, _, _ = _regions(6)
    assert _share(mask, garment) > 0.9


def test_a_cream_render_at_its_hex_passes_the_colour_check(fake_vision, tmp_path):
    flat = np.full((H, W, 3), BACKDROP, np.uint8)
    flat[Y0:Y1, X0:X1] = CREAM.astype(np.uint8)
    path = tmp_path / "zz-test-cream-flat.png"
    Image.fromarray(flat).save(path)
    res = qa.colour_check(path, "#EDE6D6", on_model=False)
    assert res["result"] == "pass", res
    assert res["de2000"] < 1.0, res
    assert res["mask_fraction"] > 0.9 * (Y1 - Y0) * (X1 - X0) / (H * W), res


def test_the_outline_is_cached_and_an_old_cut_mask_is_ignored(fake_vision, tmp_path):
    """The cache holds the outline (the paid part), so a re-check spends nothing and is cut by the current rule; a
    finished mask cached by the old rule is never read back."""
    image = _packshot(tmp_path, CREAM, "cream-cache")
    qa.MASK_CACHE.mkdir(parents=True)
    Image.new("L", (W, H), 0).save(qa.MASK_CACHE / f"{image.stem}.png")  # an old, wrongly cut mask
    first, source = qa.garment_mask(image, on_model=False)
    assert source == "vision" and _FakeVision.calls == 1
    assert json.loads(qa.mask_cache(image).read_text())["polygons"] == _outline(6)
    again, source = qa.garment_mask(image, on_model=False)
    assert source == "vision (cached)" and _FakeVision.calls == 1
    assert np.array_equal(first, again)


def test_a_close_up_whose_frame_is_all_fabric_measures_the_fabric(fake_vision, tmp_path):
    """decoration-closeup (brand/recipes.json): the fabric fills the frame, so the image border is the garment, not a
    backdrop. The outline is trusted, and the colour check reads the fabric around the decoration."""
    rng = np.random.default_rng(7)
    img = NAVY + rng.normal(0, 2.5, (H, W, 3)) + np.linspace(-4, 4, W)[None, :, None]  # knit grain, soft light falloff
    yy, xx = np.mgrid[:H, :W]
    img[(yy - H / 2) ** 2 + (xx - W / 2) ** 2 < 55 ** 2] = CREAM  # the decoration, about 7% of the frame
    path = tmp_path / "zz-test-navy-closeup.png"
    Image.fromarray(img.clip(0, 255).astype(np.uint8)).save(path)
    _FakeVision.polygons = [_rect(0, 0, W - 1, H - 1)]
    res = qa.colour_check(path, "#1F2A44", on_model=False)
    assert res["result"] == "pass", res
    assert res["mask_fraction"] > 0.85, res


def test_a_near_white_garment_on_a_light_backdrop_is_whole(fake_vision, tmp_path):
    mask, _ = qa.garment_mask(_packshot(tmp_path, np.array((244, 244, 244), float), "near-white"), on_model=False)
    garment, ring, _ = _regions(6)
    assert _share(mask, garment) > 0.9


def test_an_empty_outline_is_not_cached(fake_vision, tmp_path):
    """Vision found nothing: the check fails on a too-small mask, and the next check asks vision again."""
    _FakeVision.polygons = []
    image = _packshot(tmp_path, NAVY, "navy-empty")
    assert qa.colour_check(image, "#1F2A44", on_model=False)["reason"] == "garment mask too small"
    assert not qa.mask_cache(image).exists()
