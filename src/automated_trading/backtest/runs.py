"""실행별 백테스트 산출물을 분리 저장하고 해시 무결성을 확인합니다."""

from __future__ import annotations

import csv
import hashlib
import json
import os
import tempfile
import uuid
from dataclasses import asdict
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Iterable, Mapping

from .engine import ExecutionConfig
from .audit import reconcile_result


def _canonical_json(value: Any) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)


def _sha256_bytes(value: bytes) -> str:
    return hashlib.sha256(value).hexdigest()


def _sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _code_sha256() -> str:
    """실행에 사용한 패키지를 설치 경로와 무관한 상대 경로로 해시합니다."""
    source_root = Path(__file__).resolve().parents[1]
    digest = hashlib.sha256()
    for source in sorted(source_root.rglob("*.py"), key=lambda path: path.as_posix()):
        relative = source.relative_to(source_root).as_posix().encode("utf-8")
        digest.update(relative + b"\0" + source.read_bytes() + b"\0")
    return digest.hexdigest()


def _write_csv(path: Path, rows: Iterable[Mapping[str, Any]], columns: list[str]) -> None:
    with path.open("w", encoding="utf-8", newline="") as output:
        writer = csv.DictWriter(output, fieldnames=columns, extrasaction="ignore", lineterminator="\n")
        writer.writeheader()
        for row in rows:
            writer.writerow(row)
        output.flush()
        os.fsync(output.fileno())


