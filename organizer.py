"""
organizer.py — File categorization, collision handling, and move logic.

Public API
----------
  get_destination(file, config)           -> Path   Subfolder for this file
  resolve_collision(dest)                 -> Path   Safe dest that won't overwrite
  is_incomplete(file, config)             -> bool   True for .crdownload / .part etc.
  move_file(src, dest, dry_run, batch_id) -> bool   Move + log; return success flag
  sweep(folder, config, args)             -> None   Organise all files in folder once
"""

import logging
import shutil
import uuid
from pathlib import Path

import history
import image_optimizer


# ---------------------------------------------------------------------------
# Categorisation
# ---------------------------------------------------------------------------

def get_destination(file: Path, config: dict) -> Path:
    """
    Return the target *subfolder* Path for a file based on its extension.

    The subfolder is a child of the file's current parent directory so the
    organiser works on any folder, not just Downloads.

    Falls back to 'Others' when no rule matches.
    """
    ext    = file.suffix.lower()
    rules  = config.get("rules", {})
    folder = file.parent  # destination subfolders live inside the target folder

    for subfolder, extensions in rules.items():
        if ext in extensions:
            return folder / subfolder

    return folder / "Others"


def is_incomplete(file: Path, config: dict) -> bool:
    """
    Return True when the file has an extension that marks an in-progress
    download (.crdownload, .part, .tmp, etc.).
    """
    incomplete = config.get("incomplete_extensions", [])
    return file.suffix.lower() in incomplete


# ---------------------------------------------------------------------------
# Collision handling
# ---------------------------------------------------------------------------

def resolve_collision(dest: Path) -> Path:
    """
    If *dest* already exists, append _1, _2, … until we find a free name.

    Example
    -------
      report.pdf  →  report_1.pdf  →  report_2.pdf  …
    """
    if not dest.exists():
        return dest

    stem   = dest.stem
    suffix = dest.suffix
    parent = dest.parent
    counter = 1

    while True:
        candidate = parent / f"{stem}_{counter}{suffix}"
        if not candidate.exists():
            return candidate
        counter += 1


# ---------------------------------------------------------------------------
# Single-file move
# ---------------------------------------------------------------------------

def move_file(
    src: Path,
    dest_folder: Path,
    dry_run: bool,
    batch_id: str,
    compress_images: bool = False,
    config: dict | None = None,
) -> bool:
    """
    Move *src* into *dest_folder*, handling collisions and logging the move.

    Parameters
    ----------
    src             : Path   File to move.
    dest_folder     : Path   Target subfolder (will be created if missing).
    dry_run         : bool   If True, only print the planned move — touch nothing.
    batch_id        : str    UUID for this sweep; passed to history.log_move().
    compress_images : bool   If True, optimise images after moving (needs Pillow).
    config          : dict   Full config — passed to image_optimizer if needed.

    Returns
    -------
    bool  True on success (or dry-run), False on failure.
    """
    dest = resolve_collision(dest_folder / src.name)

    if dry_run:
        tag = "  + compress" if compress_images and image_optimizer.should_optimize(src) else ""
        print(f"  [DRY-RUN]  {src.name}  →  {dest_folder.name}/{dest.name}{tag}")
        return True

    try:
        dest_folder.mkdir(parents=True, exist_ok=True)
        shutil.move(str(src), str(dest))
        history.log_move(batch_id, src, dest)
        logging.info("Moved  %-40s  →  %s", src.name, dest_folder.name)

        # Optimise in-place after the move so the original is never touched
        if config is not None:
            image_optimizer.optimize_if_needed(dest, config, compress_images)

        return True

    except PermissionError:
        logging.warning("SKIP  %s  — file is locked / in use.", src.name)
        return False
    except FileNotFoundError:
        logging.warning("SKIP  %s  — file disappeared before move.", src.name)
        return False
    except Exception as exc:
        logging.error("ERROR moving %s: %s", src.name, exc)
        return False


# ---------------------------------------------------------------------------
# One-time sweep
# ---------------------------------------------------------------------------

def sweep(folder: Path, config: dict, args) -> None:
    """
    Iterate over every file directly inside *folder* and move each one into
    the appropriate subfolder according to the extension rules in *config*.

    Skips:
      - Subdirectories (we only move loose files in the root of the folder).
      - Incomplete downloads (.crdownload, .part, .tmp).
      - Files already inside a managed subfolder (avoids re-organising).

    Parameters
    ----------
    folder : Path   The folder to sweep (e.g. Downloads).
    config : dict   Loaded config.json content.
    args          : argparse.Namespace with .dry_run flag.
    """
    history.init_db()
    batch_id = str(uuid.uuid4())

    managed_subfolders = set(config.get("rules", {}).keys()) | {"Others"}

    files = [
        f for f in folder.iterdir()
        if f.is_file() and f.parent.name not in managed_subfolders
    ]

    if not files:
        logging.info("Nothing to organise in %s", folder)
        return

    logging.info("Sweeping %d file(s)  |  batch %s", len(files), batch_id)

    moved   = 0
    skipped = 0

    for file in sorted(files):
        # Skip active downloads
        if is_incomplete(file, config):
            logging.debug("SKIP (incomplete): %s", file.name)
            skipped += 1
            continue

        dest_folder = get_destination(file, config)

        # Skip files already in the right place (edge case)
        if dest_folder == folder:
            logging.debug("SKIP (already in root): %s", file.name)
            skipped += 1
            continue

        success = move_file(
            file, dest_folder, args.dry_run, batch_id,
            compress_images=getattr(args, "compress_images", False),
            config=config,
        )
        if success:
            moved += 1
        else:
            skipped += 1

    # Summary
    if args.dry_run:
        print(f"\n[DRY-RUN] Would move {moved} file(s).  Skipped {skipped}.")
    else:
        logging.info("Sweep done — moved: %d  |  skipped: %d", moved, skipped)
