"""롱 전용, 다음 봉 시가 체결 대리모형을 쓰는 연구용 포트폴리오 시뮬레이터."""

from __future__ import annotations

import math
from bisect import bisect_right
from dataclasses import asdict, dataclass
from datetime import datetime
from zoneinfo import ZoneInfo
from typing import Any, Iterable

from ..data.market_data import MarketBar, validate_bars
from ..data.models import utc_timestamp
from ..governance.research_risk import ResearchRiskLimits
from .dividends import CashDividend, DividendLedger


SIGNAL_ACTIONS = {"BUY", "SELL", "HOLD", "NO_TRADE"}
EASTERN = ZoneInfo("America/New_York")


@dataclass(frozen=True)
class StockSplit:
    """효력 시각에 기존 old_shares주가 new_shares주로 바뀌는 분할."""

    symbol: str
    effective_at_utc: str | datetime
    available_at_utc: str | datetime
    new_shares: int
    old_shares: int

    def normalized(self) -> "StockSplit":
        symbol = self.symbol.strip().upper()
        if not symbol or any(type(n) is not int or n <= 0 for n in (self.new_shares, self.old_shares)):
            raise ValueError("분할에는 종목과 양의 정수 신주·구주 비율이 필요합니다.")
        effective = utc_timestamp(self.effective_at_utc)
        available = utc_timestamp(self.available_at_utc)
        if available > effective:
            raise ValueError("효력 시각 이후에 입수한 분할 자료는 소급 적용할 수 없습니다.")
        return StockSplit(symbol, effective, available, self.new_shares, self.old_shares)


@dataclass(frozen=True)
class CashMerger:
    """연구 통화로 효력 시각에 순현금이 확정·지급되는 현금합병."""

    symbol: str
    effective_at_utc: str
    available_at_utc: str
    net_cash_per_share: float
    currency: str


@dataclass(frozen=True)
class TradeSignal:
    """전략이 계산한 판단. 이 모듈은 신호 자체의 수익성을 만들거나 평가하지 않습니다."""

    signal_id: str
    symbol: str
    decided_at_utc: str | datetime
    source_available_at_utc: str | datetime
    action: str
    priority: int = 0
    limit_price: float | None = None
    max_fill_quantity: int | None = None
    reason_text: str | None = None

    def normalized(self) -> "TradeSignal":
        if not self.signal_id.strip() or not self.symbol.strip():
            raise ValueError("신호 ID와 종목 기호는 필수입니다.")
        if self.action not in SIGNAL_ACTIONS:
            raise ValueError(f"지원하지 않는 신호입니다: {self.action}")
        decided = utc_timestamp(self.decided_at_utc)
        available = utc_timestamp(self.source_available_at_utc)
        if available > decided:
            raise ValueError("판단 시각에 아직 이용할 수 없던 정보가 신호에 포함되어 있습니다.")
        if self.limit_price is not None and (not math.isfinite(self.limit_price) or self.limit_price <= 0):
            raise ValueError("지정가는 유한한 양수여야 합니다.")
        if self.max_fill_quantity is not None and (type(self.max_fill_quantity) is not int or self.max_fill_quantity < 0):
            raise ValueError("체결 가능 수량 가정은 음이 아닌 정수여야 합니다.")
        return TradeSignal(
            signal_id=self.signal_id,
            symbol=self.symbol.strip().upper(),
            decided_at_utc=decided,
            source_available_at_utc=available,
            action=self.action,
            priority=self.priority,
            limit_price=self.limit_price,
            max_fill_quantity=self.max_fill_quantity,
            reason_text=self.reason_text,
        )


