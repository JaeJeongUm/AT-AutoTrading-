"""검증한 연구 실행에서 의사결정·관측 결과와 일별 대사 기록을 만듭니다."""

from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path

from ..backtest.audit import EASTERN
from ..backtest.runs import verified_documents
from ..data.models import LearningEvent, utc_timestamp
from .journals import _write_once, render_daily_journal, render_weekly_review
from .learning_store import LearningStore


def local_day(time):
    return datetime.fromisoformat(time.replace("Z", "+00:00")).astimezone(EASTERN).date().isoformat()


def record_run(root: Path, folder: Path):
    manifest, result = verified_documents(folder)
    if result.get("source_kind") not in {"SYNTHETIC", "REGISTERED_CSV"} or result["scenario"]["partition"] != "development":
        raise ValueError("개발 구간의 출처가 기록된 연구 실행이 필요합니다.")
    generated = root / "reports/generated"
    # 기술 재생은 실제 연구 후보 예산 또는 운영 일지에 영향을 주지 않습니다.
    store = LearningStore(generated / ("synthetic-learning.sqlite3" if result["source_kind"] == "SYNTHETIC" else "replay-learning.sqlite3"))
    run = manifest["run_id"]
    candidate = manifest["candidate_id"]
    key = result["scenario_sha256"]
    store.reserve_candidate(candidate, key, {"기록": "기술 재생"})
    curve = result["equity_curve"]
    end = curve[-1]["timestamp_utc"]
    decisions = result["decision_records"]
    fills = {f["signal_id"]: f for f in result["unfilled_signals"] + result["fills"]}
    trades = defaultdict(list)
    for trade in result["trades"]:
        trades[trade["entry_signal_id"]].append(trade)
    open_ids = {p["entry_signal_id"] for p in result["open_positions"]}
    reasons = Counter()
    for decision in decisions:
        sid, at = decision["signal_id"], decision["decided_at_utc"]
        decision_id = run + "/decision/" + sid
        store.record_decision(decision_id, at, partition="development", payload={**decision, "run_id": run, "candidate_id": candidate, "dataset_id": manifest["dataset_id"]})
        fill = fills.get(sid)
        status = fill["status"] if fill else ("NO_NEXT_BAR" if decision["action"] in {"BUY", "SELL"} else decision["action"])
        reasons[status] += 1
        # 진입 체결과 뒤늦게 확정한 청산 라벨을 서로 다른 시각의 이벤트로 보존합니다.
        observed = max(at, (fill or {}).get("timestamp_utc", end))
        store.record_outcome(run+"/execution/"+sid, decision_id, observed,
                             payload={"execution_status": status, "label_status": "PENDING" if fill and fill.get("side") == "BUY" else "UNAVAILABLE", "fill": fill})
        if trades[sid] and sid not in open_ids:
            store.record_outcome(run+"/label/"+sid, decision_id, max(t["exit_at_utc"] for t in trades[sid]),
                                 payload={"label_status": "FINAL", "realized_net_pnl": sum(t["realized_net_pnl"] for t in trades[sid])})
    for obs in result.get("followups", []):
        sid = obs["signal_id"]
        store.record_outcome(run+"/observation/"+sid, run+"/decision/"+sid, obs["available_at_utc"], payload=obs)
    evaluation = {"candidate_id": candidate, "status": "HOLD", "run_id": run, "execution_counts": dict(reasons),
                  "reason": "기술 재생 완료. 검증 기준과 독립 자료 대기"}
    stamp = manifest["created_at_utc"]
    store.append_event(LearningEvent(run+"/evaluation", "candidate_evaluation", stamp, stamp, "development", "RESEARCH", evaluation), idempotent=True)
    directory = generated / "reviews" / run / "v2"
    directory.mkdir(parents=True, exist_ok=True)
    days = defaultdict(list)
    for point in curve:
        days[local_day(point["timestamp_utc"])].append(point)
    previous = result["initial_cash"]
    cumulative_drawdown = 0.0
    by_id = {s["signal_id"]:s for s in decisions}
    daily_fills = defaultdict(list)
    inventory_events = defaultdict(list)
    inventory = Counter()
    for f in result["fills"]:
        day = local_day(f["timestamp_utc"])
        daily_fills[day].append(f)
        if f.get("side"):
            quantity = f["quantity"] if f["side"] == "BUY" else -f["quantity"]
            inventory_events[day].append((f["timestamp_utc"], 1, f["symbol"], quantity))
    for split in result["stock_splits"]:
        inventory_events[local_day(split["effective_at_utc"])].append(
            (split["effective_at_utc"], 0, split["symbol"], split["quantity_after"]-split["quantity_before"]))
    for merger in result.get("cash_mergers", []):
        when = utc_timestamp(merger["effective_at_utc"])
        inventory_events[local_day(when)].append((when, 0, merger["symbol"], -merger["quantity"]))
    for day, points in days.items():
        last = points[-1]
        orders = daily_fills[day]
        for _, _, symbol, change in sorted(inventory_events[day]):
            inventory[symbol] += change
        cumulative_drawdown = max(cumulative_drawdown, max(p["drawdown"] for p in points))
        signals = [s for s in decisions if local_day(s["decided_at_utc"]) == day]
        exits = [t for t in result["trades"] if local_day(t["exit_at_utc"]) == day]
        net = last["equity"] - previous
        report = {"session_date": day, "as_of_utc": last["timestamp_utc"], "mode": "RESEARCH",
                  "run_id": run, "decision_record_ids": [s["signal_id"] for s in signals],
                  "reconciliation_status": "RECONCILED", "currency": result["currency"],
                  "starting_equity": previous, "ending_equity": last["equity"], "net_pnl": net,
                  "net_return": net/previous if previous else None, "max_drawdown": cumulative_drawdown,
                  "cumulative_return":last["equity"]/result["initial_cash"]-1,
                  "counts": {"buy_signals": sum(s["action"]=="BUY" for s in signals),
                             "fills": sum("price" in f for f in orders), "rejected": sum("price" not in f for f in orders),
                             "unfilled": sum(f["status"] != "FILLED" for f in orders)},
                  "buys": [{"symbol_time_et": f["symbol"], "strategy_technology": candidate,
                            "decision_reason": by_id[f["signal_id"]].get("reason_text"), "fill_and_pnl": f["quantity"]} for f in orders if f.get("side")=="BUY"],
                  "not_bought": [{"symbol_time_et":s["symbol"], "signal":s["action"], "reason":s.get("reason_text")}
                                 for s in signals if s["action"] in {"NO_TRADE","HOLD"}],
                  "exits_and_holdings": [{"symbol": t["symbol"], "status_quantity": t["quantity"], "realized_pnl": t["realized_net_pnl"]} for t in exits]
                                       + [{"symbol": s, "status_quantity": f"보유 {n}주"} for s,n in sorted(inventory.items()) if n]}
        _write_once(directory / (day + ".md"), render_daily_journal(report))
        previous = last["equity"]
    summary = ["# 개발 구간 실행 검토", "", f"실행 ID {run}", f"후보 {candidate}", f"자료 {result['source_kind']}",
               "", "## 체결과 실패 사유", "", *[f"- {s} {n}건" for s,n in sorted(reasons.items())],
               "", "## 판정", "", evaluation["reason"]]
    _write_once(directory / "review.md", "\n".join(summary)+"\n")
    return {"run_id": run, "status": "HOLD", "directory": str(directory), "days": len(days)}


