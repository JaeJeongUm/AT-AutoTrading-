"""OHLCV 기본 무결성과 시점 사용 가능성 검사."""

import unittest

from automated_trading.data.market_data import MarketBar, bars_available_as_of, validate_bars


def bar(*, symbol="AAPL", timestamp="2025-01-02T14:30:00Z", available="2025-01-02T14:30:00Z", basis="RAW", open_=100.0):
    return MarketBar(
        symbol=symbol,
        interval="1m",
        timestamp_utc=timestamp,
        available_at_utc=available,
        open=open_,
        high=open_ + 2,
        low=open_ - 1,
        close=open_ + 1,
        volume=1000,
        currency="USD",
        price_basis=basis,
        source_id="시험 데이터",
    )


class MarketDataTests(unittest.TestCase):
    def test_future_or_not_yet_available_bars_are_excluded(self):
        bars = [
            bar(symbol="AAPL"),
            bar(symbol="MSFT", available="2025-01-02T14:32:00Z"),
            bar(symbol="NVDA", timestamp="2025-01-02T14:33:00Z", available="2025-01-02T14:33:00Z"),
        ]
        result = bars_available_as_of(bars, "2025-01-02T14:32:30Z")
        self.assertEqual([item.symbol for item in result], ["AAPL", "MSFT"])

    def test_mixed_price_basis_is_invalid(self):
        result = validate_bars([bar(), bar(symbol="MSFT", basis="ADJUSTED")])
        self.assertEqual([issue["code"] for issue in result], ["B1_PRICE_BASIS_MIXED"])

    def test_duplicate_symbol_interval_and_timestamp_is_invalid(self):
        result = validate_bars([bar(), bar()])
        self.assertEqual([issue["code"] for issue in result], ["B9_DUPLICATE_BAR"])

    def test_invalid_ohlc_relationship_is_rejected(self):
        invalid = MarketBar(
            symbol="AAPL", interval="1m", timestamp_utc="2025-01-02T14:30:00Z",
            available_at_utc="2025-01-02T14:30:00Z", open=100, high=99, low=98,
            close=99, volume=100, currency="USD", price_basis="RAW", source_id="시험 데이터",
        )
        with self.assertRaises(ValueError):
            invalid.normalized()

    def test_naive_timestamp_is_rejected(self):
        with self.assertRaises(ValueError):
            bar(timestamp="2025-01-02T14:30:00").normalized()


if __name__ == "__main__":
    unittest.main()
