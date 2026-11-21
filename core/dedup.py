"""URL normalization and cross-source near-duplicate clustering."""

import re
import urllib.parse
from difflib import SequenceMatcher
from typing import List, Set

from core.models import NewsItem

_TRACKING_PARAMS = {
    "utm_source",
    "utm_medium",
    "utm_campaign",
    "utm_term",
    "utm_content",
    "spm",
    "from",
    "ref",
    "source",
    "fbclid",
    "gclid",
}
_PUNCT_RE = re.compile(r"[\W_]+", re.UNICODE)


def normalize_url(url: str) -> str:
    if not url:
        return ""
    try:
        parsed = urllib.parse.urlparse(url.strip())
        query_items = [
            (k, v)
            for k, v in urllib.parse.parse_qsl(parsed.query, keep_blank_values=False)
            if k.lower() not in _TRACKING_PARAMS
        ]
        clean_query = urllib.parse.urlencode(sorted(query_items))
        path = parsed.path.rstrip("/")
        return urllib.parse.urlunparse(
            (parsed.scheme.lower(), parsed.netloc.lower(), path, "", clean_query, "")
        )
    except Exception:
        return url.strip().lower()


def _normalize_title(title: str) -> str:
    return _PUNCT_RE.sub("", (title or "").lower())


def _bigrams(text: str) -> Set[str]:
    if len(text) < 2:
        return {text} if text else set()
    return {text[i : i + 2] for i in range(len(text) - 1)}


def title_similarity(title_a: str, title_b: str) -> float:
    na = _normalize_title(title_a)
    nb = _normalize_title(title_b)
    if not na or not nb:
        return 0.0
    if na == nb:
        return 1.0
    bg_a = _bigrams(na)
    bg_b = _bigrams(nb)
    union = len(bg_a | bg_b)
    jaccard = len(bg_a & bg_b) / union if union else 0.0
    if jaccard < 0.35:
        return jaccard
    seq = SequenceMatcher(None, na, nb).ratio()
    return max(jaccard, seq)


def deduplicate_items(items: List[NewsItem], threshold: float = 0.72) -> List[NewsItem]:
    """Merge same-URL or near-duplicate-title items, keeping the highest-tier representative."""
    kept: List[NewsItem] = []
    kept_urls: dict[str, NewsItem] = {}

    # Prefer lower tier number (Tier 1 > Tier 2 > Tier 3), then longer content
    ordered = sorted(
        items,
        key=lambda x: (x.source_tier, -len(x.content or ""), x.id),
    )

    for item in ordered:
        nurl = normalize_url(item.url)
        if nurl and nurl in kept_urls:
            rep = kept_urls[nurl]
            if item.source_name and item.source_name not in rep.corroboration_sources:
                rep.corroboration_sources.append(item.source_name)
            continue

        matched_rep = None
        for rep in kept:
            if title_similarity(item.title, rep.title) >= threshold:
                matched_rep = rep
                break

        if matched_rep is not None:
            if item.source_name and item.source_name not in matched_rep.corroboration_sources:
                matched_rep.corroboration_sources.append(item.source_name)
            if len(item.content or "") > len(matched_rep.content or ""):
                matched_rep.content = item.content
            continue

        if item.source_name and item.source_name not in item.corroboration_sources:
            item.corroboration_sources.append(item.source_name)
        kept.append(item)
        if nurl:
            kept_urls[nurl] = item

    return kept
