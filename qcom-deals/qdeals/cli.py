"""Command line: python -m qdeals <command>   (see README for the full workflow)"""
from __future__ import annotations

import argparse
import sys
import time
from pathlib import Path

from . import config, db, matching
from .ingest import Ingestor
from .service import Service

WATCHLIST = config.ROOT / "watchlist.txt"


def _conn():
    c = db.connect()
    db.init_db(c)
    return c


def _table(rows: list[list], headers: list[str]) -> None:
    rows = [[("" if v is None else str(v)) for v in r] for r in rows]
    widths = [max(len(h), *(len(r[i]) for r in rows)) if rows else len(h) for i, h in enumerate(headers)]
    widths = [min(w, 48) for w in widths]
    line = "  ".join(h.ljust(w) for h, w in zip(headers, widths))
    print(line + "\n" + "-" * len(line))
    for r in rows:
        print("  ".join(v[:w].ljust(w) for v, w in zip(r, widths)))


def _rs(v):
    return f"₹{v:g}" if isinstance(v, (int, float)) else ""


# ------------------------------------------------------------------ commands

def cmd_demo(a):
    from .scrapers.simulated import LOCATIONS, Simulator
    if config.DB_PATH.exists() and not a.keep:
        config.DB_PATH.unlink()
        for ext in ("-wal", "-shm"):
            Path(str(config.DB_PATH) + ext).unlink(missing_ok=True)
    conn = _conn()
    for pin, city, label in LOCATIONS:
        db.upsert_location(conn, pin, city, label)
    conn.commit()
    sim = Simulator(days=a.days)
    t = time.time()
    n = Ingestor(conn).add_many(sim.run())
    print(f"Loaded {n:,} simulated price points in {time.time()-t:.1f}s -> {config.DB_PATH}")
    print("Planted events (should show up in glitches / all-time lows):")
    for e in sim.planted:
        print(f"  {e['event']:<14} {e['platform']:<17} {e['title']}")


def cmd_setup_location(a):
    from .scrapers.browser import setup_location
    conn = _conn()
    db.upsert_location(conn, a.pincode, a.city, a.label)
    conn.commit()
    setup_location(a.platform, a.pincode)


def _queries(a) -> list[str]:
    if a.query:
        return a.query
    if not WATCHLIST.exists():
        sys.exit(f"No queries given and {WATCHLIST.name} not found")
    return [l.strip() for l in WATCHLIST.read_text(encoding="utf-8").splitlines() if l.strip() and not l.startswith("#")]


def _platforms(a, pincode: str) -> list[str]:
    from .scrapers.browser import profile_dir
    from .scrapers.platforms import SITES
    if a.platform:
        return a.platform
    ready = [p for p, s in SITES.items() if s.enabled and profile_dir(p, pincode).exists()]
    if not ready:
        sys.exit(f"No platform has a saved location for {pincode}. Run setup-location first.")
    return ready


def cmd_scrape(a):
    from .scrapers.browser import scrape
    conn = _conn()
    ing = Ingestor(conn)
    queries = _queries(a)
    for plat in _platforms(a, a.pincode):
        items = scrape(plat, a.pincode, queries, headless=a.headless, dump=a.dump)
        print(f"{plat}: stored {ing.add_many(items)} prices")


def cmd_compare(a):
    """Live: scrape one search on every ready app now, then print a fresh comparison."""
    from .scrapers.browser import scrape
    conn = _conn()
    ing = Ingestor(conn)
    for plat in _platforms(a, a.pincode):
        try:
            ing.add_many(scrape(plat, a.pincode, [a.text], headless=a.headless, delay=(0, 0)))
        except Exception as e:
            print(f"{plat}: failed ({e})")
    a.query_text = a.text
    cmd_search(a)


def cmd_search(a):
    svc = Service(_conn())
    for prod in svc.search(getattr(a, "query_text", None) or a.text, a.pincode):
        print(f"\n#{prod['product_id']} {prod['product_name']}  ({prod['unit_label']})")
        _table([[o["platform"], _rs(o["current"]), f"{o['unit_price']:.2f}" if o["unit_price"] else "",
                 _rs(o["atl"]), (o["current_ts"] or "")[:16].replace("T", " "),
                 "" if o["fresh"] else "STALE/OOS"] for o in prod["offers"]],
               ["platform", "now", "unit", "all-time low", "checked (UTC)", ""])


def cmd_deals(a):
    svc = Service(_conn())
    rows = svc.deals(a.pincode, a.limit)
    _table([[d["product_name"], d["platform"], _rs(d["current"]), _rs(d["median30"]),
             f"{d['pct_vs_median30']}%", "ATL" if d["is_atl"] else "", d["deal_score"]] for d in rows],
           ["product", "platform", "now", "usual", "vs usual", "", "score"])


def cmd_atl(a):
    svc = Service(_conn())
    rows = svc.atl(a.pincode, a.limit)
    _table([[d["product_name"], d["platform"], _rs(d["current"]), _rs(d["prev_atl"]),
             _rs(d["median30"])] for d in rows],
           ["product", "platform", "now", "previous low", "usual"])


def cmd_glitches(a):
    svc = Service(_conn())
    rows = svc.glitches(a.pincode, a.limit)
    _table([[d["confidence"], d["kind"], d["product_name"], d["platform"], _rs(d["current"]),
             d["reason"]] for d in rows],
           ["conf", "kind", "product", "platform", "now", "why"])


