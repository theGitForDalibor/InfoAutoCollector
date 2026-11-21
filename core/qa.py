"""Final quality gate enforcing URL scheme safety, content minimums, and soft caps."""

import urllib.parse
from collections import Counter
from typing import Any, Dict, List, Tuple

from core.models import NewsItem


def _is_safe_http_url(url: str) -> bool:
    if not url:
        return False
    parsed = urllib.parse.urlparse(url.strip())
    return (parsed.scheme or "").lower() in ("http", "https") and bool(parsed.netloc)


class QualityGate:
    """Validates analyzed items before rendering and sending."""

    def evaluate(
        self,
        items: List[NewsItem],
        profile: Dict[str, Any],
    ) -> Tuple[List[NewsItem], Dict[str, Any]]:
        soft_caps = profile.get("soft_caps", {})
        max_per_source = int(soft_caps.get("max_per_source", 4))
        max_per_category = int(soft_caps.get("max_per_category", 5))
        max_total = int(soft_caps.get("max_total", profile.get("target_count", 10)))
        min_summary_chars = int(soft_caps.get("min_summary_chars", 20))

        passed: List[NewsItem] = []
        rejected: List[Dict[str, str]] = []
        overrides: List[Dict[str, str]] = []

        seen_ids = set()
        seen_urls = set()
        source_counts: Counter[str] = Counter()
        category_counts: Counter[str] = Counter()

        for item in items:
            if item.id in seen_ids:
                rejected.append({"id": item.id, "reason": "duplicate_id"})
                continue
            if not _is_safe_http_url(item.url):
                rejected.append({"id": item.id, "reason": "unsafe_or_missing_url"})
                continue
            norm_url = item.url.strip()
            if norm_url in seen_urls:
                rejected.append({"id": item.id, "reason": "duplicate_url"})
                continue
            if not (item.title or "").strip():
                rejected.append({"id": item.id, "reason": "empty_title"})
                continue
            if len((item.what_happened or "").strip()) < min_summary_chars:
                rejected.append({"id": item.id, "reason": "summary_too_short"})
                continue

            if len(passed) >= max_total:
                if item.quota_override_reason:
                    overrides.append(
                        {"id": item.id, "type": "max_total", "reason": item.quota_override_reason}
                    )
                else:
                    rejected.append({"id": item.id, "reason": "max_total_cap"})
                    continue

            if source_counts[item.source_name] >= max_per_source:
                if item.quota_override_reason:
                    overrides.append(
                        {"id": item.id, "type": "max_per_source", "reason": item.quota_override_reason}
                    )
                else:
                    rejected.append({"id": item.id, "reason": "max_per_source_cap"})
                    continue

            cat_key = item.category or "综合"
            if category_counts[cat_key] >= max_per_category:
                if item.quota_override_reason:
                    overrides.append(
                        {"id": item.id, "type": "max_per_category", "reason": item.quota_override_reason}
                    )
                else:
                    rejected.append({"id": item.id, "reason": "max_per_category_cap"})
                    continue

            seen_ids.add(item.id)
            seen_urls.add(norm_url)
            source_counts[item.source_name] += 1
            category_counts[cat_key] += 1
            passed.append(item)

        report = {
            "input_count": len(items),
            "passed_count": len(passed),
            "rejected": rejected,
            "quota_overrides": overrides,
        }
        return passed, report
