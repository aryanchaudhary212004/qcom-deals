"""Price intelligence: all-time lows, deals, mispricing detection, forecasts.

Everything is computed per (listing, location) because quick commerce prices
are set per dark store. Cross-platform comparisons use unit prices so that a
500 ml pack and a 1 L pack can be compared fairly.
"""
from __future__ import annotations

import math
import sqlite3
import statistics
from collections import defaultdict
from dataclasses import dataclass, field, asdict
from datetime import datetime, timedelta, timezone

import numpy as np

from . import config
from .normalize import Quantity, unit_price

FRESH_HOURS = 36  # a price older than this is not "today's" price


def _dt(s: str) -> datetime:
    d = datetime.fromisoformat(s)
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


@dataclass
class Point:
    ts: datetime
    price: float
    mrp: float | None
    in_stock: bool


@dataclass
class ListingStats:
    listing_id: int
    product_id: int
    platform: str
    title: str
    qty_value: float | None
    qty_unit: str | None
    url: str | None
    image_url: str | None
    n_points: int
    history_days: float
    current: float | None
    current_ts: str | None
    current_mrp: float | None
    in_stock: bool
    fresh: bool
    atl: float
    atl_ts: str
    ath: float
    median30: float
    avg30: float
    prev_atl: float | None          # lowest price *before* the current observation
    is_atl: bool
    pct_vs_median30: float | None   # negative = cheaper than usual
    pct_off_mrp: float | None
    percentile: float | None        # 0 = cheapest ever, 100 = most expensive ever
    unit_price: float | None
    trusted: bool                   # enough history for ATL / anomaly verdicts

    def to_dict(self) -> dict:
        return asdict(self)


# ------------------------------------------------------------------ loading

def as_of(conn: sqlite3.Connection, location_id: int) -> datetime:
    row = conn.execute("SELECT MAX(ts) AS t FROM price_points WHERE location_id=?",
                       (location_id,)).fetchone()
    return _dt(row["t"]) if row and row["t"] else datetime.now(timezone.utc)


def load_points(conn: sqlite3.Connection, location_id: int,
                listing_ids: list[int] | None = None) -> dict[int, list[Point]]:
    sql = "SELECT listing_id, ts, price, mrp, in_stock FROM price_points WHERE location_id=?"
    args: list = [location_id]
    if listing_ids is not None:
        if not listing_ids:
            return {}
        sql += f" AND listing_id IN ({','.join('?' * len(listing_ids))})"
        args += listing_ids
    sql += " ORDER BY listing_id, ts"
    out: dict[int, list[Point]] = defaultdict(list)
    for r in conn.execute(sql, args):
        out[r["listing_id"]].append(Point(_dt(r["ts"]), r["price"], r["mrp"], bool(r["in_stock"])))
    return out


def load_listings(conn: sqlite3.Connection, listing_ids=None, product_ids=None) -> dict[int, sqlite3.Row]:
    sql = "SELECT * FROM listings WHERE product_id IS NOT NULL"
    args: list = []
    if listing_ids is not None:
        sql += f" AND id IN ({','.join('?' * len(listing_ids)) or 'NULL'})"
        args += listing_ids
    if product_ids is not None:
        sql += f" AND product_id IN ({','.join('?' * len(product_ids)) or 'NULL'})"
        args += product_ids
    return {r["id"]: r for r in conn.execute(sql, args)}


# -------------------------------------------------------------------- stats

