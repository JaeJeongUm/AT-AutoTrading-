"""시점 무결성을 위한 OHLCV 데이터 형식과 검사."""

from __future__ import annotations

import math
from dataclasses import dataclass
from datetime import datetime
from typing import Iterable

from .models import utc_timestamp


PRICE_BASES = {"RAW", "ADJUSTED"}


@dataclass(frozen=True)
class MarketBar:
    """하나의 시점별 가격 봉. `available_at_utc`는 실제 수신 가능 시각입니다."""

    symbol: str
    interval: str
    timestamp_utc: str | datetime
    available_at_utc: str | datetime
    open: float
    high: float
    low: float
    close: float
    volume: float
    currency: str
    price_basis: str
    source_id: str

    def normalized(self) -> "MarketBar":
        symbol = self.symbol.strip().upper()
        if not symbol:
            raise ValueError("종목 기호는 비어 있을 수 없습니다.")
        if not self.interval.strip() or not self.source_id.strip():
            raise ValueError("봉 주기와 데이터 출처 ID는 필수입니다.")
        if self.price_basis not in PRICE_BASES:
            raise ValueError("가격 기준은 RAW 또는 ADJUSTED여야 합니다.")
        currency = self.currency.strip().upper()
        if len(currency) != 3 or not currency.isalpha():
            raise ValueError("통화는 ISO 4217 세 글자 코드여야 합니다.")
        timestamp = utc_timestamp(self.timestamp_utc)
        available = utc_timestamp(self.available_at_utc)
        if available < timestamp:
            raise ValueError("가격 봉은 해당 시각이 되기 전에 이용 가능했다고 기록할 수 없습니다.")
        values = (self.open, self.high, self.low, self.close, self.volume)
        if any(not math.isfinite(value) for value in values):
            raise ValueError("OHLCV 값에 NaN 또는 무한대가 포함되어 있습니다.")
        if min(self.open, self.high, self.low, self.close) <= 0 or self.volume < 0:
            raise ValueError("가격은 0보다 커야 하며 거래량은 음수일 수 없습니다.")
        if self.high < max(self.open, self.close, self.low):
            raise ValueError("고가는 시가·종가·저가보다 낮을 수 없습니다.")
        if self.low > min(self.open, self.close, self.high):
            raise ValueError("저가는 시가·종가·고가보다 높을 수 없습니다.")
        return MarketBar(
            symbol=symbol,
            interval=self.interval.strip(),
            timestamp_utc=timestamp,
            available_at_utc=available,
            open=float(self.open),
            high=float(self.high),
            low=float(self.low),
            close=float(self.close),
            volume=float(self.volume),
            currency=currency,
            price_basis=self.price_basis,
            source_id=self.source_id.strip(),
        )


def bars_available_as_of(bars: Iterable[MarketBar], decision_time_utc: str | datetime) -> list[MarketBar]:
    """판단 시각에 이미 생성되고 실제 이용 가능했던 가격 봉만 반환합니다."""
    cutoff = utc_timestamp(decision_time_utc)
    available = []
    for bar in bars:
        normalized = bar.normalized()
        if normalized.timestamp_utc <= cutoff and normalized.available_at_utc <= cutoff:
            available.append(normalized)
    return sorted(available, key=lambda item: (item.timestamp_utc, item.symbol, item.interval))


def validate_bars(bars: Iterable[MarketBar]) -> list[dict[str, str]]:
    """시장 데이터의 기본 OHLCV·가격 기준·중복 무결성 문제를 반환합니다."""
    normalized = [bar.normalized() for bar in bars]
    issues: list[dict[str, str]] = []
    price_bases = {bar.price_basis for bar in normalized}
    if len(price_bases) > 1:
        issues.append({"code": "B1_PRICE_BASIS_MIXED", "severity": "INVALID", "detail": "원주가와 수정주가가 한 데이터 집합에 섞여 있습니다."})
    currencies = {bar.currency for bar in normalized}
    if len(currencies) > 1:
        issues.append({"code": "CURRENCY_MIXED", "severity": "INVALID", "detail": "서로 다른 통화의 가격이 한 평가 단위에 섞여 있습니다."})
    seen: set[tuple[str, str, str]] = set()
    for bar in normalized:
        key = (bar.symbol, bar.interval, bar.timestamp_utc)
        if key in seen:
            issues.append({
                "code": "B9_DUPLICATE_BAR",
                "severity": "INVALID",
                "detail": f"중복 가격 봉: {bar.symbol} {bar.interval} {bar.timestamp_utc}",
            })
        seen.add(key)
    return issues
