"""외부 연결 없이 거래 달력, 페이지네이션 및 수집 실패 경계를 확인합니다."""

import csv
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from automated_trading.data import alpaca_data as api


class OfflineProviderTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.calendar = {"calendar":[{"date":"2025-07-03","core_start":"2025-07-03T13:30:00Z","core_end":"2025-07-03T17:00:00Z"}]}

    def download(self):
        return api.download_alpaca_iex_dataset(self.root, symbols=["TEST"], timeframe="1Min", start="2025-07-03",
                                              end="2025-07-04", dataset_id="mock-session", partition="development",
                                              api_key="fixture", api_secret="fixture")

    def page(self, stamps, token=None):
        return {"bars":{"TEST":[{"t":t,"o":10,"h":11,"l":9,"c":10,"v":30} for t in stamps]},"next_page_token":token}

    def test_반일장_종료와_휴장_페이지_경계(self):
        pages = [self.calendar, self.page(["2025-07-03T13:29:00Z","2025-07-03T13:30:00Z"],"next"),
                 self.page(["2025-07-03T16:59:00Z","2025-07-03T17:00:00Z","2025-07-04T13:30:00Z"])]
        with patch.object(api,"_request_page",side_effect=pages) as request:
            entry = self.download()
        self.assertEqual(request.call_count,3)
        self.assertEqual(entry["row_count"],2)
        self.assertEqual(entry["metadata"]["partition"], "development")
        with (self.root / entry["data_path"]).open(encoding="utf-8") as stream:
            rows = list(csv.DictReader(stream))
        self.assertEqual(rows[-1]["available_at_utc"],"2025-07-03T17:15:00.000000Z")

    def test_반복_페이지_실패_뒤_원본과_등록부를_남기지_않는다(self):
        page = self.page(["2025-07-03T13:30:00Z"],"same")
        with patch.object(api,"_request_page",side_effect=[self.calendar,page,page]), self.assertRaisesRegex(api.AlpacaDataError,"반복"):
            self.download()
        self.assertFalse(list((self.root/"data/raw").rglob("*.csv")))
        self.assertFalse((self.root/"data/manifest.json").exists())

    def test_과거_피드_권한은_개별_응답으로_판정한다(self):
        with patch.object(api.CredentialStore, "get", return_value="fixture"), patch.object(
                api, "_request_page", side_effect=[self.page(["2025-07-03T13:30:00Z"]), api.AlpacaDataError("권한 거부")]) as get:
            result = api.probe_free_history(self.root, "TEST", "2025-07-03", "2025-07-03")
        self.assertEqual(result, {"iex":"과거 봉 수신", "sip":"권한 거부"})
        self.assertEqual([call.args[1]["feed"] for call in get.call_args_list], ["iex", "sip"])
        self.assertFalse((self.root/"data").exists())
