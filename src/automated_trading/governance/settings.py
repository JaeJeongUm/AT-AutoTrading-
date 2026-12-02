"""프로젝트 설정을 읽고 위험한 초기 상태를 차단합니다."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import yaml


class ConfigurationError(ValueError):
    """설정 누락 또는 안전하지 않은 실행 설정입니다."""


def load_yaml_mapping(path: str | Path) -> dict[str, Any]:
    source = Path(path)
    try:
        with source.open("r", encoding="utf-8") as config_file:
            loaded = yaml.safe_load(config_file)
    except FileNotFoundError as error:
        raise ConfigurationError(f"설정 파일을 찾을 수 없습니다: {source}") from error
    except yaml.YAMLError as error:
        raise ConfigurationError(f"YAML 형식이 올바르지 않습니다: {source}") from error
    if not isinstance(loaded, dict):
        raise ConfigurationError(f"설정 파일 최상위 값은 매핑이어야 합니다: {source}")
    return loaded


def load_project_settings(root: str | Path) -> dict[str, dict[str, Any]]:
    project_root = Path(root)
    research = load_yaml_mapping(project_root / "config" / "research.yaml")
    validation = load_yaml_mapping(project_root / "config" / "validation.yaml")
    runtime = load_yaml_mapping(project_root / "config" / "runtime.yaml")
    research_settings = research.get("research", {})
    candidate_budget = int(research_settings.get("candidate_budget", 0))
    if candidate_budget <= 0:
        raise ConfigurationError("연구 후보 예산은 1 이상이어야 합니다.")
    if candidate_budget > 100 and not research_settings.get("candidate_budget_approval_reference"):
        raise ConfigurationError("최초 100개를 넘는 연구 예산에는 승인 기록이 필요합니다.")
    if runtime.get("mode") not in {"RESEARCH", "PAPER", "SHADOW", "LIVE"}:
        raise ConfigurationError("실행 모드가 올바르지 않습니다.")
    if runtime.get("mode") == "LIVE" or runtime.get("live_enabled") or runtime.get("order_submission_enabled"):
        raise ConfigurationError("실전 모드/주문 전송은 이 초기 빌드에서 비활성입니다.")
    return {"research": research, "validation": validation, "runtime": runtime}
