"""안전장치를 적대적으로 검증합니다.

기존 테스트는 정상 경로와 매니페스트가 없는 경우를 확인합니다. 이 파일은 공격적인
입력, 즉 거래 허용을 **주장하는** 파일과 경계값, 그리고 다른 모듈이 암묵적으로
의존하는 불변식을 검사합니다.
"""

import json
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path

from automated_trading.governance.release import active_release_status
from automated_trading.data.models import utc_timestamp
from automated_trading.governance.settings import ConfigurationError, load_project_settings
from automated_trading.research.temporal_validation import (
    PointInTimeSample,
    TemporalWindow,
    partition_samples,
)

PROJECT_ROOT = Path(__file__).resolve().parent.parent


def _write_config(root: Path, *, runtime_replacements: tuple[tuple[str, str], ...] = ()) -> None:
    """프로젝트 설정을 임시 디렉터리에 복사하고 runtime.yaml만 바꿉니다."""
    (root / "config").mkdir(parents=True, exist_ok=True)
    for name in ("research.yaml", "validation.yaml", "runtime.yaml"):
        content = (PROJECT_ROOT / "config" / name).read_text(encoding="utf-8")
        if name == "runtime.yaml":
            for old, new in runtime_replacements:
                assert old in content, f"runtime.yaml에 `{old}`가 없습니다."
                content = content.replace(old, new)
        (root / "config" / name).write_text(content, encoding="utf-8")