def compute_stats(listing: sqlite3.Row, pts: list[Point], now: datetime) -> ListingStats | None:
    priced = [p for p in pts if p.in_stock] or pts
    if not priced:
        return None
    last = pts[-1]
    current_pt = last if last.in_stock else None
    fresh = current_pt is not None and (now - current_pt.ts) <= timedelta(hours=FRESH_HOURS)

    prices = [p.price for p in priced]
    atl_pt = min(priced, key=lambda p: (p.price, -p.ts.timestamp()))  # most recent at the min
    ath = max(prices)
    recent = [p.price for p in priced if p.ts >= now - timedelta(days=30)] or prices
    median30 = statistics.median(recent)
    avg30 = statistics.fmean(recent)
    before = [p.price for p in priced if current_pt is None or p.ts < current_pt.ts]
    prev_atl = min(before) if before else None
    span_days = (priced[-1].ts - priced[0].ts).total_seconds() / 86400
    trusted = len(priced) >= config.MIN_HISTORY_POINTS and span_days >= config.MIN_HISTORY_DAYS

    cur = current_pt.price if current_pt else None
    qty = Quantity(listing["qty_value"], listing["qty_unit"]) if listing["qty_value"] else None
    is_atl = bool(cur is not None and fresh and trusted and prev_atl is not None
                  and cur <= prev_atl * (1 + config.ATL_TOLERANCE))
    pct_med = round((cur / median30 - 1) * 100, 1) if cur and median30 else None
    mrp = current_pt.mrp if current_pt else None
    pct_mrp = round((1 - cur / mrp) * 100, 1) if cur and mrp else None
    pctile = None
    if cur is not None and ath > atl_pt.price:
        pctile = round((cur - atl_pt.price) / (ath - atl_pt.price) * 100, 1)
    elif cur is not None:
        pctile = 0.0

    return ListingStats(
        listing_id=listing["id"], product_id=listing["product_id"], platform=listing["platform"],
        title=listing["title"], qty_value=listing["qty_value"], qty_unit=listing["qty_unit"],
        url=listing["url"], image_url=listing["image_url"], n_points=len(priced),
        history_days=round(span_days, 1), current=cur,
        current_ts=current_pt.ts.isoformat() if current_pt else None, current_mrp=mrp,
        in_stock=bool(current_pt), fresh=fresh, atl=atl_pt.price, atl_ts=atl_pt.ts.isoformat(),
        ath=ath, median30=round(median30, 2), avg30=round(avg30, 2), prev_atl=prev_atl,
        is_atl=is_atl, pct_vs_median30=pct_med, pct_off_mrp=pct_mrp, percentile=pctile,
        unit_price=round(unit_price(cur, qty), 3) if cur and qty else None, trusted=trusted,
    )


class Snapshot:
    """All listing stats for one location, computed once and reused."""

    def __init__(self, conn: sqlite3.Connection, location_id: int):
        self.conn = conn
        self.location_id = location_id
        self.now = as_of(conn, location_id)
        self.points = load_points(conn, location_id)
        listings = load_listings(conn, list(self.points))
        self.stats: dict[int, ListingStats] = {}
        for lid, pts in self.points.items():
            if lid in listings:
                s = compute_stats(listings[lid], pts, self.now)
                if s:
                    self.stats[lid] = s
        self.by_product: dict[int, list[ListingStats]] = defaultdict(list)
        for s in self.stats.values():
            self.by_product[s.product_id].append(s)

    def fresh(self) -> list[ListingStats]:
        return [s for s in self.stats.values() if s.fresh and s.current is not None]

    def cheapest_platform(self, product_id: int) -> ListingStats | None:
        live = [s for s in self.by_product.get(product_id, []) if s.fresh and s.unit_price is not None]
        return min(live, key=lambda s: s.unit_price) if live else None

    def other_platform_unit_prices(self, s: ListingStats) -> list[float]:
        return [o.unit_price for o in self.by_product.get(s.product_id, [])
                if o.listing_id != s.listing_id and o.fresh and o.unit_price is not None]


# -------------------------------------------------------------------- deals

def deal_score(s: ListingStats, snap: Snapshot) -> float:
    """Higher = better deal. Driven by how far below its usual price it is."""
    score = 0.0
    if s.pct_vs_median30 is not None:
        score += max(0.0, -s.pct_vs_median30)          # % below 30-day median
    if s.is_atl:
        score += 10
    if s.pct_off_mrp is not None:
        score += 0.15 * max(0.0, s.pct_off_mrp)          # MRP discounts are often inflated
    best = snap.cheapest_platform(s.product_id)
    if best and best.listing_id == s.listing_id and len(snap.by_product[s.product_id]) > 1:
        score += 5                                       # cheapest across apps right now
    return round(score, 2)


def deals_today(snap: Snapshot, limit: int = 50, min_drop_pct: float = 8.0) -> list[dict]:
    out = []
    for s in snap.fresh():
        if not s.trusted:
            continue
        drop = -(s.pct_vs_median30 or 0)
        if drop < min_drop_pct and not (s.is_atl and drop >= 3):
            continue
        d = s.to_dict()
        d["deal_score"] = deal_score(s, snap)
        out.append(d)
    out.sort(key=lambda d: d["deal_score"], reverse=True)
    return out[:limit]


def all_time_lows(snap: Snapshot, limit: int = 100) -> list[dict]:
    out = [dict(s.to_dict(), deal_score=deal_score(s, snap)) for s in snap.fresh() if s.is_atl]
    out.sort(key=lambda d: (d["pct_vs_median30"] or 0))
    return out[:limit]


