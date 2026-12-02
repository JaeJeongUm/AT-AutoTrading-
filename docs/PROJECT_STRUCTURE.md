# 프로젝트 폴더 구조

이 프로젝트는 웹 CRUD 서비스가 아니라 데이터 수집, 과거 백테스트, 연구 기록, 안전 정책을 함께 제공하는 Python 애플리케이션입니다. 따라서 MVC보다 **도메인 기능별 모듈형 모놀리스**를 사용합니다. 하나의 설치·실행 단위를 유지하면서 기능 경계를 패키지로 나눕니다.

## 소스 코드 구조

```text
src/automated_trading/
├── data/                    # 시장 데이터 계약, CSV 등록, Alpaca 수집
│   ├── models.py
│   ├── market_data.py
│   ├── data_catalog.py
│   └── alpaca_data.py
├── backtest/                # 롱 전용 시뮬레이션과 실행 산출물
│   ├── engine.py
│   └── runs.py
├── research/                # 시계열 검증, 학습 원장, 일지·체크포인트
│   ├── temporal_validation.py
│   ├── learning_store.py
│   ├── journals.py
│   └── checkpoints.py
├── governance/              # 설정, 자격 증명, 릴리스·실행 안전 정책
│   ├── credentials.py
│   ├── settings.py
│   └── release.py
├── interfaces/              # 사용자 입력/출력 경계
│   └── cli.py
├── __init__.py
└── __main__.py

dashboard/                   # 반응형 브라우저 대시보드
tests/                       # 기능 경계별 자동 검사
```

## 패키지 책임과 의존 방향

| 패키지 | 책임 | 허용하는 주요 의존 |
|---|---|---|
| `data` | OHLCV 계약과 시점·가격 무결성, CSV 등록, 외부 데이터 수집 | `governance.credentials`는 외부 수집 시 비밀값 읽기에만 사용 |
| `backtest` | 신호 검증, 체결 대리모형, 비용·현금 회계, 실행별 산출물 | `data` |
| `research` | 시간 분할·purge, 학습 이벤트, 일지, 재개 체크포인트 | `data`의 시간 정규화 모델 |
| `governance` | 설정값 검증, 비밀값 상태, 안전한 릴리스 상태 | 표준 라이브러리 및 설정 라이브러리 |
| `interfaces` | CLI 인자·출력과 각 기능 연결 | 위 패키지 전체; 정책이나 회계를 직접 재구현하지 않음 |
| `dashboard` | 백테스트 결과를 사람이 보는 화면으로 표현 | 로컬 읽기 전용 결과 API와 조작용 예시 화면 |

하위 기능에서 `interfaces`를 역참조하지 않습니다. 기능 간 순환 import를 만들지 않으며, 수수료·체결·위험 정책을 CLI나 화면에 중복 구현하지 않습니다. 새 기능이 필요할 때는 해당 도메인 패키지에 구현하고 `interfaces`에서 호출합니다.

## MVC 및 AI 폴더 선택

- **MVC는 현재 적용하지 않습니다.** MVC의 Controller/Model/View 분리는 서버가 요청을 받아 화면이나 응답을 만드는 웹 애플리케이션에 유용합니다. 현재 Python 코드는 CLI 중심이고 대시보드는 정적 웹 파일이므로, 소스에 비어 있는 `controllers/`, `views/`, `models/` 계층을 추가하면 책임이 오히려 중복됩니다.
- **별도 `ai/` 폴더도 아직 만들지 않습니다.** LLM/AI 기반 실제 기능은 구현되어 있지 않고 메타프롬프트의 역할 정의만 있습니다. 나중에 필요해지면 우선 `research/` 안에 설명·가설 생성만 담당하는 기능을 추가하고, 공급자 연결 코드는 `data/`와 분리된 adapter 경계에 둡니다. 모델이 손익·주문을 직접 계산하거나 실전 주문을 실행하는 권한은 주지 않습니다.
- 추후 HTTP 백엔드가 생기면 `interfaces/http/`에 라우트와 요청 처리를 두고, HTML 템플릿을 서버 렌더링할 필요가 생긴 경우에만 웹 MVC 요소를 도입합니다.

## 저장소 최상위 구조

