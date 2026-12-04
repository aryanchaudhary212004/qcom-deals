"""Playwright engine: open a search page as a real user would, capture the JSON
the page loads, and extract product cards from it.

Location is set once per (platform, pincode) by YOU in a visible browser
window (`qdeals setup-location blinkit 560001`). The session is kept in a
persistent browser profile under data/profiles/ and reused for scraping.

Scraping runs in a normal, visible browser window by default (some sites send
no data to headless browsers). Be a good citizen: this is for personal,
low-volume use. Keep delays, keep the query list small, and do not hammer the
sites. Scraping may breach a platform's terms of service - read them and
decide for yourself.
"""
from __future__ import annotations

import json
import random
import re
import time
from datetime import datetime
from pathlib import Path

from .. import config
from ..models import ScrapedItem
from .extract import extract_items
from .platforms import SITES, PlatformSite

RESULT_WAIT_MS = 20_000   # how long to wait for the first search-result response
SCROLL_WAIT_MS = 2_000    # pause after each scroll for the next page of results


def profile_dir(platform: str, pincode: str) -> Path:
    return config.DATA_DIR / "profiles" / f"{platform}_{pincode}"


def _launch(pw, platform: str, pincode: str, headless: bool):
    return pw.chromium.launch_persistent_context(
        str(profile_dir(platform, pincode)), headless=headless, locale="en-IN",
        timezone_id="Asia/Kolkata", viewport={"width": 1280, "height": 900},
    )


def setup_location(platform: str, pincode: str) -> None:
    """Open a visible browser so you can set the delivery location once."""
    from playwright.sync_api import sync_playwright

    site = SITES[platform]
    with sync_playwright() as pw:
        ctx = _launch(pw, platform, pincode, headless=False)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        page.goto(site.home_url)
        input(f"\nSet the delivery location to {pincode} in the {platform} window "
              f"(and sign in if the site requires it).\nThen press Enter here to save the session... ")
        ctx.close()
    print(f"Saved profile: {profile_dir(platform, pincode)}")


def _is_result(site: PlatformSite, url: str) -> bool:
    return not site.json_url_hints or any(h in url for h in site.json_url_hints)


def scrape(platform: str, pincode: str, queries: list[str], *, headless: bool = False,
           dump: bool = False, delay: tuple[float, float] = (4.0, 9.0)) -> list[ScrapedItem]:
    from playwright.sync_api import sync_playwright

    site: PlatformSite = SITES[platform]
    if not profile_dir(platform, pincode).exists():
        raise SystemExit(f"No saved location for {platform}/{pincode}. "
                         f"Run: qdeals setup-location {platform} {pincode}")
    raw_dir = config.DATA_DIR / "raw" / platform / datetime.now().strftime("%Y%m%d-%H%M%S")
    items: dict[str, ScrapedItem] = {}

    with sync_playwright() as pw:
        ctx = _launch(pw, platform, pincode, headless=headless)
        page = ctx.pages[0] if ctx.pages else ctx.new_page()
        captured: list[tuple[str, object]] = []

        def on_response(resp):
            try:
                ctype = resp.headers.get("content-type", "")
                if "json" not in ctype or resp.status != 200 or not _is_result(site, resp.url):
                    return
                captured.append((resp.url, resp.json()))
            except Exception:
                pass

        page.on("response", on_response)
        for qi, q in enumerate(queries):
            captured.clear()
            try:
                # Do not wait for "networkidle": these apps keep connections open forever.
                page.goto(site.search(q), wait_until="domcontentloaded", timeout=45_000)
                waited = 0
                while not captured and waited < RESULT_WAIT_MS:
                    page.wait_for_timeout(500)
                    waited += 500
                for _ in range(site.scrolls if captured else 0):
                    page.mouse.wheel(0, 2500)
                    page.wait_for_timeout(SCROLL_WAIT_MS)
            except Exception as e:  # keep going with other queries
                print(f"  [{platform}] '{q}': {e.__class__.__name__}: {str(e).splitlines()[0]}")

            safe = re.sub(r"[^a-z0-9]+", "_", q.lower())[:40]
            if not captured:
                shot = raw_dir / f"{safe}_NO_RESULTS.png"
                try:
                    raw_dir.mkdir(parents=True, exist_ok=True)
                    page.screenshot(path=str(shot))
                    print(f"  [{platform}/{pincode}] '{q}': no search results captured - "
                          f"see what the page showed: {shot}")
                except Exception:
                    print(f"  [{platform}/{pincode}] '{q}': no search results captured")
            found = 0
            for i, (url, payload) in enumerate(captured):
                if dump:
                    raw_dir.mkdir(parents=True, exist_ok=True)
                    (raw_dir / f"{safe}_{i:02d}.json").write_text(
                        json.dumps({"url": url, "payload": payload}, ensure_ascii=False, indent=1),
                        encoding="utf-8")
                for it in extract_items(payload, platform=platform, pincode=pincode, hints=site.hints):
                    items[it.platform_sku] = it
                    found += 1
            if captured:
                print(f"  [{platform}/{pincode}] '{q}': {len(captured)} result pages, {found} products")
            if qi < len(queries) - 1:
                time.sleep(random.uniform(*delay))
        ctx.close()
    return list(items.values())