"""신호 시점, 다음 봉 시가 체결 대리값, 현금·비용 제약 검사."""

import unittest
from dataclasses import replace

from automated_trading.backtest.engine import CashMerger, ExecutionConfig, StockSplit, TradeSignal, simulate_long_only
from automated_trading.backtest.audit import reconcile_result
from automated_trading.governance.research_risk import ResearchRiskLimits
from automated_trading.data.market_data import MarketBar


TIMES = [
    "2025-01-02T14:30:00Z",
    "2025-01-02T14:31:00Z",
    "2025-01-02T14:32:00Z",
    "2025-01-02T14:33:00Z",
]


def bar(timestamp, open_, close, *, symbol="AAPL", currency="USD"):
    return MarketBar(
        symbol=symbol, interval="1m", timestamp_utc=timestamp, available_at_utc=timestamp,
        open=open_, high=max(open_, close) + 1, low=min(open_, close) - 1,
        close=close, volume=1000, currency=currency, price_basis="RAW", source_id="fixture",
    )


def config(**overrides):
    values = {
        "initial_cash": 1000.0,
        "currency": "USD",
        "commission_per_side_rate": 0.01,
        "slippage_per_side_rate": 0.01,
        "position_weight": 0.5,
    }
    values.update(overrides)
    return ExecutionConfig(**values)


class BacktestTests(unittest.TestCase):
    def setUp(self):
        self.bars = [
            bar(TIMES[0], 100, 100),
            bar(TIMES[1], 110, 112),
            bar(TIMES[2], 120, 125),
            bar(TIMES[3], 130, 129),
        ]

    def test_signal_fills_at_next_bar_open_and_exits_with_costs(self):
        signals = [
            TradeSignal("진입", "AAPL", TIMES[0], TIMES[0], "BUY"),
            TradeSignal("청산", "AAPL", TIMES[2], TIMES[2], "SELL"),
        ]
        result = simulate_long_only(self.bars, signals, config())
        self.assertEqual(result["status"], "SIMULATION_ONLY")
        self.assertEqual(result["execution_model"], "NEXT_BAR_OPEN_PROXY")
        self.assertEqual(result["fills"][0]["price"], 111.1)
        self.assertEqual(result["fills"][0]["quantity"], 4)
        self.assertEqual(result["fills"][1]["price"], 128.7)
        self.assertAlmostEqual(result["trades"][0]["realized_net_pnl"], 60.808)
        self.assertAlmostEqual(result["ending_equity"], 1060.808)
        self.assertIsNone(result["P9"])
        self.assertIsNone(result["P10"])

    def test_same_bar_fill_is_not_used_and_buy_cannot_exceed_cash(self):
        result = simulate_long_only(
            self.bars,
            [TradeSignal("진입", "AAPL", TIMES[0], TIMES[0], "BUY")],
            config(position_weight=1.0),
        )
        entry = result["fills"][0]
        self.assertEqual(entry["price"], 111.1)
        self.assertLessEqual(entry["quantity"] * entry["price"] * 1.01, 1000.0)
        self.assertEqual(entry["status"], "FILLED")

    def test_future_information_cannot_generate_signal(self):
        with self.assertRaises(ValueError):
            simulate_long_only(
                self.bars,
                [TradeSignal("미래정보", "AAPL", TIMES[0], TIMES[1], "BUY")],
                config(),
            )

    def test_currency_mismatch_is_rejected_until_fx_support_exists(self):
        with self.assertRaisesRegex(ValueError, "FX"):
            simulate_long_only(
                [bar(timestamp, open_, close, currency="KRW") for timestamp, open_, close in zip(TIMES, (100, 110, 120, 130), (100, 112, 125, 129))],
                [],
                config(currency="USD"),
            )

    def test_conflicting_same_symbol_orders_at_same_fill_time_are_rejected(self):
        signals = [
            TradeSignal("매수", "AAPL", TIMES[0], TIMES[0], "BUY"),
            TradeSignal("매도", "AAPL", TIMES[0], TIMES[0], "SELL"),
        ]
        with self.assertRaisesRegex(ValueError, "여러 주문 신호"):
            simulate_long_only(self.bars, signals, config())

    def test_missing_next_bar_is_reported_as_unfilled(self):
        result = simulate_long_only(
            self.bars,
            [TradeSignal("마지막봉", "AAPL", TIMES[-1], TIMES[-1], "BUY")],
            config(),
        )
        self.assertEqual(result["unfilled_signals"], [{"signal_id": "마지막봉", "status": "NO_NEXT_BAR"}])
        self.assertEqual(result["closed_trade_count"], 0)

    def test_unsettled_sale_proceeds_are_not_reused_by_default(self):
        signals = [
            TradeSignal("첫매수", "AAPL", TIMES[0], TIMES[0], "BUY"),
            TradeSignal("첫매도", "AAPL", TIMES[1], TIMES[1], "SELL"),
            TradeSignal("재매수", "AAPL", TIMES[2], TIMES[2], "BUY"),
        ]
        result = simulate_long_only(
            self.bars,
            signals,
            config(initial_cash=500.0, position_weight=1.0),
        )
        self.assertEqual([fill["status"] for fill in result["fills"]], ["FILLED", "FILLED", "INSUFFICIENT_CASH"])
        self.assertGreater(result["final_unsettled_sale_proceeds"], 0)
        self.assertGreaterEqual(result["final_settled_cash"], 0)
        self.assertEqual(result["open_positions"], [])

    def test_합성_분할_전후의_가격_기준과_정수주_체결(self):
        # 2대1 분할 전 마지막 시가는 100, 분할 후 첫 시가는 50인 합성 자료입니다.
        before = bar("2025-01-02T20:59:00Z", 100, 100)
        after = bar("2025-01-03T14:30:00Z", 50, 50)
        adjusted_before = replace(before, open=50, high=50.5, low=49.5, close=50, price_basis="ADJUSTED")
        signals = [TradeSignal("합성매수", "AAPL", before.timestamp_utc, before.timestamp_utc, "BUY")]
        settings = config(initial_cash=150, position_weight=1, commission_per_side_rate=0, slippage_per_side_rate=0)

        with self.assertRaisesRegex(ValueError, "B1_PRICE_BASIS_MIXED"):
            simulate_long_only([adjusted_before, after], signals, settings)
        with self.assertRaisesRegex(ValueError, "B1_EXECUTION_REQUIRES_RAW"):
            simulate_long_only([adjusted_before, replace(after, price_basis="ADJUSTED")], signals, settings)

        result = simulate_long_only([before, after], signals, settings)
        self.assertEqual(result["fills"][0]["price"], 50)
        self.assertEqual(result["fills"][0]["quantity"], 3)
        self.assertEqual(result["ending_equity"], 150)


