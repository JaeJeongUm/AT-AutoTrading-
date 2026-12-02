"""단일 외화 계좌의 자산 곡선을 당시 이용 가능한 환율로 평가합니다."""

import math
from datetime import datetime

from ..data.models import utc_timestamp


def home_currency_curve(result, *, home_currency, account_currency, quotes, max_age_seconds,
                        starting_home_cash, entry_fee_rate):
    if account_currency != result["currency"] or home_currency == account_currency:
        raise ValueError("환율의 기준·상대 통화와 계좌 통화를 확인하세요.")
    if home_currency != "KRW" or not math.isfinite(starting_home_cash) or starting_home_cash <= 0:
        raise ValueError("평가 통화는 KRW이며 초기 원화는 양수여야 합니다.")
    if not math.isfinite(max_age_seconds) or max_age_seconds < 0 or not 0 <= entry_fee_rate < 1:
        raise ValueError("환율 유효기간과 환전 비용률을 확인하세요.")
    prices = []
    for q in quotes:
        at = utc_timestamp(q["at_utc"])
        available = utc_timestamp(q["available_at_utc"])
        rate = q["home_per_account_unit"]
        if available < at or not math.isfinite(rate) or rate <= 0:
            raise ValueError("환율 관측·공개 시각과 통화 단위를 확인하세요.")
        prices.append((available, at, rate))
    if len({(available, at) for available, at, _ in prices}) != len(prices):
        raise ValueError("같은 관측·공개 시각에 중복된 환율이 있습니다.")
    prices.sort()
    cursor = 0
    latest_at = rate = None
    curve = []
    for point in result["equity_curve"]:
        timestamp = point["timestamp_utc"]
        while cursor < len(prices) and prices[cursor][0] <= timestamp:
            _, observed, value = prices[cursor]
            if latest_at is None or observed >= latest_at:
                latest_at, rate = observed, value
            cursor += 1
        if latest_at is None:
            raise ValueError("평가 시각에 이용할 수 있는 환율이 없습니다.")
        age = datetime.fromisoformat(timestamp[:-1]) - datetime.fromisoformat(latest_at[:-1])
        if age.total_seconds() > max_age_seconds:
            raise ValueError("환율 유효기간을 초과했습니다.")
        if not curve and not math.isclose(result["initial_cash"] * rate,
                                          starting_home_cash * (1-entry_fee_rate), abs_tol=1e-6):
            raise ValueError("초기 환전 비용을 반영한 원화와 계좌 초기 현금이 일치하지 않습니다.")
        curve.append({"timestamp_utc":timestamp, "quote_at_utc":latest_at, "rate":rate,
                      "marked_equity":point["equity"] * rate})
    return {"home_currency":home_currency, "starting_cash":starting_home_cash,
            "entry_fee":starting_home_cash*entry_fee_rate, "curve":curve}