def cheapest_today(snap: Snapshot, limit: int = 100) -> list[dict]:
    """Per product: which app is cheapest right now and how much you save vs the priciest."""
    out = []
    for pid, items in snap.by_product.items():
        live = [s for s in items if s.fresh and s.unit_price is not None]
        if len(live) < 2:
            continue
        live.sort(key=lambda s: s.unit_price)
        lo, hi = live[0], live[-1]
        out.append({
            "product_id": pid, "best": lo.to_dict(), "worst_platform": hi.platform,
            "worst_price": hi.current, "spread_pct": round((1 - lo.unit_price / hi.unit_price) * 100, 1),
            "n_platforms": len(live),
        })
    out.sort(key=lambda d: d["spread_pct"], reverse=True)
    return out[:limit]


# ------------------------------------------------------------- mispricing

def _robust_z(value: float, history: list[float]) -> float | None:
    if len(history) < config.MIN_HISTORY_POINTS:
        return None
    logs = np.log(history)
    med = float(np.median(logs))
    mad = float(np.median(np.abs(logs - med))) * 1.4826
    mad = max(mad, 0.03)  # prices are sticky; avoid divide-by-tiny
    return (math.log(value) - med) / mad


def glitches(snap: Snapshot, limit: int = 50) -> list[dict]:
    """Listings priced implausibly low (likely mistakes) plus MRP violations.

    kind = 'price_glitch'     far below its own history AND/OR other apps
           'check_pack_size'  cheap vs other apps but stable in own history ->
                              usually a pack-size/matching error, not a deal
           'above_mrp'        selling price above MRP (illegal in India)
    """
    out = []
    for s in snap.fresh():
        if s.current_mrp and s.current > s.current_mrp * 1.001:
            out.append(dict(s.to_dict(), kind="above_mrp", confidence="high",
                            reference=s.current_mrp, ratio=round(s.current / s.current_mrp, 3),
                            reason=f"Selling at ₹{s.current:g}, above MRP ₹{s.current_mrp:g}"))
            continue

        pts = snap.points[s.listing_id]
        own_hist = [p.price for p in pts if p.in_stock and p.ts < snap.now - timedelta(hours=24)]
        own_ref = statistics.median(own_hist) if len(own_hist) >= config.MIN_HISTORY_POINTS else None
        others = snap.other_platform_unit_prices(s)
        cross_ref_unit = statistics.median(others) if others else None

        own_ratio = s.current / own_ref if own_ref else None
        cross_ratio = s.unit_price / cross_ref_unit if (cross_ref_unit and s.unit_price) else None
        z = _robust_z(s.current, own_hist) if own_hist else None

        own_flag = own_ratio is not None and own_ratio <= config.GLITCH_MAX_RATIO and (
            z is None or z <= config.GLITCH_ROBUST_Z)
        cross_flag = cross_ratio is not None and cross_ratio <= config.GLITCH_MAX_RATIO

        if own_flag:
            conf = "high" if cross_flag or cross_ratio is None else "medium"
            ref, ratio = own_ref, own_ratio
            reason = f"{(1-own_ratio)*100:.0f}% below its usual ₹{own_ref:g}"
            if cross_flag:
                reason += f" and {(1-cross_ratio)*100:.0f}% below other apps"
            out.append(dict(s.to_dict(), kind="price_glitch", confidence=conf, reference=ref,
                            ratio=round(ratio, 3), robust_z=round(z, 1) if z is not None else None,
                            reason=reason))
        elif cross_flag:
            stable = own_ratio is not None and own_ratio > 0.85
            if stable:
                out.append(dict(s.to_dict(), kind="check_pack_size", confidence="low",
                                reference=cross_ref_unit, ratio=round(cross_ratio, 3),
                                reason="Much cheaper per unit than other apps but always priced "
                                       "like this here - likely a pack-size or matching error"))
            else:
                extra = (f", {(1-own_ratio)*100:.0f}% below its usual ₹{own_ref:g}"
                         if own_ratio is not None else " (little own history)")
                out.append(dict(s.to_dict(), kind="price_glitch", confidence="medium",
                                reference=cross_ref_unit, ratio=round(cross_ratio, 3),
                                reason=f"{(1-cross_ratio)*100:.0f}% below other apps per unit{extra}"))
        elif not others and s.unit_price is not None:
            sib = _sibling_unit_prices(snap, s)
            if sib and s.unit_price / statistics.median(sib) <= config.GLITCH_MAX_RATIO:
                ratio = s.unit_price / statistics.median(sib)
                out.append(dict(s.to_dict(), kind="check_pack_size", confidence="low",
                                reference=statistics.median(sib), ratio=round(ratio, 3),
                                reason=f"Only listing of this pack size; {(1-ratio)*100:.0f}% cheaper "
                                       "per unit than the same item in other sizes/apps - pack size "
                                       "on the listing is probably wrong"))
    order = {"high": 0, "medium": 1, "low": 2}
    out.sort(key=lambda d: (order[d["confidence"]], d["ratio"]))
    return out[:limit]


