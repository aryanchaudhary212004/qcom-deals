"""Realistic fake data so the whole pipeline can be built and demoed offline.

Simulates: per-platform and per-pincode price levels, promo cycles, weekend
dips, slow inflation, stock-outs, platform-specific title formats (to exercise
the matcher), and a few planted events in the latest snapshot: all-time lows,
pricing mistakes, an above-MRP listing and a pack-size mismatch.
"""
from __future__ import annotations

import random
from datetime import datetime, timedelta, timezone
from typing import Iterator

from ..models import ScrapedItem

LOCATIONS = [
    ("560034", "Bengaluru", "Koramangala"),
    ("560066", "Bengaluru", "Whitefield"),
    ("560001", "Bengaluru", "MG Road"),
]

# brand, name, size, unit ('g'|'ml'|'pc'), base price, category
CATALOGUE = [
    ("Amul", "Taaza Toned Milk", 500, "ml", 28, "Dairy"),
    ("Amul", "Gold Full Cream Milk", 1000, "ml", 70, "Dairy"),
    ("Amul", "Butter Pasteurised", 100, "g", 58, "Dairy"),
    ("Amul", "Masti Dahi", 400, "g", 36, "Dairy"),
    ("Mother Dairy", "Classic Curd", 400, "g", 35, "Dairy"),
    ("Britannia", "Good Day Cashew Cookies", 200, "g", 40, "Biscuits"),
    ("Parle", "Hide & Seek Chocolate Chip Cookies", 200, "g", 45, "Biscuits"),
    ("Britannia", "Brown Bread", 400, "g", 55, "Bakery"),
    ("Lay's", "Classic Salted Potato Chips", 52, "g", 20, "Snacks"),
    ("Lay's", "India's Magic Masala Potato Chips", 52, "g", 20, "Snacks"),
    ("Kurkure", "Masala Munch", 90, "g", 20, "Snacks"),
    ("Haldiram's", "Aloo Bhujia", 400, "g", 110, "Snacks"),
    ("Maggi", "2-Minute Masala Instant Noodles", 280, "g", 56, "Instant Food"),
    ("Coca-Cola", "Soft Drink", 750, "ml", 40, "Beverages"),
    ("Red Bull", "Energy Drink", 250, "ml", 125, "Beverages"),
    ("Tata", "Tea Gold", 500, "g", 330, "Beverages"),
    ("Nescafe", "Classic Instant Coffee", 100, "g", 345, "Beverages"),
    ("Aashirvaad", "Shudh Chakki Atta", 5000, "g", 285, "Staples"),
    ("Fortune", "Sunlite Refined Sunflower Oil", 1000, "ml", 165, "Staples"),
    ("Tata Sampann", "Unpolished Toor Dal", 1000, "g", 199, "Staples"),
    ("India Gate", "Basmati Rice Classic", 1000, "g", 215, "Staples"),
    ("Tata", "Salt Iodized", 1000, "g", 28, "Staples"),
    ("Madhur", "Pure Sugar", 1000, "g", 62, "Staples"),
    ("Surf Excel", "Matic Liquid Detergent Front Load", 2000, "ml", 499, "Household"),
    ("Vim", "Dishwash Liquid Gel Lemon", 750, "ml", 175, "Household"),
    ("Harpic", "Power Plus Toilet Cleaner Original", 1000, "ml", 219, "Household"),
    ("Colgate", "Strong Teeth Toothpaste", 200, "g", 120, "Personal Care"),
    ("Dove", "Cream Beauty Bathing Bar", 125, "g", 72, "Personal Care"),
    ("Dettol", "Original Liquid Handwash Refill", 750, "ml", 119, "Personal Care"),
    ("Head & Shoulders", "Anti Dandruff Shampoo Smooth & Silky", 340, "ml", 399, "Personal Care"),
    ("Gillette", "Mach3 Razor Cartridges", 2, "pc", 400, "Personal Care"),
    ("Whisper", "Ultra Clean Sanitary Pads XL", 30, "pc", 375, "Personal Care"),
    ("Pampers", "Active Baby Diapers Medium", 56, "pc", 1199, "Baby Care"),
    ("Cadbury", "Dairy Milk Silk Chocolate", 150, "g", 190, "Chocolates"),
    ("Kwality Wall's", "Cornetto Double Chocolate", 105, "ml", 55, "Ice Cream"),
    ("Kissan", "Fresh Tomato Ketchup", 950, "g", 140, "Sauces"),
    ("Kellogg's", "Corn Flakes Original", 475, "g", 199, "Breakfast"),
    ("Saffola", "Masala Oats Classic", 500, "g", 210, "Breakfast"),
    ("Eggoz", "Farm Fresh White Eggs", 6, "pc", 60, "Eggs"),
    ("Duracell", "AA Alkaline Batteries", 4, "pc", 199, "Electronics"),
]

