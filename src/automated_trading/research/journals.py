"""조정이 완료된 거래일의 일지와 주간 비교 보고서를 생성합니다."""

from __future__ import annotations

import os
import re
import tempfile
from datetime import date
from pathlib import Path
from typing import Any, Mapping

from ..data.models import utc_timestamp


class JournalError(ValueError):
    """일지/주간 보고서 입력이나 저장 경로가 올바르지 않습니다."""


def _display(value: Any) -> str:
    if value is None:
        return "미측정"
    if isinstance(value, float):
        return f"{value:.6f}".rstrip("0").rstrip(".")
    return str(value).replace("|", "\\|").replace("\r", " ").replace("\n", " ")


def _table(headers: list[str], rows: list[list[Any]]) -> str:
    lines = ["| " + " | ".join(headers) + " |", "|" + "|".join("---" for _ in headers) + "|"]
    if not rows:
        rows = [["기록 없음"] + [""] * (len(headers) - 1)]
    lines.extend("| " + " | ".join(_display(value) for value in row) + " |" for row in rows)
    return "\n".join(lines)


def render_daily_journal(record: Mapping[str, Any]) -> str:
    """주문/잔고 대사가 끝난 거래일의 간결한 한국어 일지를 만듭니다."""
    if record.get("reconciliation_status") != "RECONCILED":
        raise JournalError("주문 및 포지션 대사가 완료된 뒤에만 최종 일지를 생성할 수 있습니다.")
    session_date = str(record.get("session_date", ""))
    try:
        parsed_date = date.fromisoformat(session_date)
    except ValueError as error:
        raise JournalError("session_date는 YYYY-MM-DD 형식이어야 합니다.") from error
    if parsed_date.isoformat() != session_date:
        raise JournalError("session_date는 YYYY-MM-DD 형식이어야 합니다.")
    as_of = utc_timestamp(record["as_of_utc"])
    mode = record.get("mode")
    if mode not in {"RESEARCH", "PAPER", "SHADOW", "LIVE"}:
        raise JournalError("일지 실행 모드가 올바르지 않습니다.")

    counts = record.get("counts", {})
    count_text = " / ".join(
        _display(counts.get(key)) for key in ("scanned", "buy_signals", "fills", "rejected", "unfilled")
    )
    no_trade = " — 무매매" if counts.get("fills") == 0 else ""
    buys = record.get("buys", [])
    no_buys = record.get("not_bought", [])
    exits = record.get("exits_and_holdings", [])
    lessons = list(record.get("lessons", []))[:3]
    issues = record.get("operational_issues", [])
    lesson_lines = [f"- {_display(lesson)}" for lesson in lessons] if lessons else ["- 기록 없음"]
    issue_lines = [f"- {_display(issue)}" for issue in issues] if issues else ["- 보고된 이상 없음"]
    lines = [
        f"# {session_date} 미국 거래일 일지{no_trade}",
        f"- 대사 상태: 완료 (기준 시각 UTC {as_of})",
        f"- 모드/릴리스: {_display(mode)} / {_display(record.get('release_id'))}",
        f"- 시장 국면: {_display(record.get('market_regime'))}",
        f"- 시작/종료 자산: {_display(record.get('starting_equity'))} / {_display(record.get('ending_equity'))} {_display(record.get('currency'))}",
        f"- 일일 순손익/수익률: {_display(record.get('net_pnl'))} / {_display(record.get('net_return'))}",
        f"- 누적 수익률/MDD: {_display(record.get('cumulative_return'))} / {_display(record.get('max_drawdown'))}",
        f"- 스캔/매수 신호/체결/거부/미체결: {count_text}",
        "",
        "## 매수한 이유",
        _table(["종목/시각 ET", "전략/기술·기준값", "당시 매수 이유", "체결/손익"], [
            [row.get("symbol_time_et"), row.get("strategy_technology"), row.get("decision_reason"), row.get("fill_and_pnl")]
            for row in buys
        ]),
        "",
        "## 매수하지 않은 이유",
        _table(["종목/시각 ET", "발생 신호", "당시 미매수 이유", "사후 추적"], [
            [row.get("symbol_time_et"), row.get("signal"), row.get("reason"), row.get("follow_up", "PENDING")]
            for row in no_buys
        ]),
        "",
        "## 매도 및 보유",
        _table(["종목", "상태/수량", "실현 손익", "근거"], [
            [row.get("symbol"), row.get("status_quantity"), row.get("realized_pnl"), row.get("reason")]
            for row in exits
        ]),
        "",
        "## 오늘의 학습 (최대 3개)",
        *lesson_lines,
        "",
        "## 운영 이상",
        *issue_lines,
        "",
        "## 출처",
        f"- 실행 ID: {_display(record.get('run_id'))}",
        f"- 의사결정 기록 ID: {_display(record.get('decision_record_ids'))}",
        "- 판단 당시 이유와 사후 평가는 각각의 원본 이벤트에서 가져와야 합니다.",
        "",
    ]
    return "\n".join(lines)


