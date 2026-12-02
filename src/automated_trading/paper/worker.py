"""Alpaca IEX 시세로만 가상 체결하는 독립 실행기."""

import json
import math
import re
import sqlite3
import time
from contextlib import closing
from dataclasses import asdict, dataclass
from datetime import datetime, timezone
from pathlib import Path

from ..data.alpaca_data import EASTERN, _load_market_calendar, _request_page
from ..data.models import utc_timestamp
from ..governance.credentials import CredentialStore

QUOTE_URL = "https://data.alpaca.markets/v2/stocks/quotes/latest"
ACCOUNT_ID = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,47}")
POLL_SECONDS = 5


@dataclass(frozen=True)
class PaperStrategy:
    account_id: str
    symbol: str
    initial_cash: float
    quantity: int
    buy_at_or_below: float
    sell_at_or_above: float
    commission_rate: float
    max_quote_age_seconds: float

    def validate(self):
        if not ACCOUNT_ID.fullmatch(self.account_id) or not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", self.symbol):
            raise ValueError("모의 계좌 ID와 미국 주식 종목 기호를 확인하세요.")
        numbers = (self.initial_cash, self.buy_at_or_below, self.sell_at_or_above,
                   self.commission_rate, self.max_quote_age_seconds)
        if not all(math.isfinite(value) for value in numbers):
            raise ValueError("모의 전략 설정에는 유한한 수가 필요합니다.")
        if (self.initial_cash <= 0 or type(self.quantity) is not int or self.quantity <= 0
                or not 0 < self.buy_at_or_below < self.sell_at_or_above
                or not 0 <= self.commission_rate < 1 or self.max_quote_age_seconds <= 0):
            raise ValueError("가상 자본·수량·매수/매도 가격·비용·시세 유효기간을 확인하세요.")


class PaperLedger:
    def __init__(self, directory: Path, strategy: PaperStrategy):
        strategy.validate()
        self.strategy = strategy
        directory.mkdir(parents=True, exist_ok=True)
        self.path = directory / (strategy.account_id + ".sqlite3")
        payload = json.dumps(asdict(strategy), sort_keys=True)
        with closing(sqlite3.connect(self.path)) as db, db:
            db.executescript("""
                CREATE TABLE IF NOT EXISTS settings (id INTEGER PRIMARY KEY CHECK(id=1), strategy TEXT NOT NULL);
                CREATE TABLE IF NOT EXISTS observations (quote_at TEXT PRIMARY KEY, payload TEXT NOT NULL);
                CREATE TRIGGER IF NOT EXISTS observations_no_update BEFORE UPDATE ON observations
                BEGIN SELECT RAISE(ABORT, '가상 체결 원장은 수정할 수 없습니다.'); END;
                CREATE TRIGGER IF NOT EXISTS observations_no_delete BEFORE DELETE ON observations
                BEGIN SELECT RAISE(ABORT, '가상 체결 원장은 삭제할 수 없습니다.'); END;
            """)
            db.execute("INSERT OR IGNORE INTO settings VALUES(1,?)", (payload,))
            if db.execute("SELECT strategy FROM settings").fetchone()[0] != payload:
                raise ValueError("설정이 변경된 후보는 새 모의 계좌 ID로 실행하세요.")

    def observe(self, quote, observed_at, session):
        """가상 체결 판정과 잔고를 동일한 SQLite 트랜잭션에 기록합니다."""
        at = utc_timestamp(quote["t"])
        observed = utc_timestamp(observed_at)
        age = (datetime.fromisoformat(observed[:-1]) - datetime.fromisoformat(at[:-1])).total_seconds()
        strategy = self.strategy
        if session is None or not utc_timestamp(session[0]) <= at <= observed < utc_timestamp(session[1]):
            return None
        if not 0 <= age <= strategy.max_quote_age_seconds:
            return None
        bid, ask = float(quote["bp"]), float(quote["ap"])
        if not math.isfinite(bid) or not math.isfinite(ask) or not 0 < bid <= ask:
            return None
        with closing(sqlite3.connect(self.path)) as db, db:
            db.execute("BEGIN IMMEDIATE")
            previous = db.execute("SELECT quote_at,payload FROM observations ORDER BY quote_at DESC LIMIT 1").fetchone()
            if previous and previous[0] >= at:
                return None
            state = json.loads(previous[1]) if previous else {
                "cash": strategy.initial_cash, "quantity": 0, "entry_cost": 0.0,
                "realized_pnl": 0.0, "fees": 0.0,
            }
            cash, quantity = state["cash"], state["quantity"]
            action, fee, price, trade_pnl = "HOLD", 0.0, None, None
            if not quantity and ask <= strategy.buy_at_or_below:
                gross = ask * strategy.quantity
                cost = gross * (1 + strategy.commission_rate)
                if cost <= cash:
                    action, price, fee = "BUY", ask, cost - gross
                    state.update(cash=cash-cost, quantity=strategy.quantity, entry_cost=cost)
                else:
                    action = "INSUFFICIENT_CASH"
            elif quantity and bid >= strategy.sell_at_or_above:
                action, price = "SELL", bid
                gross = bid * quantity
                fee = gross * strategy.commission_rate
                trade_pnl = gross - fee - state["entry_cost"]
                state.update(cash=cash+gross-fee, quantity=0, entry_cost=0.0,
                             realized_pnl=state["realized_pnl"]+trade_pnl)
            state.update(quote_at=at, observed_at=observed, bid=bid, ask=ask, action=action,
                         fill_price=price, fill_fee=fee, trade_pnl=trade_pnl,
                         fill_quantity=(quantity or strategy.quantity) if price is not None else 0,
                         fees=state["fees"]+fee)
            state["equity"] = state["cash"] + state["quantity"] * bid
            db.execute("INSERT INTO observations VALUES(?,?)", (at, json.dumps(state, allow_nan=False)))
            return state


def read_account(path):
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        strategy = json.loads(db.execute("SELECT strategy FROM settings").fetchone()[0])
        history = [json.loads(row[0]) for row in db.execute(
            "SELECT payload FROM observations ORDER BY quote_at DESC LIMIT 100"
        )]
        fills = [json.loads(row[0]) for row in db.execute(
            "SELECT payload FROM observations WHERE json_extract(payload,'$.action') IN ('BUY','SELL') "
            "ORDER BY quote_at DESC LIMIT 25"
        )]
    return {"strategy": strategy, "state": history[0] if history else None,
            "history": list(reversed(history)), "fills": fills}


def run_worker(root, strategy):
    strategy.validate()
    credentials = CredentialStore(root)
    key, secret = credentials.get("APCA_API_KEY_ID"), credentials.get("APCA_API_SECRET_KEY")
    if not key or not secret:
        raise ValueError("로컬 Alpaca 시세 키가 필요합니다.")
    ledger = PaperLedger(root / "learning_data/paper", strategy)
    session_day = None
    while True:
        now = datetime.now(timezone.utc)
        day = now.astimezone(EASTERN).date()
        if day != session_day:
            calendar = _load_market_calendar(now, now, api_key=key, api_secret=secret, timeout=15)
            session_day = day
        session = calendar.get(day)
        if session is not None and session[0] <= now < session[1]:
            result = _request_page(QUOTE_URL, {"symbols":strategy.symbol, "feed":"iex"},
                                   api_key=key, api_secret=secret, timeout=15)
            quote = result["quotes"].get(strategy.symbol)
            if quote:
                ledger.observe(quote, datetime.now(timezone.utc), session)
        time.sleep(POLL_SECONDS)
