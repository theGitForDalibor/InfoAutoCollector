"""Channel-scoped state, run history, and 4-state SendJournal crash recovery."""

import json
import logging
import os
from datetime import timedelta
from typing import Any, Dict, List, Tuple

from core.models import NewsItem
from core.time_utils import now_shanghai, parse_datetime

logger = logging.getLogger("daily_briefing.state")


def _atomic_write_json(path: str, data: Any) -> None:
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp_path = f"{path}.tmp"
    with open(tmp_path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2)
    os.replace(tmp_path, path)


def _read_json(path: str, default: Any) -> Any:
    if not os.path.exists(path):
        return default
    try:
        with open(path, "r", encoding="utf-8") as f:
            return json.load(f)
    except Exception as exc:
        logger.warning("Failed to read JSON %s: %s", path, exc)
        return default


class StateManager:
    """Tracks seen item IDs and daily run history per channel."""

    def __init__(self, state_file: str, history_file: str, seen_ttl_days: int = 30):
        self.state_file = state_file
        self.history_file = history_file
        self.seen_ttl_days = seen_ttl_days
        self.state: Dict[str, Any] = _read_json(self.state_file, {"seen_item_ids": {}})
        if not isinstance(self.state.get("seen_item_ids"), dict):
            self.state["seen_item_ids"] = {}
        self.history: List[Dict[str, Any]] = _read_json(self.history_file, [])
        if not isinstance(self.history, list):
            self.history = []

    def prune_seen(self) -> None:
        cutoff = now_shanghai() - timedelta(days=self.seen_ttl_days)
        kept = {}
        for item_id, ts_str in self.state.get("seen_item_ids", {}).items():
            dt = parse_datetime(ts_str)
            if dt is None or dt >= cutoff:
                kept[item_id] = ts_str
        self.state["seen_item_ids"] = kept

    def filter_unseen(self, items: List[NewsItem]) -> List[NewsItem]:
        seen = self.state.get("seen_item_ids", {})
        return [item for item in items if item.id not in seen]

    def mark_sent(
        self,
        item_ids: List[str],
        run_summary: Dict[str, Any],
        dry_run: bool = False,
    ) -> None:
        if dry_run:
            return
        now_iso = now_shanghai().isoformat()
        seen = self.state.setdefault("seen_item_ids", {})
        for item_id in item_ids:
            seen[item_id] = now_iso
        self.state["last_run_at"] = now_iso
        self.prune_seen()
        _atomic_write_json(self.state_file, self.state)

        self.history.append(run_summary)
        self.history = self.history[-60:]
        _atomic_write_json(self.history_file, self.history)


class SendJournalManager:
    """Four-state send journal: prepared -> sending -> sent -> state_committed."""

    def __init__(self, journal_file: str):
        self.journal_file = journal_file
        self.data: Dict[str, Any] = _read_json(self.journal_file, {"runs": {}})
        if not isinstance(self.data.get("runs"), dict):
            self.data = {"runs": {}}

    def get_run(self, run_date: str) -> Dict[str, Any]:
        return self.data["runs"].get(run_date, {})

    def can_send(self, run_date: str, force: bool = False) -> Tuple[bool, str]:
        entry = self.get_run(run_date)
        status = entry.get("status")
        if status == "sent":
            return False, "recover_commit_only"
        if status == "sending":
            return False, "blocked_ambiguous_sending"
        if status == "state_committed" and not force:
            return False, "already_committed"
        return True, "ok"

    def set_status(
        self,
        run_date: str,
        status: str,
        extra: Dict[str, Any] | None = None,
        dry_run: bool = False,
    ) -> None:
        if dry_run:
            return
        entry = self.data["runs"].setdefault(run_date, {})
        entry["status"] = status
        entry["updated_at"] = now_shanghai().isoformat()
        if extra:
            entry.update(extra)
        _atomic_write_json(self.journal_file, self.data)