def _write_once(path: Path, content: str) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    if path.exists():
        if path.read_text(encoding="utf-8") == content:
            return path
        raise JournalError(f"기존 보고서는 덮어쓰지 않습니다. 새 버전 ID로 저장하세요: {path}")
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=path.parent,
            prefix=f".{path.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = temporary.name
            temporary.write(content)
            temporary.flush()
            os.fsync(temporary.fileno())
        try:
            os.link(temporary_path, path)
        except FileExistsError:
            if path.read_text(encoding="utf-8") != content:
                raise JournalError(f"동시에 다른 내용의 보고서가 생성되었습니다: {path}")
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
    return path


def write_daily_journal(project_root: str | Path, record: Mapping[str, Any]) -> Path:
    """대사가 완료된 날짜별 일지를 생성하며 수정은 새 revision_id로 보존합니다."""
    content = render_daily_journal(record)
    session_date = date.fromisoformat(str(record["session_date"]))
    revision_id = record.get("revision_id")
    if revision_id is not None and not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", str(revision_id)):
        raise JournalError("revision_id는 영문자·숫자·점·밑줄·하이픈 1~40자여야 합니다.")
    filename = f"{session_date.isoformat()}{'.' + str(revision_id) if revision_id else ''}.md"
    destination = (
        Path(project_root) / "learning_data" / "daily_journal"
        / f"{session_date:%Y}" / f"{session_date:%m}" / filename
    )
    return _write_once(destination, content)


def render_weekly_review(record: Mapping[str, Any]) -> str:
    """잠금 데이터 사용을 막고 승격은 권고로만 남기는 주간 비교 보고서를 만듭니다."""
    week_id = str(record.get("week_id", ""))
    if not re.fullmatch(r"\d{4}-W\d{2}", week_id):
        raise JournalError("week_id는 YYYY-Www 형식이어야 합니다.")
    partition = record.get("data_partition")
    if partition not in {"development", "model_selection"}:
        raise JournalError("주간 최적화에는 개발 또는 모델 선정 자료만 사용할 수 있습니다. 잠금 자료는 사용할 수 없습니다.")
    as_of = utc_timestamp(record["as_of_utc"])
    recommendation = record.get("recommendation", "KEEP")
    if recommendation not in {"KEEP", "INVESTIGATE", "PROMOTION_RECOMMENDED", "ROLLBACK_REVIEW"}:
        raise JournalError("알 수 없는 주간 권고 상태입니다.")
    comparisons = record.get("comparisons", [])
    change_lines = [f"- {_display(item)}" for item in record.get("changes", [])] or ["- 확인된 변경 없음"]
    next_step_lines = [f"- {_display(item)}" for item in record.get("next_steps", [])] or ["- 미지정"]
    lines = [
        f"# 주간 연구 검토 — {week_id}",
        f"- 기준 시각: {as_of}",
        f"- 사용 데이터 구간: {partition}",
        f"- Champion: {_display(record.get('champion_id'))}",
        f"- Challenger: {_display(record.get('challenger_ids'))}",
        f"- 데이터/비용/체결 비교 기준: {_display(record.get('comparison_basis'))}",
        f"- 상태: {_display(record.get('status', 'UNTESTABLE'))}",
        "",
        "## 결론",
        _display(record.get("conclusion")),
        "",
        "## 동일 조건 비교",
        _table(["전략 ID", "순수익률", "EV", "G", "MDD", "거래 수", "상태"], [
            [item.get("strategy_id"), item.get("net_return"), item.get("ev"), item.get("g"), item.get("mdd"), item.get("trade_count"), item.get("status")]
            for item in comparisons
        ]),
        "",
        "## 변경 기술/기준값",
        *change_lines,
        "",
        "## 승격 검토",
        f"- 권고: {recommendation}",
        "- 이 문서는 권고 기록일 뿐 활성 릴리스나 실제 위험 한도를 변경하지 않습니다.",
        "",
        "## 다음 작업",
        *next_step_lines,
        "",
    ]
    return "\n".join(lines)


def write_weekly_review(project_root: str | Path, record: Mapping[str, Any]) -> Path:
    content = render_weekly_review(record)
    week_id = str(record["week_id"])
    review_id = record.get("review_id")
    if review_id is not None and not re.fullmatch(r"[A-Za-z0-9._-]{1,40}", str(review_id)):
        raise JournalError("review_id는 영문자·숫자·점·밑줄·하이픈 1~40자여야 합니다.")
    filename = f"weekly_review{'.' + str(review_id) if review_id else ''}.md"
    destination = Path(project_root) / "learning_data" / "weekly_review" / week_id / filename
    return _write_once(destination, content)
