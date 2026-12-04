"""Per-platform browser settings.

URLs here are starting points and WILL drift - the apps change their web
frontends often. Verify each one in a normal browser and adjust. Amazon Now
and Flipkart Minutes are primarily in-app experiences; if their web pages do
not show hyperlocal prices for your pincode, they need an app-traffic approach
(see README) and are disabled here until verified.
"""
from __future__ import annotations

from dataclasses import dataclass, field
from urllib.parse import quote_plus

from .extract import FieldHints


@dataclass
class PlatformSite:
    id: str
    home_url: str
    search_url: str                 # contains {q}
    enabled: bool = True
    json_url_hints: list[str] = field(default_factory=list)  # substrings of API urls to keep
    hints: FieldHints = field(default_factory=FieldHints)
    scrolls: int = 3                # infinite-scroll pages to load per search

    def search(self, query: str) -> str:
        return self.search_url.format(q=quote_plus(query))


SITES: dict[str, PlatformSite] = {
    s.id: s for s in [
        PlatformSite("blinkit", "https://blinkit.com/", "https://blinkit.com/s/?q={q}",
                     json_url_hints=["/v1/layout/search"],
                     hints=FieldHints(url_template="https://blinkit.com/prn/x/prid/{id}")),
        PlatformSite("zepto", "https://www.zepto.com/", "https://www.zepto.com/search?query={q}",
                     # Check a dump: if prices look 100x too big, set price_divisor=100.
                     hints=FieldHints(url_prefix="https://www.zepto.com")),
        PlatformSite("instamart", "https://www.swiggy.com/instamart",
                     "https://www.swiggy.com/instamart/search?query={q}"),
        PlatformSite("bigbasket", "https://www.bigbasket.com/", "https://www.bigbasket.com/ps/?q={q}",
                     hints=FieldHints(url_prefix="https://www.bigbasket.com")),
        PlatformSite("jiomart", "https://www.jiomart.com/", "https://www.jiomart.com/search/{q}",
                     hints=FieldHints(url_prefix="https://www.jiomart.com")),
        PlatformSite("flipkart_minutes", "https://www.flipkart.com/",
                     "https://www.flipkart.com/search?q={q}&marketplace=HYPERLOCAL", enabled=False),
        PlatformSite("amazon_now", "https://www.amazon.in/", "https://www.amazon.in/s?k={q}",
                     enabled=False),
    ]
}
