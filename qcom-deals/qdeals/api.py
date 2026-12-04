"""JSON API + dashboard. Run: qdeals serve   (or uvicorn qdeals.api:app)"""
from __future__ import annotations

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse
from starlette.routing import Route

from . import config, db
from .service import Service

_conn = db.connect()
db.init_db(_conn)
svc = Service(_conn)


def _int(req: Request, name: str, default: int) -> int:
    try:
        return max(1, min(500, int(req.query_params.get(name, default))))
    except ValueError:
        return default


def _wrap(fn):
    async def handler(req: Request):
        try:
            return JSONResponse(fn(req))
        except KeyError as e:
            return JSONResponse({"error": str(e).strip("'")}, status_code=404)
    return handler


def _pin(req: Request):
    return req.query_params.get("pincode") or None


routes = [
    Route("/", lambda req: FileResponse(config.ROOT / "web" / "index.html")),
    Route("/api/platforms", _wrap(lambda r: {k: {"name": p.name, "color": p.color}
                                             for k, p in config.PLATFORMS.items()})),
    Route("/api/locations", _wrap(lambda r: svc.locations())),
    Route("/api/summary", _wrap(lambda r: svc.summary(_pin(r)))),
    Route("/api/deals", _wrap(lambda r: svc.deals(_pin(r), _int(r, "limit", 50)))),
    Route("/api/atl", _wrap(lambda r: svc.atl(_pin(r), _int(r, "limit", 100)))),
    Route("/api/cheapest", _wrap(lambda r: svc.cheapest(_pin(r), _int(r, "limit", 100)))),
    Route("/api/glitches", _wrap(lambda r: svc.glitches(_pin(r), _int(r, "limit", 50)))),
    Route("/api/search", _wrap(lambda r: svc.search(r.query_params.get("q", ""), _pin(r)))),
    Route("/api/products/{pid:int}", _wrap(
        lambda r: svc.product(r.path_params["pid"], _pin(r), _int(r, "days", 90)))),
]

app = Starlette(routes=routes)
