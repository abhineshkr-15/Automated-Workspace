"""
watcher.py — Real-time folder monitoring via watchdog.

How it works
------------
1.  A watchdog Observer watches the target folder (non-recursive — top level only).
2.  DownloadEventHandler fires on every file creation or modification event.
3.  Before acting, the handler waits up to SETTLE_TIMEOUT seconds for the file
    size to stop changing (catches slow/large downloads still being written).
4.  Incomplete-extension files (.crdownload, .part, .tmp) are skipped outright;
    the browser renames them to their real extension when the download finishes,
    which triggers a fresh event that the handler then processes normally.
5.  Each event gets its own single-item batch UUID so each move is independently
    undoable via  python main.py --undo.

Public API
----------
  start(folder, config, args) -> None   Block until Ctrl+C, then clean up.
"""

import logging
import time
import uuid
from pathlib import Path

from watchdog.events import FileSystemEventHandler, FileSystemEvent
from watchdog.observers import Observer

import organizer
import history

# How long (seconds) to wait between size checks before treating a file as stable
SETTLE_INTERVAL: float = 1.0
# Maximum total seconds to wait for a file to finish being written
SETTLE_TIMEOUT: float = 30.0


# ---------------------------------------------------------------------------
# Event handler
# ---------------------------------------------------------------------------

class DownloadEventHandler(FileSystemEventHandler):
    """
    Handles file-created and file-modified events in the watched folder.

    Parameters
    ----------
    folder  : Path              Root folder being watched.
    config  : dict              Loaded config.json content.
    dry_run : bool              If True, print planned moves without acting.
    """

    def __init__(self, folder: Path, config: dict, dry_run: bool, compress_images: bool = False) -> None:
        super().__init__()
        self.folder          = folder
        self.config          = config
        self.dry_run         = dry_run
        self.compress_images = compress_images

        # Track files currently being processed to avoid duplicate triggers
        self._in_progress: set[str] = set()

    # watchdog calls this for both created and modified events
    def on_created(self, event: FileSystemEvent) -> None:
        self._handle(event)

    def on_modified(self, event: FileSystemEvent) -> None:
        self._handle(event)

    def _handle(self, event: FileSystemEvent) -> None:
        """Central handler — validate, settle-wait, then organise."""
        if event.is_directory:
            return

        file = Path(event.src_path)

        # Only process files sitting directly in the watched folder
        if file.parent != self.folder:
            return

        # Avoid processing the same file twice from rapid create+modify bursts
        if str(file) in self._in_progress:
            return

        self._in_progress.add(str(file))
        try:
            self._process(file)
        finally:
            self._in_progress.discard(str(file))

    def _process(self, file: Path) -> None:
        """Wait for the file to stabilise, then move it."""
        # Outright skip known incomplete-download extensions
        if organizer.is_incomplete(file, self.config):
            logging.debug("IGNORE (incomplete): %s", file.name)
            return

        # Wait for the file to finish being written
        if not _wait_for_stable(file):
            logging.warning("SKIP %s — still changing after %.0fs", file.name, SETTLE_TIMEOUT)
            return

        dest_folder = organizer.get_destination(file, self.config)

        # Skip if already inside a managed subfolder (shouldn't happen with
        # top-level-only watching, but guard anyway)
        managed = set(self.config.get("rules", {}).keys()) | {"Others"}
        if file.parent.name in managed:
            return

        batch_id = str(uuid.uuid4())
        history.init_db()
        organizer.move_file(
            file, dest_folder, self.dry_run, batch_id,
            compress_images=self.compress_images,
            config=self.config,
        )


# ---------------------------------------------------------------------------
# Stability check
# ---------------------------------------------------------------------------

def _wait_for_stable(file: Path) -> bool:
    """
    Poll the file size every SETTLE_INTERVAL seconds.
    Return True once the size has not changed for one full interval.
    Return False if the file never stabilises within SETTLE_TIMEOUT seconds.
    """
    elapsed   = 0.0
    last_size = -1

    while elapsed < SETTLE_TIMEOUT:
        try:
            current_size = file.stat().st_size
        except FileNotFoundError:
            # File vanished — nothing to do
            return False

        if current_size == last_size:
            return True  # stable

        last_size = current_size
        time.sleep(SETTLE_INTERVAL)
        elapsed += SETTLE_INTERVAL

    return False  # timed out


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------

def start(folder: Path, config: dict, args) -> None:
    """
    Start a blocking watchdog Observer on *folder*.

    Blocks until the user presses Ctrl+C, then stops the observer cleanly.

    Parameters
    ----------
    folder : Path              Folder to monitor (e.g. Downloads).
    config : dict              Loaded config.json content.
    args   : argparse.Namespace  Must have .dry_run (bool).
    """
    history.init_db()

    event_handler = DownloadEventHandler(
        folder=folder,
        config=config,
        dry_run=args.dry_run,
        compress_images=getattr(args, "compress_images", False),
    )

    observer = Observer()
    # recursive=False — only watch the top level of the folder
    observer.schedule(event_handler, str(folder), recursive=False)
    observer.start()

    mode_label = "[DRY-RUN] " if args.dry_run else ""
    logging.info("%sWatching  %s  —  press Ctrl+C to stop.", mode_label, folder)

    try:
        while observer.is_alive():
            time.sleep(1)
    except KeyboardInterrupt:
        logging.info("Stopping watcher…")
    finally:
        observer.stop()
        observer.join()
        logging.info("Watcher stopped.")