PLATFORMS = ["blinkit", "zepto", "instamart", "bigbasket", "flipkart_minutes", "amazon_now", "jiomart"]


def _size(v: float, u: str, style: int) -> str:
    if u == "pc":
        return [f"{v:g} pcs", f"{v:g} units", f"Pack of {v:g}"][style % 3]
    big = "kg" if u == "g" else "L"
    if v >= 1000 and style % 2:
        return f"{v/1000:g} {big}"
    if v < 1000 and style == 3:
        return f"{v/1000:g} {big}"
    return f"{v:g} {u}" if style != 2 else f"{v:g}{u}"


def _title(platform: str, brand: str, name: str, v: float, u: str) -> tuple[str, str]:
    """Return (title, pack_text) in a platform-ish style."""
    i = PLATFORMS.index(platform)
    pack = _size(v, u, i % 4)
    styles = {
        "blinkit": f"{brand} {name}",
        "zepto": f"{brand} {name}",
        "instamart": f"{brand} {name}",
        "bigbasket": f"{brand} {name}",
        "flipkart_minutes": f"{brand.upper()} {name}",
        "amazon_now": f"{brand} {name} | {_size(v, u, 0)}",
        "jiomart": f"{brand} {name} {_size(v, u, 1)}",
    }
    return styles[platform], pack


class Simulator:
    def __init__(self, days: int = 90, step_hours: int = 12, seed: int = 7,
                 end: datetime | None = None):
        self.rng = random.Random(seed)
        self.days, self.step = days, step_hours
        end = end or datetime.now(timezone.utc)
        self.end = end.replace(minute=0, second=0, microsecond=0)
        self.planted: list[dict] = []

    def run(self) -> Iterator[ScrapedItem]:
        rng = self.rng
        steps = self.days * 24 // self.step
        times = [self.end - timedelta(hours=self.step * (steps - 1 - k)) for k in range(steps)]

        series = []  # (product idx, platform, base level, mrp)
        for pi, (brand, name, v, u, base, cat) in enumerate(CATALOGUE):
            mrp = round(base * rng.uniform(1.0, 1.15) + 0.4)
            for plat in PLATFORMS:
                if rng.random() < 0.15 and plat not in ("blinkit", "zepto"):
                    continue  # not every app stocks every item
                series.append((pi, plat, base * rng.gauss(1.0, 0.045), mrp))

        # plant special events on specific series (applied to last timestamp)
        idx = list(range(len(series)))
        rng.shuffle(idx)
        events = {}
        for j in idx[:3]:
            events[j] = "glitch"
        for j in idx[3:12]:
            events[j] = "atl"
        events[idx[12]] = "above_mrp"
        events[idx[13]] = "pack_mismatch"

        for j, (pi, plat, level, mrp) in enumerate(series):
            brand, name, v, u, base, cat = CATALOGUE[pi]
            ev = events.get(j)
            title, pack = _title(plat, brand, name, v, u)
            level_mult = 1.0
            if ev == "pack_mismatch":
                # platform lists the pack as double size but price is for the single pack
                pack = _size(v * 2, u, 0)
            sku = f"{plat[:3]}-{pi:04d}"
            for pin, city, _ in LOCATIONS:
                pin_mult = rng.gauss(1.0, 0.03)
                promo_left, promo_depth = 0, 0.0
                for k, ts in enumerate(times):
                    if promo_left == 0 and rng.random() < 0.05:
                        promo_left, promo_depth = rng.randint(2, 8), rng.uniform(0.06, 0.25)
                    disc = promo_depth if promo_left > 0 else 0.0
                    promo_left = max(0, promo_left - 1)
                    weekend = 0.03 if ts.weekday() >= 5 and cat in ("Snacks", "Beverages", "Ice Cream") else 0
                    drift = 1 + 0.03 * k / len(times)
                    p = level * pin_mult * drift * (1 - disc - weekend) * level_mult
                    p = min(round(p), mrp)
                    last = k == len(times) - 1
                    in_stock = rng.random() > 0.03 or last
                    if last and ev == "glitch":
                        p = max(1, round(p * rng.uniform(0.08, 0.3)))
                    elif last and ev == "atl":
                        p = max(1, round(level * pin_mult * 0.62))
                    elif last and ev == "above_mrp":
                        p = round(mrp * 1.12)
                    yield ScrapedItem(
                        platform=plat, platform_sku=sku, title=title, pack_text=pack,
                        price=float(p), mrp=float(mrp), pincode=pin, category=cat,
                        in_stock=in_stock, ts=ts, source="simulated",
                        url=None, image_url=None,
                    )
            if ev:
                self.planted.append({"event": ev, "platform": plat, "title": title})
