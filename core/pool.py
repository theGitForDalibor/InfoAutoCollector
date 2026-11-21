"""Source-aware candidate pool allocation replacing length-biased global truncation."""

from collections import defaultdict
from typing import Any, Dict, List, Tuple

from core.models import NewsItem
from core.time_utils import parse_datetime


def _item_sort_key(item: NewsItem) -> Tuple[int, float, int, str]:
    dt = parse_datetime(item.published_at)
    ts = dt.timestamp() if dt is not None else 0.0
    corroborated = len(item.corroboration_sources or [])
    return (
        int(item.source_tier),
        -ts,
        -corroborated,
        item.id,
    )


def build_candidate_pool(
    items: List[NewsItem],
    profile: Dict[str, Any],
) -> Tuple[List[NewsItem], Dict[str, Any]]:
    """Allocate candidate pool across sources with per-source floor, cap, and dynamic fill."""
    pool_size = int(profile.get("candidate_pool_size", 40))
    if pool_size <= 0 or not items:
        return [], {"pool_size": pool_size, "input_count": len(items), "output_count": 0, "by_source": {}}

    pool_cfg = profile.get("pool_config", {})
    min_per_source = int(pool_cfg.get("min_per_source", 3))
    max_source_share = float(pool_cfg.get("max_source_share", 0.55))
    default_max_cap = max(min_per_source, int(pool_size * max_source_share))
    source_caps: Dict[str, int] = {
        str(k): int(v) for k, v in (pool_cfg.get("source_caps") or {}).items()
    }

    buckets: Dict[str, List[NewsItem]] = defaultdict(list)
    for it in items:
        buckets[it.source_name or "unknown"].append(it)

    for src in buckets:
        buckets[src].sort(key=_item_sort_key)

    # Order sources deterministically: best (lowest) tier first, then source name
    ordered_sources = sorted(
        buckets.keys(),
        key=lambda s: (min(int(x.source_tier) for x in buckets[s]), s),
    )

    selected: List[NewsItem] = []
    selected_counts: Dict[str, int] = {s: 0 for s in ordered_sources}
    cursors: Dict[str, int] = {s: 0 for s in ordered_sources}

    def _cap_for(src: str) -> int:
        return source_caps.get(src, default_max_cap)

    # Pass 1: guaranteed floor per source (round-robin up to min_per_source)
    for _ in range(min_per_source):
        for src in ordered_sources:
            if len(selected) >= pool_size:
                break
            if selected_counts[src] >= _cap_for(src):
                continue
            idx = cursors[src]
            if idx < len(buckets[src]):
                selected.append(buckets[src][idx])
                cursors[src] = idx + 1
                selected_counts[src] += 1
        if len(selected) >= pool_size:
            break

    # Pass 2: dynamic round-robin fill respecting per-source caps
    while len(selected) < pool_size:
        progressed = False
        for src in ordered_sources:
            if len(selected) >= pool_size:
                break
            if selected_counts[src] >= _cap_for(src):
                continue
            idx = cursors[src]
            if idx < len(buckets[src]):
                selected.append(buckets[src][idx])
                cursors[src] = idx + 1
                selected_counts[src] += 1
                progressed = True
        if not progressed:
            break

    report = {
        "pool_size": pool_size,
        "input_count": len(items),
        "output_count": len(selected),
        "by_source": {k: v for k, v in selected_counts.items() if v > 0},
    }
    return selected, report
