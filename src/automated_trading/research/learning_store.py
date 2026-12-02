"""시간 방화벽과 append-only 원칙을 적용한 SQLite 학습 저장소."""

from __future__ import annotations

import hashlib
import json
import sqlite3
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

from ..data.models import LearningEvent, utc_timestamp


class DuplicateEventError(ValueError):
    """이미 등록된 이벤트 ID를 다시 사용했습니다."""


class CandidateBudgetExhausted(ValueError):
    """허용된 고유 연구 후보 수를 모두 사용했습니다."""


class LearningStore:
    """학습 이벤트와 연구 후보 예산을 영구 저장합니다."""

    def __init__(
        self,
        database_path: str | Path,
        candidate_budget: int = 100,
        *,
        budget_approval_reference: str | None = None,
    ) -> None:
        if candidate_budget <= 0:
            raise ValueError("후보 예산은 1 이상이어야 합니다.")
        if candidate_budget > 100 and not (budget_approval_reference and budget_approval_reference.strip()):
            raise ValueError("최초 100개를 넘는 연구 예산은 승인 기록을 연결하기 전까지 설정할 수 없습니다.")
        self.database_path = Path(database_path)
        self.candidate_budget = candidate_budget
        self.database_path.parent.mkdir(parents=True, exist_ok=True)
        self._initialize()

    def _connect(self) -> sqlite3.Connection:
        connection = sqlite3.connect(self.database_path, timeout=30, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection

    def _initialize(self) -> None:
        with self._connect() as connection:
            connection.execute("PRAGMA journal_mode = WAL")
            connection.executescript(
                """
                CREATE TABLE IF NOT EXISTS learning_events (
                    event_id TEXT PRIMARY KEY,
                    event_type TEXT NOT NULL,
                    event_at_utc TEXT NOT NULL,
                    available_at_utc TEXT NOT NULL,
                    label_end_at_utc TEXT,
                    data_partition TEXT NOT NULL CHECK(data_partition IN ('development', 'model_selection', 'locked')),
                    source_mode TEXT NOT NULL CHECK(source_mode IN ('RESEARCH', 'PAPER', 'SHADOW', 'LIVE')),
                    payload_json TEXT NOT NULL,
                    content_sha256 TEXT NOT NULL,
                    created_at_utc TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_events_available
                    ON learning_events(available_at_utc, data_partition);
                CREATE TABLE IF NOT EXISTS research_candidates (
                    candidate_id TEXT PRIMARY KEY,
                    hypothesis_sha256 TEXT NOT NULL UNIQUE,
                    registered_at_utc TEXT NOT NULL,
                    metadata_json TEXT NOT NULL,
                    status TEXT NOT NULL DEFAULT 'REGISTERED'
                );
                CREATE TRIGGER IF NOT EXISTS learning_events_no_update
                BEFORE UPDATE ON learning_events
                BEGIN SELECT RAISE(ABORT, '학습 이벤트는 수정할 수 없습니다. 정정 이벤트를 추가하세요.'); END;
                CREATE TRIGGER IF NOT EXISTS learning_events_no_delete
                BEFORE DELETE ON learning_events
                BEGIN SELECT RAISE(ABORT, '학습 이벤트는 삭제할 수 없습니다. 정정 이벤트를 추가하세요.'); END;
                CREATE TRIGGER IF NOT EXISTS research_candidates_no_update
                BEFORE UPDATE ON research_candidates
                BEGIN SELECT RAISE(ABORT, '등록된 연구 후보는 수정할 수 없습니다. 새 후보 ID와 예산 등록을 사용하세요.'); END;
                CREATE TRIGGER IF NOT EXISTS research_candidates_no_delete
                BEFORE DELETE ON research_candidates
                BEGIN SELECT RAISE(ABORT, '연구 후보 기록은 삭제할 수 없습니다. 등록된 예산 이력을 보존하세요.'); END;
                """
            )

    @staticmethod
    def _canonical_json(value: Any) -> str:
        return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"), allow_nan=False)

    def append_event(self, event: LearningEvent, *, idempotent: bool = False) -> str:
        normalized = event.normalized()
        payload_json = self._canonical_json(normalized.payload)
        content = {
            "event_id": normalized.event_id,
            "event_type": normalized.event_type,
            "event_at_utc": normalized.event_at_utc,
            "available_at_utc": normalized.available_at_utc,
            "label_end_at_utc": normalized.label_end_at_utc,
            "data_partition": normalized.data_partition,
            "source_mode": normalized.source_mode,
            "payload": json.loads(payload_json),
        }
        digest = hashlib.sha256(self._canonical_json(content).encode("utf-8")).hexdigest()
        try:
            with self._connect() as connection:
                connection.execute(
                    """INSERT INTO learning_events (
                        event_id, event_type, event_at_utc, available_at_utc, label_end_at_utc,
                        data_partition, source_mode, payload_json, content_sha256, created_at_utc
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)""",
                    (
                        normalized.event_id,
                        normalized.event_type,
                        normalized.event_at_utc,
                        normalized.available_at_utc,
                        normalized.label_end_at_utc,
                        normalized.data_partition,
                        normalized.source_mode,
                        payload_json,
                        digest,
                        utc_timestamp(datetime.now(timezone.utc)),
                    ),
                )
        except sqlite3.IntegrityError as error:
            if "learning_events.event_id" in str(error):
                if idempotent:
                    with self._connect() as connection:
                        existing = connection.execute("SELECT content_sha256 FROM learning_events WHERE event_id=?", (normalized.event_id,)).fetchone()
                    if existing and existing[0] == digest:
                        return digest
                raise DuplicateEventError(f"이미 존재하는 이벤트 ID입니다: {normalized.event_id}") from error
            raise
        return digest

    def events_available_as_of(
        self,
        as_of_utc: str,
        *,
        partition: str | None = None,
        include_locked: bool = False,
        require_matured_label: bool = False,
    ) -> list[dict[str, Any]]:
        """시점까지 이용 가능했던 이벤트만 반환하며 잠금 구간은 기본 제외합니다."""
        cutoff = utc_timestamp(as_of_utc)
        if partition is not None and partition not in {"development", "model_selection", "locked"}:
            raise ValueError(f"지원하지 않는 데이터 구간입니다: {partition}")
        if partition == "locked" and not include_locked:
            raise ValueError("잠금 검증 데이터는 명시적으로 include_locked=True를 지정해야 검색할 수 있습니다.")
        clauses = ["available_at_utc <= ?"]
        params: list[Any] = [cutoff]
        if partition:
            clauses.append("data_partition = ?")
            params.append(partition)
        elif not include_locked:
            clauses.append("data_partition != 'locked'")
        if require_matured_label:
            clauses.append("label_end_at_utc IS NOT NULL AND label_end_at_utc <= ?")
            params.append(cutoff)
        with self._connect() as connection:
            rows = connection.execute(
                "SELECT * FROM learning_events WHERE " + " AND ".join(clauses) + " ORDER BY available_at_utc, event_id",
                params,
            ).fetchall()
        return [
            {
                **dict(row),
                "payload": json.loads(row["payload_json"]),
            }
            for row in rows
        ]

    def register_candidate(self, candidate_id: str, hypothesis_sha256: str, metadata: dict[str, Any]) -> bool:
        """새 가설만 한 번 예산에 등록합니다. 중복은 예산을 소비하지 않습니다."""
        if not candidate_id.strip() or not hypothesis_sha256.strip():
            raise ValueError("candidate_id와 hypothesis_sha256는 비어 있을 수 없습니다.")
        if len(hypothesis_sha256) != 64 or any(character not in "0123456789abcdef" for character in hypothesis_sha256.lower()):
            raise ValueError("hypothesis_sha256는 64자리 SHA-256 16진수여야 합니다.")
        hypothesis_sha256 = hypothesis_sha256.lower()
        metadata_json = self._canonical_json(metadata)
        with self._connect() as connection:
            connection.execute("BEGIN IMMEDIATE")
            count = connection.execute("SELECT COUNT(*) FROM research_candidates").fetchone()[0]
            existing = connection.execute(
                "SELECT 1 FROM research_candidates WHERE candidate_id = ? OR hypothesis_sha256 = ?",
                (candidate_id, hypothesis_sha256),
            ).fetchone()
            if existing:
                connection.rollback()
                return False
            if count >= self.candidate_budget:
                connection.rollback()
                raise CandidateBudgetExhausted(
                    f"고유 후보 예산 {self.candidate_budget}개를 모두 사용했습니다. 추가 예산 승인 전에는 등록할 수 없습니다."
                )
            connection.execute(
                "INSERT INTO research_candidates(candidate_id, hypothesis_sha256, registered_at_utc, metadata_json) VALUES (?, ?, ?, ?)",
                (candidate_id, hypothesis_sha256, utc_timestamp(datetime.now(timezone.utc)), metadata_json),
            )
            connection.commit()
            return True

    def candidate_budget_status(self) -> dict[str, int]:
        with self._connect() as connection:
            used = connection.execute("SELECT COUNT(*) FROM research_candidates").fetchone()[0]
        return {"limit": self.candidate_budget, "used": used, "remaining": max(0, self.candidate_budget - used)}

    def reserve_candidate(self, candidate_id, hypothesis_sha256, metadata):
        """같은 후보의 재시도는 허용하고, ID나 가설의 재사용 충돌은 거부합니다."""
        if self.register_candidate(candidate_id, hypothesis_sha256, metadata):
            return
        with self._connect() as conn:
            row = conn.execute("SELECT hypothesis_sha256 FROM research_candidates WHERE candidate_id=?", (candidate_id,)).fetchone()
        if row is None or row[0] != hypothesis_sha256:
            raise ValueError("후보 ID 또는 가설이 기존 원장과 충돌합니다.")

    def record_decision(self, event_id, at, *, partition, payload):
        if not payload.get("symbol") or payload.get("action") not in {"BUY", "SELL", "HOLD", "NO_TRADE"}:
            raise ValueError("판단에는 종목과 유효한 행동이 필요합니다.")
        if utc_timestamp(payload["source_available_at_utc"]) > utc_timestamp(at):
            raise ValueError("판단 이후에 공개된 정보를 사용할 수 없습니다.")
        return self.append_event(LearningEvent(event_id, "decision", at, at, partition, "RESEARCH", payload), idempotent=True)

    def record_outcome(self, event_id, decision_id, at, *, payload):
        with self._connect() as connection:
            decision = connection.execute("SELECT * FROM learning_events WHERE event_id=? AND event_type='decision'", (decision_id,)).fetchone()
        if decision is None or utc_timestamp(at) < decision["available_at_utc"]:
            raise ValueError("결과 시각 이전의 원본 판단이 필요합니다.")
        status = payload.get("label_status")
        if status not in {"PENDING", "FINAL", "UNAVAILABLE"}:
            raise ValueError("결과 라벨 상태를 확인하세요.")
        return self.append_event(LearningEvent(event_id, "outcome", at, at, decision["data_partition"],
                                              decision["source_mode"], {**payload, "decision_id": decision_id},
                                              at if status == "FINAL" else None), idempotent=True)

    def candidate_status(self, candidate_id, as_of_utc):
        with self._connect() as connection:
            row = connection.execute(
                "SELECT payload_json FROM learning_events WHERE event_type='candidate_evaluation' "
                "AND json_extract(payload_json,'$.candidate_id')=? AND available_at_utc<=? "
                "AND data_partition!='locked' ORDER BY available_at_utc DESC,event_id DESC LIMIT 1",
                (candidate_id, utc_timestamp(as_of_utc))).fetchone()
            if row:
                return json.loads(row[0])["status"]
            registered = connection.execute("SELECT 1 FROM research_candidates WHERE candidate_id=? AND registered_at_utc<=?",
                                            (candidate_id, utc_timestamp(as_of_utc))).fetchone()
            return "REGISTERED" if registered else None
