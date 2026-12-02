"""가상 체결에서 시점이 분리된 사례를 추가 전용 학습 저장소로 전달합니다."""

import json
import sqlite3
from contextlib import closing

from ..data.models import LearningEvent
from ..research.learning_store import LearningStore
from .worker import ACCOUNT_ID


def collect_cases(root, account):
    if not ACCOUNT_ID.fullmatch(account):
        raise ValueError("모의 계좌 ID를 확인하세요.")
    directory = root / "learning_data/paper"
    path = directory / (account + ".sqlite3")
    if not path.is_file() or path.is_symlink():
        raise ValueError("모의 계좌 원장이 없습니다.")
    store = LearningStore(root / "learning_data/paper-cases.sqlite3")
    observations = cases = 0
    entry_id = None
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        strategy = json.loads(db.execute("SELECT strategy FROM settings").fetchone()[0])
        for (payload,) in db.execute("SELECT payload FROM observations ORDER BY quote_at"):
            row = json.loads(payload)
            observed = row["observed_at"]
            event_id = f"paper/{account}/{row['quote_at']}"
            decision = {"symbol": strategy["symbol"], **{
                key: row[key] for key in ("bid", "ask", "action", "quote_at", "fill_price", "fill_fee", "fill_quantity")
            }}
            decision.update(account_id=account, feed="iex")
            store.append_event(LearningEvent(event_id, "paper_decision", observed, observed,
                                              "development", "PAPER", decision), idempotent=True)
            if row["action"] == "BUY":
                entry_id = event_id
            if row["action"] == "SELL" and entry_id:
                result = {"decision_id": entry_id, "exit_decision_id": event_id,
                          "realized_net_pnl": row["trade_pnl"], "label_status": "FINAL"}
                store.append_event(LearningEvent(event_id + "/result", "paper_outcome", observed, observed,
                                                  "development", "PAPER", result, observed), idempotent=True)
                cases += 1
                entry_id = None
            observations += 1
    return {"account_id": account, "observations": observations, "closed_cases": cases}
