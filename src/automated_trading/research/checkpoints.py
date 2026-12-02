"""프로세스 중단 시에도 손상되지 않는 원자적 체크포인트."""

from __future__ import annotations

import json
import os
import tempfile
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any


def save_checkpoint(path: str | Path, state: dict[str, Any]) -> None:
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    document = {
        "schema_version": 1,
        "saved_at_utc": datetime.now(timezone.utc).isoformat().replace("+00:00", "Z"),
        "state": state,
    }
    payload = json.dumps(document, ensure_ascii=False, sort_keys=True, indent=2, allow_nan=False) + "\n"
    temporary_path: str | None = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="\n", dir=destination.parent,
            prefix=f".{destination.name}.", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = temporary.name
            temporary.write(payload)
            temporary.flush()
            os.fsync(temporary.fileno())
        # Windows에서 파일을 잠깐 열어 둔 읽기 프로세스가 있으면 원자 교체를 다시 시도합니다.
        for attempt in range(6):
            try:
                os.replace(temporary_path, destination)
                break
            except PermissionError as error:
                if getattr(error, "winerror", None) not in {5, 32, 33} or attempt == 5:
                    raise
                time.sleep(0.02 * 2 ** attempt)
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)


def load_checkpoint(path: str | Path) -> dict[str, Any]:
    with Path(path).open("r", encoding="utf-8") as checkpoint_file:
        document = json.load(checkpoint_file)
    if not isinstance(document, dict) or document.get("schema_version") != 1 or not isinstance(document.get("state"), dict):
        raise ValueError("체크포인트 스키마가 올바르지 않습니다.")
    return document
