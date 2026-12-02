# 자동매매 연구 시스템

`metaPrompt/AI_Trading_MetaPrompt_v7.md`를 구현 명세로 삼는 한국어 기반의 자동매매 연구 프로젝트입니다. 현재는 안전한 연구 기반을 구축하는 초기 단계입니다.

Python 3.10 이상을 사용합니다. Windows의 정규장 시간대 계산에는 `tzdata`가 필요합니다.
새 대화의 읽기 순서는 [프로젝트 지침](AGENTS.md), 다음 작업은 [작업 인계](HANDOFF.md), 패키지별 책임은 [프로젝트 구조](docs/PROJECT_STRUCTURE.md)를 참고하세요.

## 개발 환경 준비

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install -r requirements.txt
python -m pip install -e .
```

## 실행

프로젝트 루트에서 다음 명령을 실행합니다.

```powershell
automated-trading status
automated-trading init
```

`status`는 설정·후보 예산·활성 릴리스의 안전 상태를 표시합니다. `init`은 연구용 SQLite 저장소와 필요한 데이터/보고서 디렉터리를 준비할 뿐, 외부 API에 접속하거나 주문을 내지 않습니다.

## 대시보드

백테스트는 과거 데이터로 전략 후보를 검증합니다. 모의투자는 현재 시세와 가상 현금으로 운용합니다. 대시보드의 모의투자와 실전 자동매매 화면은 각각의 상태를 표시합니다. [전략 검증과 모의투자 사용법](docs/PAPER_TRADING.md)

프로젝트 루트에서 다음 순서로 합성 자료를 실행합니다. 저장된 실행은 `http://127.0.0.1:8000/runs.html`에서 선택합니다. 대시보드 서버는 루프백 주소에서 읽기 전용으로 동작합니다.

```powershell
$run = automated-trading replay | ConvertFrom-Json
automated-trading verify-run $run.directory
automated-trading record-run $run.directory
automated-trading dashboard
```

대시보드는 반응형 화면이며 백테스트 요약, 가상 현금·포지션, 손익·비용, 매매 이력, 전략 상태, 자산 추이를 보여줍니다. 데이터 공급원, 자격 증명 및 데이터 검증 상태는 상단의 백테스트 예시 표기와 [`docs/MARKET_DATA_PROVIDER.md`](docs/MARKET_DATA_PROVIDER.md)를 확인하세요.

로컬 CSV 재생, 시나리오 필드, 후보 묶음 재개, 비교 방법 및 B1~B10의 검증 범위는 [오프라인 연구 실행](docs/OFFLINE_RESEARCH.md)에 정리했습니다.

Alpaca 무료 플랜만 사용하며 유료 구독·데이터 업그레이드는 하지 않습니다. 현재 수집기는 IEX 피드를 사용합니다. 공식 FAQ에서 설명한 15분보다 오래된 과거 SIP 무료 조회는 API 접근을 확인한 뒤 검토합니다. 공급원·이용조건 선택과 한계는 [`docs/MARKET_DATA_PROVIDER.md`](docs/MARKET_DATA_PROVIDER.md)에 기록했습니다. 무료 IEX 피드는 미국 전체 시장을 대표하지 않으므로 전략 성과 검증용 전수 자료로 간주하지 않습니다.

### 자격 증명 설정

필요한 키 이름은 모두 `src/automated_trading/governance/credentials.py`에 선언되어 있습니다. 값은 환경변수 또는 `.env` 파일에서만 읽으며, 같은 이름이 둘 다 있으면 환경변수가 우선합니다. 키 값은 저장소나 대화에 넣지 않습니다.

어떤 키가 필요한지, 무엇이 설정되었는지 먼저 확인합니다. 이 명령은 값을 출력하지 않고 설정 여부와 출처만 보여줍니다.

```powershell
automated-trading credentials
```

**방법 1 — `.env` 파일에 한꺼번에 입력 (권장).** 템플릿을 만들고 값을 채웁니다. `.env`는 `.gitignore` 대상이라 커밋되지 않으며, 기존 파일이 있으면 덮어쓰지 않습니다.

```powershell
automated-trading credentials --write-template
notepad .env
```

**방법 2 — 현재 PowerShell 세션에만 설정.** 터미널을 닫으면 사라집니다.

```powershell
$env:APCA_API_KEY_ID = "발급한 키 ID"
$env:APCA_API_SECRET_KEY = "발급한 비밀 키"
```

키가 없어도 나머지 기능과 자동화 검사는 정상 동작합니다. 실제 외부 호출이 필요한 명령을 실행할 때만 어떤 키가 빠졌는지 알려주고 중단합니다.

그 다음 데이터를 내려받습니다. `download-alpaca`는 과거자료 GET 요청만 수행하며 주문 API를 호출하지 않습니다. 동일 데이터 ID의 원본은 덮어쓰지 않으므로 다시 수집할 때 새 ID를 사용합니다.

```powershell
automated-trading download-alpaca --symbols AAPL,MSFT --timeframe 5Min --start 2025-01-01 --end 2025-03-31 --dataset-id alpaca-iex-2025q1-5m
```

사용자가 별도로 확보한 UTF-8 CSV는 `data/raw/`에 두고 다음처럼 등록할 수 있습니다. 등록은 네트워크에 접속하지 않으며 라이선스 상태가 `UNCONFIRMED`면 격리 상태로 남습니다.

```powershell
automated-trading register-data --file data/raw/sample.csv --dataset-id sample-2026-01 --provider "공급자명" --license "이용조건명" --license-status UNCONFIRMED --retrieved-at-utc 2026-01-02T00:00:00Z
```

