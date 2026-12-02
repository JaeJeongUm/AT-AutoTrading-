"""시간 순서 분할, 라벨 기간 purge, 잠금 구간 기본 차단 검사."""

from datetime import timedelta
import unittest

from automated_trading.research.temporal_validation import PointInTimeSample, TemporalWindow, partition_samples


WINDOWS = {
    "development": TemporalWindow("2025-01-01T00:00:00Z", "2025-01-03T00:00:00Z"),
    "model_selection": TemporalWindow("2025-01-04T00:00:00Z", "2025-01-06T00:00:00Z"),
    "locked": TemporalWindow("2025-01-08T00:00:00Z", "2025-01-10T00:00:00Z"),
}


def sample(sample_id, event_at, label_end):
    return PointInTimeSample(sample_id, event_at, event_at, label_end, {"표식": sample_id})


class TemporalValidationTests(unittest.TestCase):
    def test_partitions_and_purges_labels_that_cross_window_boundary(self):
        samples = [
            sample("개발-정상", "2025-01-02T10:00:00Z", "2025-01-02T11:00:00Z"),
            sample("개발-경계누설", "2025-01-02T23:00:00Z", "2025-01-04T00:00:00Z"),
            sample("선정-정상", "2025-01-04T10:00:00Z", "2025-01-05T00:00:00Z"),
            sample("잠금-정상", "2025-01-08T10:00:00Z", "2025-01-09T00:00:00Z"),
        ]
        result = partition_samples(samples, WINDOWS, embargo=timedelta(days=1))
        self.assertEqual([item.sample_id for item in result.development], ["개발-정상"])
        self.assertEqual([item.sample_id for item in result.model_selection], ["선정-정상"])
        self.assertEqual(result.locked, ())
        self.assertEqual(result.locked_count, 1)
        self.assertFalse(result.locked_exposed)
        self.assertEqual(result.dropped_counts["PURGED_LABEL_OVERLAP"], 1)

    def test_locked_samples_require_explicit_exposure(self):
        samples = [sample("잠금", "2025-01-08T10:00:00Z", "2025-01-09T00:00:00Z")]
        result = partition_samples(samples, WINDOWS, include_locked=True)
        self.assertTrue(result.locked_exposed)
        self.assertEqual([item.sample_id for item in result.locked], ["잠금"])

    def test_overlapping_windows_are_rejected(self):
        invalid = dict(WINDOWS)
        invalid["model_selection"] = TemporalWindow("2025-01-02T00:00:00Z", "2025-01-06T00:00:00Z")
        with self.assertRaisesRegex(ValueError, "겹칩니다"):
            partition_samples([], invalid)

    def test_missing_or_future_available_data_is_rejected(self):
        future = PointInTimeSample(
            "미래", "2025-01-02T10:00:00Z", "2025-01-02T10:01:00Z",
            "2025-01-02T11:00:00Z", {},
        )
        with self.assertRaisesRegex(ValueError, "이후 이용 가능"):
            partition_samples([future], WINDOWS)

    def test_unlabeled_samples_are_not_used_as_final_evaluation_cases(self):
        result = partition_samples(
            [PointInTimeSample("대기", "2025-01-02T10:00:00Z", "2025-01-02T10:00:00Z", None, {})],
            WINDOWS,
        )
        self.assertEqual(result.development, ())
        self.assertEqual(result.dropped_counts["LABEL_PENDING"], 1)


if __name__ == "__main__":
    unittest.main()
