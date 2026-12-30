import json
import sqlite3
from pathlib import Path

DB_PATH = Path("data/lotteries.db")


def get_conn() -> sqlite3.Connection:
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def init_db() -> None:
    with get_conn() as conn:
        conn.execute("""
            CREATE TABLE IF NOT EXISTS draws (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                lottery_key TEXT NOT NULL,
                board TEXT NOT NULL,
                draw_number INTEGER NOT NULL,
                draw_date TEXT NOT NULL,
                special_symbol TEXT,
                numbers_json TEXT NOT NULL,
                scraped_at TEXT DEFAULT CURRENT_TIMESTAMP,
                UNIQUE(lottery_key, draw_number)
            )
        """)


def save_draws(lottery_key: str, board: str, draws: list[dict]) -> int:
    """Insert new draws, ignoring duplicates. Returns count of newly added rows."""
    added = 0
    with get_conn() as conn:
        for d in draws:
            cur = conn.execute(
                """
                INSERT OR IGNORE INTO draws
                    (lottery_key, board, draw_number, draw_date, special_symbol, numbers_json)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (
                    lottery_key,
                    board,
                    d["draw_number"],
                    d["draw_date"],
                    d.get("special_symbol"),
                    json.dumps(d["numbers"]),
                ),
            )
            added += cur.rowcount
    return added