| 경로 | 책임 | 관리 기준 |
|---|---|---|
| `src/automated_trading/` | 설치 가능한 Python 코드 | 기능별 패키지 분리, 새 import 경로를 사용 |
| `tests/` | 기능 및 안전 경계 검사 | 관련 패키지와 같은 책임별로 파일 구분 |
| `config/` | 연구·검증·실행 설정 | 확인 전 가정은 미확정으로 표시, 비밀정보 금지 |
| `data/` | 원본 자료와 데이터 등록부 | `raw/` 원본은 변경 금지, 생성 자료는 Git 제외 |
| `learning_data/` | 로컬 학습 원장·DB·운영 기록 | 개인정보/실행 자료로 Git 추적 금지 |
| `strategy_management/` | 현재·후보 전략과 릴리스 기록 | 검증 전 활성화·성과 주장 금지 |
| `reports/`, `logs/`, `checkpoints/` | 연구 결과 및 실행 중 생성물 | 템플릿과 정책 문서 외 생성 결과는 Git 제외 |
| `dashboard/` | 브라우저 대시보드 | 저장된 엔진 결과와 예시 화면. 실계좌 미연결 |
| `docs/`, `metaPrompt/` | 한국어 안내/결정 문서, 상위 요구사항 원문 | 메타프롬프트 원문은 보존 |
| `.agents/skills/`, `.codex/skills/` | 저장소 전용 스킬 | Codex 전역 설치와 분리 |

## 메타프롬프트 §9 경로 대응

아래 패키지명은 `src/automated_trading/` 기준입니다. 예정 기능은 구현 시 해당 책임 안에서 분리합니다.

| §9 기능 | 현재 위치와 구현 범위 |
|---|---|
| indicators, scanners, strategies, regime, models, agents, opportunity | 전략 신호·후보 생성은 `research/` 예정. 현재 시뮬레이터는 호출자가 만든 신호를 받음 |
| execution, portfolio, backtest | 연구용 체결·현금·포지션 계산은 `backtest/engine.py`, 실행 기록과 검증은 `backtest/runs.py`. 자본 배분은 백테스트 안에서 검증 예정 |
| risk, governance | 모드·승격 차단과 설정 검증은 `governance/`. 명시한 연구용 매수 한도는 `governance/research_risk.py`에서 검사 |
| broker | 자격 증명 선언은 `governance/credentials.py`. 증권사 연동은 `interfaces/` 경계에 배치 예정. 시세 수집은 `data/` |
| optimizer, failure_analysis, learning | 후보 원장·시간 분리·일지·체크포인트는 `research/`. 최적화와 실패 분석은 후속 작업 |
| main.py, tests | CLI는 `interfaces/cli.py`, 모듈 실행은 `__main__.py`, 검사는 루트 `tests/` |
| config, data, reports, logs, checkpoints | 루트 폴더명을 사용. 백테스트 실행별 파일은 `reports/generated/runs/<run_id>/`에 저장 |
| learning_data, strategy_management | 로컬 학습 자료는 `learning_data/`. 전략 명세는 추적하고 후보·릴리스·주간 최적화·보관·기각 실행 폴더는 Git 제외 |

## 데이터 흐름

1. 외부/사용자 자료를 `data/raw/`에 보존하고 출처·이용조건·범위·SHA-256을 `data/manifest.json`에 등록합니다.
2. `data/`가 형식·시점 무결성을 확인합니다. 등록 개발 자료는 재생 시 원본 해시를 확인하고 `data/cache/market-bars.sqlite3`에 적재·조회합니다.
3. `backtest/`는 명시적으로 전달된 신호와 비용 가정으로 연구 시뮬레이션만 실행합니다.
4. 실행별 결과는 `reports/generated/`에 별도 ID와 해시로 저장하고, `research/`는 학습 이벤트·일지·재개 상태를 기록합니다.
5. `interfaces/dashboard.py`가 해시 및 대사를 통과한 저장 실행을 `dashboard/runs.html`에 제공합니다. `examples/offline/`은 합성 입력이며 로컬 연구 명령은 `research/replay.py`, `research/batch.py`, `research/run_review.py`를 거칩니다.

## 이관 원칙

- 이번 패키지 이동은 Python 소스의 내부 경로만 바꿉니다. CSV, SQLite, JSON 원장, 보고서 디렉터리는 이동하거나 삭제하지 않습니다.
- 저장소 내부에서만 사용하던 import 경로와 CLI 진입점은 새 패키지에 맞춥니다. 공개 배포 API가 아니므로 하위 호환 shim은 만들지 않습니다.
- 문서와 생성 템플릿의 소스 경로도 새 위치로 함께 고칩니다.
- Graphify 산출물 `graphify-out/`은 로컬 탐색 색인으로만 유지하고 Git에 포함하지 않습니다.
