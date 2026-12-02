"""로컬 CSV 시세 자료를 검증하고 해시와 출처를 매니페스트에 등록합니다."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import re
import sqlite3
import tempfile
from contextlib import closing
from pathlib import Path
from typing import Any, Iterator, Mapping

from .market_data import MarketBar
from .bar_cache import BarCache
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


def load_registered_bars(root: Path, dataset_id: str, *, storage="sqlite"):
    """개발 자료 등록부와 원본을 확인한 다음 선택한 저장소에서 읽습니다."""
    manifest = json.loads((root / "data/manifest.json").read_text(encoding="utf-8"))
    entries = [row for row in manifest["datasets"] if row["dataset_id"] == dataset_id]
    if len(entries) != 1 or entries[0]["status"] != "READY" or entries[0]["license_status"] != "CONFIRMED":
        raise DatasetRegistrationError("사용 가능한 등록 데이터 묶음이 없습니다.")
    entry = entries[0]
    if entry.get("metadata", {}).get("partition") != "development":
        raise DatasetRegistrationError("재생 전에 등록부에 개발 구간으로 지정된 CSV가 필요합니다.")
    if any(row.get("sha256") == entry["sha256"] and row.get("metadata", {}).get("partition") in {"locked", "model_selection"}
           for row in manifest["datasets"]):
        raise DatasetRegistrationError("같은 자료가 잠금 또는 모델 선정 구간에 등록되어 있습니다.")
    path = (root / entry["data_path"]).resolve()
    if not path.is_relative_to((root / "data/raw").resolve()) or _sha256(path) != entry["sha256"]:
        raise DatasetRegistrationError("등록 경로 또는 원본 해시가 일치하지 않습니다.")
    def verified_rows():
        yield from _read_bars(path)
        if _sha256(path) != entry["sha256"]:
            raise DatasetRegistrationError("실행 입력을 읽는 동안 원본이 변경되었습니다.")

    if storage == "csv":
        return list(verified_rows()), entry["sha256"]
    if storage != "sqlite":
        raise ValueError("시세 저장소는 sqlite 또는 csv여야 합니다.")
    try:
        cache_path = root / "data/cache/market-bars.sqlite3"
        if not cache_path.resolve().is_relative_to(root.resolve()):
            raise ValueError("조회 DB 위치가 프로젝트 밖에 있습니다.")
        cache = BarCache(cache_path)
        cache.populate(entry["sha256"], entry["row_count"], verified_rows())
        return cache.load(entry["sha256"]), entry["sha256"]
    except (ValueError, sqlite3.Error) as error:
        raise DatasetRegistrationError(str(error)) from error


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
    # 여러 수집 프로세스가 같은 등록부를 읽고 서로의 추가 항목을 잃는 것을 방지합니다.
    with closing(sqlite3.connect(root / "data/.manifest-lock.sqlite3", timeout=30)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        return _publish_entry(root / "data/manifest.json", entry)


def _publish_entry(manifest_path: Path, entry: dict[str, Any]) -> dict[str, Any]:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8")) if manifest_path.exists() else {
            "schema_version": 1, "status": "UNINITIALIZED", "datasets": []
        }
    except (OSError, ValueError) as error:
        raise DatasetRegistrationError("기존 데이터 매니페스트를 읽을 수 없습니다.") from error
    if not isinstance(manifest, dict) or not isinstance(manifest.get("datasets"), list):
        raise DatasetRegistrationError("매니페스트의 datasets 항목이 목록이 아닙니다.")
    dataset_id = entry["dataset_id"]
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
