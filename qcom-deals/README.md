# QDeals – quick commerce price tracker (personal / learning project)

Tracks prices on Blinkit, Zepto, Swiggy Instamart, BigBasket (BB Now), JioMart,
Flipkart Minutes and Amazon Now **for your own delivery address**, and shows:

- **Deals today** – biggest drops vs each listing's usual (30-day median) price
- **All-time lows** – listings at the lowest price ever recorded at your location
- **Cheapest app** – same product across apps, compared per 100 g / 100 ml / piece
- **Price errors** – likely pricing mistakes, prices above MRP, wrong pack sizes
- **Price history chart** per product with every app, the all-time low, and a
  *"should you wait?"* estimate (chance of a lower price in the next 7 days, best weekday)

## Why this is more accurate than the comparison apps

| Common failure | What QDeals does |
|---|---|
| Wrong dark store / generic city price | Each app uses a browser session where **you** set your exact address once |
| Stale cached prices | Every price stores its timestamp; the UI shows "checked 12 min ago"; `compare` fetches live |
| 500 ml matched with 1 L, or two flavours mixed up | Strict matching: same brand + same pack size + similar name, otherwise no match. Manual fixes are locked. |
| Member prices mixed with normal prices | `member_price` is stored separately from `price` |
| Different pack sizes | All comparisons use unit price |

## Quick start (offline demo, no scraping)

```bash
python -m venv .venv && source .venv/bin/activate      # Windows: .venv\Scripts\activate
pip install -r requirements.txt
python -m playwright install chromium                    # only needed for real scraping

python -m qdeals demo          # 90 days of simulated prices for 3 Bengaluru pincodes
python -m qdeals deals         # CLI views: deals / atl / glitches / search "amul milk"
python -m qdeals serve         # dashboard at http://127.0.0.1:8000
python -m pytest -q            # tests
```

The demo plants pricing mistakes, all-time lows, an above-MRP listing and a
wrong pack size; `demo` prints them so you can check the detectors catch them.

## Real data: your address, your sessions

1. **Set your location once per app** (opens a visible browser; set the address,
   sign in if the site asks, then press Enter in the terminal):
   ```bash
   python -m qdeals setup-location blinkit 560034 --city Bengaluru --label Home
   python -m qdeals setup-location zepto 560034
   python -m qdeals setup-location instamart 560034
   ```
2. **First scrape with raw dumps on**, then look at what came back:
   ```bash
   python -m qdeals scrape 560034 -p blinkit -q "amul milk" --dump --headed
   ```
   Raw JSON lands in `data/raw/<platform>/…`. The generic extractor finds most
   product cards automatically. If prices look 100× too big, set
   `price_divisor=100` for that app in `qdeals/scrapers/platforms.py`; if it
   picks the wrong field, add the exact keys in that app's `FieldHints`.
3. **Live compare** one item across all ready apps:
   ```bash
   python -m qdeals compare 560034 "amul taaza 500 ml"
   ```
4. **Build history**: edit `watchlist.txt`, then schedule
   `python -m qdeals scrape 560034` a few times a day (cron / Task Scheduler).
   All-time lows and forecasts become meaningful after a week or two.
5. **Fix matches** when something looks off:
   ```bash
   python -m qdeals review                 # least confident matches + single-app products
   python -m qdeals link <listing> <product>
   python -m qdeals unlink <listing>
   ```

### Notes on each app
- Search URLs in `platforms.py` are starting points; the web frontends change
  often. If a search returns 0 products, open it with `--headed` and check.
- **Flipkart Minutes** and **Amazon Now** are disabled: they are mainly in-app,
  so their web pages may not show hyperlocal prices. Enable them only after
  confirming the website shows your pincode's prices. (Capturing app traffic
  with mitmproxy + an Android emulator is the advanced route.)
- Keep it low-volume and slow (default 4–9 s between searches). Scraping may
  breach an app's terms of service; this project is for personal learning.

## How the pieces fit

```
scrapers/browser.py   Playwright: open search page, capture JSON responses
scrapers/extract.py   find product cards in any JSON (name + price + mrp + pack…)
scrapers/simulated.py realistic fake data for offline development
ingest.py             store listing, match to product, append price point
normalize.py          pack-size parsing, brand aliases, name tokens, unit price
matching.py           conservative cross-app product matching
analytics.py          stats, all-time lows, deals, glitch detection, forecast
service.py / api.py   JSON API (Starlette)      web/index.html  dashboard
cli.py                every command above
```

Data model: `products` (canonical item) ← `listings` (one SKU on one app) ←
`price_points` (listing × pincode × time → price, MRP, member price, stock).

### How detection works
- **All-time low**: current ≤ every earlier price for that listing at that
  pincode, with at least 6 observations over 3+ days.
- **Price mistake**: ≤55% of its own usual price *and* a robust z-score below −4
  (so normal promos are ignored), confirmed against other apps' unit prices
  when available (high confidence).
- **Pack size?**: much cheaper per unit than the same item elsewhere but stable
  in its own history → the listed pack size is probably wrong, not a deal.
- **Above MRP**: selling price > MRP.
- **Should you wait?**: looks at past days when the price was at a similar level
  and counts how often a ≥3% lower price followed within 7 days. It's an
  estimate from history, not a guarantee.

## Next steps
- Cart optimizer: cheapest app (or split) for a whole basket including delivery
  and handling fees
- Telegram bot alerts for price mistakes and watched items hitting a target
- Image-based matching for listings with poor titles
