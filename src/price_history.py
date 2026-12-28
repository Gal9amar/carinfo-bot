"""Yad2 market-price history — one median snapshot per (make, model, year) per day.

Snapshots are recorded organically whenever a fresh market price is fetched
(src.yad2.get_market_price_cached), so building history costs no extra Yad2
calls. The trend (points + % change vs ~30/90 days ago) is shown in the Mini
App market card and, when available, on the bot result card. History starts
empty and fills up over time; there is no backfill.
"""
from __future__ import annotations

import logging
from datetime import date, timedelta
from typing import Optional

from src.db import execute

logger = logging.getLogger(__name__)

MIN_LISTINGS = 3   # a median from 1-2 listings is noise, not a trend point


async def init_price_history() -> None:
    await execute("""CREATE TABLE IF NOT EXISTS yad2_price_history (
    make        TEXT NOT NULL,
    model       TEXT NOT NULL,
    year        TEXT NOT NULL DEFAULT '',
    median      INTEGER NOT NULL,
    avg         INTEGER,
    listings    INTEGER,
    recorded_on TEXT NOT NULL,
    PRIMARY KEY (make, model, year, recorded_on)
)""")


def _key(make: str, model: str, year) -> tuple[str, str, str]:
    return (str(make or "").strip(), str(model or "").strip(), str(year or "").strip())


async def record_snapshot(make: str, model: str, year, market: Optional[dict]) -> None:
    """Store today's median for this make/model/year. Never raises (best-effort)."""
    try:
        if not market:
            return
        median = market.get("median") or market.get("avg")
        count = market.get("count") or market.get("total") or 0
        if not median or int(count) < MIN_LISTINGS:
            return
        mk, mdl, yr = _key(make, model, year)
        if not mk or not mdl:
            return
        await execute(
            "INSERT INTO yad2_price_history (make, model, year, median, avg, listings, recorded_on) "
            "VALUES (?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(make, model, year, recorded_on) DO UPDATE SET "
            "median=excluded.median, avg=excluded.avg, listings=excluded.listings",
            [mk, mdl, yr, int(median), int(market["avg"]) if market.get("avg") else None,
             int(count), date.today().isoformat()],
        )
    except Exception as exc:
        logger.info("price history snapshot skipped: %s", type(exc).__name__)


def trend_from_points(points: list[dict]) -> Optional[dict]:
    """points: [{date, median, listings}] ascending. Returns the trend summary or
    None when there is not enough span to say anything honest (<2 points or <7 days)."""
    pts = [p for p in points if p.get("median")]
    if len(pts) < 2:
        return None
    first = date.fromisoformat(pts[0]["date"])
    last = date.fromisoformat(pts[-1]["date"])
    if (last - first).days < 7:
        return None

    def change_vs(days_ago: int) -> Optional[dict]:
        target = last - timedelta(days=days_ago)
        # Closest point on/before the target (allow a week's slack after it).
        candidates = [p for p in pts[:-1] if date.fromisoformat(p["date"]) <= target + timedelta(days=7)]
        if not candidates:
            return None
        base = min(candidates, key=lambda p: abs((date.fromisoformat(p["date"]) - target).days))
        span = (last - date.fromisoformat(base["date"])).days
        if span < max(7, days_ago // 2):
            return None
        pct = round((pts[-1]["median"] - base["median"]) / base["median"] * 100, 1)
        return {"pct": pct, "days": span, "from_median": base["median"]}

    return {
        "points": pts,
        "latest_median": pts[-1]["median"],
        "span_days": (last - first).days,
        "change_30d": change_vs(30),
        "change_90d": change_vs(90),
    }


async def get_trend(make: str, model: str, year, days: int = 180) -> Optional[dict]:
    mk, mdl, yr = _key(make, model, year)
    if not mk or not mdl:
        return None
    since = (date.today() - timedelta(days=days)).isoformat()
    try:
        r = await execute(
            "SELECT recorded_on, median, listings FROM yad2_price_history "
            "WHERE make=? AND model=? AND year=? AND recorded_on>=? ORDER BY recorded_on",
            [mk, mdl, yr, since],
        )
    except Exception as exc:
        logger.info("price history read skipped: %s", type(exc).__name__)
        return None
    points = [{"date": row[0], "median": row[1], "listings": row[2]} for row in r.rows]
    return trend_from_points(points)


def trend_text(trend: Optional[dict]) -> Optional[str]:
    """Short Hebrew line for the bot card, e.g. 'ירד 6% ב־90 הימים האחרונים'."""
    if not trend:
        return None
    change = trend.get("change_90d") or trend.get("change_30d")
    if not change:
        return None
    pct = change["pct"]
    if abs(pct) < 1:
        return f"יציב ב־{change['days']} הימים האחרונים"
    direction = "עלה" if pct > 0 else "ירד"
    return f"{direction} {abs(round(pct))}% ב־{change['days']} הימים האחרונים"
