"""학습 저장소의 시간 방화벽, 불변성, 후보 예산 검사."""

import tempfile
import unittest
import hashlib
from pathlib import Path

from automated_trading.research.learning_store import CandidateBudgetExhausted, DuplicateEventError, LearningStore
from automated_trading.data.models import LearningEvent


class LearningStoreTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.store = LearningStore(Path(self.temporary.name) / "learning.sqlite3", candidate_budget=1)

    def tearDown(self):
        self.temporary.cleanup()

    def make_event(self, event_id, *, available, partition="development", label_end=None):
        return LearningEvent(
            event_id=event_id,
            event_type="decision",
            event_at_utc="2025-01-01T10:00:00Z",
            available_at_utc=available,
            label_end_at_utc=label_end,
            data_partition=partition,
            source_mode="RESEARCH",
            payload={"설명": "검증용"},
        )

    def test_as_of_filter_excludes_future_and_locked_events(self):
        self.store.append_event(self.make_event("과거", available="2025-01-01T11:00:00Z"))
        self.store.append_event(self.make_event("미래", available="2025-01-02T11:00:00Z"))
        self.store.append_event(self.make_event("잠금", available="2025-01-01T11:00:00Z", partition="locked"))
        result = self.store.events_available_as_of("2025-01-01T12:00:00+00:00")
        self.assertEqual([item["event_id"] for item in result], ["과거"])

    def test_locked_partition_requires_explicit_opt_in(self):
        self.store.append_event(self.make_event("잠금", available="2025-01-01T11:00:00Z", partition="locked"))
        with self.assertRaises(ValueError):
            self.store.events_available_as_of("2025-01-01T12:00:00Z", partition="locked")
        result = self.store.events_available_as_of("2025-01-01T12:00:00Z", partition="locked", include_locked=True)
        self.assertEqual([item["event_id"] for item in result], ["잠금"])

    def test_matured_label_filter_requires_label_end_before_cutoff(self):
        self.store.append_event(self.make_event("진행중", available="2025-01-01T11:00:00Z", label_end="2025-01-03T00:00:00Z"))
        self.store.append_event(self.make_event("완료", available="2025-01-01T11:00:00Z", label_end="2025-01-02T00:00:00Z"))
        result = self.store.events_available_as_of("2025-01-02T12:00:00Z", require_matured_label=True)
        self.assertEqual([item["event_id"] for item in result], ["완료"])

    def test_duplicate_event_id_is_rejected(self):
        event = self.make_event("같은ID", available="2025-01-01T11:00:00Z")
        self.store.append_event(event)
        with self.assertRaises(DuplicateEventError):
            self.store.append_event(event)

    def test_naive_datetime_is_rejected(self):
        with self.assertRaises(ValueError):
            self.store.append_event(self.make_event("시간대누락", available="2025-01-01T11:00:00"))

    def test_duplicate_hypothesis_does_not_consume_budget_and_exhaustion_blocks(self):
        first_hash = hashlib.sha256("첫 가설".encode()).hexdigest()
        second_hash = hashlib.sha256("다른 가설".encode()).hexdigest()
        self.assertTrue(self.store.register_candidate("후보-1", first_hash, {"가설": "첫 후보"}))
        self.assertFalse(self.store.register_candidate("후보-2", first_hash, {"가설": "중복 가설"}))
        self.assertEqual(self.store.candidate_budget_status(), {"limit": 1, "used": 1, "remaining": 0})
        with self.assertRaises(CandidateBudgetExhausted):
            self.store.register_candidate("후보-3", second_hash, {})

    def test_invalid_hypothesis_hash_is_rejected(self):
        with self.assertRaises(ValueError):
            self.store.register_candidate("후보-1", "not-a-sha256", {})

    def test_initial_budget_cannot_be_increased_without_approval_reference(self):
        with self.assertRaisesRegex(ValueError, "승인 기록"):
            LearningStore(Path(self.temporary.name) / "larger-budget.sqlite3", candidate_budget=101)

    def test_events_are_append_only(self):
        self.store.append_event(self.make_event("불변", available="2025-01-01T11:00:00Z"))
        import sqlite3
        with sqlite3.connect(self.store.database_path) as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM learning_events WHERE event_id = '불변'")

    def test_candidate_budget_ledger_is_append_only(self):
        candidate_hash = hashlib.sha256("고정 후보".encode()).hexdigest()
        self.store.register_candidate("후보-불변", candidate_hash, {})
        import sqlite3
        with sqlite3.connect(self.store.database_path) as connection:
            with self.assertRaises(sqlite3.IntegrityError):
                connection.execute("DELETE FROM research_candidates WHERE candidate_id = '후보-불변'")


if __name__ == "__main__":
    unittest.main()
