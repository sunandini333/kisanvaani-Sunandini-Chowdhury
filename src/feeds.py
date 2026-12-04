"""
feeds.py — live-feed connector (weather + latest prices).

The data pack ships mock API responses as JSON files. FileFeedClient reads them behind the
same two methods a real HTTP client would offer, so swapping in a real weather/price API
later means writing one new class, not touching the agents.

Every response keeps its own `fetched_at`, and callers check freshness themselves
(is_feed_expired for weather, is_stale_record for each price record).
"""

from __future__ import annotations

from pathlib import Path

from src import data_hygiene as dh


class FileFeedClient:
    def __init__(self, feeds_dir: Path = dh.FEEDS_DIR):
        self.feeds_dir = feeds_dir

    def weather_path(self, district: str) -> Path:
        return self.feeds_dir / "weather" / f"{district.lower()}.json"

    def get_weather(self, district: str) -> dict | None:
        """7-day forecast for a district, or None if we have no feed for it."""
        path = self.weather_path(district)
        return dh.load_json(path) if path.exists() else None

    def get_latest_prices(self) -> dict:
        return dh.load_json(self.feeds_dir / "prices_latest.json")

    def find_price(self, mandi: str, commodity: str) -> dict | None:
        """Newest feed record for (mandi, commodity), case-insensitive, or None."""
        records = [r for r in self.get_latest_prices()["records"]
                   if r["mandi"].lower() == mandi.lower()
                   and r["commodity"].lower() == commodity.lower()]
        return max(records, key=lambda r: r["date"]) if records else None