class 보유중분할검사(unittest.TestCase):
    def setUp(self):
        self.시각 = ["2025-01-02T20:58:00Z", "2025-01-02T20:59:00Z", "2025-01-03T14:30:00Z"]
        판단, 진입, 분할 = self.시각
        self.봉 = [bar(t, p, p) for t, p in zip(self.시각, (100, 100, 50))]
        self.매수 = TradeSignal("진입", "AAPL", 판단, 판단, "BUY")
        self.매도 = TradeSignal("청산", "AAPL", 진입, 진입, "SELL")
        self.분할 = StockSplit("aapl", 분할, 판단, 2, 1)
        self.설정 = config(initial_cash=101, position_weight=1, commission_per_side_rate=0.01, slippage_per_side_rate=0)

    def test_분할_직전과_직후_평가액과_현금이_일치한다(self):
        result = simulate_long_only(self.봉, [self.매수], self.설정, splits=[self.분할])
        before, after = result["equity_curve"][-2:]
        for field in ("market_value", "settled_cash", "unsettled_sale_proceeds", "equity", "drawdown"):
            self.assertEqual(before[field], after[field], field)
        self.assertEqual(result["open_positions"][0]["quantity"], 2)
        event, = result["stock_splits"]
        self.assertEqual((event["quantity_before"], event["quantity_after"], event["entry_cost_including_fee"]), (1, 2, 101))

    def test_현금합병_대사와_소멸종목_시세_차단(self):
        merger = CashMerger("AAPL",self.시각[-1],self.시각[0],110,"USD")
        last = replace(self.봉[-1],symbol="MSFT")
        result = simulate_long_only([*self.봉[:-1],last],[self.매수],self.설정,mergers=[merger])
        reconcile_result(result)
        self.assertEqual((result["ending_equity"],result["realized_net_pnl"]),(110,9))
        with self.assertRaisesRegex(ValueError,"B6"):
            simulate_long_only(self.봉,[self.매수],self.설정,mergers=[merger])

    def test_동일발행사_중복진입과_오래된_신호_차단(self):
        bars = [*self.봉, *(replace(b,symbol="OTHER") for b in self.봉)]
        other = replace(self.매수,signal_id="다른주식종류",symbol="OTHER",priority=-1)
        result = simulate_long_only(bars,[self.매수,other],self.설정,issuer_ids={"AAPL":"X","OTHER":"X"})
        self.assertEqual([f["status"] for f in result["fills"]],["FILLED","SAME_ISSUER"])
        stale = simulate_long_only(self.봉,[self.매수],replace(self.설정,max_signal_age_seconds=1))
        self.assertEqual(stale["unfilled_signals"][0]["status"],"STALE_SIGNAL")

    def test_진입전_갭과_보유중_갭_분리(self):
        bars = [self.봉[0],bar(self.시각[1],100,100),bar(self.시각[2],110,112)]
        held = simulate_long_only(bars,[self.매수],self.설정)
        self.assertEqual(held["equity_curve"][-1]["overnight_pnl"],10)
        self.assertEqual(held["equity_curve"][-1]["other_net_pnl"],2)
        bought_later = simulate_long_only(bars,[replace(self.매수,decided_at_utc=self.시각[1])],
                                          replace(self.설정, initial_cash=150))
        self.assertEqual(bought_later["equity_curve"][-1]["overnight_pnl"],0)

    def test_명시한_연구_한도는_신규매수에만_적용(self):
        limits = ResearchRiskLimits(1, .2, .1)
        self.assertEqual(limits.block_buy({}, 79, 100, 90), "RISK_DRAWDOWN")
        self.assertEqual(limits.block_buy({}, 89, 100, 100), "RISK_SESSION_LOSS")
        bars = [*self.봉, *(replace(b,symbol="OTHER") for b in self.봉)]
        other = replace(self.매수,signal_id="두번째",symbol="OTHER",priority=-1)
        result = simulate_long_only(bars,[self.매수,other,self.매도],self.설정,risk_limits=limits)
        self.assertEqual([f["status"] for f in result["fills"]],["FILLED","RISK_POSITION_COUNT","FILLED"])

    def test_분할_시각_매도에_수수료와_기존_취득원가를_반영한다(self):
        result = simulate_long_only(self.봉, [self.매수, self.매도], self.설정, splits=[self.분할])
        trade, = result["trades"]
        self.assertEqual((trade["quantity"], trade["entry_cost_including_fee"], trade["exit_proceeds_after_fee"]), (2, 101, 99))
        self.assertEqual(result["realized_net_pnl"], -2)
        self.assertEqual(result["final_unsettled_sale_proceeds"], 99)

    def test_봉_사이_분할과_역분할을_효력순으로_처리한다(self):
        first = replace(self.분할, effective_at_utc="2025-01-03T14:00:00Z")
        reverse = replace(self.분할, new_shares=1, old_shares=2)
        bars = [*self.봉[:-1], bar(self.시각[-1], 105, 105)]
        result = simulate_long_only(bars, [self.매수], self.설정, splits=[reverse, first])
        intermediate = result["equity_curve"][-2]
        self.assertEqual((intermediate["market_value"], intermediate["stale_mark_symbols"]), (100, ["AAPL"]))
        self.assertEqual(result["open_positions"][0]["quantity"], 1)
        self.assertEqual(result["ending_equity"], 105)

    def test_분할_당일_새로_산_주식에는_분할을_거듭_적용하지_않는다(self):
        buy = replace(self.매수, decided_at_utc=self.시각[1])
        result = simulate_long_only(self.봉, [buy], self.설정, splits=[self.분할])
        self.assertEqual(result["stock_splits"][0]["quantity_after"], 0)
        self.assertEqual(result["open_positions"][0]["quantity"], 2)

    def test_분할_입력_오류와_단주_발생은_실행을_중단한다(self):
        for events, message in [
            ([self.분할, self.분할], "중복"),
            ([replace(self.분할, old_shares=0)], "양의 정수"),
            ([replace(self.분할, available_at_utc="2025-01-04T00:00:00Z")], "소급"),
            ([replace(self.분할, symbol="MSFT")], "범위 밖"),
            ([replace(self.분할, effective_at_utc="2025-01-04T00:00:00Z")], "범위 밖"),
            ([replace(self.분할, new_shares=1, old_shares=2)], "B1_FRACTIONAL_SPLIT"),
        ]:
            with self.subTest(message=message), self.assertRaisesRegex(ValueError, message):
                simulate_long_only(self.봉, [self.매수], self.설정, splits=events)


if __name__ == "__main__":
    unittest.main()
