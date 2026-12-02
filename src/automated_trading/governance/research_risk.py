"""연구 시나리오가 명시한 한도로 신규 모의 매수를 심사합니다."""

import math
from dataclasses import dataclass


@dataclass(frozen=True)
class ResearchRiskLimits:
    max_open_positions: int
    max_drawdown: float
    max_session_loss: float

    def validate(self):
        if type(self.max_open_positions) is not int or self.max_open_positions <= 0:
            raise ValueError("최대 보유 종목 수는 양의 정수여야 합니다.")
        for limit in (self.max_drawdown, self.max_session_loss):
            if not math.isfinite(limit) or not 0 < limit <= 1:
                raise ValueError("연구 손실 한도는 0 초과 1 이하의 비율이어야 합니다.")

    def block_buy(self, positions, equity, peak, session_start):
        if len(positions) >= self.max_open_positions:
            return "RISK_POSITION_COUNT"
        if equity <= peak * (1 - self.max_drawdown):
            return "RISK_DRAWDOWN"
        if equity <= session_start * (1 - self.max_session_loss):
            return "RISK_SESSION_LOSS"
        return None
