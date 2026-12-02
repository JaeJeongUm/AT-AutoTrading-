"""로컬 자료 등록의 해시, 라이선스 격리, 원본 경로 보호 검사."""

import csv
import hashlib
import json
import tempfile
import unittest
from pathlib import Path

from automated_trading.data.data_catalog import DatasetRegistrationError, register_local_csv_dataset


FIELDS = [
    "symbol", "interval", "timestamp_utc", "available_at_utc", "open", "high", "low",
    "close", "volume", "currency", "price_basis", "source_id",
]


def write_sample(path: Path, symbol="AAPL"):
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=FIELDS)
        writer.writeheader()
        writer.writerow({
            "symbol": symbol, "interval": "1m", "timestamp_utc": "2025-01-02T14:30:00Z",
            "available_at_utc": "2025-01-02T14:30:00Z", "open": "100", "high": "102",
            "low": "99", "close": "101", "volume": "1000", "currency": "USD",
            "price_basis": "RAW", "source_id": "묶음-1",
        })


class DataCatalogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.root = Path(self.temporary.name)
        (self.root / "data" / "raw").mkdir(parents=True)
        self.csv_path = self.root / "data" / "raw" / "sample.csv"
        write_sample(self.csv_path)

    def tearDown(self):
        self.temporary.cleanup()

    def register(self, *, license_status="CONFIRMED", dataset_id="sample-1"):
        return register_local_csv_dataset(
            self.root, self.csv_path, dataset_id=dataset_id, provider="테스트 공급원",
            license_name="테스트 이용조건", license_status=license_status,
            retrieved_at_utc="2025-01-03T00:00:00Z",
        )

    def test_registers_hash_and_coverage_without_changing_source_file(self):
        original = self.csv_path.read_bytes()
        entry = self.register()
        self.assertEqual(entry["status"], "READY")
        self.assertEqual(entry["row_count"], 1)
        self.assertEqual(entry["sha256"], hashlib.sha256(original).hexdigest())
        self.assertEqual(self.csv_path.read_bytes(), original)
        self.assertEqual(entry["coverage_start_utc"], "2025-01-02T14:30:00.000000Z")

    def test_unconfirmed_license_quarantines_dataset(self):
        entry = self.register(license_status="UNCONFIRMED")
        self.assertEqual(entry["status"], "QUARANTINED")
        manifest = json.loads((self.root / "data" / "manifest.json").read_text(encoding="utf-8"))
        self.assertEqual(manifest["datasets"][0]["license_status"], "UNCONFIRMED")

    def test_data_outside_raw_directory_is_rejected(self):
        outside = self.root / "elsewhere.csv"
        write_sample(outside)
        with self.assertRaisesRegex(DatasetRegistrationError, "data/raw"):
            register_local_csv_dataset(
                self.root, outside, dataset_id="outside", provider="x", license_name="x",
                license_status="CONFIRMED", retrieved_at_utc="2025-01-03T00:00:00Z",
            )

    def test_dataset_id_cannot_be_reused_for_different_data(self):
        self.register()
        write_sample(self.csv_path, symbol="MSFT")
        with self.assertRaisesRegex(DatasetRegistrationError, "이미 사용된 dataset_id"):
            self.register()

    def test_duplicate_market_bars_are_rejected_before_registration(self):
        write_sample(self.csv_path)
        with self.csv_path.open("a", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=FIELDS)
            writer.writerow({
                "symbol": "AAPL", "interval": "1m", "timestamp_utc": "2025-01-02T14:30:00Z",
                "available_at_utc": "2025-01-02T14:30:00Z", "open": "100", "high": "102",
                "low": "99", "close": "101", "volume": "1000", "currency": "USD",
                "price_basis": "RAW", "source_id": "묶음-1",
            })
        with self.assertRaisesRegex(DatasetRegistrationError, "B9_DUPLICATE_BAR"):
            self.register()
        self.assertFalse((self.root / "data" / "manifest.json").exists())

    def test_분할_전후_가격이_같아도_기준을_혼용한_CSV는_등록할_수_없다(self):
        with self.csv_path.open(encoding="utf-8") as source:
            row = next(csv.DictReader(source))
        # 2대1 분할을 소급한 전일 수정주가와 다음 날 원주가는 모두 50입니다.
        before = dict(row, open=50, high=50, low=50, close=50, price_basis="ADJUSTED")
        after = dict(before, timestamp_utc="2025-01-03T14:30:00Z", available_at_utc="2025-01-03T14:30:00Z")
        with self.csv_path.open("w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows([before, after])
        entry = self.register()
        self.assertEqual(entry["price_basis"], "ADJUSTED")
        manifest = self.root / "data" / "manifest.json"
        previous = manifest.read_bytes()
        self.csv_path = self.csv_path.with_name("mixed.csv")
        with self.csv_path.open("w", encoding="utf-8", newline="") as output:
            writer = csv.DictWriter(output, fieldnames=FIELDS)
            writer.writeheader()
            writer.writerows([before, dict(after, price_basis="RAW")])
        with self.assertRaisesRegex(DatasetRegistrationError, "B1_PRICE_BASIS_MIXED"):
            self.register(dataset_id="split-mixed")
        self.assertEqual(manifest.read_bytes(), previous)


if __name__ == "__main__":
    unittest.main()