CSV 열 이름과 가격 단위는 [`docs/DATA_SCHEMA.md`](docs/DATA_SCHEMA.md)를 따릅니다. 이 예시는 공급자나 라이선스가 확정되었다는 뜻이 아닙니다.

## 설정과 사용자 확인

- `config/research.yaml`: 메타프롬프트의 제안 연구값. 확인 전에는 가정으로 취급합니다.
- `config/validation.yaml`: 독립 검증 기준. 미확정 값은 `null`로 두어 승격을 막습니다.
- `config/runtime.yaml`: 실행 모드와 안전 설정. 초기 실행은 연구 전용입니다.
- `data/manifest.json`: 데이터 공급원·범위·라이선스·해시를 기록합니다.
- [`docs/MARKET_DATA_PROVIDER.md`](docs/MARKET_DATA_PROVIDER.md): Alpaca 무료 플랜 이용조건·IEX 한계·무료 과거 SIP 확인 계획입니다.
- [`src/automated_trading/data/alpaca_data.py`](src/automated_trading/data/alpaca_data.py): 과거 IEX 자료 페이지 수집, 정규장 필터, 지연 가정 및 불변 CSV 등록을 처리합니다.
- [`docs/DATA_SCHEMA.md`](docs/DATA_SCHEMA.md): 시점별 OHLCV 데이터 계약과 검사 범위입니다.
- [`src/automated_trading/backtest/engine.py`](src/automated_trading/backtest/engine.py): 신호 입력 기반 연구 시뮬레이터입니다. 실제 데이터·확인된 비용·환율 없이는 성과 검증을 하지 않습니다.
- [`src/automated_trading/research/temporal_validation.py`](src/automated_trading/research/temporal_validation.py): 날짜 구간과 라벨 종료를 사용해 개발/선정/잠금 샘플을 분리합니다. 잠금 샘플은 기본적으로 반환하지 않습니다.
- [`src/automated_trading/backtest/runs.py`](src/automated_trading/backtest/runs.py): 시뮬레이션 실행별 산출물과 설정·데이터·코드 해시를 기록하고 사후 변경을 탐지합니다.
- [`src/automated_trading/research/journals.py`](src/automated_trading/research/journals.py): 조정 완료 일일 일지와 잠금 구간을 배제하는 주간 비교 보고서를 한국어로 생성합니다. 실제 이벤트 저장소 연동은 아직 구현 중입니다.
- `strategy_management/ACTIVE_RELEASE.json`: 초기에는 `UNINITIALIZED` 상태입니다.
- `.env.example`: 필요한 환경 변수 이름의 예시만 포함하며 실제 비밀을 넣지 않습니다.

사용자 결정이 필요한 값은 `docs/USER_INPUTS.md`에 순서대로 기록합니다. 사용자는 Alpaca 유료 데이터 구독을 하지 않기로 확정했습니다. 유료 데이터·계좌 접근·실전 주문 및 활성 전략 변경은 별도 명시 승인 전까지 수행하지 않습니다.

## 검사 실행

```powershell
$env:PYTHONPATH = "src"
python -m unittest discover -s tests -v
python -m compileall -q src tests
python -m automated_trading status
```

## 연구 데이터 취급

학습 이벤트는 SQLite에 추가만 가능하도록 기록하고, `available_at_utc` 및 라벨 종료 시각을 기준으로 과거 시점 검색을 제한합니다. 잠금 검증 구간은 기본 검색에서 제외됩니다. 로컬 DB와 시장 원자료는 Git 추적 대상이 아닙니다.

## Graphify 코드 그래프

프로젝트 루트에서 다음 명령으로 코드 색인을 갱신하고 실제 심벌 경로를 확인합니다. 실행기는 PATH와 uv 기본 설치 위치를 차례로 확인합니다. 코드 갱신은 로컬 AST 분석입니다. 새 환경에서는 먼저 `uv tool install --python 3.12 "graphifyy[mcp]==0.9.124"`로 CLI와 MCP 서버를 설치합니다.

```powershell
python .codex/graphify_local.py --version
python .codex/graphify_local.py update .
python .codex/graphify_local.py query "verify_backtest_run"
```

## 프로젝트 전용 MCP

Codex가 이 폴더를 신뢰하면 `.codex/config.toml`에서 Graphify, OpenAI 공식 문서, Context7, Playwright 서버를 읽습니다. 프로젝트 기본 쓰기 범위는 작업공간이며 실제 권한은 실행 중인 호스트 설정에서 확인합니다. 변경한 연결은 새 세션에서 불러옵니다.

Claude Code는 `.mcp.json`에서 같은 버전의 격리 Playwright를 읽습니다. Windows에서 Node.js와 npx가 필요합니다. `claude mcp get playwright`로 연결 상태를 확인합니다. 양쪽에서 위 대시보드 서버를 실행한 뒤 8000번 로컬 주소를 검수합니다.

## Ponytail 코딩 스킬

공식 `DietrichGebert/ponytail` 코어 스킬을 `.codex/skills/ponytail/`에 프로젝트 전용으로 설치하고, 프로젝트 한글 규칙에 맞춰 지침을 번역했습니다. Codex에서 `$ponytail`로 호출할 수 있습니다. 전역 플러그인과 lifecycle hook은 설치하지 않았습니다. 원본 커밋과 MIT 라이선스는 스킬 파일 및 `LICENSE`에 기록되어 있습니다.

## Unslop 화면 디자인 스킬

공식 `heydamir/unslop` 스킬을 `.agents/skills/unslop/`에 설치했습니다. Codex에서 `$unslop`으로 호출할 수 있으며, CC BY 4.0 조건에 따라 원작자와 저장소를 대시보드에 표시합니다.
