"""등록된 장중 자료 또는 내장 합성 자료를 재생하는 로컬 연구 경로."""

import hashlib
import json
from dataclasses import asdict
from pathlib import Path

from ..backtest.audit import check_market_inputs, contributions, reconcile_result
from ..backtest.dividends import CashDividend
from ..backtest.fx import home_currency_curve
from ..backtest.engine import CashMerger, ExecutionConfig, StockSplit, TradeSignal, simulate_long_only
from ..backtest.runs import write_backtest_run
from ..data.data_catalog import _read_bars, load_registered_bars
from ..data.models import utc_timestamp
from ..governance.research_risk import ResearchRiskLimits


def replay(root: Path, scenario_path=None, dataset_id=None, *, synthetic=False, scenario_bytes=None, storage="sqlite"):
    example = scenario_path is None or synthetic
    if example != (dataset_id is None):
        raise ValueError("등록 자료 실행에는 시나리오 파일과 데이터 ID를 함께 지정하세요.")
    if example:
        directory = root / "examples/offline"
        scenario_path = scenario_path or directory / "scenario.json"
        csv_path = directory / "bars.csv"
        digest = hashlib.sha256(csv_path.read_bytes()).hexdigest()
        bars = list(_read_bars(csv_path))
        dataset_id = "synthetic-accounting"
    else:
        bars, digest = load_registered_bars(root, dataset_id, storage=storage)
    raw = Path(scenario_path).read_bytes() if scenario_bytes is None else scenario_bytes
    scenario = json.loads(raw)
    allowed = {"partition", "candidate_id", "execution", "sessions", "memberships", "signals",
               "splits", "dividends", "mergers", "settlements", "regimes", "technologies", "fx", "followups", "risk_limits"}
    if not isinstance(scenario, dict) or scenario.keys() - allowed:
        raise ValueError("미지원 시나리오 필드 또는 기업행동이 있습니다.")
    if scenario["partition"] != "development":
        raise ValueError("이 연구 실행기는 개발 구간만 허용합니다.")
    technologies = scenario.get("technologies", [])
    if not isinstance(technologies, list) or any(not isinstance(t, str) or not t.strip() for t in technologies) or len(set(technologies)) != len(technologies):
        raise ValueError("기술 목록에는 중복 없는 기술 ID가 필요합니다.")
    signals = [TradeSignal(**row).normalized() for row in scenario["signals"]]
    config = ExecutionConfig(**scenario["execution"])
    issuers, gaps = check_market_inputs(bars, signals, scenario["sessions"], scenario["memberships"])
    result = simulate_long_only(bars, signals, config, splits=[StockSplit(**row) for row in scenario.get("splits", [])],
                                dividends=[CashDividend(**row) for row in scenario.get("dividends", [])],
                                mergers=[CashMerger(**row) for row in scenario.get("mergers", [])],
                                risk_limits=ResearchRiskLimits(**scenario["risk_limits"]) if "risk_limits" in scenario else None,
                                settlements=scenario.get("settlements"), issuer_ids=issuers)
    reconcile_result(result)
    if "fx" in scenario:
        result["home_valuation"] = home_currency_curve(result, **scenario["fx"])
    # 사전 고정한 관측 종료 봉만 보존합니다. 미체결 거래에 가상 수익을 배정하지 않습니다.
    by_signal = {s.signal_id:s for s in signals}
    by_bar = {(bar.symbol,bar.timestamp_utc):bar for bar in bars}
    end_of_data = max(b.available_at_utc for b in bars)
    observations = []
    for sid, target in scenario.get("followups", {}).items():
        signal = by_signal[sid]
        end = utc_timestamp(target)
        if end <= signal.decided_at_utc:
            raise ValueError("사후 관측 종료는 판단 시각보다 늦어야 합니다.")
        bar = by_bar.get((signal.symbol,end))
        observations.append({"signal_id":sid, "target_at_utc":end,
                             "label_status":"FINAL" if bar else ("PENDING" if end > end_of_data else "UNAVAILABLE"),
                             "available_at_utc":bar.available_at_utc if bar else end_of_data,
                             "observed_close":bar.close if bar else None})
    result["followups"] = observations
    documents = {}
    for name in ("CURRENT_STRATEGY.md", "CURRENT_PARAMETERS.yaml", "TECHNOLOGY_STACK.md", "ACTIVE_RELEASE.json"):
        path = root / "strategy_management" / name
        documents[name] = hashlib.sha256(path.read_bytes()).hexdigest() if path.is_file() else None
    result["strategy_documents"] = documents
    result.update(source_kind="SYNTHETIC" if example else "REGISTERED_CSV",
                  scenario_sha256=hashlib.sha256(raw).hexdigest(), scenario=scenario,
                  decision_records=[asdict(signal) for signal in signals],
                  intraday_gap_count=gaps, contributions=contributions(result["trades"], scenario.get("regimes", {})))
    return write_backtest_run(root, candidate_id=scenario["candidate_id"], dataset_id=dataset_id,
                              dataset_sha256=digest, execution_config=config, result=result)
