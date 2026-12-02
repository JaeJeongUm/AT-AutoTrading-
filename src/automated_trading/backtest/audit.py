"""오프라인 연구 실행의 시점·회계 대사와 기여도 집계."""

import math
from collections import defaultdict
from datetime import datetime, time, timedelta
from zoneinfo import ZoneInfo

from ..data.models import utc_timestamp

EASTERN = ZoneInfo("America/New_York")


def check_market_inputs(bars, signals, sessions, memberships):
    """제공된 거래소 세션과 당시 알려진 편입 범위를 기준으로 검사합니다."""
    calendar = {}
    for row in sessions:
        opening, closing = (utc_timestamp(row[key]) for key in ("open", "close"))
        local_open = datetime.fromisoformat(opening.replace("Z", "+00:00")).astimezone(EASTERN)
        local_close = datetime.fromisoformat(closing.replace("Z", "+00:00")).astimezone(EASTERN)
        day = local_open.date()
        if (closing <= opening or day in calendar or day.weekday() >= 5 or day != local_close.date()
                or local_open.time() < time(9, 30) or local_close.time() > time(16)):
            raise ValueError("B7: 중복 또는 역순 거래 세션입니다.")
        calendar[day] = opening, closing
    records = defaultdict(list)
    for row in memberships:
        start = utc_timestamp(row["start"])
        end = utc_timestamp(row["end"]) if row.get("end") else None
        known = utc_timestamp(row["available_at_utc"])
        if not row["issuer_id"] or (end and end <= start):
            raise ValueError("B6: 발행사 또는 편입 구간을 확인하세요.")
        records[row["symbol"].upper()].append((start, end, known, row["issuer_id"]))
    issuers = {}
    def membership(symbol, time):
        eligible = [issuer for start, end, known, issuer in records[symbol]
                    if start <= time and (end is None or time < end) and known <= time]
        if len(eligible) != 1 or issuers.setdefault(symbol, eligible[0]) != eligible[0]:
            raise ValueError(f"B6: {symbol}의 시점별 종목·발행사 자료가 누락 또는 중복됐습니다.")
    if len({b.interval for b in bars}) != 1:
        raise ValueError("B7: 연구 실행에는 단일 봉 주기가 필요합니다.")
    previous = {}
    gaps = 0
    for bar in sorted(bars, key=lambda b: b.timestamp_utc):
        stamp = datetime.fromisoformat(bar.timestamp_utc.replace("Z", "+00:00"))
        day = stamp.astimezone(EASTERN).date()
        session = calendar.get(day)
        if not session or not session[0] <= bar.timestamp_utc < session[1]:
            raise ValueError(f"B7: 정규장 밖의 봉입니다. {bar.symbol} {bar.timestamp_utc}")
        membership(bar.symbol, bar.timestamp_utc)
        key = (bar.symbol, day)
        minutes = {"1m": 1, "5m": 5, "15m": 15, "30m": 30, "1h": 60}.get(bar.interval)
        if minutes is None:
            raise ValueError("B7: 이 실행기는 개장 시각이 확인된 장중 봉을 사용합니다.")
        if utc_timestamp(stamp + timedelta(minutes=minutes)) > session[1]:
            raise ValueError("B7: 봉의 전체 구간이 정규장 안에 있어야 합니다.")
        if key in previous and stamp - previous[key] != timedelta(minutes=minutes):
            gaps += 1
        previous[key] = stamp
    for signal in signals:
        membership(signal.symbol, signal.decided_at_utc)
    return issuers, gaps


def reconcile_result(result):
    """체결·포지션 원가·배당과 평가 곡선에서 종료 자산을 각각 대사합니다."""
    def agree(a, b):
        if not math.isclose(a, b, rel_tol=1e-10, abs_tol=1e-7):
            raise ValueError(f"B8: 회계 대사 불일치 ({a}, {b})")
    initial = result["initial_cash"]
    previous = peak = initial
    maximum_drawdown = 0.0
    for row in result["equity_curve"]:
        agree(row["equity"], sum(row[k] for k in ("settled_cash", "unsettled_sale_proceeds", "market_value", "dividend_receivable")))
        agree(row["equity"] - previous, row["overnight_pnl"] + row["other_net_pnl"])
        peak = max(peak, row["equity"])
        agree(peak, row["peak_equity"])
        drawdown = (peak - row["equity"]) / peak
        agree(drawdown, row["drawdown"])
        maximum_drawdown = max(maximum_drawdown, drawdown)
        previous = row["equity"]
    realized = sum(t["realized_net_pnl"] for t in result["trades"])
    unrealized = sum(p["last_price"] * p["quantity"] - p["entry_cost_including_fee"] for p in result["open_positions"])
    income = sum(row["amount"] for row in result["cash_dividends"])
    agree(realized, result["realized_net_pnl"])
    agree(previous, result["ending_equity"])
    agree(previous - initial, realized + unrealized + income)
    agree(previous / initial - 1, result["net_return"])
    agree(maximum_drawdown, result["max_drawdown"])
    balance = initial
    for fill in result["fills"]:
        if "price" in fill:
            gross = fill["price"] * fill["quantity"]
            balance += (gross if fill["side"] == "SELL" else -gross) - fill["commission"]
    balance += sum(row["amount"] for row in result["cash_dividends"] if row["paid"])
    balance += sum(row["proceeds"] for row in result.get("cash_mergers", []))
    agree(balance, result["final_settled_cash"] + result["final_unsettled_sale_proceeds"])


def contributions(trades, regimes):
    """합격 기준을 추정하지 않고 청산된 거래 손익만 기간·종목·국면별로 집계합니다."""
    groups = {key: defaultdict(float) for key in ("year", "symbol", "regime")}
    for trade in trades:
        day = datetime.fromisoformat(trade["exit_at_utc"].replace("Z", "+00:00")).astimezone(EASTERN).date()
        for key, label in (("year", str(day.year)), ("symbol", trade["symbol"]), ("regime", regimes.get(day.isoformat(), "미분류"))):
            groups[key][label] += trade["realized_net_pnl"]
    report = {}
    for key, values in groups.items():
        gains = sum(max(0, v) for v in values.values())
        report[key] = {"net_pnl": dict(values), "largest_positive_share": max(values.values()) / gains if gains else None}
    return report