@dataclass(frozen=True)
class ExecutionConfig:
    """백테스트마다 명시해야 하는 자본·비용·비중 가정."""

    initial_cash: float
    currency: str
    commission_per_side_rate: float
    slippage_per_side_rate: float
    position_weight: float
    reuse_unsettled_sale_proceeds: bool = False
    limit_penetration_rate: float = 0.0
    max_signal_age_seconds: float | None = None

    def validate(self) -> None:
        if not math.isfinite(self.initial_cash) or self.initial_cash <= 0:
            raise ValueError("초기 현금은 유한한 양수여야 합니다.")
        if len(self.currency.strip()) != 3 or not self.currency.strip().isalpha():
            raise ValueError("평가 통화는 ISO 4217 세 글자 코드여야 합니다.")
        for name, value in (
            ("편도 수수료율", self.commission_per_side_rate),
            ("편도 슬리피지율", self.slippage_per_side_rate),
            ("지정가 관통률", self.limit_penetration_rate),
        ):
            if not math.isfinite(value) or not 0 <= value < 1:
                raise ValueError(f"{name}은 0 이상 1 미만이어야 합니다.")
        if not math.isfinite(self.position_weight) or not 0 < self.position_weight <= 1:
            raise ValueError("종목당 목표 비중은 0 초과 1 이하여야 합니다.")
        if not isinstance(self.reuse_unsettled_sale_proceeds, bool):
            raise ValueError("미결제 매도대금 재사용 여부는 true 또는 false여야 합니다.")
        if self.max_signal_age_seconds is not None and (not math.isfinite(self.max_signal_age_seconds) or self.max_signal_age_seconds < 0):
            raise ValueError("신호 자료 유효기간은 유한한 음이 아닌 초 단위 값이어야 합니다.")