def _sibling_unit_prices(snap: Snapshot, s: ListingStats) -> list[float]:
    """Unit prices of near-identical products (same brand & unit, different size)."""
    from .matching import similarity
    import json as _json
    if not hasattr(snap, "_products"):
        snap._products = {r["id"]: r for r in snap.conn.execute(
            "SELECT id, brand, qty_unit, norm_name FROM products")}
    me = snap._products.get(s.product_id)
    if not me:
        return []
    my_tokens = _json.loads(me["norm_name"])
    out = []
    for pid, p in snap._products.items():
        if pid == s.product_id or p["brand"] != me["brand"] or p["qty_unit"] != me["qty_unit"]:
            continue
        if similarity(my_tokens, _json.loads(p["norm_name"])) < 0.85:
            continue
        out += [o.unit_price for o in snap.by_product.get(pid, []) if o.fresh and o.unit_price]
    return out


# --------------------------------------------------------------- forecast

def _daily_min(pts: list[Point]) -> list[tuple[datetime, float]]:
    days: dict = {}
    for p in pts:
        if not p.in_stock:
            continue
        k = p.ts.date()
        days[k] = min(days.get(k, math.inf), p.price)
    return [(datetime.combine(k, datetime.min.time(), tzinfo=timezone.utc), v)
            for k, v in sorted(days.items())]


def forecast(pts: list[Point], current: float | None,
             horizon: int = config.PREDICT_HORIZON_DAYS) -> dict:
    """Empirical estimate of whether waiting is likely to pay off.

    Not a price oracle: quick commerce prices move in promo steps, so we look
    at how often, historically, a price at today's level was followed by a
    lower one within `horizon` days.
    """
    series = _daily_min(pts)
    res = {"horizon_days": horizon, "basis_days": len(series), "p_lower": None,
           "expected_low": None, "best_weekday": None, "trend": None, "verdict": "not enough data"}
    if current is None or len(series) < horizon + 7:
        return res

    prices = np.array([v for _, v in series])
    med = float(np.median(prices))
    cur_ratio = current / med
    samples, lows = [], []
    for i in range(len(prices) - horizon):
        future_min = prices[i + 1:i + 1 + horizon].min()
        r = prices[i] / med
        weight = math.exp(-((r - cur_ratio) / 0.05) ** 2)   # condition on similar price level
        samples.append((weight, future_min <= prices[i] * (1 - config.PREDICT_MIN_DROP)))
        lows.append((weight, future_min / prices[i]))
    wsum = sum(w for w, _ in samples)
    if wsum < 1.0:   # today's level is unusual - fall back to unconditional rate
        samples = [(1.0, hit) for _, hit in samples]
        lows = [(1.0, r) for _, r in lows]
        wsum = len(samples)
    p_lower = sum(w for w, hit in samples if hit) / wsum
    exp_low = current * sum(w * r for w, r in lows) / wsum

    by_wd: dict[int, list[float]] = defaultdict(list)
    for d, v in series:
        by_wd[d.weekday()].append(v / med)
    wd_avg = {k: statistics.fmean(v) for k, v in by_wd.items() if len(v) >= 2}
    names = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"]
    best_wd = None
    if wd_avg:
        k = min(wd_avg, key=wd_avg.get)
        if wd_avg[k] < statistics.fmean(wd_avg.values()) * 0.98:
            best_wd = names[k]

    last30 = prices[-30:]
    trend = None
    if len(last30) >= 10:
        slope = np.polyfit(np.arange(len(last30)), np.log(last30), 1)[0] * 30
        trend = "rising" if slope > 0.04 else "falling" if slope < -0.04 else "flat"

    atl = float(prices.min())
    if current <= atl * 1.02:
        verdict = "buy now - at or near all-time low"
    elif p_lower >= 0.6:
        verdict = "wait - usually drops soon"
    elif p_lower <= 0.3:
        verdict = "buy now - unlikely to drop soon"
    else:
        verdict = "fair price - could go either way"

    res.update(p_lower=round(p_lower, 2), expected_low=round(exp_low, 2),
               best_weekday=best_wd, trend=trend, verdict=verdict)
    return res
