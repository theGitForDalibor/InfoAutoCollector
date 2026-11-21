"""Cross-day event memory for continuity and new-development detection."""

import json
import logging
import os
from datetime import timedelta
from typing import Any, Dict, List

from core.models import NewsItem
from core.time_utils import now_shanghai, parse_datetime

logger = logging.getLogger("daily_briefing.memory")


def _atomic_write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


class EventMemory:
    """Stores recent multi-day events so LLM stages can distinguish new developments."""

    def __init__(self, memory_file: str, ttl_days: int = 14):
        self.memory_file = memory_file
        self.ttl_days = ttl_days
        self.events: Dict[str, Dict[str, Any]] = {}
        self.load()

    def load(self) -> None:
        if not os.path.exists(self.memory_file):
            self.events = {}
            return
        try:
            with open(self.memory_file, "r", encoding="utf-8") as f:
                data = json.load(f)
            if isinstance(data, dict):
                self.events = data.get("events", data) if "events" in data else data
            else:
                self.events = {}
        except Exception as exc:
            logger.warning("Failed to load event memory %s: %s", self.memory_file, exc)
            self.events = {}
        self.prune_expired()

    def prune_expired(self) -> None:
        cutoff = now_shanghai() - timedelta(days=self.ttl_days)
        kept: Dict[str, Dict[str, Any]] = {}
        for eid, ev in self.events.items():
            last_seen = parse_datetime(ev.get("last_seen"))
            if last_seen is None or last_seen >= cutoff:
                kept[eid] = ev
        self.events = kept

    def format_context(self, max_events: int = 25) -> str:
        if not self.events:
            return "(暂无历史连续事件记录)"
        ordered = sorted(
            self.events.values(),
            key=lambda x: x.get("last_seen", ""),
            reverse=True,
        )[:max_events]
        lines = []
        for ev in ordered:
            lines.append(
                f"- event_id={ev.get('event_id', '')} | "
                f"headline={ev.get('headline', '')} | "
                f"last_seen={str(ev.get('last_seen', ''))[:10]} | "
                f"summary={str(ev.get('latest_summary', ''))[:120]}"
            )
        return "\n".join(lines)

    def record_sent_items(self, items: List[NewsItem], dry_run: bool = False) -> None:
        if dry_run or not items:
            return
        now_iso = now_shanghai().isoformat()
        for item in items:
            eid = (item.event_id or "").strip() or f"evt_{item.id}"
            existing = self.events.get(eid)
            summary = item.what_happened or item.title
            if existing:
                existing["last_seen"] = now_iso
                existing["latest_summary"] = summary[:300]
                existing["send_count"] = int(existing.get("send_count", 1)) + 1
                urls = existing.setdefault("article_urls", [])
                if item.url and item.url not in urls:
                    urls.append(item.url)
            else:
                self.events[eid] = {
                    "event_id": eid,
                    "headline": item.title[:160],
                    "region": item.region,
                    "category": item.category,
                    "first_seen": now_iso,
                    "last_seen": now_iso,
                    "latest_summary": summary[:300],
                    "article_urls": [item.url] if item.url else [],
                    "send_count": 1,
                }
        self.prune_expired()
        _atomic_write_json(self.memory_file, {"events": self.events})
