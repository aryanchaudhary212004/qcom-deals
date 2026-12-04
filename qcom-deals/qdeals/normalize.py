"""Turn messy platform titles into comparable facts.

"Amul Taaza Homogenised Toned Milk (500ml)"   -> brand amul, 500 ml
"Amul Taaza Toned Milk - Pouch, 0.5 L"         -> brand amul, 500 ml
"Lay's Classic Salted Chips 2 x 52 g"          -> brand lays, 104 g
"Maggi 2-Minute Noodles Masala (Pack of 4)"    -> qty only if a unit size is present
"""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass

# unit -> (base unit, multiplier)
_UNITS = {
    "kg": ("g", 1000), "kgs": ("g", 1000), "kilo": ("g", 1000), "kilogram": ("g", 1000),
    "g": ("g", 1), "gm": ("g", 1), "gms": ("g", 1), "gram": ("g", 1), "grams": ("g", 1), "gr": ("g", 1),
    "mg": ("g", 0.001),
    "l": ("ml", 1000), "lt": ("ml", 1000), "ltr": ("ml", 1000), "ltrs": ("ml", 1000),
    "litre": ("ml", 1000), "litres": ("ml", 1000), "liter": ("ml", 1000), "liters": ("ml", 1000),
    "ml": ("ml", 1), "mls": ("ml", 1),
    "pc": ("pc", 1), "pcs": ("pc", 1), "piece": ("pc", 1), "pieces": ("pc", 1),
    "unit": ("pc", 1), "units": ("pc", 1), "n": ("pc", 1), "nos": ("pc", 1),
    "tablets": ("pc", 1), "sachets": ("pc", 1), "rolls": ("pc", 1), "pods": ("pc", 1),
    "eggs": ("pc", 1),
}
_UNIT_RE = "|".join(sorted(map(re.escape, _UNITS), key=len, reverse=True))
_NUM = r"(\d+(?:[.,]\d+)?)"

# "2 x 500 ml", "2x500ml", "500 ml x 2"
_MULTI_A = re.compile(rf"\b(\d+)\s*[x×*]\s*{_NUM}\s*({_UNIT_RE})\b", re.I)
_MULTI_B = re.compile(rf"\b{_NUM}\s*({_UNIT_RE})\s*[x×*]\s*(\d+)\b", re.I)
_SINGLE = re.compile(rf"\b{_NUM}\s*({_UNIT_RE})\b", re.I)
_PACK_OF = re.compile(r"\b(?:pack|set|combo|box)\s*of\s*(\d+)\b", re.I)

STOPWORDS = {
    "the", "and", "with", "of", "for", "in", "a", "an", "new", "pack", "pouch", "bottle",
    "jar", "box", "packet", "pouches", "combo", "fresh", "pc", "pcs", "x", "set", "can",
    "tetra", "carton", "value", "free", "offer", "buy", "get",
}

# Brands with spellings that differ across apps. Extend as you see mismatches.
BRAND_ALIASES = {
    "lays": "lays", "lay s": "lays",
    "haldirams": "haldirams", "haldiram s": "haldirams", "haldiram": "haldirams",
    "britannia": "britannia", "amul": "amul", "mother dairy": "mother dairy",
    "coca cola": "coca cola", "coke": "coca cola", "nestle": "nestle", "maggi": "maggi",
    "tata": "tata", "tata sampann": "tata sampann", "aashirvaad": "aashirvaad",
    "fortune": "fortune", "surf excel": "surf excel", "colgate": "colgate",
    "parle": "parle", "kurkure": "kurkure", "dettol": "dettol", "dove": "dove",
}


@dataclass(frozen=True)
class Quantity:
    value: float          # total quantity in base unit
    unit: str             # 'g' | 'ml' | 'pc'
    count: int = 1        # number of packs in the listing

    def __str__(self) -> str:  # pragma: no cover - display only
        v = self.value
        if self.unit == "g" and v >= 1000:
            return f"{v/1000:g} kg"
        if self.unit == "ml" and v >= 1000:
            return f"{v/1000:g} L"
        return f"{v:g} {self.unit}"


def ascii_fold(s: str) -> str:
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


def clean(s: str) -> str:
    s = ascii_fold(s or "").lower()
    s = s.replace("&", " and ").replace("’", "'")
    s = re.sub(r"'s\b", "s", s)
    s = re.sub(r"[^a-z0-9.]+", " ", s)
    return re.sub(r"\s+", " ", s).strip()


def _num(s: str) -> float:
    return float(s.replace(",", "."))


def parse_quantity(*texts: str | None) -> Quantity | None:
    """Find the pack size in the pack text first, then the title."""
    for text in texts:
        if not text:
            continue
        t = ascii_fold(text)
        m = _MULTI_A.search(t)
        if m:
            count, size, unit = int(m.group(1)), _num(m.group(2)), m.group(3).lower()
            base, mul = _UNITS[unit]
            return Quantity(count * size * mul, base, count)
        m = _MULTI_B.search(t)
        if m:
            size, unit, count = _num(m.group(1)), m.group(2).lower(), int(m.group(3))
            base, mul = _UNITS[unit]
            return Quantity(count * size * mul, base, count)
        m = _SINGLE.search(t)
        if m:
            size, unit = _num(m.group(1)), m.group(2).lower()
            base, mul = _UNITS[unit]
            pack = _PACK_OF.search(t)
            count = int(pack.group(1)) if pack and base != "pc" else 1
            return Quantity(size * mul * count, base, count)
        pack = _PACK_OF.search(t)
        if pack:
            return Quantity(float(pack.group(1)), "pc", 1)
    return None


def guess_brand(title: str, brand: str | None = None) -> str | None:
    if brand:
        b = clean(brand)
        return BRAND_ALIASES.get(b, b) or None
    t = clean(title)
    for alias in sorted(BRAND_ALIASES, key=len, reverse=True):
        if t == alias or t.startswith(alias + " "):
            return BRAND_ALIASES[alias]
    first = t.split(" ", 1)[0] if t else ""
    return first or None


def name_tokens(title: str, brand: str | None = None) -> list[str]:
    """Descriptive tokens with brand, sizes and filler words removed."""
    t = ascii_fold(title)
    t = _MULTI_A.sub(" ", t)
    t = _MULTI_B.sub(" ", t)
    t = _SINGLE.sub(" ", t)
    t = _PACK_OF.sub(" ", t)
    t = clean(t)
    if brand:
        for alias, canon in BRAND_ALIASES.items():
            if canon == brand:
                t = re.sub(rf"\b{re.escape(alias)}\b", " ", t)
        t = re.sub(rf"\b{re.escape(brand)}\b", " ", t)
    toks = [w for w in t.split() if w not in STOPWORDS and not re.fullmatch(r"[\d.]+", w)]
    # crude singularisation so "chips"/"chip", "noodles"/"noodle" meet
    out = []
    for w in toks:
        if len(w) > 4 and re.search(r"(x|ch|sh)es$", w):
            w = w[:-2]
        elif len(w) > 3 and w.endswith("s") and not w.endswith("ss"):
            w = w[:-1]
        out.append(w)
    return sorted(set(out))


def unit_price(price: float, qty: Quantity | None) -> float | None:
    """Rupees per 100 g / 100 ml / 1 piece."""
    if not qty or qty.value <= 0:
        return None
    per = 100 if qty.unit in ("g", "ml") else 1
    return price / qty.value * per


def unit_label(unit: str | None) -> str:
    return {"g": "per 100 g", "ml": "per 100 ml", "pc": "per piece"}.get(unit or "", "")
