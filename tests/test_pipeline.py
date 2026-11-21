"""Tests for channel isolation, SendJournal, EventMemory, QA Gate, Stage-1 dedup, and Web UI APIs."""

import json
import os
import tempfile
import unittest
from unittest.mock import MagicMock

from core.config import get_channel_paths
from core.llm import SemanticEditor
from core.memory import EventMemory
from core.models import NewsItem
from core.qa import QualityGate
from core.state import SendJournalManager, StateManager
from web.server import build_channels_payload


class TestPipelineCore(unittest.TestCase):
    def test_channel_paths_are_isolated(self):
        g = get_channel_paths("global")
        a = get_channel_paths("ai")
        self.assertNotEqual(g["storage_dir"], a["storage_dir"])
        self.assertNotEqual(g["drafts_dir"], a["drafts_dir"])
        self.assertNotEqual(g["sent_dir"], a["sent_dir"])
        self.assertNotEqual(g["profile_file"], a["profile_file"])

    def test_send_journal_four_state_and_dry_run_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            journal_path = os.path.join(tmp, "send_journal.json")
            jm = SendJournalManager(journal_path)
            self.assertEqual(jm.can_send("2026-11-21"), (True, "ok"))

            # dry-run must not mutate journal
            jm.set_status("2026-11-21", "sending", dry_run=True)
            self.assertEqual(jm.can_send("2026-11-21"), (True, "ok"))

            jm.set_status("2026-11-21", "sending")
            self.assertEqual(jm.can_send("2026-11-21"), (False, "blocked_ambiguous_sending"))

            jm.set_status("2026-11-21", "sent", {"item_ids": ["id1"]})
            self.assertEqual(jm.can_send("2026-11-21"), (False, "recover_commit_only"))

            jm.set_status("2026-11-21", "state_committed")
            self.assertEqual(jm.can_send("2026-11-21"), (False, "already_committed"))
            self.assertEqual(jm.can_send("2026-11-21", force=True), (True, "ok"))

    def test_state_and_event_memory_dry_run_isolation(self):
        with tempfile.TemporaryDirectory() as tmp:
            sm = StateManager(os.path.join(tmp, "state.json"), os.path.join(tmp, "history.json"))
            em = EventMemory(os.path.join(tmp, "event_memory.json"))
            item = NewsItem(
                id="item_1",
                title="Test Event",
                content="Details",
                url="https://example.com/1",
                source_name="TestSource",
                event_id="evt_test",
                what_happened="Something important happened in the test.",
            )
            sm.mark_sent(["item_1"], {"date": "2026-11-21"}, dry_run=True)
            em.record_sent_items([item], dry_run=True)
            self.assertEqual(len(sm.filter_unseen([item])), 1)
            self.assertEqual(em.events, {})

            sm.mark_sent(["item_1"], {"date": "2026-11-21"}, dry_run=False)
            em.record_sent_items([item], dry_run=False)
            self.assertEqual(len(sm.filter_unseen([item])), 0)
            self.assertIn("evt_test", em.events)

    def test_qa_gate_rejects_unsafe_url_and_enforces_soft_caps(self):
        gate = QualityGate()
        profile = {
            "target_count": 2,
            "soft_caps": {
                "max_per_source": 1,
                "max_per_category": 2,
                "max_total": 2,
                "min_summary_chars": 15,
            },
        }
        items = [
            NewsItem(
                id="bad_url",
                title="Bad URL",
                content="",
                url="javascript:alert(1)",
                source_name="S1",
                what_happened="Valid length summary text here.",
            ),
            NewsItem(
                id="ok1",
                title="Good 1",
                content="",
                url="https://example.com/1",
                source_name="S1",
                category="宏观金融",
                what_happened="Valid length summary text here.",
            ),
            NewsItem(
                id="cap_blocked",
                title="Good 2 same source",
                content="",
                url="https://example.com/2",
                source_name="S1",
                category="宏观金融",
                what_happened="Valid length summary text here.",
            ),
            NewsItem(
                id="cap_override",
                title="Good 3 override",
                content="",
                url="https://example.com/3",
                source_name="S1",
                category="宏观金融",
                what_happened="Valid length summary text here.",
                quota_override_reason="Major central bank emergency action",
            ),
        ]
        passed, report = gate.evaluate(items, profile)
        self.assertEqual([x.id for x in passed], ["ok1", "cap_override"])
        self.assertEqual(len(report["quota_overrides"]), 1)

    def test_stage1_deduplicates_duplicate_llm_ids(self):
        mock_client = MagicMock()
        mock_client.chat_json.return_value = {
            "decisions": [
                {"id": "n1", "selected": True, "importance_score": 90},
                {"id": "n1", "selected": True, "importance_score": 85},
            ]
        }
        editor = SemanticEditor(client=mock_client)
        profile = {
            "channel_id": "global",
            "target_count": 5,
            "prompts": {"stage1": "global_stage1.txt"},
        }
        items = [
            NewsItem(id="n1", title="Headline", content="Body", url="https://example.com/n1", source_name="S")
        ]
        selected, _ = editor.select_candidates(items, profile, "", mock=False)
        self.assertEqual(len(selected), 1)

    def test_web_payload_loads_both_channels(self):
        payload = build_channels_payload()
        self.assertIn("global", payload["channels"])
        self.assertIn("ai", payload["channels"])
        self.assertGreaterEqual(len(payload["prompts"]), 4)

    def test_web_auth_enforced_when_token_set(self):
        import threading
        import urllib.error
        import urllib.request
        from http.server import ThreadingHTTPServer
        from web.server import BriefingUIHandler

        old_tok = os.environ.get("UI_AUTH_TOKEN")
        os.environ["UI_AUTH_TOKEN"] = "unit-test-secret-token"
        server = ThreadingHTTPServer(("127.0.0.1", 0), BriefingUIHandler)
        port = server.server_address[1]
        t = threading.Thread(target=server.serve_forever, daemon=True)
        t.start()
        try:
            with self.assertRaises(urllib.error.HTTPError) as ctx:
                urllib.request.urlopen(f"http://127.0.0.1:{port}/api/channels")
            self.assertEqual(ctx.exception.code, 401)

            req = urllib.request.Request(
                f"http://127.0.0.1:{port}/api/channels",
                headers={"Authorization": "Bearer unit-test-secret-token"},
            )
            with urllib.request.urlopen(req) as resp:
                self.assertEqual(resp.status, 200)
                data = json.loads(resp.read().decode("utf-8"))
                self.assertIn("global", data["channels"])
        finally:
            server.shutdown()
            server.server_close()
            if old_tok is None:
                os.environ.pop("UI_AUTH_TOKEN", None)
            else:
                os.environ["UI_AUTH_TOKEN"] = old_tok


if __name__ == "__main__":
    unittest.main()
