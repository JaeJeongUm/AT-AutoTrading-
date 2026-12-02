"""활성 릴리스 상태를 fail-closed 방식으로 확인합니다."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any


def active_release_status(manifest_path: str | Path) -> dict[str, Any]:
    source = Path(manifest_path)
    if not source.exists():
        return {"status": "UNINITIALIZED", "active_release_id": None, "trading_allowed": False, "reason": "활성 릴리스 매니페스트가 없습니다."}
    try:
        with source.open("r", encoding="utf-8") as manifest_file:
            manifest = json.load(manifest_file)
    except (OSError, UnicodeError, json.JSONDecodeError) as error:
        return {"status": "BLOCKED", "active_release_id": None, "trading_allowed": False, "reason": f"매니페스트를 읽을 수 없습니다: {error}"}
    if not isinstance(manifest, dict):
        # 최상위 값이 리스트·문자열·숫자여도 예외로 끝나지 않고 차단 상태로 보고합니다.
        return {"status": "BLOCKED", "active_release_id": None, "trading_allowed": False, "reason": "매니페스트 최상위 값이 매핑이 아닙니다."}
    state = manifest.get("status")
    release_id = manifest.get("active_release_id")
    # 이 단계에서는 릴리스 해시 검증과 사용자 승격 절차가 구현되지 않았습니다.
    # 따라서 파일에 LIVE/ACTIVE가 적혀 있어도 실행 허용으로 간주하지 않습니다.
    return {
        "status": state if state == "UNINITIALIZED" else "NOT_VERIFIED",
        "active_release_id": release_id,
        "trading_allowed": False,
        "reason": "초기 버전은 릴리스 검증 및 실전 실행을 지원하지 않습니다.",
    }
