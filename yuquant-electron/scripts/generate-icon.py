#!/usr/bin/env python3
"""Generate the 启行智研 app icon set from design/icon-source.jpg.

The source file is the approved brand artwork (red square + white 研). This script
only cleans up and re-renders that artwork: it never redraws or replaces the glyph.

Outputs (all under resources/):
  icon.png   1024x1024 RGBA master (also used for Linux and extraResources)
  icon.icns  macOS iconset generated with iconutil
  icon.ico   Windows multi-size icon (16..256)

Usage: python3 scripts/generate-icon.py
Dependencies: Pillow, numpy, macOS iconutil.
"""
from __future__ import annotations

import shutil
import subprocess
import sys
from pathlib import Path

import numpy as np
from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent
SOURCE = ROOT / "design" / "icon-source.jpg"
RESOURCES = ROOT / "resources"
PUBLIC = ROOT / "public"
TMP = ROOT / "tmp" / "icon-build"

SIZE = 1024
SS = 2  # supersampling factor for smooth rounded corners and gradient edges

# Keep the brand crimson (#A60112 family) with a gentle top-left light falloff.
BG_TOP_LEFT = np.array([188.0, 12.0, 30.0])
BG_BOTTOM_RIGHT = np.array([139.0, 0.0, 15.0])
BG_HIGHLIGHT = np.array([255.0, 76.0, 90.0])


def extract_glyph_mask() -> Image.Image:
    """Return a tightly-cropped antialiased mask of the white 研 artwork."""
    rgb = np.asarray(Image.open(SOURCE).convert("RGB"), dtype=np.float32)
    # The background is saturated red (G/B near zero), the glyph is near-white.
    # min(G, B) gives a clean luminance signal with negligible red-channel bleed.
    whiteness = np.minimum(rgb[..., 1], rgb[..., 2])
    alpha = np.clip((whiteness - 36.0) / (238.0 - 36.0), 0.0, 1.0)
    # Remove JPEG ringing in the background and snap opaque interiors.
    alpha[alpha < 0.06] = 0.0
    alpha[alpha > 0.94] = 1.0
    mask = Image.fromarray(np.uint8(alpha * 255.0 + 0.5), "L")
    bbox = mask.point(lambda v: 255 if v > 128 else 0).getbbox()
    if bbox is None:
        raise RuntimeError(f"No white glyph found in {SOURCE}")
    pad = 10
    x0, y0, x1, y1 = bbox
    box = (max(0, x0 - pad), max(0, y0 - pad), min(mask.width, x1 + pad), min(mask.height, y1 + pad))
    return mask.crop(box)


def rounded_mask(size: int, box: tuple[int, int, int, int], radius: int) -> Image.Image:
    mask = Image.new("L", (size, size), 0)
    ImageDraw.Draw(mask).rounded_rectangle(box, radius=radius, fill=255)
    return mask


def build_master(glyph_mask: Image.Image) -> Image.Image:
    n = SIZE * SS
    inset = 56 * SS
    tile = n - inset * 2
    radius = round(tile * 0.224)
    box = (inset, inset, n - inset, n - inset)

    # Soft drop shadow in the transparent margin, in the style of modern app icons.
    shadow_mask = Image.new("L", (n, n), 0)
    ImageDraw.Draw(shadow_mask).rounded_rectangle(
        (inset, inset + 14 * SS, n - inset, n - inset + 14 * SS), radius=radius, fill=255
    )
    shadow_mask = shadow_mask.filter(ImageFilter.GaussianBlur(22 * SS))
    shadow_mask = shadow_mask.point(lambda v: round(v * 0.30))

    # Gradient field limited to the rounded-square tile.
    yy, xx = np.mgrid[0:n, 0:n].astype(np.float32)
    tx = np.clip((xx - inset) / tile, 0.0, 1.0)
    ty = np.clip((yy - inset) / tile, 0.0, 1.0)
    t = 0.56 * tx + 0.44 * ty
    field = BG_TOP_LEFT[None, None, :] * (1.0 - t[..., None]) + BG_BOTTOM_RIGHT[None, None, :] * t[..., None]

    # Warm glow in the upper-left, like light falling across lacquer.
    dx = (tx - 0.26) / 0.72
    dy = (ty - 0.18) / 0.62
    glow = np.clip(1.0 - np.sqrt(dx * dx + dy * dy), 0.0, 1.0) ** 2 * 0.16
    field = field * (1.0 - glow[..., None]) + BG_HIGHLIGHT[None, None, :] * glow[..., None]

    # Very gentle lower-edge falloff keeps the tile planted on light backgrounds.
    vignette = np.clip((ty - 0.72) / 0.28, 0.0, 1.0) * 0.06
    field = field * (1.0 - vignette[..., None])

    field = np.uint8(np.clip(field + 0.5, 0, 255))
    tile_rgba = Image.fromarray(field, "RGB").convert("RGBA")
    tile_alpha = rounded_mask(n, box, radius)
    tile_rgba.putalpha(tile_alpha)

    canvas = Image.new("RGBA", (n, n), (0, 0, 0, 0))
    canvas.alpha_composite(Image.merge("RGBA", (
        Image.new("L", (n, n), 0),
        Image.new("L", (n, n), 0),
        Image.new("L", (n, n), 0),
        shadow_mask,
    )))
    canvas.alpha_composite(tile_rgba)

    # Hairline inner highlight (top-left brighter, bottom-right subtler).
    ring_outer = tile_alpha
    ring_inner = rounded_mask(n, (inset + 3 * SS, inset + 3 * SS, n - inset - 3 * SS, n - inset - 3 * SS), max(1, radius - 3 * SS))
    ring = np.asarray(ring_outer, dtype=np.int16) - np.asarray(ring_inner, dtype=np.int16)
    ring_a = np.clip(ring, 0, 255).astype(np.float32) / 255.0
    ring_a *= (0.12 + 0.06 * (1.0 - (tx + ty) / 2.0))
    ring_rgba = Image.new("RGBA", (n, n), (255, 255, 255, 0))
    ring_rgba.putalpha(Image.fromarray(np.uint8(ring_a * 255.0 + 0.5), "L"))
    canvas.alpha_composite(ring_rgba)

    # White 研, extracted verbatim from the approved source, sized to ~72% of the tile width.
    target_w = round(660 * SS)
    target_h = round(target_w * glyph_mask.height / glyph_mask.width)
    glyph = glyph_mask.resize((target_w, target_h), Image.Resampling.LANCZOS)
    gx = (n - target_w) // 2
    gy = (n - target_h) // 2 - 5 * SS  # optical, not geometric, centering

    glyph_shadow = Image.new("L", (n, n), 0)
    glyph_shadow.paste(glyph, (gx, gy + 6 * SS))
    glyph_shadow = glyph_shadow.filter(ImageFilter.GaussianBlur(5 * SS)).point(lambda v: round(v * 0.24))
    shadow_rgba = Image.new("RGBA", (n, n), (20, 0, 4, 0))
    shadow_rgba.putalpha(glyph_shadow)
    canvas.alpha_composite(shadow_rgba)

    glyph_layer = Image.new("RGBA", (n, n), (255, 255, 255, 0))
    glyph_layer.putalpha(Image.new("L", (n, n), 0))
    glyph_alpha = Image.new("L", (n, n), 0)
    glyph_alpha.paste(glyph, (gx, gy))
    glyph_layer.putalpha(glyph_alpha)
    canvas.alpha_composite(glyph_layer)

    return canvas.resize((SIZE, SIZE), Image.Resampling.LANCZOS)


