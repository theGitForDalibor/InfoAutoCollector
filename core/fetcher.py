"""Optional full-text article fetcher with SSRF protection and total time budget."""

import html
import logging
import re
import time
from typing import Iterable, List, Optional, Set

from core.models import NewsItem
from core.net import SSRFBlockedError, fetch_text

logger = logging.getLogger("daily_briefing.fetcher")

_SCRIPT_STYLE_RE = re.compile(
    r"<(script|style|noscript|nav|footer|header|aside)\b[^>]*>.*?</\1>",
    re.IGNORECASE | re.DOTALL,
)
_P_RE = re.compile(r"<p\b[^>]*>(.*?)</p>", re.IGNORECASE | re.DOTALL)
_TAG_RE = re.compile(r"<[^>]+>")
_WS_RE = re.compile(r"\s+")


def extract_readable_text(raw_html: str, max_chars: int = 2500) -> str:
    if not raw_html:
        return ""
    cleaned = _SCRIPT_STYLE_RE.sub(" ", raw_html)
    paragraphs = _P_RE.findall(cleaned)
    parts: List[str] = []
    for p in paragraphs:
        txt = _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", p))).strip()
        if len(txt) >= 25:
            parts.append(txt)
    if not parts:
        fallback = _WS_RE.sub(" ", html.unescape(_TAG_RE.sub(" ", cleaned))).strip()
        return fallback[:max_chars]
    joined = "\n".join(parts)
    return joined[:max_chars]


class FullTextFetcher:
    """Fetches article bodies sequentially with a strict total wall-clock budget."""

    def __init__(
        self,
        timeout: int = 12,
        total_budget_seconds: float = 90.0,
        max_chars: int = 2500,
        proxy_sources: Optional[Iterable[str]] = None,
    ):
        self.timeout = timeout
        self.total_budget_seconds = total_budget_seconds
        self.max_chars = max_chars
        self.proxy_sources: Set[str] = set(proxy_sources or [])

    def enrich_items(self, items: List[NewsItem]) -> List[NewsItem]:
        start_ts = time.monotonic()
        for item in items:
            if not item.url:
                item.full_text_status = "skipped_no_url"
                continue
            if len(item.content or "") >= 1000:
                item.full_text = item.content[: self.max_chars]
                item.full_text_status = "already_sufficient"
                continue

            elapsed = time.monotonic() - start_ts
            if elapsed >= self.total_budget_seconds:
                item.full_text_status = "budget_exceeded"
                item.full_text_error = f"Total fetch budget ({self.total_budget_seconds}s) exceeded"
                continue

            remaining = max(2, int(min(self.timeout, self.total_budget_seconds - elapsed)))
            use_proxy = item.source_name in self.proxy_sources
            try:
                body_html = fetch_text(
                    item.url,
                    timeout=remaining,
                    use_proxy=use_proxy,
                    validate_ssrf=True,
                )
                extracted = extract_readable_text(body_html, max_chars=self.max_chars)
                if len(extracted) >= 120:
                    item.full_text = extracted
                    item.full_text_status = "ok"
                else:
                    item.full_text_status = "too_short"
            except SSRFBlockedError as exc:
                item.full_text_status = "ssrf_blocked"
                item.full_text_error = str(exc)
                logger.warning("SSRF blocked full-text fetch for %s: %s", item.id, exc)
            except Exception as exc:
                item.full_text_status = "error"
                item.full_text_error = str(exc)[:200]
                logger.debug("Full-text fetch failed for %s (%s): %s", item.id, item.url, exc)

        return items
