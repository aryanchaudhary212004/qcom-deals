from datetime import datetime, timedelta, timezone

import pytest

from qdeals import analytics, db
from qdeals.ingest import Ingestor
from qdeals.matching import similarity
from qdeals.models import ScrapedItem
from qdeals.normalize import guess_brand, name_tokens, parse_quantity, unit_price
from qdeals.scrapers.extract import FieldHints, extract_items


# ---------------------------------------------------------------- normalize

@pytest.mark.parametrize("text,value,unit", [
    ("Amul Taaza Toned Milk (500ml)", 500, "ml"),
    ("Amul Taaza Toned Milk - Pouch, 0.5 L", 500, "ml"),
    ("Lay's Classic Salted 2 x 52 g", 104, "g"),
    ("Coca-Cola 750ml x 2", 1500, "ml"),
    ("Aashirvaad Atta 5 kg", 5000, "g"),
    ("Eggs 6 pcs", 6, "pc"),
    ("Maggi Noodles 70 g (Pack of 4)", 280, "g"),
])
def test_parse_quantity(text, value, unit):
    q = parse_quantity(text)
    assert q and q.value == pytest.approx(value) and q.unit == unit


def test_pack_text_wins_over_title():
    assert parse_quantity("1 L", "Some Milk 500 ml").value == 1000


def test_unit_price():
    assert unit_price(30, parse_quantity("500 ml")) == pytest.approx(6.0)


def test_brand_aliases():
    assert guess_brand("Lay's Magic Masala") == "lays"
    assert guess_brand("HALDIRAM'S Bhujia") == "haldirams"


def test_similarity_same_vs_variant():
    a = name_tokens("Amul Taaza Homogenised Toned Milk", "amul")
    b = name_tokens("Amul Taaza Toned Milk - Pouch", "amul")
    c = name_tokens("Lay's Classic Salted", "lays")
    d = name_tokens("Lay's Magic Masala", "lays")
    assert similarity(a, b) > 0.7
    assert similarity(c, d) < 0.3


# ---------------------------------------------------------------- matching

@pytest.fixture
def conn(tmp_path):
    c = db.connect(tmp_path / "t.sqlite3")
    db.init_db(c)
    return c


def _item(platform, sku, title, price, pack=None, ts=None, **kw):
    return ScrapedItem(platform=platform, platform_sku=sku, title=title, price=price,
                       pincode="560034", pack_text=pack,
                       ts=ts or datetime(2026, 12, 1, tzinfo=timezone.utc), **kw)


def test_matching_links_same_product_and_splits_sizes(conn):
    ing = Ingestor(conn)
    ing.add_many([
        _item("blinkit", "b1", "Amul Taaza Toned Milk", 28, "500 ml"),
        _item("zepto", "z1", "Amul Taaza Toned Milk (Pouch)", 29, "0.5 L"),
        _item("instamart", "i1", "Amul Taaza Toned Milk", 54, "1 L"),        # different size
        _item("zepto", "z2", "Amul Gold Full Cream Milk", 35, "500 ml"),       # different product
    ])
    rows = {r["platform_sku"]: r["product_id"] for r in conn.execute("SELECT * FROM listings")}
    assert rows["b1"] == rows["z1"]
    assert rows["i1"] != rows["b1"]
    assert rows["z2"] != rows["b1"]


# ---------------------------------------------------------------- analytics

def _history(conn, prices, platform="blinkit", sku="b1", mrp=100):
    ing = Ingestor(conn)
    start = datetime(2026, 11, 1, tzinfo=timezone.utc)
    ing.add_many(_item(platform, sku, "Test Brand Widget", p, "1 kg",
                       ts=start + timedelta(hours=12 * i), mrp=mrp) for i, p in enumerate(prices))


def test_atl_and_deal(conn):
    _history(conn, [90, 92, 88, 91, 90, 89, 90, 92, 91, 90, 70])
    snap = analytics.Snapshot(conn, 1)
    s = next(iter(snap.stats.values()))
    assert s.is_atl and s.prev_atl == 88 and s.current == 70
    assert analytics.deals_today(snap)[0]["listing_id"] == s.listing_id


def test_glitch_detected_but_not_normal_promo(conn):
    _history(conn, [90, 92, 88, 91, 90, 89, 90, 92, 91, 90, 12])
    snap = analytics.Snapshot(conn, 1)
    g = analytics.glitches(snap)
    assert g and g[0]["kind"] == "price_glitch"


def test_promo_is_not_glitch(conn):
    _history(conn, [90, 92, 88, 91, 90, 89, 90, 92, 91, 90, 78])
    assert analytics.glitches(analytics.Snapshot(conn, 1)) == []


def test_above_mrp(conn):
    _history(conn, [90] * 10 + [110], mrp=100)
    g = analytics.glitches(analytics.Snapshot(conn, 1))
    assert g[0]["kind"] == "above_mrp"


def test_forecast_shape(conn):
    import random
    rng = random.Random(1)
    _history(conn, [rng.choice([80, 90, 90, 90, 100]) for _ in range(80)])
    snap = analytics.Snapshot(conn, 1)
    lid = next(iter(snap.points))
    f = analytics.forecast(snap.points[lid], 100)
    assert 0 <= f["p_lower"] <= 1 and f["verdict"]


# ---------------------------------------------------------------- extractor

def test_generic_extractor_finds_nested_products():
    payload = {"data": {"widgets": [
        {"type": "banner", "title": "Big Sale"},
        {"items": [
            {"product_id": 11, "name": "Amul Butter", "unit": "100 g",
             "price": {"sp": 56, "mrp": 60}, "inventory": 5, "image_url": "x.jpg"},
            {"product_id": 12, "name": "Amul Cheese Slices", "unit": "200 g",
             "selling_price": "₹ 145", "mrp": 160, "out_of_stock": True},
        ]}]}}
    items = {i.platform_sku: i for i in extract_items(payload, platform="blinkit", pincode="560034")}
    assert set(items) == {"11", "12"}
    assert items["11"].price == 56 and items["11"].mrp == 60 and items["11"].pack_text == "100 g"
    assert items["12"].price == 145 and items["12"].in_stock is False


def test_extractor_price_divisor():
    payload = [{"id": "a", "name": "Some Milk 500 ml", "sellingPrice": 2900, "mrp": 3000}]
    it = extract_items(payload, platform="zepto", pincode="1", hints=FieldHints(price_divisor=100))[0]
    assert it.price == 29 and it.mrp == 30
