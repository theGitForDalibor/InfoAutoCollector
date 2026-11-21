"""
Unified NewsItem data model across all channels.
"""

from dataclasses import dataclass, field, asdict
from typing import List, Dict, Any


@dataclass
class NewsItem:
    id: str
    title: str
    content: str
    url: str
    source_name: str = ""
    source_tier: int = 2
    category: str = "综合"
    published_at: str = ""

    importance_score: int = 0
    score_breakdown: Dict[str, int] = field(default_factory=dict)

    what_happened: str = ""
    background_cause: str = ""
    impact_analysis: str = ""
    future_watch: str = ""

    corroboration_sources: List[Dict[str, str]] = field(default_factory=list)
    is_verified: bool = False

    collected_at: str = ""
    full_text: str = ""
    full_text_status: str = "summary_only"
    full_text_error: str = ""
    region: str = ""
    event_id: str = ""
    is_new_development: bool = False
    selection_reason: str = ""
    key_facts: List[str] = field(default_factory=list)
    uncertainty_note: str = ""
    quota_override_reason: str = ""
    raw_data: Dict[str, Any] = field(default_factory=dict)

    def evidence_text(self, max_chars: int = 1500) -> str:
        text = self.full_text if (self.full_text_status == "fetched" and self.full_text) else self.content
        return (text or "")[:max_chars]

    def to_dict(self) -> Dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "NewsItem":
        return cls(**data)
