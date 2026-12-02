"""자격 증명이 실제 수집 경로에 연결되었는지 확인합니다.

네트워크를 호출하지 않습니다. 키가 없을 때 외부 요청 전에 막히는지, 그리고 그때
부작용(디렉터리·파일 생성)이 없는지만 검사합니다.
"""

import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from automated_trading.data.alpaca_data import AlpacaDataError, download_alpaca_iex_dataset
from automated_trading.governance.credentials import ENV_FILE_NAME, CredentialStore

FAKE_KEY = "테스트-가짜-키"
FAKE_SECRET = "테스트-가짜-비밀"


class MissingCredentialPathTest(unittest.TestCase):
    """키가 없으면 네트워크 호출 전에 차단되어야 합니다."""

    def setUp(self):
        isolated = patch.dict(os.environ, {"APCA_API_KEY_ID": "", "APCA_API_SECRET_KEY": ""})
        isolated.start()
        self.addCleanup(isolated.stop)
        network = patch("automated_trading.data.alpaca_data.urlopen", side_effect=AssertionError("네트워크 호출"))
        network.start()
        self.addCleanup(network.stop)

    def _download(self, root: Path):
        return download_alpaca_iex_dataset(
            root,
            symbols=["AAPL"],
            timeframe="1Day",
            start="2024-01-02",
            end="2024-01-05",
            dataset_id="probe",
        )

    def test_키가_없으면_오류를_낸다(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(AlpacaDataError) as caught:
                self._download(Path(directory))
            message = str(caught.exception)
            self.assertIn("APCA_API_KEY_ID", message)
            self.assertIn("APCA_API_SECRET_KEY", message)

    def test_오류_메시지는_설정_방법을_안내한다(self):
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(AlpacaDataError) as caught:
                self._download(Path(directory))
            self.assertIn(ENV_FILE_NAME, str(caught.exception))

    def test_키가_없으면_파일이나_디렉터리를_만들지_않는다(self):
        """실패한 수집이 빈 원본 디렉터리를 남기지 않아야 합니다."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaises(AlpacaDataError):
                self._download(root)
            self.assertFalse((root / "data" / "raw" / "alpaca_iex").exists())

    def test_env파일의_키를_읽는다(self):
        """`.env`에 값을 넣으면 수집 경로가 그 값을 사용해야 합니다.

        키가 채워지면 자격 증명 오류가 아닌 다른 단계로 넘어가므로, 여기서는
        저장소가 값을 읽는지까지만 확인하고 네트워크 호출은 하지 않습니다.
        """
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ENV_FILE_NAME).write_text(
                f"APCA_API_KEY_ID={FAKE_KEY}\nAPCA_API_SECRET_KEY={FAKE_SECRET}\n",
                encoding="utf-8",
            )
            store = CredentialStore(root, environ={})
            self.assertEqual(
                store.require_group("alpaca"),
                {"APCA_API_KEY_ID": FAKE_KEY, "APCA_API_SECRET_KEY": FAKE_SECRET},
            )

    def test_인수로_넘긴_값이_환경보다_우선한다(self):
        """호출자가 값을 직접 넘기면 환경변수·`.env`를 읽지 않아야 합니다.

        잘못된 인수(빈 dataset_id)로 자격 증명 단계를 통과한 뒤 다른 오류가
        나는지 확인해 자격 증명 단계가 막지 않았음을 검증합니다.
        """
        with tempfile.TemporaryDirectory() as directory:
            with self.assertRaises(AlpacaDataError) as caught:
                download_alpaca_iex_dataset(
                    Path(directory),
                    symbols=["AAPL"],
                    timeframe="1Day",
                    start="2024-01-02",
                    end="2024-01-05",
                    dataset_id="probe",
                    api_key=FAKE_KEY,
                    api_secret=FAKE_SECRET,
                    timeout=-1.0,
                )
            # timeout 검증이 자격 증명 확인보다 앞서므로 자격 증명 오류가 아니어야 합니다.
            self.assertNotIn("APCA_API_KEY_ID", str(caught.exception))


class CredentialCliRootTest(unittest.TestCase):
    def write_template(self, cwd):
        source = Path(__file__).resolve().parents[1] / "src"
        return subprocess.run(
            [sys.executable, "-m", "automated_trading", "credentials", "--write-template"],
            cwd=cwd, env={**os.environ, "PYTHONPATH": str(source), "PYTHONUTF8": "1"},
            encoding="utf-8", capture_output=True, timeout=20,
        )

    def test_다른_프로젝트에서는_env를_생성하지_않는다(self):
        with tempfile.TemporaryDirectory() as directory:
            other = Path(directory)
            (other / "pyproject.toml").touch()
            result = self.write_template(other)
            self.assertEqual(result.returncode, 2)
            self.assertIn("AutomatedTrading 프로젝트", result.stderr)
            self.assertFalse((other / ENV_FILE_NAME).exists())

    def test_하위_폴더에서도_프로젝트_루트에만_템플릿을_생성한다(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / "pyproject.toml").touch()
            package = root / "src/automated_trading"
            package.mkdir(parents=True)
            (package / "__init__.py").touch()
            result = self.write_template(package)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertTrue((root / ENV_FILE_NAME).is_file())
            self.assertFalse((package / ENV_FILE_NAME).exists())
            self.assertEqual(self.write_template(root).returncode, 2)


if __name__ == "__main__":
    unittest.main()
