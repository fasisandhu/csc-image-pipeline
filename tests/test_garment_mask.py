"""The garment mask keeps a light garment whose colour sits close to the studio backdrop.

Live demo, 2026-12-02: a cream boxy tee (#EDE6D6, ΔE76 9.9 from the light grey backdrop) lost its lit upper half to
the background test (fixed threshold 10), which was intersected with the whole vision outline. The colour check then
measured only the shadowed lower half (a false colour_drift), and the free colour correction brightened patches of the
tee. The background test may trim the outline's edge, where vision overshoots onto the backdrop, but never its inside.
"""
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
OVERSHOOT = 6  # vision outline reaches this far onto the backdrop on every side


class _FakeVision:
    name, model = "gemini", "fake-vision"
    polygons: list = []

    def estimate(self):
        return 0.0

    def segment(self, image, target):
        return SimpleNamespace(data=[{"polygon": p} for p in _FakeVision.polygons])


def _packshot(tmp_path, colour, name):
    """The garment lit from above: full colour at the top, 14% darker at the hem, on a flat backdrop."""
    img = np.full((H, W, 3), BACKDROP, float)
    shade = np.linspace(1.0, 0.86, Y1 - Y0)[:, None, None]
    img[Y0:Y1, X0:X1] = colour * shade
    path = tmp_path / f"zz-test-{name}.png"
    Image.fromarray(img.clip(0, 255).astype(np.uint8)).save(path)
    return path


@pytest.fixture
def fake_vision(monkeypatch, tmp_path):
    monkeypatch.setattr(qa, "MASK_CACHE", tmp_path / "masks")
    monkeypatch.setattr(ledger, "logged_call", lambda base, estimate, fn: fn())
    monkeypatch.setattr(garments, "kind_for_image", lambda image: garments.kind_of({"kind": "tee"}))
    monkeypatch.setattr(vision_mod, "GeminiVision", _FakeVision)
    o = OVERSHOOT
    _FakeVision.polygons = [[[X0 - o, Y0 - o], [X1 + o, Y0 - o], [X1 + o, Y1 + o], [X0 - o, Y1 + o]]]


def _garment_and_overshoot(mask):
    inside = np.zeros((H, W), bool)
    inside[Y0:Y1, X0:X1] = True
    ring = np.zeros((H, W), bool)
    o = OVERSHOOT
    ring[Y0 - o:Y1 + o, X0 - o:X1 + o] = True
    ring &= ~inside
    return (mask[inside] > 0).mean(), (mask[ring] > 0).mean()


@pytest.mark.parametrize("colour,name", [(CREAM, "cream"), (NAVY, "navy")])
def test_mask_keeps_the_garment_and_trims_the_outline_overshoot(fake_vision, tmp_path, colour, name):
    mask, source = qa.garment_mask(_packshot(tmp_path, colour, name), on_model=False)
    covered, overshoot = _garment_and_overshoot(mask)
    assert source == "vision"
    assert covered > 0.9, f"{name}: the mask lost {1 - covered:.0%} of the garment"
    assert overshoot < 0.1, f"{name}: the mask kept {overshoot:.0%} of the outline's overshoot onto the backdrop"


def test_a_cream_render_at_its_hex_passes_the_colour_check(fake_vision, tmp_path):
    flat = np.full((H, W, 3), BACKDROP, np.uint8)
    flat[Y0:Y1, X0:X1] = CREAM.astype(np.uint8)
    path = tmp_path / "zz-test-cream-flat.png"
    Image.fromarray(flat).save(path)
    res = qa.colour_check(path, "#EDE6D6", on_model=False)
    assert res["de2000"] < 1.0, res
    assert res["mask_fraction"] > 0.9 * (Y1 - Y0) * (X1 - X0) / (H * W), res
