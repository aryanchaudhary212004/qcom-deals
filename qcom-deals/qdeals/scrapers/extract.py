"""Generic product extraction from any JSON the apps' web frontends load.

Instead of hard-coding each private API (which change often), the browser
engine captures every JSON response a search page loads and this module walks
it looking for objects that look like product cards: something with a name and
a price. Per-platform `FieldHints` let you pin exact keys once you have looked
at a raw dump (run `qdeals scrape ... --dump` and open data/raw/).
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterator

from ..models import ScrapedItem

NAME_KEYS = ["product_name", "productName", "display_name", "displayName", "name", "title"]
ID_KEYS = ["product_id", "productId", "variant_id", "variantId", "sku_id", "skuId",
           "item_id", "itemId", "id", "pid", "sku"]
PRICE_KEYS = ["selling_price", "sellingPrice", "offer_price", "offerPrice", "final_price",
              "finalPrice", "discounted_price", "discountedPrice", "sp", "price", "store_price",
              "storePrice"]
MRP_KEYS = ["mrp", "MRP", "max_retail_price", "maxRetailPrice", "list_price", "listPrice",
            "original_price", "originalPrice", "marked_price", "markedPrice"]
MEMBER_KEYS = ["member_price", "memberPrice", "pass_price", "passPrice", "super_saver_price"]
PACK_KEYS = ["unit", "quantity", "pack_size", "packSize", "pack_desc", "packDesc",
             "weight", "variant", "unit_quantity", "unitQuantity", "pack"]
BRAND_KEYS = ["brand", "brand_name", "brandName"]
STOCK_KEYS = ["in_stock", "inStock", "is_in_stock", "available", "is_available", "isAvailable"]
OOS_KEYS = ["out_of_stock", "outOfStock", "is_sold_out", "soldOut", "sold_out"]
INVENTORY_KEYS = ["inventory", "available_quantity", "availableQuantity", "max_allowed_quantity"]
IMAGE_KEYS = ["image_url", "imageUrl", "image", "thumbnail", "img", "images"]
URL_KEYS = ["url", "product_url", "productUrl", "deeplink", "slug"]


@dataclass
class FieldHints:
    """Per-platform overrides discovered from raw dumps (dot paths allowed)."""
    name: list[str] = field(default_factory=list)
    id: list[str] = field(default_factory=list)
    price: list[str] = field(default_factory=list)
    mrp: list[str] = field(default_factory=list)
    pack: list[str] = field(default_factory=list)
    price_divisor: float = 1.0     # e.g. 100 if an API returns paise
    url_prefix: str = ""
    url_template: str = ""         # e.g. "https://site/p/{id}" when cards carry no web link


def _get(d: dict, path: str) -> Any:
    cur: Any = d
    for part in path.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            return None
    return cur


def _first(d: dict, keys: list[str]) -> Any:
    for k in keys:
        v = _get(d, k) if "." in k else d.get(k)
        if v not in (None, "", [], {}):
            return v
    return None


def _money(v: Any, divisor: float) -> float | None:
    if isinstance(v, dict):  # {"value": 49, "currency": "INR"} or {"sp": 49, "mrp": 55}
        v = _first(v, ["value", "amount", "sp", "selling_price", "offer", "final", "price"])
    if isinstance(v, str):
        v = v.replace("₹", "").replace(",", "").replace("Rs.", "").strip()
        try:
            v = float(v)
        except ValueError:
            return None
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    v = float(v) / divisor
    return v if 0 < v < 200_000 else None


def _image(v: Any) -> str | None:
    if isinstance(v, list) and v:
        v = v[0]
    if isinstance(v, dict):
        v = _first(v, ["url", "image_url", "src", "path"])
    return v if isinstance(v, str) else None


def _walk(obj: Any, depth: int = 0) -> Iterator[dict]:
    if depth > 25:
        return
    if isinstance(obj, dict):
        yield obj
        for v in obj.values():
            yield from _walk(v, depth + 1)
    elif isinstance(obj, list):
        for v in obj:
            yield from _walk(v, depth + 1)


def extract_items(payload: Any, *, platform: str, pincode: str,
                  hints: FieldHints | None = None) -> list[ScrapedItem]:
    h = hints or FieldHints()
    seen: set[str] = set()
    out: list[ScrapedItem] = []
    for d in _walk(payload):
        name = _first(d, h.name + NAME_KEYS)
        if not isinstance(name, str) or len(name) < 3:
            continue
        raw_price = _first(d, h.price + PRICE_KEYS)
        # price objects like {"price": {"sp": 49, "mrp": 55}}
        price_obj = raw_price if isinstance(raw_price, dict) else None
        price = _money(raw_price, h.price_divisor)
        if price is None:
            continue
        mrp = _money(_first(d, h.mrp + MRP_KEYS) or (price_obj or {}).get("mrp"), h.price_divisor)
        if mrp is not None and mrp < price * 0.5:   # probably a different field, ignore
            mrp = None
        pid = _first(d, h.id + ID_KEYS)
        sku = str(pid) if pid is not None else f"name:{name.strip().lower()}"
        pack = _first(d, h.pack + PACK_KEYS)
        pack = pack if isinstance(pack, str) else (str(pack) if isinstance(pack, (int, float)) else None)
        brand = _first(d, BRAND_KEYS)
        if isinstance(brand, dict):
            brand = _first(brand, ["name", "brand_name"])

        in_stock = True
        st = _first(d, STOCK_KEYS)
        if isinstance(st, bool):
            in_stock = st
        oos = _first(d, OOS_KEYS)
        if isinstance(oos, bool) and oos:
            in_stock = False
        inv = _first(d, INVENTORY_KEYS)
        if isinstance(inv, (int, float)) and not isinstance(inv, bool) and inv <= 0:
            in_stock = False

        url = _first(d, URL_KEYS)
        url = (h.url_prefix + url) if isinstance(url, str) and not url.startswith("http") and h.url_prefix else url
        if h.url_template and pid is not None:
            url = h.url_template.format(id=pid)        

        key = f"{sku}|{price}"
        if key in seen:
            continue
        seen.add(key)
        out.append(ScrapedItem(
            platform=platform, platform_sku=sku, title=name.strip(), price=round(price, 2),
            pincode=pincode, mrp=mrp, member_price=_money(_first(d, MEMBER_KEYS), h.price_divisor),
            pack_text=pack, brand=brand if isinstance(brand, str) else None, in_stock=in_stock,
            url=url if isinstance(url, str) else None, image_url=_image(_first(d, IMAGE_KEYS)),
        ))
    # Prefer the most specific object per SKU (inner variant objects come later in the walk)
    by_sku: dict[str, ScrapedItem] = {}
    for it in out:
        prev = by_sku.get(it.platform_sku)
        if prev is None or (it.mrp and not prev.mrp) or (it.pack_text and not prev.pack_text):
            by_sku[it.platform_sku] = it
    return list(by_sku.values())
