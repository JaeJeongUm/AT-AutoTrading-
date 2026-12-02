"""실행별 결과 분리와 파일 해시 무결성 검사."""

import hashlib
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from automated_trading.backtest.engine import ExecutionConfig, TradeSignal, simulate_long_only
from automated_trading.data.market_data import MarketBar
from automated_trading.backtest.runs import verify_backtest_run, write_backtest_run


class ResearchRunTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        start = "2025-01-02T14:30:00Z"
        next_time = "2025-01-02T14:31:00Z"
        self.bars = [
            MarketBar("AAPL", "1m", start, start, 100, 102, 99, 101, 100, "USD", "RAW", "시험"),
            MarketBar("AAPL", "1m", next_time, next_time, 102, 104, 101, 103, 100, "USD", "RAW", "시험"),
        ]
        self.result = simulate_long_only(
            self.bars,
            [TradeSignal("진입", "AAPL", start, start, "BUY")],
            ExecutionConfig(1000, "USD", 0.001, 0.001, 0.5),
        )

    def tearDown(self):
        self.temporary.cleanup()

    def write(self):
        return write_backtest_run(
            self.root,
            dataset_id="시험-데이터",
            dataset_sha256="a" * 64,
            candidate_id="후보-001",
            execution_config=ExecutionConfig(1000, "USD", 0.001, 0.001, 0.5),
            result=self.result,
        )

    def test_run_has_unique_directory_and_verifiable_output_hashes(self):
        artifact = self.write()
        report = verify_backtest_run(artifact["run_directory"])
        self.assertTrue(report["valid"])
        self.assertEqual(report["run_id"], artifact["run_id"])
        self.assertEqual(report["verified_files"], 5)
        self.assertEqual(artifact["manifest"]["status"], "SIMULATION_ONLY_NOT_VALIDATED")

    def test_output_modification_is_detected(self):
        artifact = self.write()
        output = artifact["run_directory"] / "result.json"
        output.write_text("{}\n", encoding="utf-8")
        report = verify_backtest_run(artifact["run_directory"])
        self.assertFalse(report["valid"])
        self.assertIn("산출물 해시 불일치: result.json", report["errors"])

    def test_하위_패키지의_코드_변경은_새_실행의_코드_해시에_반영된다(self):
        package = self.root / "설치된코드" / "automated_trading" / "backtest"
        package.mkdir(parents=True)
        engine = package / "engine.py"
        with patch("automated_trading.backtest.runs.__file__", str(package / "runs.py")):
            engine.write_text("version = 1\n", encoding="utf-8")
            first = self.write()["manifest"]["code_sha256"]
            self.assertEqual(first, self.write()["manifest"]["code_sha256"])
            engine.write_text("version = 2\n", encoding="utf-8")
            self.assertNotEqual(first, self.write()["manifest"]["code_sha256"])

    def test_invalid_utf8_manifest_returns_invalid_instead_of_raising(self):
        artifact = self.write()
        manifest_path = artifact["run_directory"] / "run_manifest.json"
        invalid_bytes = b"\xff\xfe"
        manifest_path.write_bytes(invalid_bytes)
        (artifact["run_directory"] / "run_manifest.sha256").write_text(
            hashlib.sha256(invalid_bytes).hexdigest() + "  run_manifest.json\n", encoding="ascii"
        )
        report = verify_backtest_run(artifact["run_directory"])
        self.assertFalse(report["valid"])
        self.assertEqual(report["status"], "INVALID")
        self.assertIn("매니페스트 검증 실패", report["reason"])

    def test_manifest_with_non_object_json_returns_invalid(self):
        artifact = self.write()
        manifest_path = artifact["run_directory"] / "run_manifest.json"
        invalid_bytes = b"[]"
        manifest_path.write_bytes(invalid_bytes)
        (artifact["run_directory"] / "run_manifest.sha256").write_text(
            hashlib.sha256(invalid_bytes).hexdigest() + "  run_manifest.json\n", encoding="ascii"
        )
        report = verify_backtest_run(artifact["run_directory"])
        self.assertFalse(report["valid"])
        self.assertEqual(report["reason"], "run_manifest 최상위 값이 객체가 아닙니다.")

    def test_manifest_missing_required_outputs_returns_invalid(self):
        artifact = self.write()
        manifest_path = artifact["run_directory"] / "run_manifest.json"
        manifest = artifact["manifest"].copy()
        manifest["output_sha256"] = {}
        manifest_bytes = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        manifest_path.write_bytes(manifest_bytes)
        (artifact["run_directory"] / "run_manifest.sha256").write_text(
            hashlib.sha256(manifest_bytes).hexdigest() + "  run_manifest.json\n", encoding="ascii"
        )
        report = verify_backtest_run(artifact["run_directory"])
        self.assertFalse(report["valid"])
        self.assertEqual(report["reason"], "필수 실행 산출물 목록이 일치하지 않습니다.")

    def test_invalid_dataset_hash_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "SHA-256"):
            write_backtest_run(
                self.root, dataset_id="시험", dataset_sha256="bad", candidate_id="후보",
                execution_config=ExecutionConfig(1000, "USD", 0, 0, 0.5), result=self.result,
            )

    def test_non_simulation_result_is_rejected(self):
        with self.assertRaisesRegex(ValueError, "SIMULATION_ONLY"):
            write_backtest_run(
                self.root, dataset_id="시험", dataset_sha256="a" * 64, candidate_id="후보",
                execution_config=ExecutionConfig(1000, "USD", 0, 0, 0.5), result={"status": "LIVE"},
            )


if __name__ == "__main__":
    unittest.main()
