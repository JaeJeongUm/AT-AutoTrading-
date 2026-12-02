"""필요한 자격 증명을 한곳에 선언하고 환경변수에서만 읽습니다.

이 모듈은 **이름만** 선언합니다. 실제 키 값은 이 파일이나 저장소의 어떤 파일에도
저장하지 않습니다. 값은 다음 두 곳에서만 읽습니다.

1. 운영체제 환경변수
2. 프로젝트 루트의 `.env` 파일 (``.gitignore`` 대상이므로 커밋되지 않습니다)

같은 이름이 두 곳에 있으면 환경변수가 우선합니다. 자동화 환경에서 파일을 고치지 않고
값을 덮어쓸 수 있도록 한 순서입니다.

키가 설정되지 않아도 import와 테스트는 실패하지 않습니다. 실제 외부 호출 직전에
:meth:`CredentialStore.require` 로만 확인합니다. 덕분에 키 없이도 나머지 기능을
개발하고 검증할 수 있습니다.

상태를 출력할 때는 설정 여부와 출처만 보여주고 값이나 값의 일부, 길이는 노출하지
않습니다.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping

ENV_FILE_NAME = ".env"
ENV_TEMPLATE_NAME = ".env.example"

SOURCE_ENVIRON = "환경변수"
SOURCE_ENV_FILE = ".env 파일"
SOURCE_MISSING = "미설정"

_NAME_PATTERN = re.compile(r"[A-Za-z_][A-Za-z0-9_]*")


class CredentialError(ValueError):
    """자격 증명 선언 또는 `.env` 파일 형식 문제입니다."""


class MissingCredentialError(CredentialError):
    """필요한 자격 증명이 설정되지 않았습니다."""

    def __init__(self, missing: Iterable[str]) -> None:
        self.missing = tuple(missing)
        super().__init__(_missing_message(self.missing))


@dataclass(frozen=True)
class CredentialSpec:
    """자격 증명 한 건의 선언입니다. 값은 담지 않습니다."""

    name: str
    group: str
    purpose: str
    required_for: str
    secret: bool = True
    optional: bool = False


@dataclass(frozen=True)
class CredentialStatus:
    """설정 여부만 담은 상태입니다. 값은 담지 않습니다."""

    spec: CredentialSpec
    configured: bool
    source: str


# 이 프로젝트가 실제로 사용하거나 사용할 예정인 자격 증명 선언입니다.
# 아직 도입하지 않은 외부 서비스의 키는 임의로 추가하지 않습니다. 새 공급자를
# 연동할 때 이 목록에 한 줄을 더하고 `.env.example`을 다시 생성합니다.
CREDENTIAL_REGISTRY: tuple[CredentialSpec, ...] = (
    CredentialSpec(
        name="APCA_API_KEY_ID",
        group="alpaca",
        purpose="Alpaca 과거 시세 조회용 API 키 ID",
        required_for="download-alpaca 명령의 과거 봉 수집",
    ),
    CredentialSpec(
        name="APCA_API_SECRET_KEY",
        group="alpaca",
        purpose="Alpaca 과거 시세 조회용 API 비밀키",
        required_for="download-alpaca 명령의 과거 봉 수집",
    ),
    CredentialSpec(
        name="KIS_APP_KEY",
        group="kis",
        purpose="한국투자증권 Open API 앱 키",
        required_for="증권사 연동 (아직 구현하지 않았습니다)",
        optional=True,
    ),
    CredentialSpec(
        name="KIS_APP_SECRET",
        group="kis",
        purpose="한국투자증권 Open API 앱 비밀키",
        required_for="증권사 연동 (아직 구현하지 않았습니다)",
        optional=True,
    ),
    CredentialSpec(
        name="KIS_ACCOUNT_NUMBER",
        group="kis",
        purpose="한국투자증권 계좌번호",
        required_for="증권사 연동 (아직 구현하지 않았습니다)",
        optional=True,
    ),
)

GROUP_DESCRIPTIONS: Mapping[str, str] = {
    "alpaca": "Alpaca 무료 데이터 플랜 (과거 시세 조회 전용, 주문 API 사용 안 함)",
    "kis": "한국투자증권 Open API (연동 미구현, 값이 없어도 현재 기능은 동작합니다)",
}


def _missing_message(missing: tuple[str, ...]) -> str:
    names = ", ".join(missing)
    return (
        f"다음 자격 증명이 설정되지 않았습니다: {names}\n"
        "설정 방법 중 하나를 선택합니다.\n"
        f"  1) 프로젝트 루트에 {ENV_FILE_NAME} 파일을 만들고 `이름=값` 형태로 입력합니다.\n"
        f"     {ENV_FILE_NAME}는 .gitignore 대상이라 커밋되지 않습니다.\n"
        "     템플릿 생성: python -m automated_trading credentials --write-template\n"
        "  2) 또는 운영체제 환경변수로 설정합니다.\n"
        "현재 설정 상태 확인: python -m automated_trading credentials"
    )


def registry_names() -> tuple[str, ...]:
    """선언된 자격 증명 이름을 선언 순서대로 돌려줍니다."""
    return tuple(spec.name for spec in CREDENTIAL_REGISTRY)


def find_spec(name: str) -> CredentialSpec | None:
    for spec in CREDENTIAL_REGISTRY:
        if spec.name == name:
            return spec
    return None


def parse_env_text(text: str) -> dict[str, str]:
    """`.env` 내용을 이름/값 매핑으로 바꿉니다.

    `#`으로 시작하는 줄과 빈 줄은 건너뜁니다. `export 이름=값` 형태도 허용합니다.
    값 전체를 감싼 따옴표 한 쌍은 제거합니다. 그 외에는 `=` 뒤의 내용을 그대로
    값으로 사용합니다. 비밀값에 `#`이 포함될 수 있어 줄 끝 주석을 임의로 자르지
    않습니다.

    형식 오류는 줄 번호만 알리고 해당 줄의 내용을 메시지에 넣지 않습니다.
    """
    values: dict[str, str] = {}
    for number, raw_line in enumerate(text.splitlines(), start=1):
        line = raw_line.lstrip("﻿").strip()
        if not line or line.startswith("#"):
            continue
        if line.startswith("export ") or line.startswith("set "):
            line = line.split(" ", 1)[1].lstrip()
        name, separator, value = line.partition("=")
        name = name.strip()
        if not separator:
            raise CredentialError(
                f"{ENV_FILE_NAME} {number}행의 형식이 올바르지 않습니다. `이름=값` 형태로 적습니다."
            )
        if not _NAME_PATTERN.fullmatch(name):
            raise CredentialError(
                f"{ENV_FILE_NAME} {number}행의 변수 이름이 올바르지 않습니다. "
                "영문자 또는 밑줄로 시작하고 영문자·숫자·밑줄만 사용합니다."
            )
        values[name] = _strip_wrapping_quotes(value.strip())
    return values


def _strip_wrapping_quotes(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
        return value[1:-1]
    return value


def read_env_file(root: str | Path) -> dict[str, str]:
    """프로젝트 루트의 `.env`를 읽습니다. 파일이 없으면 빈 매핑을 돌려줍니다."""
    path = Path(root) / ENV_FILE_NAME
    try:
        text = path.read_text(encoding="utf-8-sig")
    except FileNotFoundError:
        return {}
    except OSError as error:
        raise CredentialError(f"{ENV_FILE_NAME} 파일을 읽을 수 없습니다: {error}") from error
    return parse_env_text(text)


class CredentialStore:
    """환경변수와 `.env`에서 자격 증명을 조회합니다.

    테스트에서는 `environ`과 `env_file_values`를 직접 넣어 실제 환경을 바꾸지 않고
    동작을 확인할 수 있습니다.
    """

    def __init__(
        self,
        root: str | Path | None = None,
        *,
        environ: Mapping[str, str] | None = None,
        env_file_values: Mapping[str, str] | None = None,
        read_env: bool = True,
    ) -> None:
        self.root = Path(root) if root is not None else None
        self._environ = dict(os.environ if environ is None else environ)
        if env_file_values is not None:
            self._env_file = dict(env_file_values)
        elif read_env and self.root is not None:
            self._env_file = read_env_file(self.root)
        else:
            self._env_file = {}

    def get(self, name: str) -> str | None:
        """설정된 값을 돌려주고, 없거나 빈 값이면 None을 돌려줍니다."""
        for source in (self._environ, self._env_file):
            value = source.get(name)
            if value is not None and value.strip():
                return value.strip()
        return None

    def source(self, name: str) -> str:
        """값의 출처를 돌려줍니다. 값 자체는 돌려주지 않습니다."""
        value = self._environ.get(name)
        if value is not None and value.strip():
            return SOURCE_ENVIRON
        value = self._env_file.get(name)
        if value is not None and value.strip():
            return SOURCE_ENV_FILE
        return SOURCE_MISSING

    def is_configured(self, name: str) -> bool:
        return self.get(name) is not None

    def missing(self, names: Iterable[str]) -> tuple[str, ...]:
        return tuple(name for name in names if not self.is_configured(name))

    def require(self, *names: str) -> dict[str, str]:
        """주어진 이름의 값을 모두 돌려주거나, 하나라도 없으면 예외를 냅니다."""
        if not names:
            raise CredentialError("확인할 자격 증명 이름을 하나 이상 지정해야 합니다.")
        absent = self.missing(names)
        if absent:
            raise MissingCredentialError(absent)
        return {name: value for name in names if (value := self.get(name)) is not None}

    def group_names(self, group: str) -> tuple[str, ...]:
        names = tuple(spec.name for spec in CREDENTIAL_REGISTRY if spec.group == group)
        if not names:
            raise CredentialError(f"선언되지 않은 자격 증명 그룹입니다: {group}")
        return names

    def require_group(self, group: str) -> dict[str, str]:
        """그룹에 선언된 자격 증명을 모두 확인합니다."""
        return self.require(*self.group_names(group))

    def statuses(self) -> list[CredentialStatus]:
        """선언된 모든 자격 증명의 설정 여부를 돌려줍니다. 값은 포함하지 않습니다."""
        return [
            CredentialStatus(
                spec=spec,
                configured=self.is_configured(spec.name),
                source=self.source(spec.name),
            )
            for spec in CREDENTIAL_REGISTRY
        ]


def render_status_lines(statuses: Iterable[CredentialStatus]) -> list[str]:
    """사람이 읽을 상태 줄을 만듭니다. 값과 값의 길이를 넣지 않습니다."""
    lines: list[str] = []
    grouped: dict[str, list[CredentialStatus]] = {}
    for status in statuses:
        grouped.setdefault(status.spec.group, []).append(status)
    for group, items in grouped.items():
        description = GROUP_DESCRIPTIONS.get(group, group)
        lines.append(f"[{group}] {description}")
        for status in items:
            mark = "설정됨" if status.configured else "미설정"
            tag = " (선택)" if status.spec.optional else ""
            lines.append(f"  - {status.spec.name}{tag}: {mark} / 출처: {status.source}")
            lines.append(f"      용도: {status.spec.purpose}")
            lines.append(f"      필요 시점: {status.spec.required_for}")
        lines.append("")
    return lines


def build_env_template(*, example: bool = False) -> str:
    """선언된 자격 증명으로 `.env` 템플릿 내용을 만듭니다. 값은 비워 둡니다.

    `example=True`는 저장소에 커밋되는 `.env.example` 용 머리말을 사용합니다.
    두 파일의 변수 목록은 항상 이 레지스트리에서 생성되므로 서로 어긋나지 않습니다.
    """
    if example:
        lines = [
            "# 이 파일은 필요한 변수 이름을 보여주는 예시이며 커밋됩니다.",
            "# 실제 자격 증명은 절대 이 파일에 넣지 않습니다.",
            f"# 사용법: 이 파일을 {ENV_FILE_NAME}로 복사한 뒤 값을 채웁니다.",
            f"#         또는 `python -m automated_trading credentials --write-template`로 {ENV_FILE_NAME}를 만듭니다.",
            f"# {ENV_FILE_NAME}는 .gitignore 대상이라 커밋되지 않습니다.",
            "# 이 목록은 src/automated_trading/governance/credentials.py의 선언에서 생성됩니다.",
            "# 데이터는 개인·비상업적 연구로만 사용하고 외부에 재배포하지 않습니다.",
            "",
        ]
    else:
        lines = [
            "# 이 파일에는 실제 자격 증명을 넣습니다. 절대 커밋하지 않습니다.",
            "# .gitignore가 .env를 제외하지만, 커밋 전 `git status`로 다시 확인합니다.",
            "# 값은 `이름=값` 형태로 적습니다. 따옴표는 필요할 때만 사용합니다.",
            "# 값에 `#`이 있어도 줄 끝 주석으로 잘리지 않습니다.",
            "# 비워 두면 미설정으로 처리되며, 해당 기능을 실행할 때만 오류가 납니다.",
            "# 데이터는 개인·비상업적 연구로만 사용하고 외부에 재배포하지 않습니다.",
            "",
        ]
    for group, description in GROUP_DESCRIPTIONS.items():
        specs = [spec for spec in CREDENTIAL_REGISTRY if spec.group == group]
        if not specs:
            continue
        lines.append(f"# === {group}: {description} ===")
        for spec in specs:
            suffix = " (선택)" if spec.optional else " (필수)"
            lines.append(f"# {spec.purpose}{suffix}")
            lines.append(f"# 필요 시점: {spec.required_for}")
            lines.append(f"{spec.name}=")
        lines.append("")
    return "\n".join(lines)


def write_env_template(root: str | Path, *, overwrite: bool = False) -> Path:
    """`.env` 템플릿을 만듭니다. 기존 파일은 기본적으로 덮어쓰지 않습니다.

    기존 `.env`에는 사용자의 실제 키가 들어 있을 수 있어, 덮어쓰기는 호출자가
    `overwrite=True`로 명시해야 합니다.
    """
    path = Path(root) / ENV_FILE_NAME
    try:
        with path.open("w" if overwrite else "x", encoding="utf-8", newline="\n") as destination:
            destination.write(build_env_template())
    except FileExistsError as error:
        raise CredentialError(
            f"{ENV_FILE_NAME} 파일이 이미 있어 덮어쓰지 않았습니다: {path}\n"
            "기존 값을 유지하려면 파일을 직접 편집합니다. "
            "새로 만들려면 먼저 기존 파일을 다른 이름으로 옮깁니다."
        ) from error
    return path


def default_store(root: str | Path | None = None) -> CredentialStore:
    """프로젝트 루트를 기준으로 기본 저장소를 만듭니다."""
    return CredentialStore(Path.cwd() if root is None else root)
