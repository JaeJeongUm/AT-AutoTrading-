"""학습 저장소에서 사용하는 불변 데이터 형식."""

from __future__ import annotations

import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Any, Mapping


PARTITIONS = {"development", "model_selection", "locked"}
SOURCE_MODES = {"RESEARCH", "PAPER", "SHADOW", "LIVE"}

# 시각 문자열의 소수점 이하 자리를 찾습니다. 날짜와 시간대 표기에는 소수점이 없으므로
# `T` 뒤의 첫 소수점만 대상이 됩니다.
_FRACTION_PATTERN = re.compile(r"T[^.]*\.(?P<digits>\d+)")


def _normalize_iso_text(value: str) -> str:
    """RFC 3339 문자열을 `datetime.fromisoformat`이 받는 형태로 맞춥니다.

    Python 3.10의 `fromisoformat`은 소수점 이하 자리가 3자리 또는 6자리일 때만
    문자열을 해석합니다. 외부 API는 `...:00.5Z`처럼 다른 자릿수를 보낼 수 있어
    6자리로 채우거나 잘라 줍니다. 6자리를 넘는 값(나노초)은 잘라내므로 그보다
    정밀한 시각은 보존되지 않습니다.
    """
    text = value.strip()
    if text.endswith(("Z", "z")):
        text = text[:-1] + "+00:00"
    match = _FRACTION_PATTERN.search(text)
    if match is not None:
        digits = match.group("digits")
        start, end = match.span("digits")
        text = text[:start] + digits.ljust(6, "0")[:6] + text[end:]
    return text


def utc_timestamp(value: str | datetime) -> str:
    """시간대를 가진 시각을 UTC ISO-8601 문자열로 정규화합니다.

    결과는 항상 마이크로초 6자리와 `Z`로 끝나는 고정 폭 문자열입니다. 시점 분할이
    문자열 비교로 구간을 판정하므로 이 고정 폭이 시간 순서와 문자열 순서를
    일치시키는 전제가 됩니다.
    """
    parsed = datetime.fromisoformat(_normalize_iso_text(value)) if isinstance(value, str) else value
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("시간 값에는 시간대가 포함되어야 합니다.")
    return parsed.astimezone(timezone.utc).isoformat(timespec="microseconds").replace("+00:00", "Z")


@dataclass(frozen=True)
class LearningEvent:
    """수정하지 않고 추가만 하는 의사결정·결과 이벤트."""

    event_id: str
    event_type: str
    event_at_utc: str | datetime
    available_at_utc: str | datetime
    data_partition: str
    source_mode: str
    payload: Mapping[str, Any]
    label_end_at_utc: str | datetime | None = None

    def normalized(self) -> "LearningEvent":
        if not self.event_id.strip():
            raise ValueError("event_id는 비어 있을 수 없습니다.")
        if not self.event_type.strip():
            raise ValueError("event_type은 비어 있을 수 없습니다.")
        if self.data_partition not in PARTITIONS:
            raise ValueError(f"지원하지 않는 데이터 구간입니다: {self.data_partition}")
        if self.source_mode not in SOURCE_MODES:
            raise ValueError(f"지원하지 않는 실행 모드입니다: {self.source_mode}")
        event_at = utc_timestamp(self.event_at_utc)
        available_at = utc_timestamp(self.available_at_utc)
        label_end = utc_timestamp(self.label_end_at_utc) if self.label_end_at_utc is not None else None
        if available_at < event_at:
            raise ValueError("이벤트는 실제 발생 시각보다 먼저 이용 가능했다고 기록할 수 없습니다.")
        if label_end is not None and label_end < available_at:
            raise ValueError("결과 라벨 종료 시각은 데이터 이용 가능 시각보다 앞설 수 없습니다.")
        return LearningEvent(
            event_id=self.event_id,
            event_type=self.event_type,
            event_at_utc=event_at,
            available_at_utc=available_at,
            data_partition=self.data_partition,
            source_mode=self.source_mode,
            payload=dict(self.payload),
            label_end_at_utc=label_end,
        )
