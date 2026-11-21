"""DeepSeek API client and Two-Stage Semantic Editor reading channel prompts."""

import json
import logging
import re
import time
import urllib.error
import urllib.request
from typing import Any, Dict, List, Optional, Tuple

from core.config import get_proxy_url, load_llm_config, load_prompt_text
from core.models import NewsItem

logger = logging.getLogger("daily_briefing.llm")

_FENCE_RE = re.compile(r"^```(?:json)?\s*|\s*```$", re.IGNORECASE | re.DOTALL)


class LLMError(RuntimeError):
    """Raised when LLM API call fails or returns invalid/truncated JSON."""


def _extract_json_object(raw_text: str) -> Dict[str, Any]:
    cleaned = _FENCE_RE.sub("", (raw_text or "").strip()).strip()
    if not cleaned:
        raise LLMError("Empty LLM response")
    try:
        obj = json.loads(cleaned)
        if not isinstance(obj, dict):
            raise LLMError("LLM JSON root is not an object")
        return obj
    except json.JSONDecodeError:
        start = cleaned.find("{")
        end = cleaned.rfind("}")
        if start != -1 and end > start:
            try:
                obj = json.loads(cleaned[start : end + 1])
                if isinstance(obj, dict):
                    return obj
            except json.JSONDecodeError as exc:
                raise LLMError(f"Malformed JSON from LLM: {exc}") from exc
        raise LLMError("Could not parse JSON object from LLM response")


class DeepSeekClient:
    """Minimal stdlib HTTP client for OpenAI-compatible /chat/completions (DeepSeek & Gemini)."""

    def __init__(self, config: Optional[Dict[str, Any]] = None):
        cfg = config or load_llm_config()
        self.base_url = cfg["base_url"].rstrip("/")
        self.api_key = cfg["api_key"]
        self.model = cfg["model"]
        self.fallback_model = str(cfg.get("fallback_model", "")).strip()
        self.use_proxy = bool(cfg.get("use_proxy", False))
        self.timeout = int(cfg.get("timeout", 90))
        self.max_retries = int(cfg.get("max_retries", 2))

    def _open_request(self, req: urllib.request.Request) -> str:
        proxy_url = get_proxy_url() if self.use_proxy else ""
        if self.use_proxy and proxy_url:
            opener = urllib.request.build_opener(
                urllib.request.ProxyHandler({"http": proxy_url, "https": proxy_url})
            )
        else:
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(req, timeout=self.timeout) as resp:
            return resp.read().decode("utf-8", errors="replace")

    def chat_json(
        self,
        system_prompt: str,
        user_prompt: str,
        max_tokens: int = 4096,
        temperature: float = 0.2,
    ) -> Dict[str, Any]:
        if not self.api_key:
            raise LLMError("LLM_API_KEY / GEMINI_API_KEY / DEEPSEEK_API_KEY is not configured")

        endpoint = f"{self.base_url}/chat/completions"
        headers = {
            "Content-Type": "application/json",
            "Authorization": f"Bearer {self.api_key}",
        }
        models_to_try = [self.model]
        if self.fallback_model and self.fallback_model != self.model:
            models_to_try.append(self.fallback_model)

        last_err: Optional[Exception] = None
        for model_name in models_to_try:
            payload = {
                "model": model_name,
                "messages": [
                    {"role": "system", "content": system_prompt},
                    {"role": "user", "content": user_prompt},
                ],
                "temperature": temperature,
                "max_tokens": max_tokens,
                "response_format": {"type": "json_object"},
            }
            body = json.dumps(payload, ensure_ascii=False).encode("utf-8")

            for attempt in range(self.max_retries + 1):
                req = urllib.request.Request(endpoint, data=body, headers=headers, method="POST")
                try:
                    raw = self._open_request(req)
                    parsed = json.loads(raw)
                    choices = parsed.get("choices") or []
                    if not choices:
                        raise LLMError("LLM response missing choices")
                    choice = choices[0]
                    finish_reason = choice.get("finish_reason")
                    if finish_reason == "length":
                        raise LLMError("LLM output truncated (finish_reason=length)")
                    content = (choice.get("message") or {}).get("content", "")
                    return _extract_json_object(content)
                except (urllib.error.URLError, urllib.error.HTTPError, TimeoutError, LLMError, json.JSONDecodeError) as exc:
                    last_err = exc
                    logger.warning(
                        "LLM (%s) attempt %d/%d failed: %s",
                        model_name,
                        attempt + 1,
                        self.max_retries + 1,
                        exc,
                    )
                    if attempt < self.max_retries:
                        time.sleep(2 ** attempt)
        raise LLMError(f"LLM failed after retries: {last_err}")


