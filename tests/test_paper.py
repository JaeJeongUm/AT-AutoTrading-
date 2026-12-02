"""실시간 시세 입력을 대체하여 가상 체결과 학습 경계를 검사합니다."""

import tempfile
import unittest
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from automated_trading.paper.learning import collect_cases
from automated_trading.paper.worker import QUOTE_URL, PaperLedger, PaperStrategy, read_account, run_worker
from automated_trading.research.learning_store import LearningStore


class PaperTests(unittest.TestCase):
    def test_실행기는_시세를_조회하고_가상_원장에만_기록한다(self):
        now = datetime(2025, 1, 3, 14, 30, tzinfo=timezone.utc)
        session = {now.date(): (now, now.replace(hour=21))}
        strategy = PaperStrategy("fixture", "TEST", 100, 1, 100, 110, 0, 10)
        worker = "automated_trading.paper.worker"
        with tempfile.TemporaryDirectory() as tmp, patch(worker + ".datetime", wraps=datetime) as clock, \
                patch(worker + ".CredentialStore") as credentials, patch(worker + "._load_market_calendar", return_value=session), \
                patch(worker + "._request_page", return_value={"quotes": {"TEST": {
                    "t": "2025-01-03T14:30:00.000000123Z", "ap": 100, "bp": 99,
                }}}) as request, patch(worker + ".time.sleep", side_effect=KeyboardInterrupt):
            root = Path(tmp)
            clock.now.return_value = now
            credentials.return_value.get.return_value = "fixture"
            with self.assertRaises(KeyboardInterrupt):
                run_worker(root, strategy)
            self.assertEqual(request.call_args.args, (QUOTE_URL, {"symbols": "TEST", "feed": "iex"}))
            self.assertEqual(read_account(root / "learning_data/paper/fixture.sqlite3")["state"]["action"], "BUY")

    def test_가상_잔고_재개와_청산_라벨의_시점(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            strategy = PaperStrategy("example", "TEST", 101, 1, 100, 110, 0.01, 10)
            ledger = PaperLedger(root / "learning_data/paper", strategy)
            opening, closing = "2025-01-03T14:30:00Z", "2025-01-03T21:00:00Z"
            first = {"t": opening, "ap": 100, "bp": 99}
            self.assertIsNone(ledger.observe(first, "2025-01-03T14:30:11Z", (opening, closing)))
            self.assertIsNone(ledger.observe(first, opening, None))
            self.assertIsNone(ledger.observe({**first, "bp": 101}, opening, (opening, closing)))
            buy = ledger.observe(first, opening, (opening, closing))
            self.assertEqual((buy["quantity"],buy["cash"]), (1,0))
            ledger = PaperLedger(ledger.path.parent, strategy)
            self.assertIsNone(ledger.observe(first, opening, (opening, closing)))
            with self.assertRaisesRegex(ValueError, "새 모의 계좌"):
                PaperLedger(ledger.path.parent, replace(strategy, quantity=2))
            sale_time = "2025-01-03T14:31:00Z"
            sell = ledger.observe({"t": sale_time, "bp": 110, "ap":111}, sale_time, (opening, closing))
            self.assertAlmostEqual(sell["realized_pnl"], 7.9)
            self.assertEqual(read_account(ledger.path)["fills"][0]["action"], "SELL")
            self.assertEqual(collect_cases(root, "example"), collect_cases(root, "example"))
            store = LearningStore(root / "learning_data/paper-cases.sqlite3")
            self.assertFalse(store.events_available_as_of(opening,require_matured_label=True))
            label, = store.events_available_as_of(sale_time,require_matured_label=True)
            self.assertEqual(label["source_mode"], "PAPER")
            self.assertAlmostEqual(label["payload"]["realized_net_pnl"], 7.9)
            self.assertFalse((root / "learning_data/learning.sqlite3").exists())