def simulate_long_only(
    bars: Iterable[MarketBar], signals: Iterable[TradeSignal], config: ExecutionConfig,
    *, splits: Iterable[StockSplit] = (), dividends: Iterable[CashDividend] = (),
    settlements: dict[str, str] | None = None,
    issuer_ids: dict[str, str] | None = None,
    mergers: Iterable[CashMerger] = (),
    risk_limits: ResearchRiskLimits | None = None,
) -> dict[str, Any]:
    """신호 다음 봉의 시가를 체결가 대리값으로 쓰는 결정론적 연구 시뮬레이션.

    호가·세금·환전·시장 충격·부분 체결·거래 정지 및 체결 보장은 모델링하지 않습니다.
    다른 통화의 데이터는 검증된 환율로 변환하기 전까지 거부합니다.
    """
    config.validate()
    if risk_limits:
        risk_limits.validate()
    normalized_bars = [bar.normalized() for bar in bars]
    if not normalized_bars:
        raise ValueError("시뮬레이션할 가격 데이터가 없습니다.")
    issues = validate_bars(normalized_bars)
    if issues:
        raise ValueError("가격 데이터 무결성 오류: " + "; ".join(issue["code"] for issue in issues))
    # validate_bars를 통과한 데이터 집합의 가격 기준은 하나입니다.
    if normalized_bars[0].price_basis != "RAW":
        raise ValueError("B1_EXECUTION_REQUIRES_RAW: 정수 주식 체결에는 당시 원주가(RAW)가 필요합니다.")
    currencies = {bar.currency for bar in normalized_bars}
    if currencies != {config.currency.upper()}:
        raise ValueError("모든 가격 통화가 평가 통화와 일치해야 합니다. FX 변환은 아직 지원하지 않습니다.")

    by_symbol: dict[str, list[MarketBar]] = {}
    for bar in normalized_bars:
        by_symbol.setdefault(bar.symbol, []).append(bar)
    for symbol_bars in by_symbol.values():
        symbol_bars.sort(key=lambda bar: bar.timestamp_utc)
    if issuer_ids is not None and any(not issuer_ids.get(symbol) for symbol in by_symbol):
        raise ValueError("B9: 모든 종목에 발행사 식별자가 필요합니다.")

    scheduled: dict[str, list[tuple[TradeSignal, MarketBar]]] = {}
    signal_ids: set[str] = set()
    no_next_bar: list[dict[str, str]] = []
    for raw_signal in signals:
        signal = raw_signal.normalized()
        if signal.signal_id in signal_ids:
            raise ValueError(f"중복 신호 ID입니다: {signal.signal_id}")
        signal_ids.add(signal.signal_id)
        if signal.action in {"HOLD", "NO_TRADE"}:
            continue
        symbol_bars = by_symbol.get(signal.symbol, [])
        times = [bar.timestamp_utc for bar in symbol_bars]
        next_index = bisect_right(times, signal.decided_at_utc)
        if next_index >= len(symbol_bars):
            no_next_bar.append({"signal_id": signal.signal_id, "status": "NO_NEXT_BAR"})
            continue
        fill_bar = symbol_bars[next_index]
        if config.max_signal_age_seconds is not None:
            age = datetime.fromisoformat(fill_bar.timestamp_utc[:-1]) - datetime.fromisoformat(signal.source_available_at_utc[:-1])
            if age.total_seconds() > config.max_signal_age_seconds:
                no_next_bar.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": "STALE_SIGNAL",
                                    "timestamp_utc": fill_bar.timestamp_utc})
                continue
        scheduled.setdefault(fill_bar.timestamp_utc, []).append((signal, fill_bar))

    for fill_time, orders in scheduled.items():
        active = [(signal, bar) for signal, bar in orders if signal.action in {"BUY", "SELL"}]
        symbols = [signal.symbol for signal, _ in active]
        if len(symbols) != len(set(symbols)):
            raise ValueError(f"같은 체결 시각·종목에 여러 주문 신호가 있습니다: {fill_time}")
        buy_priorities = [signal.priority for signal, _ in active if signal.action == "BUY"]
        if len(buy_priorities) != len(set(buy_priorities)):
            raise ValueError(f"같은 체결 시각의 매수 후보 우선순위가 중복되었습니다: {fill_time}")

    cash = float(config.initial_cash)
    unsettled_proceeds = 0.0
    positions: dict[str, dict[str, Any]] = {}
    last_prices: dict[str, float] = {}
    last_price_times: dict[str, str] = {}
    fills: list[dict[str, Any]] = []
    closed_trades: list[dict[str, Any]] = []
    equity_curve: list[dict[str, Any]] = []
    latest_bars_by_time: dict[str, list[MarketBar]] = {}
    for bar in normalized_bars:
        latest_bars_by_time.setdefault(bar.timestamp_utc, []).append(bar)

    start, end = min(latest_bars_by_time), max(latest_bars_by_time)
    ledger = DividendLedger(dividends, by_symbol, config.currency, start, end)
    # 호출자가 제공한 매도 체결 시각별 결제 시각만 사용합니다.
    settlement_times = {utc_timestamp(k): utc_timestamp(v) for k, v in (settlements or {}).items()}
    for sale, settlement in settlement_times.items():
        if sale not in latest_bars_by_time or settlement <= sale or config.reuse_unsettled_sale_proceeds:
            raise ValueError("결제 계획에는 유효한 체결·결제 시각과 미결제금 재사용 금지가 필요합니다.")
    settlement_cash: dict[str, float] = {}
    splits_by_time: dict[str, dict[str, StockSplit]] = {}
    for event in splits:
        split = event.normalized()
        if split.symbol not in by_symbol or not start <= split.effective_at_utc <= end:
            raise ValueError("분할의 종목 또는 효력 시각이 실행 자료 범위 밖입니다.")
        at_time = splits_by_time.setdefault(split.effective_at_utc, {})
        if split.symbol in at_time:
            raise ValueError("같은 종목·효력 시각의 분할이 중복되었습니다.")
        at_time[split.symbol] = split
        if any(row["symbol"] == split.symbol for row in ledger.ex_dates.get(split.effective_at_utc, ())):
            raise ValueError("같은 종목의 동시 분할·배당은 주당 배당 기준을 확인해야 합니다.")

    split_history = []
    merger_dates: dict[str, list[CashMerger]] = {}
    retired = {}
    merger_history = []
    for merger in mergers:
        symbol = merger.symbol.strip().upper()
        when = utc_timestamp(merger.effective_at_utc)
        if (symbol not in by_symbol or symbol in retired or not start <= when <= end or
                utc_timestamp(merger.available_at_utc) > when or merger.currency.upper() != config.currency.upper() or
                not math.isfinite(merger.net_cash_per_share) or merger.net_cash_per_share < 0):
            raise ValueError("B1: 현금합병의 종목·시각·통화·순지급액을 확인하세요.")
        if any(b.timestamp_utc >= when for b in by_symbol[symbol]):
            raise ValueError("B6: 합병 소멸 종목에 효력 시각 이후 봉이 남아 있습니다.")
        if any(t >= when and symbol in rows for t, rows in splits_by_time.items()) or any(
                t >= when and any(r["symbol"] == symbol for r in rows) for t, rows in ledger.ex_dates.items()):
            raise ValueError("B1: 소멸 종목의 기업행동 순서를 확인하세요.")
        retired[symbol] = when
        merger_dates.setdefault(when, []).append(merger)
    stale_mark_count = 0
    last_session = None
    session_start_equity = config.initial_cash
    timeline = latest_bars_by_time.keys() | splits_by_time.keys() | ledger.ex_dates.keys() | ledger.pay_dates.keys()
    timeline.update(t for t in settlement_times.values() if t <= end)
    timeline.update(merger_dates)
    for fill_time in sorted(timeline):
        released = settlement_cash.pop(fill_time, 0.0)
        cash += released + ledger.apply(fill_time, positions, last_prices)
        unsettled_proceeds -= released
        for merger in sorted(merger_dates.get(fill_time, ()), key=lambda item: item.symbol):
            symbol = merger.symbol.strip().upper()
            position = positions.pop(symbol, None)
            quantity = position["quantity"] if position else 0
            proceeds = quantity * merger.net_cash_per_share
            cash += proceeds
            merger_history.append({**asdict(merger), "symbol": symbol, "quantity": quantity, "proceeds": proceeds})
            if position:
                closed_trades.append({
                    "symbol": symbol, "entry_signal_id": position["signal_id"], "exit_signal_id": None,
                    "exit_reason": "CASH_MERGER", "entry_at_utc": position["entry_at_utc"], "exit_at_utc": fill_time,
                    "quantity": quantity, "entry_cost_including_fee": position["entry_cost"],
                    "exit_proceeds_after_fee": proceeds, "realized_net_pnl": proceeds - position["entry_cost"],
                })
        # 같은 시각의 주문은 분할 효력이 발생한 뒤의 원주가와 수량으로 체결합니다.
        at_time = splits_by_time.get(fill_time, {})
        for symbol in sorted(at_time):
            split = at_time[symbol]
            position = positions.get(symbol)
            before = position["quantity"] if position else 0
            after, remainder = divmod(before * split.new_shares, split.old_shares)
            if remainder:
                raise ValueError(f"B1_FRACTIONAL_SPLIT: {symbol} 단주의 현금 정산 자료가 필요합니다.")
            if position:
                position["quantity"] = after
                position["entry_price"] *= split.old_shares / split.new_shares
            if symbol in last_prices:
                last_prices[symbol] *= split.old_shares / split.new_shares
            split_history.append({
                **asdict(split), "quantity_before": before, "quantity_after": after,
                "entry_cost_including_fee": position["entry_cost"] if position else 0.0,
            })
        current_bars = latest_bars_by_time.get(fill_time, [])
        opening_prices = {bar.symbol: bar.open for bar in current_bars}
        session_date = datetime.fromisoformat(fill_time.replace("Z", "+00:00")).astimezone(EASTERN).date()
        if session_date != last_session:
            session_start_equity = equity_curve[-1]["equity"] if equity_curve else config.initial_cash
            last_session = session_date
        overnight_pnl = 0.0
        for bar in current_bars:
            if bar.symbol in positions:
                previous = datetime.fromisoformat(last_price_times[bar.symbol].replace("Z", "+00:00"))
                if previous.astimezone(EASTERN).date() < session_date:
                    overnight_pnl += positions[bar.symbol]["quantity"] * (bar.open - last_prices[bar.symbol])
        orders = scheduled.get(fill_time, [])
        fill_start = len(fills)
        sell_orders = sorted(
            ((signal, bar) for signal, bar in orders if signal.action == "SELL"),
            key=lambda pair: (pair[0].symbol, pair[0].signal_id),
        )
        buy_orders = sorted(
            ((signal, bar) for signal, bar in orders if signal.action == "BUY"),
            key=lambda pair: (-pair[0].priority, pair[0].signal_id),
        )

        # 같은 시각의 매도부터 처리해 계좌 현금 흐름의 순서를 결정적으로 유지합니다.
        for signal, bar in sell_orders:
            position = positions.get(signal.symbol)
            if position is None:
                fills.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": "NO_POSITION"})
                continue
            fill_price = bar.open * (1 - config.slippage_per_side_rate)
            if signal.limit_price is not None and fill_price < signal.limit_price * (1 + config.limit_penetration_rate):
                fills.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": "LIMIT_NOT_REACHED"})
                continue
            requested = position["quantity"]
            quantity = requested if signal.max_fill_quantity is None else min(requested, signal.max_fill_quantity)
            if not quantity:
                fills.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": "NO_LIQUIDITY"})
                continue
            entry_cost = position["entry_cost"] * (quantity / requested)
            gross_proceeds = quantity * fill_price
            commission = gross_proceeds * config.commission_per_side_rate
            net_proceeds = gross_proceeds - commission
            if config.reuse_unsettled_sale_proceeds:
                cash += net_proceeds
            else:
                unsettled_proceeds += net_proceeds
                if fill_time in settlement_times:
                    due = settlement_times[fill_time]
                    settlement_cash[due] = settlement_cash.get(due, 0.0) + net_proceeds
            trade = {
                "symbol": signal.symbol,
                "entry_signal_id": position["signal_id"],
                "exit_signal_id": signal.signal_id,
                "entry_at_utc": position["entry_at_utc"],
                "exit_at_utc": fill_time,
                "quantity": quantity,
                "entry_cost_including_fee": entry_cost,
                "exit_proceeds_after_fee": net_proceeds,
                "realized_net_pnl": net_proceeds - entry_cost,
            }
            closed_trades.append(trade)
            position["quantity"] -= quantity
            position["entry_cost"] -= entry_cost
            if not position["quantity"]:
                del positions[signal.symbol]
            fills.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": "FILLED" if quantity == requested else "PARTIAL", "side": "SELL", "quantity": quantity, "remaining_quantity": requested - quantity, "price": fill_price, "commission": commission})

        for signal, bar in buy_orders:
            if signal.symbol in positions or (issuer_ids and any(issuer_ids[s] == issuer_ids[signal.symbol] for s in positions)):
                status = "ALREADY_LONG" if signal.symbol in positions else "SAME_ISSUER"
                fills.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": status})
                continue
            equity_before = cash + unsettled_proceeds + ledger.receivable + sum(item["quantity"] * opening_prices.get(symbol, last_prices.get(symbol, item["entry_price"])) for symbol, item in positions.items())
            if risk_limits:
                peak = equity_curve[-1]["peak_equity"] if equity_curve else config.initial_cash
                reason = risk_limits.block_buy(positions, equity_before, peak, session_start_equity)
                if reason:
                    fills.append({"signal_id":signal.signal_id, "symbol":signal.symbol, "status":reason})
                    continue
            fill_price = bar.open * (1 + config.slippage_per_side_rate)
            if signal.limit_price is not None and fill_price > signal.limit_price * (1 - config.limit_penetration_rate):
                fills.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": "LIMIT_NOT_REACHED"})
                continue
            unit_cost = fill_price * (1 + config.commission_per_side_rate)
            target_budget = equity_before * config.position_weight
            quantity = max(0, math.floor((min(target_budget, cash) + 1e-9) / unit_cost))
            if quantity <= 0:
                fills.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": "INSUFFICIENT_CASH"})
                continue
            requested = quantity
            if signal.max_fill_quantity is not None:
                quantity = min(quantity, signal.max_fill_quantity)
            if not quantity:
                fills.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": "NO_LIQUIDITY"})
                continue
            gross_cost = quantity * fill_price
            commission = gross_cost * config.commission_per_side_rate
            total_cost = gross_cost + commission
            if total_cost > cash + 1e-8:
                raise ArithmeticError("현금 제약을 넘는 매수 계산이 발생했습니다.")
            cash -= total_cost
            positions[signal.symbol] = {
                "quantity": quantity,
                "entry_price": fill_price,
                "entry_cost": total_cost,
                "entry_at_utc": fill_time,
                "signal_id": signal.signal_id,
            }
            fills.append({"signal_id": signal.signal_id, "symbol": signal.symbol, "status": "FILLED" if quantity == requested else "PARTIAL", "side": "BUY", "quantity": quantity, "remaining_quantity": requested - quantity, "price": fill_price, "commission": commission})

        for fill in fills[fill_start:]:
            fill["timestamp_utc"] = fill_time
            if "price" in fill:
                fill["slippage_cost"] = abs(fill["price"] - opening_prices[fill["symbol"]]) * fill["quantity"]
        for bar in current_bars:
            last_prices[bar.symbol] = bar.close
            last_price_times[bar.symbol] = fill_time
        market_value = sum(position["quantity"] * last_prices.get(symbol, position["entry_price"]) for symbol, position in positions.items())
        equity = cash + unsettled_proceeds + market_value + ledger.receivable
        stale_symbols = sorted(
            symbol for symbol in positions
            if last_price_times.get(symbol) != fill_time
        )
        stale_mark_count += len(stale_symbols)
        previous_peak = equity_curve[-1]["peak_equity"] if equity_curve else float(config.initial_cash)
        peak_equity = max(previous_peak, equity)
        drawdown = (peak_equity - equity) / peak_equity if peak_equity else 0.0
        equity_curve.append({
            "overnight_pnl": overnight_pnl,
            "other_net_pnl": equity - (equity_curve[-1]["equity"] if equity_curve else config.initial_cash) - overnight_pnl,
            "timestamp_utc": fill_time,
            "settled_cash": cash,
            "unsettled_sale_proceeds": unsettled_proceeds,
            "market_value": market_value,
            "dividend_receivable": ledger.receivable,
            "equity": equity,
            "peak_equity": peak_equity,
            "drawdown": drawdown,
            "stale_mark_symbols": stale_symbols,
        })

    ending_equity = equity_curve[-1]["equity"]
    max_drawdown = max((point["drawdown"] for point in equity_curve), default=0.0)
    net_return = ending_equity / config.initial_cash - 1
    return {
        "status": "SIMULATION_ONLY",
        "execution_model": "NEXT_BAR_OPEN_PROXY",
        "currency": config.currency.upper(),
        "initial_cash": config.initial_cash,
        "ending_equity": ending_equity,
        "net_return": net_return,
        "max_drawdown": max_drawdown,
        "closed_trade_count": len(closed_trades),
        "realized_net_pnl": sum(trade["realized_net_pnl"] for trade in closed_trades),
        "final_settled_cash": cash,
        "final_unsettled_sale_proceeds": unsettled_proceeds,
        "stale_mark_count": stale_mark_count,
        "open_positions": [
            {"symbol": symbol, "quantity": position["quantity"], "last_price": last_prices.get(symbol), "entry_cost_including_fee": position["entry_cost"], "entry_signal_id": position["signal_id"]}
            for symbol, position in sorted(positions.items())
        ],
        "unfilled_signals": no_next_bar + [fill for fill in fills if fill["status"] != "FILLED"],
        "fills": fills,
        "stock_splits": split_history,
        "cash_dividends": ledger.history,
        "cash_mergers": merger_history,
        "final_dividend_receivable": ledger.receivable,
        "settlement_times": settlement_times,
        "trades": closed_trades,
        "equity_curve": equity_curve,
        "P9": None,
        "P10": None,
        "limitations_ko": [
            "다음 봉 시가는 체결가 대리값이며 체결을 보장하지 않습니다.",
            "입력한 분할·순현금배당·즉시 지급 현금합병·결제만 반영합니다. 단주 및 주식교부 합병은 별도 검증이 필요합니다.",
            "지정가와 수량 상한은 다음 시가의 단일 체결 기회만 모델링합니다. 호가 대기열·세금·시장 충격은 별도 검증이 필요합니다.",
            "시점별 환율 변환과 다중 통화 포트폴리오는 아직 지원하지 않습니다.",
            "미결제 매도대금 재사용은 기본 차단합니다. 재사용을 켜면 별도 체결 가정이며 결제 규칙 검증을 대체하지 않습니다.",
            "거래 시점이 서로 다른 종목은 마지막 관측 종가로 평가하고 오래된 가격 표시를 남깁니다.",
            "P9/P10을 추정할 독립 연간 구간이 없으므로 산출하지 않습니다.",
        ],
    }
