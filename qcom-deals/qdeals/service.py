"""Query layer used by the API and CLI. Caches one analytics snapshot per location."""
from __future__ import annotations

import json
import sqlite3
import threading
from datetime import timedelta

from . import analytics, config
from .normalize import unit_label


class Service:
    def __init__(self, conn: sqlite3.Connection):
        self.conn = conn
        self._lock = threading.Lock()
        self._cache: dict[int, tuple[str, analytics.Snapshot]] = {}

    # ---------------------------------------------------------- helpers
    def _version(self, location_id: int) -> str:
        r = self.conn.execute(
            "SELECT MAX(id) AS m, COUNT(*) AS c FROM price_points WHERE location_id=?",
            (location_id,)).fetchone()
        return f"{r['m']}:{r['c']}"

    def snapshot(self, location_id: int) -> analytics.Snapshot:
        with self._lock:
            ver = self._version(location_id)
            hit = self._cache.get(location_id)
            if hit and hit[0] == ver:
                return hit[1]
            snap = analytics.Snapshot(self.conn, location_id)
            self._cache[location_id] = (ver, snap)
            return snap

    def location_id(self, pincode: str | None) -> int:
        if pincode:
            r = self.conn.execute("SELECT id FROM locations WHERE pincode=?", (pincode,)).fetchone()
            if not r:
                raise KeyError(f"unknown pincode {pincode}")
            return r["id"]
        r = self.conn.execute("SELECT id FROM locations ORDER BY id LIMIT 1").fetchone()
        if not r:
            raise KeyError("no locations yet - run `qdeals demo` or `qdeals scrape` first")
        return r["id"]

    def _product_names(self, ids) -> dict[int, sqlite3.Row]:
        ids = list(set(ids))
        if not ids:
            return {}
        rows = self.conn.execute(
            f"SELECT * FROM products WHERE id IN ({','.join('?' * len(ids))})", ids)
        return {r["id"]: r for r in rows}

    def _decorate(self, items: list[dict], key="product_id") -> list[dict]:
        prods = self._product_names(i[key] if key in i else i["best"]["product_id"] for i in items)
        for i in items:
            p = prods.get(i.get(key) or i["best"]["product_id"])
            if p:
                i["product_name"] = p["name"]
                i["brand"] = p["brand"]
                i["category"] = p["category"]
                i["unit_label"] = unit_label(p["qty_unit"])
        return items

    # ---------------------------------------------------------- endpoints
    def locations(self) -> list[dict]:
        return [dict(r) for r in self.conn.execute("SELECT * FROM locations ORDER BY id")]

    def summary(self, pincode=None) -> dict:
        lid = self.location_id(pincode)
        snap = self.snapshot(lid)
        return {
            "as_of": snap.now.isoformat(), "listings": len(snap.stats),
            "products": len(snap.by_product), "fresh": len(snap.fresh()),
            "atl": sum(1 for s in snap.fresh() if s.is_atl),
            "platforms": sorted({s.platform for s in snap.stats.values()}),
        }

    def deals(self, pincode=None, limit=50) -> list[dict]:
        return self._decorate(analytics.deals_today(self.snapshot(self.location_id(pincode)), limit))

    def atl(self, pincode=None, limit=100) -> list[dict]:
        return self._decorate(analytics.all_time_lows(self.snapshot(self.location_id(pincode)), limit))

    def cheapest(self, pincode=None, limit=100) -> list[dict]:
        return self._decorate(analytics.cheapest_today(self.snapshot(self.location_id(pincode)), limit))

    def glitches(self, pincode=None, limit=50) -> list[dict]:
        return self._decorate(analytics.glitches(self.snapshot(self.location_id(pincode)), limit))

    def search(self, q: str, pincode=None, limit=30) -> list[dict]:
        lid = self.location_id(pincode)
        snap = self.snapshot(lid)
        terms = [t for t in q.lower().split() if t]
        if not terms:
            return []
        where = " AND ".join("(LOWER(p.name) LIKE ? OR LOWER(COALESCE(p.brand,'')) LIKE ?)" for _ in terms)
        args = [a for t in terms for a in (f"%{t}%", f"%{t}%")]
        rows = self.conn.execute(f"SELECT p.* FROM products p WHERE {where} LIMIT ?", args + [limit]).fetchall()
        out = []
        for p in rows:
            offers = sorted(
                [s.to_dict() for s in snap.by_product.get(p["id"], [])],
                key=lambda s: (not s["fresh"], s["unit_price"] if s["unit_price"] is not None else 1e9))
            out.append({"product_id": p["id"], "product_name": p["name"], "brand": p["brand"],
                        "category": p["category"], "unit_label": unit_label(p["qty_unit"]),
                        "offers": offers})
        return out

    def product(self, product_id: int, pincode=None, days: int = 90) -> dict:
        lid = self.location_id(pincode)
        snap = self.snapshot(lid)
        p = self.conn.execute("SELECT * FROM products WHERE id=?", (product_id,)).fetchone()
        if not p:
            raise KeyError(f"no product {product_id}")
        since = snap.now - timedelta(days=days)
        listings = []
        for s in sorted(snap.by_product.get(product_id, []), key=lambda s: s.unit_price or 1e9):
            pts = snap.points[s.listing_id]
            lrow = self.conn.execute("SELECT match_score, match_locked, pack_text FROM listings WHERE id=?",
                                     (s.listing_id,)).fetchone()
            listings.append({
                **s.to_dict(),
                "match_score": lrow["match_score"], "match_locked": bool(lrow["match_locked"]),
                "pack_text": lrow["pack_text"],
                "forecast": analytics.forecast(pts, s.current if s.fresh else None),
                "series": [[pt.ts.isoformat(), pt.price, int(pt.in_stock)] for pt in pts if pt.ts >= since],
            })
        return {"product_id": p["id"], "product_name": p["name"], "brand": p["brand"],
                "category": p["category"], "qty_value": p["qty_value"], "qty_unit": p["qty_unit"],
                "unit_label": unit_label(p["qty_unit"]), "norm_tokens": json.loads(p["norm_name"]),
                "as_of": snap.now.isoformat(), "listings": listings}
