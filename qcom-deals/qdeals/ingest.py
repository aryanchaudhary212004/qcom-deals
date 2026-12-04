"""Store scraped items: upsert listing, match to product, append price point."""
from __future__ import annotations

import sqlite3
from typing import Iterable

from . import db, matching
from .models import ScrapedItem
from .normalize import guess_brand, name_tokens, parse_quantity


class Ingestor:
    def __init__(self, conn: sqlite3.Connection, city_by_pincode: dict[str, str] | None = None):
        self.conn = conn
        self.city_by_pincode = city_by_pincode or {}
        self._loc_cache: dict[str, int] = {}
        self._listing_cache: dict[tuple[str, str], int] = {}

    def _location_id(self, pincode: str) -> int:
        if pincode not in self._loc_cache:
            row = self.conn.execute("SELECT id FROM locations WHERE pincode=?", (pincode,)).fetchone()
            self._loc_cache[pincode] = row["id"] if row else db.upsert_location(
                self.conn, pincode, self.city_by_pincode.get(pincode, "unknown"))
        return self._loc_cache[pincode]

    def _listing_id(self, it: ScrapedItem) -> int:
        key = (it.platform, it.platform_sku)
        ts = it.ts.isoformat()
        if key in self._listing_cache:
            lid = self._listing_cache[key]
            self.conn.execute("UPDATE listings SET last_seen=MAX(last_seen, ?) WHERE id=?", (ts, lid))
            return lid

        row = self.conn.execute(
            "SELECT id FROM listings WHERE platform=? AND platform_sku=?", key).fetchone()
        if row:
            lid = row["id"]
            self.conn.execute(
                """UPDATE listings SET last_seen=MAX(last_seen, ?), title=?,
                   image_url=COALESCE(?, image_url), url=COALESCE(?, url) WHERE id=?""",
                (ts, it.title, it.image_url, it.url, lid))
        else:
            qty = parse_quantity(it.pack_text, it.title)
            brand = guess_brand(it.title, it.brand)
            tokens = name_tokens(it.title, brand)
            pid, score = matching.find_product(
                self.conn, platform=it.platform, brand=brand, tokens=tokens, qty=qty)
            if pid is None:
                pid = matching.create_product(
                    self.conn, title=it.title, brand=brand, tokens=tokens, qty=qty,
                    category=it.category, image_url=it.image_url)
                score = 1.0
            cur = self.conn.execute(
                """INSERT INTO listings (platform, platform_sku, product_id, title, brand, pack_text,
                     qty_value, qty_unit, category, url, image_url, match_score, first_seen, last_seen)
                   VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                (it.platform, it.platform_sku, pid, it.title, brand, it.pack_text,
                 qty.value if qty else None, qty.unit if qty else None, it.category,
                 it.url, it.image_url, score, ts, ts))
            lid = cur.lastrowid
        self._listing_cache[key] = lid
        return lid

    def add(self, it: ScrapedItem) -> None:
        if it.price is None or it.price <= 0:
            return
        lid = self._listing_id(it)
        self.conn.execute(
            """INSERT INTO price_points (listing_id, location_id, ts, price, mrp, member_price,
                 in_stock, source) VALUES (?,?,?,?,?,?,?,?)""",
            (lid, self._location_id(it.pincode), it.ts.isoformat(), round(it.price, 2),
             it.mrp, it.member_price, int(it.in_stock), it.source))

    def add_many(self, items: Iterable[ScrapedItem]) -> int:
        n = 0
        with db.transaction(self.conn):
            for it in items:
                self.add(it)
                n += 1
        return n
