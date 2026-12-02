"""주간/일간 보고서의 대사 요건, 시점 구간 및 append-only 저장 검사."""

import tempfile
import unittest
from pathlib import Path

from automated_trading.research.journals import JournalError, render_daily_journal, render_weekly_review, write_daily_journal


class JournalTests(unittest.TestCase):
    def daily_record(self):
        return {
            "session_date": "2025-01-02",
            "reconciliation_status": "RECONCILED",
            "as_of_utc": "2025-01-03T00:00:00Z",
            "mode": "PAPER",
            "release_id": "UNINITIALIZED",
            "counts": {"scanned": 10, "buy_signals": 0, "fills": 0, "rejected": 0, "unfilled": 0},
            "buys": [], "not_bought": [], "exits_and_holdings": [], "lessons": [], "operational_issues": [],
        }

    def test_daily_journal_requires_reconciliation(self):
        record = self.daily_record()
        record["reconciliation_status"] = "UNKNOWN"
        with self.assertRaisesRegex(JournalError, "대사가 완료"):
            render_daily_journal(record)

    def test_daily_no_trade_journal_marks_unmeasured_values(self):
        report = render_daily_journal(self.daily_record())
        self.assertIn("무매매", report)
        self.assertIn("순손익/수익률: 미측정 / 미측정", report)
        self.assertIn("매수하지 않은 이유", report)

    def test_daily_journal_is_append_only_and_idempotent(self):
        with tempfile.TemporaryDirectory() as temporary:
            record = self.daily_record()
            path = write_daily_journal(temporary, record)
            self.assertEqual(path, Path(temporary) / "learning_data" / "daily_journal" / "2025" / "01" / "2025-01-02.md")
            self.assertEqual(write_daily_journal(temporary, record), path)
            changed = self.daily_record()
            changed["market_regime"] = "새 값"
            with self.assertRaisesRegex(JournalError, "덮어쓰지"):
                write_daily_journal(temporary, changed)
            changed["revision_id"] = "v2"
            revised = write_daily_journal(temporary, changed)
            self.assertEqual(revised.name, "2025-01-02.v2.md")
            self.assertNotEqual(revised.read_text(encoding="utf-8"), path.read_text(encoding="utf-8"))

    def test_weekly_review_rejects_locked_data(self):
        with self.assertRaisesRegex(JournalError, "잠금 자료"):
            render_weekly_review({"week_id": "2025-W01", "data_partition": "locked", "as_of_utc": "2025-01-10T00:00:00Z"})

    def test_weekly_promotion_is_only_a_recommendation(self):
        report = render_weekly_review({
            "week_id": "2025-W01", "data_partition": "development", "as_of_utc": "2025-01-10T00:00:00Z",
            "champion_id": "기존", "challenger_ids": ["검토"], "recommendation": "PROMOTION_RECOMMENDED",
        })
        self.assertIn("권고: PROMOTION_RECOMMENDED", report)
        self.assertIn("활성 릴리스나 실제 위험 한도를 변경하지 않습니다", report)


if __name__ == "__main__":
    unittest.main()
