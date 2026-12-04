"""SQLite storage. Plain sqlite3 so the MVP has no ORM dependency.

Data model
----------
products      canonical product (one "Amul Taaza Toned Milk 500 ml")
listings      one SKU on one platform, linked to a product by the matcher
locations     a pincode we scrape (prices are hyperlocal: dark-store level)
price_points  an observation: listing x location x time -> prices + stock
"""
from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from . import config

SCHEMA = """
PRAGMA journal_mode = WAL;
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS locations (
    id          INTEGER PRIMARY KEY,
    pincode     TEXT NOT NULL UNIQUE,
    city        TEXT NOT NULL,
    label       TEXT,
    lat         REAL,
    lng         REAL
);

CREATE TABLE IF NOT EXISTS products (
    id          INTEGER PRIMARY KEY,
    brand       TEXT,
    name        TEXT NOT NULL,          -- display name
    norm_name   TEXT NOT NULL,          -- normalized tokens used by matcher
    qty_value   REAL,                   -- total quantity in base unit
    qty_unit    TEXT,                   -- 'g' | 'ml' | 'pc' | NULL
    category    TEXT,
    image_url   TEXT,
    created_at  TEXT NOT NULL DEFAULT (datetime('now'))
);
CREATE INDEX IF NOT EXISTS ix_products_brand_qty ON products(brand, qty_unit, qty_value);

CREATE TABLE IF NOT EXISTS listings (
    id            INTEGER PRIMARY KEY,
    platform      TEXT NOT NULL,
    platform_sku  TEXT NOT NULL,
    product_id    INTEGER REFERENCES products(id),
    title         TEXT NOT NULL,
    brand         TEXT,
    pack_text     TEXT,
    qty_value     REAL,
    qty_unit      TEXT,
    category      TEXT,
    url           TEXT,
    image_url     TEXT,
    match_score   REAL,                 -- confidence of the product match
    match_locked  INTEGER NOT NULL DEFAULT 0,  -- 1 = set by a human, never auto-change
    first_seen    TEXT NOT NULL,
    last_seen     TEXT NOT NULL,
    UNIQUE (platform, platform_sku)
);
CREATE INDEX IF NOT EXISTS ix_listings_product ON listings(product_id);

CREATE TABLE IF NOT EXISTS price_points (
    id            INTEGER PRIMARY KEY,
    listing_id    INTEGER NOT NULL REFERENCES listings(id) ON DELETE CASCADE,
    location_id   INTEGER NOT NULL REFERENCES locations(id),
    ts            TEXT NOT NULL,        -- ISO-8601 UTC
    price         REAL NOT NULL,        -- selling price shown to a normal user (INR)
    mrp           REAL,
    member_price  REAL,                 -- Zepto Pass / Swiggy One / etc, if shown
    in_stock      INTEGER NOT NULL DEFAULT 1,
    source        TEXT                  -- 'scrape' | 'simulated' | ...
);
CREATE INDEX IF NOT EXISTS ix_pp_listing_loc_ts ON price_points(listing_id, location_id, ts);
CREATE INDEX IF NOT EXISTS ix_pp_ts ON price_points(ts);
"""


def connect(path: Path | str | None = None) -> sqlite3.Connection:
    path = Path(path or config.DB_PATH)
    path.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(path, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    return conn


def init_db(conn: sqlite3.Connection) -> None:
    conn.executescript(SCHEMA)
    conn.commit()


@contextmanager
def transaction(conn: sqlite3.Connection) -> Iterator[sqlite3.Connection]:
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise


def upsert_location(conn, pincode: str, city: str, label: str | None = None,
                    lat: float | None = None, lng: float | None = None) -> int:
    conn.execute(
        """INSERT INTO locations (pincode, city, label, lat, lng) VALUES (?,?,?,?,?)
           ON CONFLICT(pincode) DO UPDATE SET city=excluded.city,
             label=COALESCE(excluded.label, label), lat=COALESCE(excluded.lat, lat),
             lng=COALESCE(excluded.lng, lng)""",
        (pincode, city, label, lat, lng),
    )
    return conn.execute("SELECT id FROM locations WHERE pincode=?", (pincode,)).fetchone()["id"]