def write_backtest_run(
    project_root: str | Path,
    *,
    dataset_id: str,
    dataset_sha256: str,
    candidate_id: str,
    execution_config: ExecutionConfig,
    result: Mapping[str, Any],
) -> dict[str, Any]:
    """시뮬레이션 결과를 새 run_id에 저장하며 이전 실행 산출물은 사용하지 않습니다."""
    if not dataset_id.strip() or not candidate_id.strip():
        raise ValueError("데이터 ID와 후보 ID는 필수입니다.")
    if len(dataset_sha256) != 64 or any(char not in "0123456789abcdef" for char in dataset_sha256.lower()):
        raise ValueError("dataset_sha256는 64자리 SHA-256 16진수여야 합니다.")
    if result.get("status") != "SIMULATION_ONLY":
        raise ValueError("SIMULATION_ONLY 결과만 연구 실행 산출물로 저장할 수 있습니다.")
    execution_config.validate()

    root = Path(project_root).resolve()
    runs_root = root / "reports" / "generated" / "runs"
    runs_root.mkdir(parents=True, exist_ok=True)
    run_id = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ") + "-" + uuid.uuid4().hex[:12]
    destination = runs_root / run_id
    if destination.exists():
        raise FileExistsError(f"run_id 경로가 이미 존재합니다: {run_id}")

    with tempfile.TemporaryDirectory(prefix=".run-", dir=runs_root) as temporary:
        temporary_root = Path(temporary)
        result_document = dict(result)
        result_bytes = (json.dumps(result_document, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n").encode("utf-8")
        (temporary_root / "result.json").write_bytes(result_bytes)
        (temporary_root / "result.json").open("rb").close()

        trades = list(result_document.get("trades", []))
        fills = list(result_document.get("fills", []))
        equity = list(result_document.get("equity_curve", []))
        _write_csv(temporary_root / "trade_history.csv", trades, [
            "symbol", "entry_signal_id", "exit_signal_id", "entry_at_utc", "exit_at_utc",
            "quantity", "entry_cost_including_fee", "exit_proceeds_after_fee", "realized_net_pnl",
        ])
        _write_csv(temporary_root / "fills.csv", fills, [
            "signal_id", "symbol", "status", "side", "quantity", "price", "commission",
            "timestamp_utc", "remaining_quantity", "slippage_cost",
        ])
        _write_csv(temporary_root / "equity_curve.csv", equity, [
            "timestamp_utc", "settled_cash", "unsettled_sale_proceeds", "market_value",
            "dividend_receivable", "equity", "peak_equity", "drawdown", "stale_mark_symbols", "overnight_pnl", "other_net_pnl",
        ])

        summary = (
            f"# 연구 실행 요약 — {run_id}\n\n"
            f"- 상태: {result_document.get('status')} (연구 시뮬레이션; 실제 성과 검증 아님)\n"
            f"- 데이터 ID/해시: {dataset_id} / {dataset_sha256.lower()}\n"
            f"- 후보 ID: {candidate_id}\n"
            f"- 통화: {result_document.get('currency', '미상')}\n"
            f"- 시작/종료 자산: {result_document.get('initial_cash', '미측정')} / {result_document.get('ending_equity', '미측정')}\n"
            f"- 순수익률/MDD: {result_document.get('net_return', '미측정')} / {result_document.get('max_drawdown', '미측정')}\n"
            f"- 종료 거래 수: {result_document.get('closed_trade_count', 0)}\n"
            f"- P9/P10: 미산출\n\n"
            "## 한계\n\n"
            + "\n".join(f"- {item}" for item in result_document.get("limitations_ko", ["검증 한계가 기록되지 않았습니다."]))
            + "\n"
        )
        (temporary_root / "summary.md").write_text(summary, encoding="utf-8", newline="\n")

        output_files = ["result.json", "trade_history.csv", "fills.csv", "equity_curve.csv", "summary.md"]
        manifest = {
            "schema_version": 1,
            "run_id": run_id,
            "created_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
            "candidate_id": candidate_id,
            "dataset_id": dataset_id,
            "dataset_sha256": dataset_sha256.lower(),
            "code_sha256": _code_sha256(),
            "execution_config": asdict(execution_config),
            "status": "SIMULATION_ONLY_NOT_VALIDATED",
            "output_sha256": {name: _sha256_file(temporary_root / name) for name in output_files},
            "note_ko": "매니페스트는 우발적인 산출물 변경을 탐지합니다. 서명된 변조 방지 저장소를 대신하지 않습니다.",
        }
        manifest_bytes = (json.dumps(manifest, ensure_ascii=False, sort_keys=True, indent=2) + "\n").encode("utf-8")
        (temporary_root / "run_manifest.json").write_bytes(manifest_bytes)
        (temporary_root / "run_manifest.sha256").write_text(_sha256_bytes(manifest_bytes) + "  run_manifest.json\n", encoding="ascii", newline="\n")
        os.replace(temporary_root, destination)

    return {"run_id": run_id, "run_directory": destination, "manifest": manifest}


def verify_backtest_run(run_directory: str | Path) -> dict[str, Any]:
    """run_manifest와 산출물 파일 해시가 서로 일치하는지 검사합니다."""
    root = Path(run_directory).resolve()
    manifest_path = root / "run_manifest.json"
    hash_path = root / "run_manifest.sha256"
    if not root.is_dir() or not manifest_path.is_file() or not hash_path.is_file():
        return {"valid": False, "status": "INVALID", "reason": "실행 디렉터리 또는 해시 매니페스트가 없습니다."}
    try:
        expected_manifest_hash = hash_path.read_text(encoding="ascii").split()[0]
        actual_manifest_hash = _sha256_file(manifest_path)
        if actual_manifest_hash != expected_manifest_hash:
            return {"valid": False, "status": "INVALID", "reason": "run_manifest 해시가 일치하지 않습니다."}
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        if not isinstance(manifest, dict):
            return {"valid": False, "status": "INVALID", "reason": "run_manifest 최상위 값이 객체가 아닙니다."}
        if manifest.get("run_id") != root.name:
            return {"valid": False, "status": "INVALID", "reason": "폴더 이름과 run_id가 다릅니다."}
        outputs = manifest.get("output_sha256")
        if not isinstance(outputs, dict):
            return {"valid": False, "status": "INVALID", "reason": "output_sha256가 객체가 아닙니다."}
        required_outputs = {"result.json", "trade_history.csv", "fills.csv", "equity_curve.csv", "summary.md"}
        if set(outputs) != required_outputs:
            return {"valid": False, "status": "INVALID", "reason": "필수 실행 산출물 목록이 일치하지 않습니다."}
        errors = []
        for relative_name, expected_hash in outputs.items():
            if not isinstance(relative_name, str) or not isinstance(expected_hash, str):
                errors.append("산출물 경로와 SHA-256은 문자열이어야 합니다.")
                continue
            output_path = (root / relative_name).resolve()
            try:
                output_path.relative_to(root)
            except ValueError:
                errors.append(f"허용 경로 밖 파일 참조: {relative_name}")
                continue
            if not output_path.is_file():
                errors.append(f"산출물 누락: {relative_name}")
            elif _sha256_file(output_path) != expected_hash:
                errors.append(f"산출물 해시 불일치: {relative_name}")
        if errors:
            return {"valid": False, "status": "INVALID", "run_id": manifest.get("run_id"), "errors": errors}
        result = json.loads((root / "result.json").read_bytes())
        if "scenario_sha256" in result:
            reconcile_result(result)
            if ExecutionConfig(**manifest["execution_config"]) != ExecutionConfig(**result["scenario"]["execution"]):
                raise ValueError("B8: 실행 설정과 결과 설정이 다릅니다.")
            for filename, key in (("trade_history.csv","trades"), ("fills.csv","fills"), ("equity_curve.csv","equity_curve")):
                with (root / filename).open(encoding="utf-8", newline="") as stream:
                    csv_rows = csv.DictReader(stream)
                    required = {"trades":"realized_net_pnl", "fills":"signal_id", "equity_curve":"equity"}
                    if required[key] not in (csv_rows.fieldnames or []):
                        raise ValueError(f"B8: {filename}의 필수 열이 누락되었습니다.")
                    expected = [{col: str(row[col]) if row.get(col) is not None else "" for col in csv_rows.fieldnames}
                                for row in result[key]]
                    if list(csv_rows) != expected:
                        raise ValueError(f"B8: {filename}와 결과가 다릅니다.")
        return {"valid": True, "status": manifest.get("status"), "run_id": manifest["run_id"], "verified_files": len(manifest.get("output_sha256", {}))}
    except (OSError, ValueError, TypeError, AttributeError, IndexError, KeyError) as error:
        return {"valid": False, "status": "INVALID", "reason": f"매니페스트 검증 실패: {error}"}


def verified_documents(folder: Path):
    """호출자가 실제 소비하는 결과까지 검증 시점의 해시와 비교합니다."""
    manifest_bytes = (folder / "run_manifest.json").read_bytes()
    report = verify_backtest_run(folder)
    if not report["valid"] or (folder / "run_manifest.json").read_bytes() != manifest_bytes:
        raise ValueError("실행 산출물 무결성 검증 실패")
    manifest = json.loads(manifest_bytes)
    raw = (folder / "result.json").read_bytes()
    if _sha256_bytes(raw) != manifest["output_sha256"]["result.json"]:
        raise ValueError("검증 후 실행 결과가 변경되었습니다.")
    result = json.loads(raw)
    return manifest, result
