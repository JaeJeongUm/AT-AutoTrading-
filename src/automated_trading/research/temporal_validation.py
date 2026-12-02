"""시점 누설을 줄이기 위한 명시적 시계열 분할과 라벨 기간 purge."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timedelta
from typing import Any, Iterable, Mapping

from ..data.models import utc_timestamp


PARTITION_NAMES = ("development", "model_selection", "locked")


@dataclass(frozen=True)
class TemporalWindow:
    """시작은 포함하고 종료는 제외하는 UTC 기간."""

    start_utc: str | datetime
    end_utc: str | datetime

    def normalized(self) -> "TemporalWindow":
        start = utc_timestamp(self.start_utc)
        end = utc_timestamp(self.end_utc)
        if start >= end:
            raise ValueError("시계열 기간은 시작 시각이 종료 시각보다 앞서야 합니다.")
        return TemporalWindow(start, end)


@dataclass(frozen=True)
class PointInTimeSample:
    """판단 당시 이용 가능 시각과 결과 확정 시각을 포함한 사례."""

    sample_id: str
    event_at_utc: str | datetime
    available_at_utc: str | datetime
    label_end_at_utc: str | datetime | None
    payload: Mapping[str, Any]

    def normalized(self) -> "PointInTimeSample":
        if not self.sample_id.strip():
            raise ValueError("sample_id는 비어 있을 수 없습니다.")
        event_at = utc_timestamp(self.event_at_utc)
        available_at = utc_timestamp(self.available_at_utc)
        label_end = utc_timestamp(self.label_end_at_utc) if self.label_end_at_utc is not None else None
        if available_at > event_at:
            raise ValueError("판단 시점 이후 이용 가능해진 정보가 포함되어 있습니다.")
        if label_end is not None and label_end < event_at:
            raise ValueError("결과 라벨 종료 시각이 사례 발생 시각보다 앞설 수 없습니다.")
        return PointInTimeSample(self.sample_id, event_at, available_at, label_end, dict(self.payload))


@dataclass(frozen=True)
class TemporalSplitResult:
    development: tuple[PointInTimeSample, ...]
    model_selection: tuple[PointInTimeSample, ...]
    locked: tuple[PointInTimeSample, ...]
    locked_count: int
    locked_exposed: bool
    dropped_counts: Mapping[str, int]


def partition_samples(
    samples: Iterable[PointInTimeSample],
    windows: Mapping[str, TemporalWindow],
    *,
    embargo: timedelta = timedelta(0),
    include_locked: bool = False,
) -> TemporalSplitResult:
    """사전 확정 기간으로 샘플을 나누고 다음 구간에 걸친 라벨을 제거합니다.

    잠금 자료의 실제 샘플은 기본적으로 반환하지 않고 개수만 돌려줍니다.
    검증자가 최종 잠금 검사를 요청할 때만 `include_locked=True`로 노출합니다.
    """
    if set(windows) != set(PARTITION_NAMES):
        raise ValueError("development, model_selection, locked 세 기간을 모두 지정해야 합니다.")
    if embargo < timedelta(0):
        raise ValueError("embargo는 음수일 수 없습니다.")
    normalized = {name: window.normalized() for name, window in windows.items()}
    ordered = [(name, normalized[name]) for name in PARTITION_NAMES]
    for (previous_name, previous), (next_name, following) in zip(ordered, ordered[1:]):
        if previous.end_utc > following.start_utc:
            raise ValueError(f"시계열 기간이 겹칩니다: {previous_name}, {next_name}")

    cutoff_by_partition: dict[str, str] = {}
    for index, (name, window) in enumerate(ordered):
        cutoff = window.end_utc
        if index + 1 < len(ordered):
            next_window = ordered[index + 1][1]
            embargo_cutoff = (datetime.fromisoformat(next_window.start_utc.replace("Z", "+00:00")) - embargo)
            cutoff = min(cutoff, utc_timestamp(embargo_cutoff))
        cutoff_by_partition[name] = cutoff

    assigned: dict[str, list[PointInTimeSample]] = {name: [] for name in PARTITION_NAMES}
    dropped = {"OUTSIDE_WINDOWS": 0, "LABEL_PENDING": 0, "PURGED_LABEL_OVERLAP": 0, "DUPLICATE_SAMPLE_ID": 0}
    seen_ids: set[str] = set()
    for raw_sample in samples:
        sample = raw_sample.normalized()
        if sample.sample_id in seen_ids:
            dropped["DUPLICATE_SAMPLE_ID"] += 1
            continue
        seen_ids.add(sample.sample_id)
        partition = next(
            (
                name for name, window in ordered
                if window.start_utc <= sample.event_at_utc < window.end_utc
            ),
            None,
        )
        if partition is None:
            dropped["OUTSIDE_WINDOWS"] += 1
            continue
        if sample.label_end_at_utc is None:
            dropped["LABEL_PENDING"] += 1
            continue
        if sample.label_end_at_utc > cutoff_by_partition[partition]:
            dropped["PURGED_LABEL_OVERLAP"] += 1
            continue
        assigned[partition].append(sample)

    locked_count = len(assigned["locked"])
    locked_samples = tuple(assigned["locked"]) if include_locked else tuple()
    return TemporalSplitResult(
        development=tuple(assigned["development"]),
        model_selection=tuple(assigned["model_selection"]),
        locked=locked_samples,
        locked_count=locked_count,
        locked_exposed=include_locked,
        dropped_counts=dropped,
    )