def write_icns(master: Image.Image) -> None:
    if shutil.which("iconutil") is None:
        raise RuntimeError("iconutil not found (macOS is required to regenerate icon.icns)")
    iconset = TMP / "icon.iconset"
    if iconset.exists():
        shutil.rmtree(iconset)
    iconset.mkdir(parents=True)
    mapping = {
        "icon_16x16.png": 16,
        "icon_16x16@2x.png": 32,
        "icon_32x32.png": 32,
        "icon_32x32@2x.png": 64,
        "icon_128x128.png": 128,
        "icon_128x128@2x.png": 256,
        "icon_256x256.png": 256,
        "icon_256x256@2x.png": 512,
        "icon_512x512.png": 512,
        "icon_512x512@2x.png": 1024,
    }
    for name, px in mapping.items():
        master.resize((px, px), Image.Resampling.LANCZOS).save(iconset / name, optimize=True)
    subprocess.run(["iconutil", "-c", "icns", str(iconset), "-o", str(RESOURCES / "icon.icns")], check=True)


def main() -> None:
    if not SOURCE.exists():
        raise SystemExit(f"Missing source image: {SOURCE}")
    RESOURCES.mkdir(parents=True, exist_ok=True)
    TMP.mkdir(parents=True, exist_ok=True)

    master = build_master(extract_glyph_mask())
    master.save(RESOURCES / "icon.png", optimize=True)
    master.save(RESOURCES / "icon.ico", format="ICO", sizes=[(16, 16), (24, 24), (32, 32), (48, 48), (64, 64), (128, 128), (256, 256)])
    write_icns(master)

    # Same master for Vite's public directory (boot splash + favicon).
    PUBLIC.mkdir(parents=True, exist_ok=True)
    master.save(PUBLIC / "icon.png", optimize=True)

    # Save a small preview artifact for review (light and dark backgrounds).
    preview = Image.new("RGB", (1080, 620), "#f4f5f7")
    light = Image.new("RGB", (540, 620), "#f4f5f7")
    dark = Image.new("RGB", (540, 620), "#18191c")
    big = master.resize((400, 400), Image.Resampling.LANCZOS)
    light.paste(big, (70, 96), big)
    dark.paste(big, (70, 96), big)
    preview.paste(light, (0, 0))
    preview.paste(dark, (540, 0))
    assets = ROOT.parent / "docs" / "assets"
    assets.mkdir(parents=True, exist_ok=True)
    preview.save(assets / "icon-preview.png", optimize=True)

    print("Generated:")
    for p in [RESOURCES / "icon.png", RESOURCES / "icon.ico", RESOURCES / "icon.icns", PUBLIC / "icon.png", assets / "icon-preview.png"]:
        print(f"  {p}  ({p.stat().st_size} bytes)")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:  # noqa: BLE001 - CLI surface for build tooling
        print(f"icon generation failed: {exc}", file=sys.stderr)
        raise
