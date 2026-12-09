"""
image_optimizer.py — Strip EXIF metadata and optionally resize/compress images.

Activated only when the user passes --compress-images.

What it does
------------
1. Opens the image with Pillow.
2. Strips ALL EXIF metadata (privacy + smaller file size).
3. If the image width exceeds `image_max_width` from config (default 1920 px),
   it is downscaled proportionally using high-quality Lanczos resampling.
4. Saves back to the same path at the configured JPEG/PNG quality (default 85).
5. Reports original vs. new file size so the user can see the saving.

Supported formats : JPEG (.jpg / .jpeg) and PNG (.png)
PNG note          : PNG is lossless; quality setting has no effect on PNGs —
                    only EXIF stripping and resize apply.

Public API
----------
  should_optimize(file)          -> bool   Quick extension check
  optimize(file, config)         -> None   Compress/strip in-place
  optimize_if_needed(file, config, enabled) -> None  Guard wrapper used by organizer
"""

import logging
from pathlib import Path

# Pillow is an optional dependency — give a clear message if missing
try:
    from PIL import Image, UnidentifiedImageError
    _PILLOW_AVAILABLE = True
except ImportError:
    _PILLOW_AVAILABLE = False


# Extensions this module handles
_SUPPORTED: set[str] = {".jpg", ".jpeg", ".png"}


# ---------------------------------------------------------------------------
# Public helpers
# ---------------------------------------------------------------------------

def should_optimize(file: Path) -> bool:
    """Return True if the file is an image type we can optimise."""
    return file.suffix.lower() in _SUPPORTED


def optimize_if_needed(file: Path, config: dict, enabled: bool) -> None:
    """
    Convenience wrapper called by organizer — only acts when all three are true:
      1. --compress-images flag is set (enabled=True)
      2. Pillow is installed
      3. The file is a supported image type
    """
    if not enabled:
        return
    if not _PILLOW_AVAILABLE:
        logging.warning(
            "Pillow is not installed — skipping image optimisation. "
            "Run:  pip install Pillow"
        )
        return
    if not should_optimize(file):
        return

    optimize(file, config)


def optimize(file: Path, config: dict) -> None:
    """
    Strip EXIF and compress/resize *file* in-place.

    Parameters
    ----------
    file   : Path   Image file to process (must exist).
    config : dict   Loaded config.json — reads image_max_width, image_quality.
    """
    max_width: int = config.get("image_max_width", 1920)
    quality:   int = config.get("image_quality",   85)

    original_size = file.stat().st_size

    try:
        with Image.open(file) as img:
            fmt = img.format  # "JPEG" or "PNG"

            # --- Convert palette/RGBA modes to RGB for JPEG saves ---
            if fmt == "JPEG" and img.mode not in ("RGB", "L"):
                img = img.convert("RGB")

            # --- Strip EXIF by rebuilding image data without metadata ---
            # Creating a new image from the pixel data drops all metadata.
            clean = Image.new(img.mode, img.size)
            clean.putdata(list(img.getdata()))

            # --- Resize if wider than max_width ---
            if clean.width > max_width:
                ratio      = max_width / clean.width
                new_height = int(clean.height * ratio)
                clean      = clean.resize(
                    (max_width, new_height),
                    Image.Resampling.LANCZOS,
                )
                logging.debug(
                    "Resized  %s  →  %dx%d",
                    file.name, max_width, new_height,
                )

            # --- Save back to the same path ---
            save_kwargs: dict = {}
            if fmt == "JPEG":
                save_kwargs = {"quality": quality, "optimize": True}

            clean.save(file, format=fmt, **save_kwargs)

    except UnidentifiedImageError:
        logging.warning("Cannot read image (corrupt or unsupported): %s", file.name)
        return
    except PermissionError:
        logging.warning("Permission denied optimising: %s", file.name)
        return
    except Exception as exc:
        logging.error("Error optimising %s: %s", file.name, exc)
        return

    new_size = file.stat().st_size
    saved_kb = (original_size - new_size) / 1024
    pct      = (1 - new_size / original_size) * 100 if original_size else 0

    logging.info(
        "Optimised  %-38s  %.1f KB → %.1f KB  (saved %.0f%%)",
        file.name,
        original_size / 1024,
        new_size / 1024,
        pct,
    )
    if saved_kb < 0:
        # Can happen with PNGs that were already well-compressed
        logging.debug("Note: file grew slightly after optimisation (already optimal).")
