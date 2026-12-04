"""Link platform listings to canonical products.

Rules (deliberately conservative: a wrong match is worse than a missed one,
because it creates fake "cheaper elsewhere" results and fake glitches):

1. Brand must be equal (after alias normalization).
2. Quantity unit must be equal and total quantity within 2%.
3. Name-token similarity must reach MATCH_THRESHOLD.
4. A product that already has a *different* SKU from the same platform needs a
   near-identical name (SAME_PLATFORM_THRESHOLD) - usually that is a variant.

Listings with match_locked=1 (fixed by a human) are never touched.
"""
from __future__ import annotations

import json
import sqlite3
from difflib import SequenceMatcher

from .normalize import Quantity

MATCH_THRESHOLD = 0.55
SAME_PLATFORM_THRESHOLD = 0.9
QTY_TOLERANCE = 0.02


def similarity(a: list[str], b: list[str]) -> float:
    """Blend of token-set Jaccard, containment and character similarity."""
    sa, sb = set(a), set(b)
    if not sa and not sb:
        return 1.0
    if not sa or not sb:
        return 0.0
    inter = len(sa & sb)
    jaccard = inter / len(sa | sb)
    containment = inter / min(len(sa), len(sb))
    chars = SequenceMatcher(None, " ".join(a), " ".join(b)).ratio()
    return round(0.45 * jaccard + 0.30 * containment + 0.25 * chars, 4)


def _qty_close(a: float | None, b: float | None) -> bool:
    if a is None or b is None:
        return a is None and b is None
    return abs(a - b) <= QTY_TOLERANCE * max(a, b)


def find_product(conn: sqlite3.Connection, *, platform: str, brand: str | None,
                 tokens: list[str], qty: Quantity | None) -> tuple[int | None, float]:
    """Return (product_id, score) of the best existing match, or (None, 0)."""
    unit = qty.unit if qty else None
    rows = conn.execute(
        """SELECT p.id, p.norm_name, p.qty_value,
                  EXISTS(SELECT 1 FROM listings l WHERE l.product_id = p.id
                         AND l.platform = ?) AS has_platform
           FROM products p
           WHERE p.brand IS ? AND p.qty_unit IS ?""",
        (platform, brand, unit),
    ).fetchall()
    best, best_score = None, 0.0
    for r in rows:
        if not _qty_close(r["qty_value"], qty.value if qty else None):
            continue
        score = similarity(tokens, json.loads(r["norm_name"]))
        needed = SAME_PLATFORM_THRESHOLD if r["has_platform"] else MATCH_THRESHOLD
        if score >= needed and score > best_score:
            best, best_score = r["id"], score
    return best, best_score


def create_product(conn: sqlite3.Connection, *, title: str, brand: str | None,
                   tokens: list[str], qty: Quantity | None, category: str | None,
                   image_url: str | None) -> int:
    cur = conn.execute(
        """INSERT INTO products (brand, name, norm_name, qty_value, qty_unit, category, image_url)
           VALUES (?,?,?,?,?,?,?)""",
        (brand, title, json.dumps(tokens), qty.value if qty else None,
         qty.unit if qty else None, category, image_url),
    )
    return cur.lastrowid


def relink(conn: sqlite3.Connection, listing_id: int, product_id: int) -> None:
    """Manual correction from the review UI / CLI. Locks the match."""
    conn.execute(
        "UPDATE listings SET product_id=?, match_score=1.0, match_locked=1 WHERE id=?",
        (product_id, listing_id),
    )
    conn.commit()