def compare_runs(root: Path, first: Path, second: Path, removed=None):
    """동일 자료·비용·기업행동을 사용한 두 개발 실행을 비교합니다."""
    left, a = verified_documents(first)
    right, b = verified_documents(second)
    if left["run_id"] == right["run_id"] or left["dataset_sha256"] != right["dataset_sha256"] or left["code_sha256"] != right["code_sha256"]:
        raise ValueError("같은 원자료·코드로 따로 수행한 두 실행이 필요합니다.")
    if a.get("source_kind") != b.get("source_kind") or a.get("source_kind") not in {"REGISTERED_CSV","SYNTHETIC"}:
        raise ValueError("출처 분류가 일치해야 합니다.")
    def conditions(result):
        return {k: v for k, v in result["scenario"].items() if k not in {"signals","technologies","candidate_id"}}
    if conditions(a) != conditions(b) or a["scenario"]["partition"] != "development":
        raise ValueError("자료 분할·비용·시장 및 실행 가정이 다릅니다.")
    if removed:
        original = set(a["scenario"].get("technologies", []))
        changed = set(b["scenario"].get("technologies", []))
        if original - changed != {removed} or changed - original:
            raise ValueError("단일 기술 제거 조건을 만족하지 않습니다.")
    at = max(left["created_at_utc"],right["created_at_utc"])
    year, week, _ = datetime.fromisoformat(at.replace("Z","+00:00")).isocalendar()
    report = {"week_id": f"{year}-W{week:02}", "data_partition":"development", "as_of_utc":at,
              "champion_id":left["candidate_id"], "challenger_ids":[right["candidate_id"]], "status":"연구 비교",
              "recommendation":"INVESTIGATE","conclusion":"독립 자료와 사전 합격 기준 확인 대기",
              "comparison_basis":left["dataset_sha256"], "changes":[f"제거 기술 {removed}"] if removed else [],
              "comparisons":[{"strategy_id":m["candidate_id"],"net_return":r["net_return"],"mdd":r["max_drawdown"],
                              "trade_count":r["closed_trade_count"],"status":"개발 구간"} for m,r in [(left,a),(right,b)]]}
    directory = root / "reports/generated/comparisons" / (left["run_id"]+"_"+right["run_id"])
    directory.mkdir(parents=True,exist_ok=True)
    sources = ["", "## 실행 당시 전략·기술 명세", ""]
    for manifest, result in ((left,a), (right,b)):
        sources.append(f"- {manifest['run_id']}")
        for name, digest in result.get("strategy_documents", {}).items():
            sources.append(f"  - {name} · {digest or '미기록'}")
    path = _write_once(directory / ("ablation.md" if removed else "comparison.md"),
                       render_weekly_review(report)+"\n".join(sources)+"\n")
    return {"report":str(path),"return_difference":b["net_return"]-a["net_return"],"status":"RESEARCH_ONLY"}
