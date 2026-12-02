"""로컬 CSV 시세 자료를 검증하고 해시와 출처를 매니페스트에 등록합니다."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import tempfile
from pathlib import Path
from typing import Any, Iterator, Mapping

from .market_data import MarketBar
from .models import utc_timestamp


CSV_FIELDS = {
    "symbol", "interval", "timestamp_utc", "available_at_utc", "open", "high",
    "low", "close", "volume", "currency", "price_basis", "source_id",
}


class DatasetRegistrationError(ValueError):
    """로컬 시세 데이터나 출처 매니페스트가 올바르지 않습니다."""


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _read_bars(path: Path) -> Iterator[MarketBar]:
    """CSV를 한 행씩 검증해 대용량 데이터 전체를 메모리에 올리지 않습니다."""
    try:
        with path.open("r", encoding="utf-8-sig", newline="") as source:
            reader = csv.DictReader(source)
            if reader.fieldnames is None or not CSV_FIELDS.issubset(set(reader.fieldnames)):
                missing = sorted(CSV_FIELDS - set(reader.fieldnames or []))
                raise DatasetRegistrationError("CSV 필수 열이 없습니다: " + ", ".join(missing))
            for line_number, row in enumerate(reader, start=2):
                try:
                    yield MarketBar(
                        symbol=row["symbol"],
                        interval=row["interval"],
                        timestamp_utc=row["timestamp_utc"],
                        available_at_utc=row["available_at_utc"],
                        open=float(row["open"]),
                        high=float(row["high"]),
                        low=float(row["low"]),
                        close=float(row["close"]),
                        volume=float(row["volume"]),
                        currency=row["currency"],
                        price_basis=row["price_basis"],
                        source_id=row["source_id"],
                    ).normalized()
                except (TypeError, ValueError, KeyError) as error:
                    raise DatasetRegistrationError(f"CSV {line_number}행을 검증할 수 없습니다: {error}") from error
    except UnicodeDecodeError as error:
        raise DatasetRegistrationError("CSV는 UTF-8 인코딩이어야 합니다.") from error


def register_local_csv_dataset(
    project_root: str | Path,
    csv_path: str | Path,
    *,
    dataset_id: str,
    provider: str,
    license_name: str,
    license_status: str,
    retrieved_at_utc: str,
    metadata: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    """`data/raw` 안의 CSV를 검증하고 불변 데이터 ID로 등록합니다.

    공급원에 연결하거나 파일을 이동/수정하지 않습니다. 라이선스 확인 전 데이터는 격리 상태로 등록됩니다.
    """
    root = Path(project_root).resolve()
    raw_root = (root / "data" / "raw").resolve()
    source = Path(csv_path)
    if not source.is_absolute():
        source = root / source
    source = source.resolve()
    try:
        relative_path = source.relative_to(raw_root)
    except ValueError as error:
        raise DatasetRegistrationError("등록할 파일은 프로젝트의 data/raw 폴더 안에 있어야 합니다.") from error
    if not source.is_file():
        raise DatasetRegistrationError(f"CSV 파일을 찾을 수 없습니다: {relative_path.as_posix()}")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", dataset_id):
        raise DatasetRegistrationError("dataset_id는 영문자/숫자로 시작하는 1~100자 ID여야 합니다.")
    if not provider.strip() or not license_name.strip():
        raise DatasetRegistrationError("데이터 공급자와 라이선스/이용조건 표기를 입력해야 합니다.")
    if license_status not in {"CONFIRMED", "UNCONFIRMED"}:
        raise DatasetRegistrationError("라이선스 상태는 CONFIRMED 또는 UNCONFIRMED여야 합니다.")
    retrieved = utc_timestamp(retrieved_at_utc)

    digest_before = _sha256(source)
    seen: set[tuple[str, str, str]] = set()
    row_count = 0
    coverage_start: str | None = None
    coverage_end: str | None = None
    price_basis: str | None = None
    currency: str | None = None
    for bar in _read_bars(source):
        row_count += 1
        if price_basis is not None and price_basis != bar.price_basis:
            raise DatasetRegistrationError("데이터 무결성 오류: B1_PRICE_BASIS_MIXED")
        if currency is not None and currency != bar.currency:
            raise DatasetRegistrationError("데이터 무결성 오류: CURRENCY_MIXED")
        price_basis = bar.price_basis
        currency = bar.currency
        key = (bar.symbol, bar.interval, bar.timestamp_utc)
        if key in seen:
            raise DatasetRegistrationError("데이터 무결성 오류: B9_DUPLICATE_BAR")
        seen.add(key)
        coverage_start = min(coverage_start, bar.timestamp_utc) if coverage_start else bar.timestamp_utc
        coverage_end = max(coverage_end, bar.timestamp_utc) if coverage_end else bar.timestamp_utc
    if row_count == 0 or coverage_start is None or coverage_end is None:
        raise DatasetRegistrationError("등록할 가격 봉이 없습니다.")
    digest_after = _sha256(source)
    if digest_before != digest_after:
        raise DatasetRegistrationError("검증 도중 원본 파일이 변경되었습니다. 등록을 중단합니다.")

    manifest_path = root / "data" / "manifest.json"
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {
            "schema_version": 1, "status": "UNINITIALIZED", "datasets": []
        }
    except (OSError, json.JSONDecodeError) as error:
        raise DatasetRegistrationError("기존 데이터 매니페스트를 읽을 수 없습니다.") from error
    if not isinstance(manifest.get("datasets"), list):
        raise DatasetRegistrationError("매니페스트의 datasets 항목이 목록이 아닙니다.")

    entry = {
        "dataset_id": dataset_id,
        "provider": provider.strip(),
        "license": license_name.strip(),
        "license_status": license_status,
        "status": "READY" if license_status == "CONFIRMED" else "QUARANTINED",
        "data_path": (Path("data") / "raw" / relative_path).as_posix(),
        "coverage_start_utc": coverage_start,
        "coverage_end_utc": coverage_end,
        "retrieved_at_utc": retrieved,
        "price_basis": price_basis,
        "currency": currency,
        "row_count": row_count,
        "sha256": digest_after,
    }
    if metadata:
        try:
            json.dumps(metadata, ensure_ascii=False, allow_nan=False)
        except (TypeError, ValueError) as error:
            raise DatasetRegistrationError("데이터 메타데이터는 유한한 JSON 값이어야 합니다.") from error
        entry["metadata"] = dict(metadata)
    existing = next((item for item in manifest["datasets"] if item.get("dataset_id") == dataset_id), None)
    if existing is not None:
        if existing == entry:
            return existing
        raise DatasetRegistrationError(f"이미 사용된 dataset_id입니다. 새 ID를 사용하세요: {dataset_id}")

    manifest["schema_version"] = 1
    manifest["status"] = "DATASETS_REGISTERED"
    manifest.setdefault("note_ko", "공급원·라이선스·시점 범위를 확인하고 데이터 상태를 관리합니다.")
    manifest["datasets"].append(entry)
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=manifest_path.parent,
            prefix=f".{manifest_path.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = temporary.name
            json.dump(manifest, temporary, ensure_ascii=False, indent=2, sort_keys=True)
            temporary.write("\n")
            temporary.flush()
            os.fsync(temporary.fileno())
        os.replace(temporary_path, manifest_path)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
    return entry