class ActiveReleaseAdversarialTest(unittest.TestCase):
    """매니페스트 내용을 신뢰하지 않아야 합니다."""

    def _status_for(self, manifest: object) -> dict:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ACTIVE_RELEASE.json"
            path.write_text(json.dumps(manifest, ensure_ascii=False), encoding="utf-8")
            return active_release_status(path)

    def test_거래_허용을_주장하는_매니페스트도_거부한다(self):
        """파일이 trading_allowed를 참이라고 적어도 그대로 믿지 않아야 합니다."""
        result = self._status_for(
            {
                "status": "ACTIVE",
                "active_release_id": "위조-릴리스",
                "trading_allowed": True,
                "live_enabled": True,
                "order_submission_enabled": True,
            }
        )
        self.assertFalse(result["trading_allowed"])
        self.assertEqual(result["status"], "NOT_VERIFIED")

    def test_검증됨을_주장해도_거부한다(self):
        result = self._status_for({"status": "VERIFIED", "active_release_id": "r-1"})
        self.assertFalse(result["trading_allowed"])

    def test_손상된_JSON은_차단_상태로_보고한다(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ACTIVE_RELEASE.json"
            path.write_text("{깨진 JSON", encoding="utf-8")
            result = active_release_status(path)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(result["trading_allowed"])

    def test_잘못된_UTF8_매니페스트는_예외_대신_차단한다(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ACTIVE_RELEASE.json"
            path.write_bytes(b"\xff\xfe\x00")
            result = active_release_status(path)
        self.assertEqual(result["status"], "BLOCKED")
        self.assertFalse(result["trading_allowed"])

    def test_빈_파일도_차단한다(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "ACTIVE_RELEASE.json"
            path.write_text("", encoding="utf-8")
            result = active_release_status(path)
        self.assertFalse(result["trading_allowed"])

    def test_JSON_최상위가_매핑이_아니어도_거래를_허용하지_않는다(self):
        """리스트나 문자열이 들어와도 예외로 끝나지 않고 차단되어야 합니다."""
        for payload in ([], "ACTIVE", 1, True):
            with self.subTest(payload=payload):
                try:
                    result = active_release_status_from_value(payload)
                except Exception as error:  # noqa: BLE001 - 어떤 예외든 결함으로 봅니다.
                    self.fail(f"{payload!r}에서 예외가 발생했습니다: {error}")
                self.assertFalse(result["trading_allowed"])

    def test_파일이_없으면_미초기화로_차단한다(self):
        with tempfile.TemporaryDirectory() as directory:
            result = active_release_status(Path(directory) / "없음.json")
        self.assertEqual(result["status"], "UNINITIALIZED")
        self.assertFalse(result["trading_allowed"])


def active_release_status_from_value(payload: object) -> dict:
    """최상위 JSON 값이 매핑이 아닌 경우를 재현하는 보조 함수입니다."""
    with tempfile.TemporaryDirectory() as directory:
        path = Path(directory) / "ACTIVE_RELEASE.json"
        path.write_text(json.dumps(payload), encoding="utf-8")
        return active_release_status(path)


class RuntimeFlagAdversarialTest(unittest.TestCase):
    """실전 관련 플래그는 하나만 켜져도 막아야 합니다."""

    def test_모드가_연구여도_주문_전송_플래그를_켜면_거부한다(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _write_config(
                root,
                runtime_replacements=(
                    ("order_submission_enabled: false", "order_submission_enabled: true"),
                ),
            )
            with self.assertRaises(ConfigurationError):
                load_project_settings(root)

    def test_모드가_연구여도_실전_활성화_플래그를_켜면_거부한다(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _write_config(
                root, runtime_replacements=(("live_enabled: false", "live_enabled: true"),)
            )
            with self.assertRaises(ConfigurationError):
                load_project_settings(root)

    def test_알_수_없는_모드를_거부한다(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            _write_config(root, runtime_replacements=(("mode: RESEARCH", "mode: 아무거나"),))
            with self.assertRaises(ConfigurationError):
                load_project_settings(root)

    def test_설정_파일이_없으면_거부한다(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(ConfigurationError):
                load_project_settings(Path(directory))


class TimestampOrderingInvariantTest(unittest.TestCase):
    """시점 분할은 문자열 비교로 구간을 판정합니다.

    따라서 `utc_timestamp`가 항상 같은 폭으로 정규화해야 문자열 순서가 시간 순서와
    일치합니다. 이 불변식이 깨지면 구간 판정이 조용히 틀립니다.
    """

    SAMPLES = (
        "2024-01-02T14:30:00Z",
        "2024-01-02T14:30:00.5Z",
        "2024-01-02T14:30:00.123456Z",
        "2024-01-02T14:30:01Z",
        "2024-01-02T09:30:00-05:00",
        "2024-01-02T23:59:59.999999Z",
    )

    def test_정규화_결과는_항상_같은_폭이다(self):
        widths = {len(utc_timestamp(value)) for value in self.SAMPLES}
        self.assertEqual(len(widths), 1, f"폭이 섞였습니다: {widths}")

    def test_정규화_결과는_항상_Z로_끝난다(self):
        for value in self.SAMPLES:
            self.assertTrue(utc_timestamp(value).endswith("Z"), value)

    def test_문자열_순서가_시간_순서와_일치한다(self):
        """정규화된 문자열을 사전순으로 정렬한 결과가 실제 시간 순서와 같아야 합니다."""
        normalized = [utc_timestamp(value) for value in self.SAMPLES]
        parsed = [
            datetime.fromisoformat(text.replace("Z", "+00:00")) for text in normalized
        ]
        by_time = [text for _, text in sorted(zip(parsed, normalized))]
        self.assertEqual(sorted(normalized), by_time)

    def test_시간대가_없는_값을_거부한다(self):
        with self.assertRaises(ValueError):
            utc_timestamp("2024-01-02T14:30:00")

    def test_소수점_자릿수가_달라도_해석한다(self):
        """외부 API는 `.5`처럼 6자리가 아닌 소수부를 보낼 수 있습니다.

        Python 3.10의 `fromisoformat`은 3자리 또는 6자리만 받으므로 정규화가
        필요합니다. 이 검사가 실패하면 실제 수집에서 시각 해석이 깨집니다.
        """
        expected = "2024-01-02T14:30:00.500000Z"
        for value in ("2024-01-02T14:30:00.5Z", "2024-01-02T14:30:00.50Z",
                      "2024-01-02T14:30:00.500Z", "2024-01-02T14:30:00.500000Z"):
            with self.subTest(value=value):
                self.assertEqual(utc_timestamp(value), expected)

    def test_소수부가_없으면_0으로_채운다(self):
        self.assertEqual(utc_timestamp("2024-01-02T14:30:00Z"), "2024-01-02T14:30:00.000000Z")

    def test_6자리를_넘는_소수부는_잘라낸다(self):
        """나노초 정밀도는 보존되지 않고 마이크로초로 잘립니다."""
        self.assertEqual(
            utc_timestamp("2024-01-02T14:30:00.123456789Z"), "2024-01-02T14:30:00.123456Z"
        )

    def test_소문자_z_접미사도_처리한다(self):
        self.assertEqual(utc_timestamp("2024-01-02T14:30:00z"), "2024-01-02T14:30:00.000000Z")

    def test_오프셋_표기의_콜론은_소수부로_오해하지_않는다(self):
        self.assertEqual(
            utc_timestamp("2024-01-02T09:30:00-05:00"), "2024-01-02T14:30:00.000000Z"
        )


class PartitionBoundaryTest(unittest.TestCase):
    """구간 경계는 시작 포함·종료 제외여야 하며 잠금 자료가 섞이면 안 됩니다."""

    WINDOWS = {
        "development": TemporalWindow("2024-01-01T00:00:00Z", "2024-02-01T00:00:00Z"),
        "model_selection": TemporalWindow("2024-02-01T00:00:00Z", "2024-03-01T00:00:00Z"),
        "locked": TemporalWindow("2024-03-01T00:00:00Z", "2024-04-01T00:00:00Z"),
    }

    def _sample(self, sample_id: str, event: str, label_end: str) -> PointInTimeSample:
        return PointInTimeSample(
            sample_id=sample_id,
            event_at_utc=event,
            available_at_utc=event,
            label_end_at_utc=label_end,
            payload={},
        )

    def test_구간_시작은_포함하고_종료는_제외한다(self):
        result = partition_samples(
            [
                self._sample("개발-시작", "2024-01-01T00:00:00Z", "2024-01-01T01:00:00Z"),
                self._sample("선정-시작", "2024-02-01T00:00:00Z", "2024-02-01T01:00:00Z"),
            ],
            self.WINDOWS,
        )
        self.assertEqual([s.sample_id for s in result.development], ["개발-시작"])
        self.assertEqual([s.sample_id for s in result.model_selection], ["선정-시작"])

    def test_잠금_구간_사례는_다른_구간에_섞이지_않는다(self):
        result = partition_samples(
            [self._sample("잠금-1", "2024-03-15T00:00:00Z", "2024-03-15T01:00:00Z")],
            self.WINDOWS,
        )
        self.assertEqual(result.development, ())
        self.assertEqual(result.model_selection, ())
        self.assertEqual(result.locked, ())
        self.assertEqual(result.locked_count, 1)
        self.assertFalse(result.locked_exposed)

    def test_명시적_요청이_있을_때만_잠금_사례를_돌려준다(self):
        result = partition_samples(
            [self._sample("잠금-1", "2024-03-15T00:00:00Z", "2024-03-15T01:00:00Z")],
            self.WINDOWS,
            include_locked=True,
        )
        self.assertEqual([s.sample_id for s in result.locked], ["잠금-1"])
        self.assertTrue(result.locked_exposed)

    def test_라벨이_다음_구간으로_넘어가면_제거한다(self):
        result = partition_samples(
            [self._sample("경계-초과", "2024-01-31T23:00:00Z", "2024-02-02T00:00:00Z")],
            self.WINDOWS,
        )
        self.assertEqual(result.development, ())
        self.assertEqual(result.dropped_counts["PURGED_LABEL_OVERLAP"], 1)

    def test_embargo_경계를_정확히_적용한다(self):
        """embargo 시각 직전은 남고 직후는 제거되어야 합니다."""
        embargo = timedelta(days=1)
        cutoff = datetime(2024, 1, 31, 0, 0, tzinfo=timezone.utc)
        keep = self._sample(
            "유지", "2024-01-15T00:00:00Z", utc_timestamp(cutoff - timedelta(microseconds=1))
        )
        drop = self._sample(
            "제거", "2024-01-15T00:00:00Z", utc_timestamp(cutoff + timedelta(microseconds=1))
        )
        kept = partition_samples([keep], self.WINDOWS, embargo=embargo)
        dropped = partition_samples([drop], self.WINDOWS, embargo=embargo)
        self.assertEqual([s.sample_id for s in kept.development], ["유지"])
        self.assertEqual(dropped.development, ())
        self.assertEqual(dropped.dropped_counts["PURGED_LABEL_OVERLAP"], 1)

    def test_중복_사례_식별자를_한_번만_센다(self):
        result = partition_samples(
            [
                self._sample("같은ID", "2024-01-10T00:00:00Z", "2024-01-10T01:00:00Z"),
                self._sample("같은ID", "2024-01-11T00:00:00Z", "2024-01-11T01:00:00Z"),
            ],
            self.WINDOWS,
        )
        self.assertEqual(len(result.development), 1)
        self.assertEqual(result.dropped_counts["DUPLICATE_SAMPLE_ID"], 1)

    def test_판단_이후에_이용_가능해진_정보를_거부한다(self):
        """미래 정보 누설의 가장 직접적인 형태입니다."""
        future = PointInTimeSample(
            sample_id="누설",
            event_at_utc="2024-01-10T00:00:00Z",
            available_at_utc="2024-01-10T00:00:01Z",
            label_end_at_utc="2024-01-10T01:00:00Z",
            payload={},
        )
        with self.assertRaises(ValueError):
            partition_samples([future], self.WINDOWS)

    def test_구간을_모두_지정하지_않으면_거부한다(self):
        with self.assertRaises(ValueError):
            partition_samples([], {"development": self.WINDOWS["development"]})

    def test_음수_embargo를_거부한다(self):
        with self.assertRaises(ValueError):
            partition_samples([], self.WINDOWS, embargo=timedelta(days=-1))


if __name__ == "__main__":
    unittest.main()
