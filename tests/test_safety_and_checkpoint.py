"""초기 실전 차단과 원자적 체크포인트 검사."""

import json
import tempfile
import unittest
from pathlib import Path

from automated_trading.research.checkpoints import load_checkpoint, save_checkpoint
from automated_trading.interfaces.cli import _read_candidate_budget
from automated_trading.governance.release import active_release_status
from automated_trading.governance.settings import ConfigurationError, load_project_settings


PROJECT_ROOT = Path(__file__).resolve().parents[1]


class SafetyAndCheckpointTests(unittest.TestCase):
    def test_project_starts_in_research_with_live_disabled(self):
        settings = load_project_settings(PROJECT_ROOT)
        self.assertEqual(settings["runtime"]["mode"], "RESEARCH")
        self.assertFalse(settings["runtime"]["live_enabled"])
        self.assertFalse(settings["runtime"]["order_submission_enabled"])

    def test_live_mode_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            for name in ("research.yaml", "validation.yaml"):
                source = PROJECT_ROOT / "config" / name
                (root / "config" / name).write_text(source.read_text(encoding="utf-8"), encoding="utf-8")
            runtime = (PROJECT_ROOT / "config" / "runtime.yaml").read_text(encoding="utf-8")
            runtime = runtime.replace("mode: RESEARCH", "mode: LIVE")
            (root / "config" / "runtime.yaml").write_text(runtime, encoding="utf-8")
            with self.assertRaises(ConfigurationError):
                load_project_settings(root)

    def test_candidate_budget_cannot_exceed_100_without_approval_reference(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            (root / "config").mkdir()
            for name in ("research.yaml", "validation.yaml", "runtime.yaml"):
                source = PROJECT_ROOT / "config" / name
                content = source.read_text(encoding="utf-8")
                if name == "research.yaml":
                    content = content.replace("candidate_budget: 100", "candidate_budget: 101")
                (root / "config" / name).write_text(content, encoding="utf-8")
            with self.assertRaisesRegex(ConfigurationError, "승인 기록"):
                load_project_settings(root)

    def test_active_release_never_enables_trading_in_initial_build(self):
        result = active_release_status(PROJECT_ROOT / "strategy_management" / "ACTIVE_RELEASE.json")
        self.assertFalse(result["trading_allowed"])
        self.assertEqual(result["status"], "UNINITIALIZED")

    def test_checkpoint_round_trip(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "nested" / "checkpoint.json"
            save_checkpoint(destination, {"후보": 4, "상태": "중단 후 재개"})
            result = load_checkpoint(destination)
            self.assertEqual(result["state"], {"후보": 4, "상태": "중단 후 재개"})
            self.assertEqual(result["schema_version"], 1)
            self.assertEqual(list(destination.parent.glob("*.tmp")), [])

    def test_invalid_checkpoint_schema_is_rejected(self):
        with tempfile.TemporaryDirectory() as temporary:
            destination = Path(temporary) / "broken.json"
            destination.write_text(json.dumps({"schema_version": 2, "state": {}}), encoding="utf-8")
            with self.assertRaises(ValueError):
                load_checkpoint(destination)

    def test_status_budget_read_does_not_create_database(self):
        with tempfile.TemporaryDirectory() as temporary:
            database = Path(temporary) / "not-created.sqlite3"
            result = _read_candidate_budget(database, 100)
            self.assertEqual(result, {"limit": 100, "used": 0, "remaining": 100})
            self.assertFalse(database.exists())


if __name__ == "__main__":
    unittest.main()
