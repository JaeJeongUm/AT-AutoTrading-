"""현금배당의 권리 확정과 지급을 분리하는 연구용 원장."""

import math
from collections import defaultdict
from dataclasses import asdict, dataclass
from typing import Iterable

from ..data.models import utc_timestamp


@dataclass(frozen=True)
class CashDividend:
    """net_per_share는 입력 자료에 명시된 주당 순수취액입니다."""

    event_id: str
    symbol: str
    available_at_utc: str
    ex_at_utc: str
    pay_at_utc: str
    currency: str
    net_per_share: float
    gross_per_share: float | None = None


class DividendLedger:
    def __init__(self, events: Iterable[CashDividend], symbols, currency, start, end):
        self.ex_dates = defaultdict(list)
        self.pay_dates = defaultdict(list)
        self.history = []
        self.receivable = 0.0
        ids = set()
        for event in events:
            row = asdict(event)
            for field in ("available_at_utc", "ex_at_utc", "pay_at_utc"):
                row[field] = utc_timestamp(row[field])
            symbol = row["symbol"] = event.symbol.strip().upper()
            ex, pay = row["ex_at_utc"], row["pay_at_utc"]
            if not event.event_id.strip() or event.event_id in ids:
                raise ValueError("배당 이벤트 ID가 비었거나 중복되었습니다.")
            if symbol not in symbols or event.currency.upper() != currency.upper():
                raise ValueError("배당 종목 또는 통화가 실행 자료와 다릅니다.")
            if not start <= ex <= end or not row["available_at_utc"] <= ex <= pay:
                raise ValueError("배당 공개·배당락·지급 시각 또는 실행 구간이 잘못되었습니다.")
            if not math.isfinite(event.net_per_share) or event.net_per_share < 0:
                raise ValueError("배당 순수취액은 유한한 음이 아닌 수여야 합니다.")
            if event.gross_per_share is not None and (not math.isfinite(event.gross_per_share) or event.gross_per_share < event.net_per_share):
                raise ValueError("주당 세전 배당은 순배당 이상인 유한한 수여야 합니다.")
            ids.add(event.event_id)
            self.ex_dates[ex].append(row)
            if pay <= end:
                self.pay_dates[pay].append(row)

    def apply(self, time, positions, last_prices):
        """주문 전 권리를 확정하고 당일 실제 사용 가능한 지급액만 반환합니다."""
        for row in sorted(self.ex_dates.get(time, ()), key=lambda r: r["event_id"]):
            symbol = row["symbol"]
            quantity = positions.get(symbol, {}).get("quantity", 0)
            amount = quantity * row["net_per_share"]
            gross = row["gross_per_share"]
            withheld = None if gross is None else quantity * (gross - row["net_per_share"])
            row.update(quantity=quantity, amount=amount, withheld=withheld, paid=False)
            self.history.append(row)
            self.receivable += amount
            # 배당락 시점에 새 봉이 없으면 직전 표시에 남아 있는 배당분을 분리합니다.
            if symbol in last_prices:
                adjustment = row["net_per_share"] if gross is None else gross
                last_prices[symbol] = max(0.0, last_prices[symbol] - adjustment)
        cash = 0.0
        for row in self.pay_dates.get(time, ()):
            cash += row["amount"]
            row["paid"] = True
        self.receivable -= cash
        return cash
