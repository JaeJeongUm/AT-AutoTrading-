"""사전 고정한 개발 시나리오를 예산 안에서 재생하고 검증 결과로 재개합니다."""

import hashlib
import json
import sqlite3
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path

from ..backtest.runs import _code_sha256, verified_documents
from ..data.models import LearningEvent, utc_timestamp
from .checkpoints import load_checkpoint, save_checkpoint
from .journals import _write_once
from .learning_store import LearningStore
from .replay import replay


def batch_replay(root: Path, plan_path: Path):
    raw = plan_path.read_bytes()
    plan = json.loads(raw)
    kind = plan["source_kind"]
    synthetic = kind == "SYNTHETIC"
    if kind not in {"SYNTHETIC", "REGISTERED_CSV"} or plan["partition"] != "development":
        raise ValueError("묶음 실행은 명시적인 출처와 개발 구간이 필요합니다.")
    dataset = plan.get("dataset_id")
    if synthetic == bool(dataset):
        raise ValueError("등록 CSV 실행에만 데이터 ID를 지정하세요.")
    candidates = plan["candidates"]
    if not isinstance(candidates, list) or not 1 <= len(candidates) <= 100:
        raise ValueError("실행 목록은 1~100개 후보여야 합니다.")
    plan_id = hashlib.sha256(raw).hexdigest()
    output = root / "reports/generated/batches" / plan_id
    output.mkdir(parents=True, exist_ok=True)
    ledger_path = root / ("reports/generated/synthetic-budget.sqlite3" if synthetic else "learning_data/learning.sqlite3")
    store = LearningStore(ledger_path)
    checkpoint = output / "checkpoint.json"
    # 같은 계획의 두 재개 요청이 같은 후보를 동시에 실행하지 않도록 직렬화합니다.
    with closing(sqlite3.connect(output / "batch.lock", timeout=30)) as lock:
        lock.execute("BEGIN IMMEDIATE")
        version = _code_sha256()
        state = load_checkpoint(checkpoint)["state"] if checkpoint.exists() else {"code_sha256":version, "results":{}}
        if state["code_sha256"] != version:
            raise ValueError("재개 시 코드 버전이 다릅니다. 새 계획으로 실행하세요.")
        seen_ids = set()
        prepared = []
        for item in candidates:
            path = (plan_path.parent / item["scenario"]).resolve()
            data = path.read_bytes()
            if hashlib.sha256(data).hexdigest() != item["scenario_sha256"]:
                raise ValueError("고정된 시나리오 해시와 입력이 다릅니다.")
            candidate = json.loads(data)["candidate_id"]
            if not candidate.strip() or candidate in seen_ids or not item["hypothesis"]:
                raise ValueError("후보 ID가 중복되거나 가설이 누락되었습니다.")
            seen_ids.add(candidate)
            prepared.append((candidate, path, data, item))
        for candidate, path, data, item in prepared:
            previous = state["results"].get(candidate)
            if previous:
                if "run_id" in previous:
                    manifest, result = verified_documents(root / "reports/generated/runs" / previous["run_id"])
                    if manifest["candidate_id"] != candidate or result["scenario_sha256"] != item["scenario_sha256"]:
                        raise ValueError("재개 기록과 실행 입력이 다릅니다.")
                row = previous
            else:
                hypothesis = hashlib.sha256(store._canonical_json(item["hypothesis"]).encode()).hexdigest()
                store.reserve_candidate(candidate, hypothesis, {"hypothesis": item["hypothesis"]})
                try:
                    artifact = replay(root, path, dataset, synthetic=synthetic, scenario_bytes=data)
                    _, result = verified_documents(artifact["run_directory"])
                    row = {"status":"HOLD", "run_id":artifact["run_id"], "net_return":result["net_return"],
                           "max_drawdown":result["max_drawdown"], "closed_trade_count":result["closed_trade_count"]}
                except (OSError, ValueError, KeyError, TypeError) as error:
                    row = {"status":"INVALID", "reason":str(error)}
                row["evaluated_at_utc"] = utc_timestamp(datetime.now(timezone.utc))
                state["results"][candidate] = row
                save_checkpoint(checkpoint, state)
            at = row["evaluated_at_utc"]
            store.append_event(LearningEvent(plan_id+"/"+candidate, "candidate_evaluation", at, at, "development",
                                             "RESEARCH", {**row, "candidate_id":candidate}), idempotent=True)
        summary = {"plan_sha256":plan_id, "source_kind":kind, "candidate_count":len(candidates),
                   "independently_validated":False, "results":state["results"]}
        _write_once(output / "report.json", json.dumps(summary, ensure_ascii=False, sort_keys=True, indent=2)+"\n")
        return summary
