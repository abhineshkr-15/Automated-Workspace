"""
main.py — Entry point for the Automated Workspace & Downloads Organizer.

Usage examples:
    python main.py --once
    python main.py --watch
    python main.py --once --dry-run
    python main.py --once --compress-images
    python main.py --undo
    python main.py --once --log-file organizer.log
"""

import argparse
import json
import logging
import sys
from pathlib import Path

import organizer
import history
import watcher


# ---------------------------------------------------------------------------
# Logging setup  (console + optional rotating file)
# ---------------------------------------------------------------------------

def setup_logging(verbose: bool = False, log_file: Path | None = None) -> None:
    """
    Configure the root logger.

    Always writes INFO (or DEBUG with --verbose) to stdout.
    When log_file is given, also writes to a rotating file (max 1 MB, 3 backups).
    """
    level = logging.DEBUG if verbose else logging.INFO

    fmt     = "%(asctime)s  %(levelname)-8s  %(message)s"
    datefmt = "%Y-%m-%d %H:%M:%S"

    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stdout)]

    if log_file:
        from logging.handlers import RotatingFileHandler
        file_handler = RotatingFileHandler(
            log_file,
            maxBytes=1 * 1024 * 1024,   # 1 MB per file
            backupCount=3,
            encoding="utf-8",
        )
        file_handler.setFormatter(logging.Formatter(fmt, datefmt))
        handlers.append(file_handler)

    logging.basicConfig(format=fmt, datefmt=datefmt, level=level, handlers=handlers)

    if log_file:
        logging.debug("Logging to file: %s", log_file)


# ---------------------------------------------------------------------------
# Config loader
# ---------------------------------------------------------------------------

CONFIG_PATH = Path(__file__).parent / "config.json"


def load_config(path: Path = CONFIG_PATH) -> dict:
    """Load and return the JSON config file as a dictionary."""
    if not path.exists():
        logging.error("config.json not found at %s", path)
        sys.exit(1)
    with path.open("r", encoding="utf-8") as fh:
        return json.load(fh)


# ---------------------------------------------------------------------------
# CLI argument parser
# ---------------------------------------------------------------------------

def build_parser() -> argparse.ArgumentParser:
    """Define and return the CLI argument parser."""
    parser = argparse.ArgumentParser(
        prog="organizer",
        description="Automatically organize your Downloads folder (or any folder).",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python main.py --once                    Organize existing files and exit
  python main.py --watch                   Watch folder in real time
  python main.py --once --dry-run          Preview moves without touching files
  python main.py --once --compress-images  Also strip/compress images
  python main.py --undo                    Undo the last batch of moves
        """,
    )

    # --- Mode (mutually exclusive: must pick exactly one) ---
    mode_group = parser.add_mutually_exclusive_group(required=True)
    mode_group.add_argument(
        "--once",
        action="store_true",
        help="Organize existing files in the target folder and exit.",
    )
    mode_group.add_argument(
        "--watch",
        action="store_true",
        help="Monitor the target folder in real time using watchdog.",
    )
    mode_group.add_argument(
        "--undo",
        action="store_true",
        help="Restore files moved in the most recent batch.",
    )

    # --- Options ---
    parser.add_argument(
        "--folder",
        type=Path,
        default=None,
        help="Target folder to organize. Defaults to the user's Downloads folder.",
    )
    parser.add_argument(
        "--dry-run",
        action="store_true",
        help="Print planned moves to console without moving any files.",
    )
    parser.add_argument(
        "--compress-images",
        action="store_true",
        help="Strip EXIF data and compress large images (requires Pillow).",
    )
    parser.add_argument(
        "--verbose",
        action="store_true",
        help="Enable DEBUG-level logging output.",
    )
    parser.add_argument(
        "--log-file",
        type=Path,
        default=None,
        metavar="PATH",
        help="Also write logs to this file (rotating, max 1 MB). "
             "Example: --log-file organizer.log",
    )

    return parser


# ---------------------------------------------------------------------------
# Folder resolution
# ---------------------------------------------------------------------------

def resolve_target_folder(args_folder: Path | None, config: dict) -> Path:
    """
    Determine the folder to organize.
    Priority: CLI --folder > config.json watch_folder > Windows Downloads default.
    """
    if args_folder:
        folder = args_folder.expanduser().resolve()
    elif config.get("watch_folder"):
        folder = Path(config["watch_folder"]).expanduser().resolve()
    else:
        folder = Path.home() / "Downloads"

    if not folder.exists():
        logging.error("Target folder does not exist: %s", folder)
        sys.exit(1)
    if not folder.is_dir():
        logging.error("Target path is not a directory: %s", folder)
        sys.exit(1)

    return folder


# ---------------------------------------------------------------------------
# Main entry point
# ---------------------------------------------------------------------------

def main() -> None:
    parser = build_parser()
    args = parser.parse_args()

    setup_logging(verbose=args.verbose, log_file=args.log_file)
    config = load_config()

    logging.debug("Python organizer starting up.")

    # Undo mode doesn't need a folder
    if args.undo:
        logging.info("UNDO mode — restoring last batch of moves.")
        history.undo_last_batch()
        return

    target_folder = resolve_target_folder(args.folder, config)
    logging.info("Target folder : %s", target_folder)

    flags = []
    if args.dry_run:        flags.append("dry-run")
    if args.compress_images: flags.append("compress-images")
    if args.verbose:        flags.append("verbose")
    if args.log_file:       flags.append(f"log→{args.log_file}")
    if flags:
        logging.info("Flags         : %s", "  ".join(flags))

    # --- Dispatch to mode ---
    if args.once:
        logging.info("Mode          : ONE-TIME sweep")
        organizer.sweep(target_folder, config, args)

    elif args.watch:
        logging.info("Mode          : REAL-TIME watch  (press Ctrl+C to stop)")
        watcher.start(target_folder, config, args)


if __name__ == "__main__":
    main()
