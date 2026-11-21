from __future__ import annotations

import json
import math
import sqlite3
from datetime import date, timedelta
from pathlib import Path

from .config import Settings

SCHEMA = """
CREATE TABLE IF NOT EXISTS hotels (
    id TEXT PRIMARY KEY,
    name TEXT NOT NULL,
    district TEXT NOT NULL,
    brand TEXT NOT NULL,
    rating REAL NOT NULL,
    address TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS room_types (
    hotel_id TEXT NOT NULL REFERENCES hotels(id),
    name TEXT NOT NULL,
    base_price REAL NOT NULL,
    breakfast INTEGER NOT NULL,
    cancelable INTEGER NOT NULL,
    PRIMARY KEY (hotel_id, name)
);

CREATE TABLE IF NOT EXISTS price_history (
    hotel_id TEXT NOT NULL,
    room_type TEXT NOT NULL,
    date TEXT NOT NULL,
    price REAL NOT NULL,
    available INTEGER NOT NULL,
    PRIMARY KEY (hotel_id, room_type, date)
);
"""


def connect(path: Path | str) -> sqlite3.Connection:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


def seed(conn: sqlite3.Connection, seed_path: Path | str) -> None:
    """Seed hotels/room types and generate 30 days of deterministic prices."""
    payload = json.loads(Path(seed_path).read_text(encoding="utf-8"))
    init_db(conn)
    conn.executemany(
        "INSERT OR REPLACE INTO hotels (id, name, district, brand, rating, address) "
        "VALUES (:id, :name, :district, :brand, :rating, :address)",
        payload["hotels"],
    )
    conn.executemany(
        "INSERT OR REPLACE INTO room_types "
        "(hotel_id, name, base_price, breakfast, cancelable) "
        "VALUES (:hotel_id, :name, :base_price, :breakfast, :cancelable)",
        payload["room_types"],
    )

    start = date(2026, 12, 1)
    rows: list[tuple[str, str, str, float, int]] = []
    for room in payload["room_types"]:
        hotel_id = room["hotel_id"]
        base = float(room["base_price"])
        for offset in range(30):
            day = start + timedelta(days=offset)
            # Weekend premium + a slow wave so price history is not flat.
            weekend = 0.08 if day.weekday() >= 5 else 0.0
            wave = 0.03 * math.sin(offset / 3.0)
            price = base * (1.0 + weekend + wave)
            # A deliberate price drop for h1 in the eval window.
            if hotel_id == "h1" and 18 <= day.day <= 22:
                price *= 0.82
            # A sold-out window for h4.
            available = 0 if hotel_id == "h4" and day.day in (20, 21) else 1
            rows.append((hotel_id, room["name"], day.isoformat(), round(price, 2), available))

    conn.executemany(
        "INSERT OR REPLACE INTO price_history "
        "(hotel_id, room_type, date, price, available) VALUES (?, ?, ?, ?, ?)",
        rows,
    )
    conn.commit()


def ensure_seeded(settings: Settings) -> Path:
    settings.ensure_dirs()
    conn = connect(settings.database_path)
    try:
        init_db(conn)
        count = conn.execute("SELECT COUNT(*) AS n FROM hotels").fetchone()["n"]
        if count == 0:
            seed_path = settings.data_dir / "seed_hotels.json"
            if not seed_path.exists():
                raise FileNotFoundError(f"seed file not found: {seed_path}")
            seed(conn, seed_path)
    finally:
        conn.close()
    return settings.database_path
