"""Sprint 1 tests: Stage 2 data integrity, targeted retry, and overview consistency."""

import unittest
from unittest.mock import MagicMock

from core.llm import LLMError, SemanticEditor
from core.models import NewsItem


def _make_item(item_id: str, title: str = "Title") -> NewsItem:
    return NewsItem(
        id=item_id,
        title=f"{title} {item_id}",
        content="Detailed evidence content for testing analysis.",
        url=f"https://example.com/{item_id}",
        source_name="TestSource",
    )


def _valid_row(item_id: str) -> dict:
    return {
        "id": item_id,
        "title_zh": f"中文标题 {item_id}",
        "category": "宏观金融",
        "region": "全球",
        "event_id": f"evt_{item_id}",
        "what_happened": f"这是关于 {item_id} 的核心事实描述，长度超过三十个字符。",
        "background_cause": "背景原因",
        "impact_analysis": "影响评估",
        "future_watch": "后续关注",
        "key_facts": ["事实1"],
        "uncertainty_note": "",
    }


class TestStage2Integrity(unittest.TestCase):
    def _profile(self, channel_id: str = "ai") -> dict:
        return {
            "channel_id": channel_id,
            "display_name": "AI 日报",
            "prompts": {"stage2": f"{channel_id}_stage2.txt"},
        }

    def test_normal_complete_return(self):
        client = MagicMock()
        client.chat_json.return_value = {
            "daily_overview": "今日概览仅包含 a1 与 a2。",
            "items": [_valid_row("a1"), _valid_row("a2")],
        }
        editor = SemanticEditor(client=client)
        res, ov = editor.analyze_items([_make_item("a1"), _make_item("a2")], self._profile(), "")
        self.assertEqual([x.id for x in res], ["a1", "a2"])
        self.assertEqual(ov, "今日概览仅包含 a1 与 a2。")
        self.assertEqual(editor.last_stage2_report["succeeded"], ["a1", "a2"])
        self.assertEqual(editor.last_stage2_report["failed"], [])

    def test_missing_one_item_recovers_via_targeted_retry_and_updates_overview(self):
        client = MagicMock()
        client.chat_json.side_effect = [
            # Round 1: only returns a1, omits a2
            {"daily_overview": "旧概览", "items": [_valid_row("a1")]},
            # Round 2: targeted retry for a2 only
            {"daily_overview": "单条概览", "items": [_valid_row("a2")]},
            # Round 3: regenerated overview for [a1, a2]
            {"daily_overview": "一致性概览：a1 与 a2。"},
        ]
        editor = SemanticEditor(client=client)
        res, ov = editor.analyze_items([_make_item("a1"), _make_item("a2")], self._profile(), "")
        self.assertEqual([x.id for x in res], ["a1", "a2"])
        self.assertEqual(editor.last_stage2_report["succeeded"], ["a1"])
        self.assertEqual(editor.last_stage2_report["retried_recovered"], ["a2"])
        self.assertEqual(editor.last_stage2_report["failed"], [])
        self.assertTrue(editor.last_stage2_report["overview_regenerated"])
        self.assertEqual(ov, "一致性概览：a1 与 a2。")

    def test_all_missing_triggers_retry_and_marks_failed_without_raw_leak(self):
        client = MagicMock()
        client.chat_json.return_value = {"daily_overview": "假概览", "items": []}
        editor = SemanticEditor(client=client)
        res, ov = editor.analyze_items([_make_item("a1"), _make_item("a2")], self._profile(), "")
        self.assertEqual(res, [])
        self.assertEqual(ov, "")
        self.assertEqual(len(editor.last_stage2_report["failed"]), 2)

    def test_unknown_and_duplicate_ids_are_detected_and_filtered(self):
        client = MagicMock()
        client.chat_json.side_effect = [
            {
                "daily_overview": "概览",
                "items": [
                    _valid_row("a1"),
                    _valid_row("a1"),       # duplicate
                    _valid_row("ghost_99"), # unknown
                ],
            },
            # retry for missing a2
            {"daily_overview": "最终概览", "items": [_valid_row("a2")]},
            # overview regen
            {"daily_overview": "最终一致性概览：a1 与 a2。"},
        ]
        editor = SemanticEditor(client=client)
        res, ov = editor.analyze_items([_make_item("a1"), _make_item("a2")], self._profile(), "")
        self.assertEqual([x.id for x in res], ["a1", "a2"])
        reasons = {x["reason"] for x in editor.last_stage2_report["anomalies"]}
        self.assertIn("duplicate_id", reasons)
        self.assertIn("unknown_id", reasons)
        self.assertEqual(ov, "最终一致性概览：a1 与 a2。")

    def test_json_error_in_batch_recovers_or_fails_explicitly(self):
        client = MagicMock()
        client.chat_json.side_effect = [
            LLMError("Malformed JSON"),
            {"items": [_valid_row("a1")]},
            LLMError("Still broken"),
            {"daily_overview": "只包含 a1 的一致概览。"},
        ]
        editor = SemanticEditor(client=client)
        res, ov = editor.analyze_items([_make_item("a1"), _make_item("a2")], self._profile(), "")
        self.assertEqual([x.id for x in res], ["a1"])
        self.assertEqual(editor.last_stage2_report["retried_recovered"], ["a1"])
        self.assertEqual(len(editor.last_stage2_report["failed"]), 1)
        self.assertEqual(editor.last_stage2_report["failed"][0]["id"], "a2")
        self.assertEqual(ov, "只包含 a1 的一致概览。")

    def test_channel_isolation_in_reports(self):
        client = MagicMock()
        client.chat_json.return_value = {"daily_overview": "概览", "items": [_valid_row("g1")]}
        ed_global = SemanticEditor(client=client)
        ed_ai = SemanticEditor(client=client)
        ed_global.analyze_items([_make_item("g1")], self._profile("global"), "")
        ed_ai.analyze_items([_make_item("a1")], self._profile("ai"), "")
        self.assertEqual(ed_global.last_stage2_report["channel"], "global")
        self.assertEqual(ed_ai.last_stage2_report["channel"], "ai")

    def test_stage2_stats_are_mutually_exclusive_and_sum_to_input_and_fallback_filters_empty_titles(self):
        client = MagicMock()
        client.chat_json.side_effect = [
            # Round 1: a1 succeeds, a2 has empty what_happened
            {"daily_overview": "概览", "items": [_valid_row("a1"), {"id": "a2", "what_happened": ""}]},
            # Round 2 retry for a2: still empty what_happened -> must be counted ONLY in failed
            {"daily_overview": "概览", "items": [{"id": "a2", "what_happened": ""}]},
            # Overview regen fails -> deterministic fallback
            LLMError("overview timeout"),
        ]
        editor = SemanticEditor(client=client)
        a1 = _make_item("a1")
        a1.title = ""
        res, ov = editor.analyze_items([a1, _make_item("a2")], self._profile(), "")
        rep = editor.last_stage2_report
        self.assertEqual(len(res), 1)
        self.assertEqual(rep["succeeded"], ["a1"])
        self.assertEqual(rep["retried_recovered"], [])
        self.assertEqual(len(rep["failed"]), 1)
        self.assertEqual(rep["failed"][0]["id"], "a2")
        self.assertEqual(
            len(rep["succeeded"]) + len(rep["retried_recovered"]) + len(rep["failed"]),
            rep["input_count"],
        )
        self.assertTrue(rep["overview_used_fallback"])
        self.assertIn("中文标题 a1", ov)


if __name__ == "__main__":
    unittest.main()