def cmd_review(a):
    """Show the matches most worth a human look."""
    conn = _conn()
    rows = conn.execute(
        """SELECT l.id, l.platform, l.title, l.pack_text, l.product_id, p.name AS product, l.match_score
           FROM listings l JOIN products p ON p.id = l.product_id
           WHERE l.match_locked = 0 AND l.match_score < 1.0
           ORDER BY l.match_score LIMIT ?""", (a.limit,)).fetchall()
    print("Auto-matched listings, least confident first:")
    _table([[r["id"], r["platform"], r["title"], r["pack_text"], r["product_id"], r["product"],
             r["match_score"]] for r in rows],
           ["listing", "platform", "title", "pack", "prod", "matched to", "score"])
    singles = conn.execute(
        """SELECT p.id, p.brand, p.name, p.qty_value, p.qty_unit, MIN(l.platform) AS platform
           FROM products p JOIN listings l ON l.product_id = p.id
           GROUP BY p.id HAVING COUNT(DISTINCT l.platform) = 1 ORDER BY p.brand LIMIT ?""",
        (a.limit,)).fetchall()
    print("\nProducts seen on only one app (possible missed matches):")
    _table([[r["id"], r["brand"], r["name"], f"{r['qty_value'] or ''}{r['qty_unit'] or ''}",
             r["platform"]] for r in singles], ["prod", "brand", "name", "qty", "platform"])
    print("\nFix with: qdeals link <listing_id> <product_id>   or   qdeals unlink <listing_id>")


def cmd_link(a):
    conn = _conn()
    matching.relink(conn, a.listing_id, a.product_id)
    print(f"Listing {a.listing_id} -> product {a.product_id} (locked)")


def cmd_unlink(a):
    from .normalize import guess_brand, name_tokens, parse_quantity
    conn = _conn()
    l = conn.execute("SELECT * FROM listings WHERE id=?", (a.listing_id,)).fetchone()
    qty = parse_quantity(l["pack_text"], l["title"])
    brand = guess_brand(l["title"], l["brand"])
    pid = matching.create_product(conn, title=l["title"], brand=brand,
                                  tokens=name_tokens(l["title"], brand), qty=qty,
                                  category=l["category"], image_url=l["image_url"])
    matching.relink(conn, a.listing_id, pid)
    print(f"Listing {a.listing_id} split into new product {pid} (locked)")


def cmd_serve(a):
    import uvicorn
    print(f"Dashboard: http://{a.host}:{a.port}")
    uvicorn.run("qdeals.api:app", host=a.host, port=a.port, log_level="warning")


def main(argv=None):
    ap = argparse.ArgumentParser(prog="qdeals", description="Quick-commerce price tracker")
    sub = ap.add_subparsers(dest="cmd", required=True)
    pin = {"default": None, "help": "pincode (default: first location)"}

    s = sub.add_parser("demo", help="load simulated data to try everything offline")
    s.add_argument("--days", type=int, default=90)
    s.add_argument("--keep", action="store_true", help="do not wipe the existing database")
    s.set_defaults(fn=cmd_demo)

    s = sub.add_parser("setup-location", help="set your delivery address once per app")
    s.add_argument("platform"); s.add_argument("pincode")
    s.add_argument("--city", default="unknown"); s.add_argument("--label")
    s.set_defaults(fn=cmd_setup_location)

    s = sub.add_parser("scrape", help="scrape watchlist.txt (or -q queries) on ready apps")
    s.add_argument("pincode"); s.add_argument("-p", "--platform", action="append")
    s.add_argument("-q", "--query", action="append")
    s.add_argument("--dump", action="store_true", help="save raw JSON to data/raw for debugging")
    s.add_argument("--headless", action="store_true", help="hide the browser (may get no data)")
    s.add_argument("--headed", action="store_true", help=argparse.SUPPRESS)  # old flag, now default
    s.set_defaults(fn=cmd_scrape)

    s = sub.add_parser("compare", help="LIVE compare one search across all ready apps")
    s.add_argument("pincode"); s.add_argument("text"); s.add_argument("-p", "--platform", action="append")
    s.add_argument("--headless", action="store_true")
    s.add_argument("--headed", action="store_true", help=argparse.SUPPRESS)
    s.set_defaults(fn=cmd_compare)

    s = sub.add_parser("search", help="compare from stored data")
    s.add_argument("text"); s.add_argument("--pincode", **pin); s.set_defaults(fn=cmd_search)

    for name, fn, lim in [("deals", cmd_deals, 25), ("atl", cmd_atl, 50),
                          ("glitches", cmd_glitches, 25), ("review", cmd_review, 30)]:
        s = sub.add_parser(name)
        s.add_argument("--pincode", **pin); s.add_argument("--limit", type=int, default=lim)
        s.set_defaults(fn=fn)

    s = sub.add_parser("link", help="manually match a listing to a product")
    s.add_argument("listing_id", type=int); s.add_argument("product_id", type=int)
    s.set_defaults(fn=cmd_link)
    s = sub.add_parser("unlink", help="split a wrongly matched listing into its own product")
    s.add_argument("listing_id", type=int); s.set_defaults(fn=cmd_unlink)

    s = sub.add_parser("serve", help="run the dashboard")
    s.add_argument("--host", default="127.0.0.1"); s.add_argument("--port", type=int, default=8000)
    s.set_defaults(fn=cmd_serve)

    for stream in (sys.stdout, sys.stderr):  # Windows consoles default to cp1252
        try:
            stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass
    a = ap.parse_args(argv)
    a.fn(a)


if __name__ == "__main__":
    main()