class SemanticEditor:
    """Two-stage semantic selector and deep editor driven by channel profile + prompts."""

    def __init__(self, client: Optional[DeepSeekClient] = None):
        self.client = client or DeepSeekClient()
        self.last_stage2_report: Dict[str, Any] = {}
        self.last_overview_used_fallback: bool = False

    def select_candidates(
        self,
        items: List[NewsItem],
        profile: Dict[str, Any],
        memory_context: str,
        mock: bool = False,
    ) -> Tuple[List[NewsItem], Dict[str, Any]]:
        if not items:
            return [], {"selected_count": 0, "dropped_count": 0}

        target_count = int(profile.get("target_count", 10))
        if mock:
            selected = items[:target_count]
            for idx, it in enumerate(selected):
                it.importance_score = max(60.0, 95.0 - idx * 3.0)
                it.selection_reason = "mock_selection"
            return selected, {"selected_count": len(selected), "mock": True}

        prompt_file = profile.get("prompts", {}).get("stage1", "")
        system_prompt = load_prompt_text(prompt_file)
        compact_items = [
            {
                "id": it.id,
                "title": it.title,
                "source": it.source_name,
                "tier": it.source_tier,
                "category": it.category,
                "region": it.region,
                "published_at": it.published_at,
                "snippet": (it.content or "")[:280],
            }
            for it in items
        ]
        user_payload = {
            "channel": profile.get("channel_id"),
            "target_count": target_count,
            "soft_caps": profile.get("soft_caps", {}),
            "focus_topics": profile.get("focus_topics", []),
            "event_memory_context": memory_context,
            "candidates": compact_items,
        }
        res = self.client.chat_json(
            system_prompt=system_prompt,
            user_prompt=json.dumps(user_payload, ensure_ascii=False),
            max_tokens=3072,
        )

        decisions = res.get("decisions") or []
        by_id = {it.id: it for it in items}
        selected: List[NewsItem] = []
        seen_ids = set()

        for dec in decisions:
            if not isinstance(dec, dict):
                continue
            item_id = str(dec.get("id", "")).strip()
            if not item_id or item_id in seen_ids or item_id not in by_id:
                continue
            seen_ids.add(item_id)
            if not dec.get("selected", False):
                continue
            it = by_id[item_id]
            it.importance_score = float(dec.get("importance_score", 70))
            it.selection_reason = str(dec.get("reason", ""))
            it.event_id = str(dec.get("event_id", ""))
            it.is_new_development = bool(dec.get("is_new_development", True))
            it.quota_override_reason = str(dec.get("quota_override_reason", ""))
            if dec.get("category"):
                it.category = str(dec["category"])
            if dec.get("region"):
                it.region = str(dec["region"])
            selected.append(it)

        selected.sort(key=lambda x: x.importance_score, reverse=True)
        return selected, {
            "selected_count": len(selected),
            "dropped_count": max(0, len(items) - len(selected)),
        }

    def _apply_analyzed_row(self, it: NewsItem, row: Dict[str, Any]) -> bool:
        what_happened = str(row.get("what_happened", "")).strip()
        if not what_happened:
            return False
        if row.get("title_zh"):
            it.title = str(row["title_zh"]).strip()
        it.what_happened = what_happened
        it.background_cause = str(row.get("background_cause", "")).strip()
        it.impact_analysis = str(row.get("impact_analysis", "")).strip()
        it.future_watch = str(row.get("future_watch", "")).strip()
        it.event_id = str(row.get("event_id", it.event_id or "")).strip()
        it.uncertainty_note = str(row.get("uncertainty_note", "")).strip()
        if isinstance(row.get("key_facts"), list):
            it.key_facts = [str(x) for x in row["key_facts"][:6]]
        if row.get("category"):
            it.category = str(row["category"]).strip()
        if row.get("region"):
            it.region = str(row["region"]).strip()
        it.is_verified = True
        return True

    def _build_evidence_payload(
        self,
        items: List[NewsItem],
        profile: Dict[str, Any],
        memory_context: str,
    ) -> str:
        evidence_list = [
            {
                "id": it.id,
                "title": it.title,
                "source": it.source_name,
                "published_at": it.published_at,
                "url": it.url,
                "category": it.category,
                "region": it.region,
                "corroboration_sources": it.corroboration_sources,
                "evidence": it.evidence_text(1500),
            }
            for it in items
        ]
        return json.dumps(
            {
                "channel": profile.get("channel_id"),
                "event_memory_context": memory_context,
                "items": evidence_list,
            },
            ensure_ascii=False,
        )

    def _parse_stage2_response(
        self,
        res: Dict[str, Any],
        expected_ids: set,
        channel_id: str,
    ) -> Tuple[Dict[str, Dict[str, Any]], List[Dict[str, str]]]:
        raw_items = res.get("items")
        if not isinstance(raw_items, list):
            logger.warning("[%s] Stage 2 response missing 'items' list", channel_id)
            return {}, [{"id": "*", "reason": "invalid_items_structure"}]

        valid_rows: Dict[str, Dict[str, Any]] = {}
        anomalies: List[Dict[str, str]] = []
        seen_in_resp = set()

        for idx, row in enumerate(raw_items):
            if not isinstance(row, dict):
                anomalies.append({"id": f"idx:{idx}", "reason": "non_dict_row"})
                logger.warning("[%s] Stage 2 row[%d] is not a dict", channel_id, idx)
                continue
            raw_id = row.get("id")
            if not isinstance(raw_id, str) or not raw_id.strip():
                anomalies.append({"id": f"idx:{idx}", "reason": "invalid_id_format"})
                logger.warning("[%s] Stage 2 row[%d] has invalid id: %r", channel_id, idx, raw_id)
                continue
            item_id = raw_id.strip()
            if item_id not in expected_ids:
                anomalies.append({"id": item_id, "reason": "unknown_id"})
                logger.warning("[%s] Stage 2 returned unknown id=%s", channel_id, item_id)
                continue
            if item_id in seen_in_resp:
                anomalies.append({"id": item_id, "reason": "duplicate_id"})
                logger.warning("[%s] Stage 2 returned duplicate id=%s", channel_id, item_id)
                continue
            seen_in_resp.add(item_id)
            if not str(row.get("what_happened", "")).strip():
                anomalies.append({"id": item_id, "reason": "empty_what_happened"})
                logger.warning("[%s] Stage 2 item id=%s has empty what_happened", channel_id, item_id)
                continue
            valid_rows[item_id] = row

        return valid_rows, anomalies

    def generate_overview(
        self,
        items: List[NewsItem],
        profile: Dict[str, Any],
        mock: bool = False,
    ) -> str:
        """Generate daily_overview strictly from the final retained items."""
        self.last_overview_used_fallback = False
        if not items:
            return ""
        channel_id = str(profile.get("channel_id", "unknown"))
        if mock:
            return f"{profile.get('display_name', channel_id)} 测试预览共收录 {len(items)} 条重点条目。"

        summary_items = [
            {
                "id": it.id,
                "title": it.title,
                "category": it.category,
                "what_happened": it.what_happened[:220],
            }
            for it in items
        ]
        sys_prompt = (
            "你是日报总编。请仅基于下面最终确认收录的条目，用 2-3 句话撰写今日概览。"
            "严禁提及未在列表中的新闻或项目。严格输出 JSON：{\"daily_overview\": \"...\"}"
        )
        try:
            res = self.client.chat_json(
                system_prompt=sys_prompt,
                user_prompt=json.dumps({"channel": channel_id, "items": summary_items}, ensure_ascii=False),
                max_tokens=512,
                temperature=0.2,
            )
            ov = str(res.get("daily_overview", "")).strip()
            if ov:
                return ov
        except LLMError as exc:
            logger.warning("[%s] Overview regeneration failed: %s", channel_id, exc)

        self.last_overview_used_fallback = True
        logger.warning("[%s] Using deterministic fallback for daily_overview (%d items)", channel_id, len(items))
        clean_titles = [
            (it.title or "").strip()[:40]
            for it in items
            if (it.title or "").strip()
        ][:4]
        if not clean_titles:
            return f"今日共收录 {len(items)} 条重点动态。"
        return f"今日共收录 {len(items)} 条重点动态，涵盖：{'；'.join(clean_titles)}。"

    def analyze_items(
        self,
        items: List[NewsItem],
        profile: Dict[str, Any],
        memory_context: str,
        mock: bool = False,
        batch_size: int = 4,
    ) -> Tuple[List[NewsItem], str]:
        channel_id = str(profile.get("channel_id", "unknown"))
        if not items:
            self.last_stage2_report = {
                "channel": channel_id,
                "input_count": 0,
                "succeeded": [],
                "retried_recovered": [],
                "failed": [],
                "filtered": [],
                "anomalies": [],
                "overview_regenerated": False,
            }
            return [], ""

        if mock:
            for it in items:
                it.what_happened = (it.content or it.title)[:240]
                if len(it.what_happened) < 25:
                    it.what_happened = f"{it.title} — 详情见原文链接与来源报道。"
                it.background_cause = "（Mock 测试模式生成背景说明）"
                it.impact_analysis = "（Mock 测试模式生成影响分析）"
                it.future_watch = "（Mock 测试模式生成后续关注点）"
                it.is_verified = True
            self.last_stage2_report = {
                "channel": channel_id,
                "input_count": len(items),
                "succeeded": [it.id for it in items],
                "retried_recovered": [],
                "failed": [],
                "filtered": [],
                "anomalies": [],
                "overview_regenerated": False,
            }
            return items, f"{profile.get('display_name', 'Daily Briefing')} 测试预览共收录 {len(items)} 条重点条目。"

        prompt_file = profile.get("prompts", {}).get("stage2", "")
        system_prompt = load_prompt_text(prompt_file)

        round1_ok_ids: set = set()
        round2_ok_ids: set = set()
        retry_failure_reasons: Dict[str, str] = {}
        all_anomalies: List[Dict[str, str]] = []
        analyzed_by_id: Dict[str, Dict[str, Any]] = {}
        first_batch_overview = ""
        batches = [items[i : i + max(1, batch_size)] for i in range(0, len(items), max(1, batch_size))]

        # Round 1: batched analysis to stay well within output token budget
        for b_idx, batch in enumerate(batches):
            expected = {it.id for it in batch}
            try:
                res = self.client.chat_json(
                    system_prompt=system_prompt,
                    user_prompt=self._build_evidence_payload(batch, profile, memory_context),
                    max_tokens=4096,
                )
                valid_rows, anomalies = self._parse_stage2_response(res, expected, channel_id)
                all_anomalies.extend(anomalies)
                if b_idx == 0:
                    first_batch_overview = str(res.get("daily_overview", "")).strip()
                for it in batch:
                    if it.id in valid_rows:
                        analyzed_by_id[it.id] = valid_rows[it.id]
                        round1_ok_ids.add(it.id)
                    else:
                        logger.warning(
                            "[%s] Stage 2 missing/invalid item in round 1: item_id=%s",
                            channel_id,
                            it.id,
                        )
            except LLMError as exc:
                logger.error(
                    "[%s] Stage 2 batch %d failed (%d items): %s",
                    channel_id,
                    b_idx,
                    len(batch),
                    exc,
                )
                all_anomalies.append({"id": f"batch:{b_idx}", "reason": f"llm_error:{exc}"})

        # Round 2: targeted single-item retry ONLY for missing/failed items
        missing_items = [it for it in items if it.id not in analyzed_by_id]
        for it in missing_items:
            try:
                res = self.client.chat_json(
                    system_prompt=system_prompt,
                    user_prompt=self._build_evidence_payload([it], profile, memory_context),
                    max_tokens=2048,
                )
                valid_rows, anomalies = self._parse_stage2_response(res, {it.id}, channel_id)
                all_anomalies.extend(anomalies)
                if it.id in valid_rows:
                    analyzed_by_id[it.id] = valid_rows[it.id]
                    round2_ok_ids.add(it.id)
                    logger.info("[%s] Stage 2 targeted retry recovered item_id=%s", channel_id, it.id)
                else:
                    retry_failure_reasons[it.id] = "missing_after_retry"
                    logger.error("[%s] Stage 2 failed after retry: item_id=%s reason=missing_after_retry", channel_id, it.id)
            except LLMError as exc:
                retry_failure_reasons[it.id] = f"retry_llm_error:{exc}"
                logger.error("[%s] Stage 2 targeted retry error: item_id=%s error=%s", channel_id, it.id, exc)

        # Final mutually-exclusive classification: len(succeeded) + len(retried_recovered) + len(failed) == len(items)
        result: List[NewsItem] = []
        succeeded_ids: List[str] = []
        retried_ids: List[str] = []
        failed_entries: List[Dict[str, str]] = []

        for it in items:
            row = analyzed_by_id.get(it.id)
            if row and self._apply_analyzed_row(it, row):
                result.append(it)
                if it.id in round1_ok_ids:
                    succeeded_ids.append(it.id)
                else:
                    retried_ids.append(it.id)
            else:
                reason = retry_failure_reasons.get(it.id, "apply_failed" if row else "missing_or_invalid")
                failed_entries.append({"id": it.id, "reason": reason})

        # Only reuse single-batch overview if ALL input items succeeded in round 1 without any split/retry/loss
        needs_overview_regen = (
            len(batches) > 1
            or bool(retried_ids)
            or bool(failed_entries)
            or not first_batch_overview
            or len(result) != len(items)
        )
        self.last_overview_used_fallback = False
        if not result:
            overview = ""
        elif needs_overview_regen:
            overview = self.generate_overview(result, profile, mock=False)
        else:
            overview = first_batch_overview

        self.last_stage2_report = {
            "channel": channel_id,
            "input_count": len(items),
            "succeeded": succeeded_ids,
            "retried_recovered": retried_ids,
            "failed": failed_entries,
            "filtered": [],
            "anomalies": all_anomalies,
            "overview_regenerated": bool(result and needs_overview_regen),
            "overview_used_fallback": self.last_overview_used_fallback,
        }
        logger.info(
            "[%s] Stage 2 summary: input=%d succeeded=%d retried=%d failed=%d overview_regen=%s",
            channel_id,
            len(items),
            len(succeeded_ids),
            len(retried_ids),
            len(failed_entries),
            bool(result and needs_overview_regen),
        )
        return result, overview
