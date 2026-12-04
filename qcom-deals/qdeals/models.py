"""Plain data objects passed between scrapers, ingestion and analytics."""
from __future__ import annotations

from dataclasses import dataclass, field
from datetime import datetime, timezone


def utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(microsecond=0)


@dataclass
class ScrapedItem:
    """One product card as seen on one platform at one pincode at one moment.

    Every scraper (real or simulated) must emit these. Prices are in rupees.
    """
    platform: str
    platform_sku: str
    title: str
    price: float
    pincode: str
    mrp: float | None = None
    member_price: float | None = None
    pack_text: str | None = None      # e.g. "500 ml", "2 x 200 g", "Pack of 6"
    brand: str | None = None
    category: str | None = None
    in_stock: bool = True
    url: str | None = None
    image_url: str | None = None
    ts: datetime = field(default_factory=utcnow)
    source: str = "scrape"
