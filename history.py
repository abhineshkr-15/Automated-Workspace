"""
history.py — SQLite-backed move log for undo support.

Each file move is recorded as a row with:
  - batch_id  : UUID shared by all moves in one sweep/event
  - src        : original absolute path
  - dest       : new absolute path after move
  - moved_at   : UTC timestamp

Public API
----------
  init_db()               -> None   Create the DB + table if missing
  log_move(batch, src, dest) -> None  Insert one move record
  undo_last_batch()       -> None   Reverse every move in the most recent batch
  get_last_batch_id()     -> str | None
"""

import logging
import sqlite3
from pathlib import Path

# DB lives next to this file so it's always findable regardless of cwd
DB_PATH = Path(__file__).parent / "history.db"


# ---------------------------------------------------------------------------
# DB bootstrap
# ---------------------------------------------------------------------------

def init_db(db_path: Path = DB_PATH) -> None:
    """Create the history database and moves table if they don't exist yet."""
    with sqlite3.connect(db_path) as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS moves (
                id        INTEGER PRIMARY KEY AUTOINCREMENT,
                batch_id  TEXT    NOT NULL,
                src       TEXT    NOT NULL,
                dest      TEXT    NOT NULL,
                moved_at  TEXT    NOT NULL DEFAULT (datetime('now'))
            )
        """)
        conn.commit()
    logging.debug("History DB ready at %s", db_path)


# ---------------------------------------------------------------------------
# Write
# ---------------------------------------------------------------------------

def log_move(batch_id: str, src: Path, dest: Path, db_path: Path = DB_PATH) -> None:
    """
    Record a single file move in the database.

    Parameters
    ----------
    batch_id : str   UUID that groups all moves from one sweep together.
    src      : Path  Where the file was before the move.
    dest     : Path  Where the file ended up after the move.
    """
    with sqlite3.connect(db_path) as conn:
        conn.execute(
            "INSERT INTO moves (batch_id, src, dest) VALUES (?, ?, ?)",
            (batch_id, str(src), str(dest)),
        )
        conn.commit()
    logging.debug("Logged move: %s  →  %s", src.name, dest)


# ---------------------------------------------------------------------------
# Read helpers
# ---------------------------------------------------------------------------

def get_last_batch_id(db_path: Path = DB_PATH) -> str | None:
    """Return the batch_id of the most recent sweep, or None if history is empty."""
    with sqlite3.connect(db_path) as conn:
        row = conn.execute(
            "SELECT batch_id FROM moves ORDER BY id DESC LIMIT 1"
        ).fetchone()
    return row[0] if row else None


def get_batch_moves(batch_id: str, db_path: Path = DB_PATH) -> list[tuple[str, str]]:
    """
    Return all (src, dest) pairs for a given batch, ordered newest-first
    so reversal is applied in reverse move order.
    """
    with sqlite3.connect(db_path) as conn:
        rows = conn.execute(
            "SELECT src, dest FROM moves WHERE batch_id = ? ORDER BY id DESC",
            (batch_id,),
        ).fetchall()
    return rows


# ---------------------------------------------------------------------------
# Undo
# ---------------------------------------------------------------------------

def undo_last_batch(db_path: Path = DB_PATH) -> None:
    """
    Reverse every file move recorded in the most recent batch.

    For each move:
      1. Check dest still exists (skip if already moved/deleted).
      2. Re-create the original directory if it was removed.
      3. Move dest → src.
      4. Remove empty directories left behind under dest parent.
      5. Delete the batch rows from the DB so it can't be undone twice.
    """
    init_db(db_path)

    batch_id = get_last_batch_id(db_path)
    if not batch_id:
        logging.warning("No move history found — nothing to undo.")
        return

    moves = get_batch_moves(batch_id, db_path)
    logging.info("Undoing batch %s  (%d move(s))", batch_id, len(moves))

    restored = 0
    skipped = 0

    for src_str, dest_str in moves:
        src  = Path(src_str)
        dest = Path(dest_str)

        if not dest.exists():
            logging.warning("SKIP (not found): %s", dest)
            skipped += 1
            continue

        try:
            # Re-create source directory if it was cleaned up
            src.parent.mkdir(parents=True, exist_ok=True)

            dest.rename(src)
            logging.info("Restored  %s  →  %s", dest.name, src.parent)
            restored += 1

            # Remove the destination subfolder if it is now empty
            _remove_if_empty(dest.parent)

        except PermissionError as exc:
            logging.error("PermissionError restoring %s: %s", dest.name, exc)
            skipped += 1
        except Exception as exc:
            logging.error("Unexpected error restoring %s: %s", dest.name, exc)
            skipped += 1

    # Purge this batch from the DB regardless of partial failures
    with sqlite3.connect(db_path) as conn:
        conn.execute("DELETE FROM moves WHERE batch_id = ?", (batch_id,))
        conn.commit()

    logging.info("Undo complete — restored: %d  |  skipped: %d", restored, skipped)


# ---------------------------------------------------------------------------
# Internal helper
# ---------------------------------------------------------------------------

def _remove_if_empty(folder: Path) -> None:
    """Remove folder only if it exists and contains no files or subdirectories."""
    try:
        if folder.is_dir() and not any(folder.iterdir()):
            folder.rmdir()
            logging.debug("Removed empty folder: %s", folder)
    except Exception as exc:
        logging.debug("Could not remove folder %s: %s", folder, exc)
