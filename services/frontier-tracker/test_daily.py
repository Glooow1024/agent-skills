import datetime as dt
import json
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from daily import load, notify_published, publish, save, week_info


class DailyTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.profile = {"report_dir": str(self.root), "runtime": str(self.root)}
        (self.root / "新发论文.md").write_text("# 新发论文\n", encoding="utf-8")
        self.day = dt.date(2026, 12, 30)
        self.candidates = {"candidates": [{"key": "testpaper", "id": "example:1"}]}
        self.draft = {"intro": "今日精选", "papers": [{
            "title": "Test Paper", "short_name": "TP", "theme": "测试主题",
            "paper_id": "example:1", "paper_url": "https://example.com/paper",
            "body": "测试正文", "brief": "短摘要"
        }], "reviewed_keys": ["testpaper"], "coverage": "测试覆盖"}

    def test_weekly_archive_and_retry_are_idempotent(self):
        report, count, reviewed = publish(self.profile, self.day, self.draft, self.candidates, [])
        self.assertEqual((report.name, count), ("2026-W53.md", 1))
        self.assertIn("testpaper", reviewed)
        before = report.read_text(encoding="utf-8")
        publish(self.profile, self.day, self.draft, self.candidates, reviewed)
        self.assertEqual(report.read_text(encoding="utf-8"), before)
        next_day = dt.date(2027, 1, 1)
        empty = {"intro": "无新增", "papers": [], "reviewed_keys": [], "coverage": "测试"}
        publish(self.profile, next_day, empty, self.candidates, reviewed)
        self.assertIn("## 2027-01-01", report.read_text(encoding="utf-8"))
        nav = (self.root / "新发论文.md").read_text(encoding="utf-8")
        self.assertEqual(nav.count("(2026-W53.md)"), 1)
        self.assertEqual(nav.count("2026-W53.md#2026-12-30"), 1)
        self.assertEqual(week_info(dt.date(2027, 1, 4))[0], "2027-W01")

    def test_notification_retries_use_same_key_and_skip_success(self):
        report, count, _ = publish(self.profile, self.day, self.draft, self.candidates, [])
        save(self.root / f"review-{self.day}.json", self.draft)
        receipt = {"date": str(self.day), "week": "2026-W53", "count": count,
                   "report": str(report), "status": "published"}
        cfg = self.root / "mock-bridge.json"
        save(cfg, {"enabled": True, "profile": "test", "chat_id": "test", "cli": ["mock"]})
        self.profile["notification_config"] = str(cfg)
        failed = subprocess.CompletedProcess([], 1, json.dumps({"ok": False, "error": {"subtype": "test"}}), "")
        passed = subprocess.CompletedProcess([], 0, json.dumps({"ok": True, "data": {"message_id": "test-id"}}), "")
        with patch("subprocess.run", side_effect=[failed, passed]) as send:
            with self.assertRaises(RuntimeError):
                notify_published(self.profile, self.root, receipt)
            first = load(self.root / f"notification-{self.day}.json")
            notify_published(self.profile, self.root, receipt)
            second = load(self.root / f"notification-{self.day}.json")
            notify_published(self.profile, self.root, receipt)
            self.assertEqual(send.call_count, 2)
            self.assertEqual(first["idempotency_key"], second["idempotency_key"])
            self.assertEqual(second["message_id"], "test-id")
            self.assertIn("短摘要", send.call_args.kwargs["input"])


if __name__ == "__main__":
    unittest.main()
