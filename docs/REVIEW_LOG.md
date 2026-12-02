# 교차검증 기록

Codex와 Claude Code가 서로의 작업을 검토한 결과를 누적합니다. 작성 규칙은
`AGENTS.md`와 `CLAUDE.md`의 교차검증 절을 따릅니다.

## 검토 대기열

| 대상 | 다음 검토자가 확인할 내용 |
|---|---|
| 시세 SQLite 조회 | 기존 CSV와 재생 결과 일치, 개발 구간 제한, 원본·DB 오류 차단, 실패 시 적재 롤백을 확인 |
| B1 보유 중 분할 | 같은 시각의 분할과 주문 처리 순서, 총원가·평가액 대사, 단주 거부 및 저장된 분할 이력을 재현 |
| B1 체결 가격 기준 | 독립 검토자가 합성 분할 검사로 수정주가 단일 묶음의 등록 허용·체결 차단 및 혼합 CSV 거부를 재현 |
| 도메인 패키지 이동과 B2 | 독립 검토자가 CLI 진입점과 코드 해시 범위, 손상된 실행 매니페스트 차단을 확인 |
| 운영 안전 경계 | 독립 검토자가 손상된 UTF-8 활성 릴리스와 미승인 거래 차단을 재현. 운영 승격은 별도 승인 필요 |
| 모바일 키보드 흐름 | 독립 검토자가 메뉴 열기·닫기·링크 이동 및 포커스 복귀를 확인 |
| 오프라인 연구 경로 | 개발 전용 자료 경계, 배당·부분체결·현금합병 회계, 후보 예산 재시도, 시점별 결과 라벨, 실제 계좌와의 차이를 독립 검토 |

## 기록 원칙

- 검토자는 발견 사항을 여기에 남깁니다. 같은 항목을 중복 기록하지 않습니다.
- 확인했지만 결함이 아니었던 가설도 남깁니다. 다음 검토자가 같은 길을 다시 가지 않게 합니다.
- 수정 주체와 상태를 명시합니다. 미해결 항목은 미해결로 둡니다.

## 2026-12-02 — Claude Code가 Codex 작업물 검토

검토 대상: `src/automated_trading/` 전체, `config/`, 안전장치 관련 테스트.
검토 방법: 메타프롬프트 v7 3.2절(시점 무결성)과 17절(실전 안전장치) 기준으로
적대적 입력을 넣는 테스트를 새로 작성해 기존 `완료` 표시를 재검증했습니다.
신규 테스트는 `tests/test_safety_adversarial.py`입니다.

### 1. 활성 릴리스 검사가 손상된 매니페스트에서 예외로 중단됨 — 수정 완료

- 위치: `src/automated_trading/governance/release.py`
- 증상: `ACTIVE_RELEASE.json`의 최상위 JSON 값이 매핑이 아닌 경우(리스트,
  문자열, 숫자, 참/거짓) `manifest.get(...)` 호출에서 `AttributeError`가
  발생해 함수가 중단되었습니다.
- 왜 문제인가: 이 함수는 fail-closed 안전 검사입니다. 차단 상태를 **반환**해야
  하는데 예외로 중단되면 호출자(`status` 명령 등)가 함께 죽습니다. 안전 검사가
  "거부"가 아니라 "고장"으로 끝나는 상태였습니다.
- 재현: `ACTIVE_RELEASE.json`에 `[]` 또는 `1`을 저장한 뒤
  `active_release_status()` 호출.
- 수정: 최상위 값이 `dict`가 아니면 `BLOCKED` 상태와 `trading_allowed: False`를
  반환하도록 했습니다. 수정 주체 Claude Code.
- 검증: `ActiveReleaseAdversarialTest` 7건 통과. 거래 허용을 **주장하는**
  매니페스트(`status: ACTIVE`, `trading_allowed: true`)도 거부함을 함께 확인했습니다.

### 2. 시각 정규화가 Python 3.10에서 일부 RFC 3339 값을 거부함 — 수정 완료

- 위치: `src/automated_trading/data/models.py`의 `utc_timestamp`
- 증상: Python 3.10의 `datetime.fromisoformat`은 소수점 이하 자리가 3자리 또는
  6자리일 때만 문자열을 해석합니다. `2026-01-02T14:30:00.5Z`처럼 1·2·4·5자리
  또는 나노초 값은 `ValueError`로 거부되었습니다.
- 왜 문제인가: 이 프로젝트는 Python 3.10.10에서 동작하며 외부 API 응답의 시각을
  이 함수로 정규화합니다. 공급자가 다른 자릿수를 보내면 데이터 수집이 실패합니다.
  저장소 안의 고정된 예시 문자열로만 검사하면 드러나지 않는 결함입니다.
- 수정: 소수부를 6자리로 채우거나 잘라 정규화하는 `_normalize_iso_text`를 추가했습니다.
  6자리를 넘는 정밀도는 보존되지 않으며 함수 문서에 명시했습니다. 수정 주체 Claude Code.
- 검증: `TimestampOrderingInvariantTest` 9건 통과.

### 3. 연구 후보의 `status` 컬럼이 영구히 변경 불가 — 미해결, Codex 판단 필요

- 위치: `src/automated_trading/research/learning_store.py`
- 증상: `research_candidates` 테이블에 `status TEXT NOT NULL DEFAULT 'REGISTERED'`가
  있지만, `research_candidates_no_update` 트리거가 모든 `UPDATE`를 차단합니다.
  따라서 이 컬럼은 `REGISTERED` 외의 값을 가질 수 없습니다.
- 확인: 후보를 등록한 뒤 `UPDATE research_candidates SET status='EVALUATED'`를
  실행하면 트리거가 중단시킵니다.
- 왜 중요한가: `TODO.md` 4단계의 "연구 후보 100개 평가"는 후보별 평가 결과
  (`INVALID`, 순위, 실패 원인)를 기록해야 합니다. 현재 스키마에는 그 결과를 둘
  곳이 없습니다. 코드 뼈대는 있지만 평가 루프를 구현하는 시점에 막힙니다.
- 수정하지 않은 이유: 원장 스키마 설계는 영구 저장 구조에 영향을 주며,
  메타프롬프트 9절의 "원본 이벤트는 append-only; 잘못된 레코드는 삭제 대신 정정
  이벤트로 연결한다"와 맞물립니다. 트리거를 느슨하게 하는 방향과, 후보 평가를
  별도 append-only 테이블로 분리하는 방향 중 선택이 필요합니다. 검토자가 임의로
  바꾸지 않고 구현 주체에게 넘깁니다.
- 제안: 후보 평가를 `candidate_evaluations` append-only 테이블로 분리하고
  `research_candidates.status`는 제거하거나 뷰로 계산하는 쪽이 append-only 원칙과
  일관됩니다. 최종 결정은 Codex 또는 사용자.

### 4. 확인했으나 결함이 아니었던 항목

다음 가설은 검증 결과 결함이 아니었습니다. 다시 조사하지 않도록 남깁니다.

| 가설 | 검증 결과 |
|---|---|
| `with sqlite3_connection`은 연결을 닫지 않으므로 연결이 누수된다 | 실측 결과 누수 0건. CPython 참조 카운팅이 메서드 반환 시 연결을 즉시 닫습니다. 이벤트 20건·상태조회 20회 후에도 열린 연결이 없고 DB 파일 삭제도 성공했습니다. |
| 시점 분할이 문자열 비교로 구간을 판정하므로 타임스탬프 정밀도가 섞이면 순서가 깨진다 | 전제는 맞지만 결함은 아닙니다. `utc_timestamp`가 항상 마이크로초 6자리 고정 폭으로 정규화하므로 사전순 == 시간순입니다. 이 전제를 못 박는 테스트를 추가했습니다(항목 2의 수정으로 입력 범위도 넓어짐). |
| `data/raw` 밖의 파일을 데이터 매니페스트에 등록할 수 있다 | 차단됩니다. 상위 경로 탈출, 절대 경로, 중첩 탈출 세 경우 모두 `DatasetRegistrationError`로 거부했습니다. |
| 실행 모드가 `RESEARCH`면 주문 관련 플래그 검사가 느슨하다 | 느슨하지 않습니다. `live_enabled` 또는 `order_submission_enabled` 중 하나만 켜도 `ConfigurationError`로 거부합니다. |

### 5. 이번 검토에서 확인하지 않은 범위

- `backtest.py`의 체결·비용·현금 회계 정확성. 메타프롬프트 B3·B5·B9에 해당하며
  별도 검토가 필요합니다.
- `market_data.py`의 CSV 스트리밍 검증 경계값.
- `dashboard/`의 키보드 전용 탐색. `TODO.md`에 미점검으로 남아 있습니다.
- 실제 네트워크 호출 경로. Alpaca API에 실제 요청을 보내지 않았습니다.
  자격 증명이 없을 때 외부 호출 **전에** 차단되는지까지만 확인했습니다.


## 2026-12-02 — Codex가 Claude Code 변경분 역방향 검토

검토 대상: `credentials.py`, `cli.py`, `alpaca_data.py`, `governance.py`, `models.py`와 신규 자격 증명/안전장치 테스트.
검사: `PYTHONPATH=src python -m unittest discover -s tests -v` 122개 통과. 실제 Alpaca 네트워크 요청은 하지 않았습니다.

### 1. 손상된 UTF-8 릴리스 매니페스트가 차단 상태 대신 예외를 냄 — 수정 필요

- 위치: `src/automated_trading/governance/release.py`의 `active_release_status()`
- 증상: JSON 문법 오류는 `BLOCKED`로 처리하지만 UTF-8 디코딩 오류(`UnicodeDecodeError`)는 `OSError` 또는 `json.JSONDecodeError`가 아니므로 함수 밖으로 빠져나옵니다.
- 재현: 임시 `ACTIVE_RELEASE.json`에 `b"\xff\xfe\x00"` 바이트를 쓰고 함수를 호출하면 `UnicodeDecodeError`가 발생합니다.
- 영향: 손상된 활성 릴리스 입력에서도 fail-closed 함수가 정해진 `trading_allowed: false` 결과를 반환하지 못하고 호출자를 중단시킵니다.
- 수정 주체: Claude Code 구현자. 검토자는 교차검증 규칙에 따라 소스를 수정하지 않고 이 결함과 재현 결과만 보고합니다. 예외를 `BLOCKED`로 바꾸는 회귀 테스트가 필요합니다.

### 2. 검토 결과와 범위

- 자격 증명 상태 출력은 키 값을 포함하지 않으며, 키가 없는 Alpaca 수집은 파일 생성과 외부 요청 전에 중단됩니다. `.env`는 기본 템플릿 작성에서 기존 파일을 덮어쓰지 않습니다.
- `utc_timestamp()`의 RFC 3339 소수 자릿수 정규화와 거래 허용을 주장하는 매니페스트 거부는 관련 테스트에서 확인했습니다.
- API 인증 후의 실제 요청/응답 경로는 키와 네트워크 접근이 없어 검토하지 않았습니다.


### 3. 사용자 요청 수정 사항 — Codex 구현, 독립 검토 대기

- 매니페스트 처리: `active_release_status()`에서 `UnicodeError`도 `BLOCKED`로 반환하도록 하고 잘못된 UTF-8 바이트 회귀 테스트를 추가했습니다.
- 모바일 키보드 메뉴: 닫힌 사이드바에 `inert`를 적용해 화면 밖 링크가 Tab 순서에 들어오지 않게 했습니다. 메뉴를 열면 첫 링크로 포커스를 옮기고, Escape/닫기/항목 선택 뒤 메뉴 버튼으로 포커스를 복귀시킵니다. 화면 크기 변경 시 열림 상태를 초기화합니다.
- 검증: Python unittest 123개 통과, `compileall` 및 JavaScript ES module 구문 검사 통과. Playwright에서 모바일 최초 Tab이 메뉴 버튼에 도달하고, 열림 중 링크에 보이는 초점 표시, Escape 닫기 및 포커스 복귀, 링크 이동 뒤 메뉴 닫힘/포커스 복귀, 데스크톱 사이드바가 inert가 아닌 상태, 콘솔 오류 0건을 확인했습니다.
- 상태: 수정 구현과 자체 검증 완료. `CLAUDE.md`의 자기 승인 금지 규칙에 따라 별도 에이전트 검토 전까지 TODO를 완료 처리하지 않습니다.

## 2026-12-02 — B2 실행 산출물 매니페스트 방어 보강

- 위치: `src/automated_trading/backtest/runs.py`의 `verify_backtest_run()`.
- 수정: UTF-8 디코딩 오류를 포함한 손상 입력을 `INVALID` 결과로 처리하고, 최상위 매니페스트와 `output_sha256` 구조, 산출물 경로/해시 자료형을 검증합니다.
- 회귀 검사: 유효한 체크섬을 가진 잘못된 UTF-8 매니페스트, JSON 배열 최상위 매니페스트, 필수 산출물 목록 누락을 추가했습니다. 관련 7개와 전체 126개 테스트, `compileall`이 통과했습니다.
- 범위: 메타프롬프트 B2 전부를 완료한 것은 아닙니다. 실행 중 실패 주입, 새 결과와 대시보드 연결 및 결과표 대사는 별도 미완료입니다. 이 구현의 독립 검토는 대기 중입니다.

## 2026-12-02 — 도메인 패키지 구조 적용

- MVC 대신 데이터·백테스트·연구·거버넌스·인터페이스로 책임을 나누는 모듈형 모놀리스를 적용했습니다. 현재 앱은 CLI 중심 연구/계산 프로그램이며 대시보드는 별도 정적 웹 화면이라 웹 MVC 컨트롤러/뷰 계층을 미리 두지 않는 선택입니다.
- 구현: `src/automated_trading/`의 모듈을 `data/`, `backtest/`, `research/`, `governance/`, `interfaces/`로 이동하고 내부 import와 `pyproject.toml`의 console script 경로를 갱신했습니다. 테스트/문서/환경 템플릿의 경로도 업데이트했습니다. SQLite, 로컬 CSV, 연구 산출물 등 런타임 데이터는 이동하지 않았습니다.
- AI: 실제 AI 기능이 없으므로 빈 `ai/` 패키지는 만들지 않았습니다. 추후 연구 설명·가설 생성 기능이 실제로 필요할 때 책임을 분리해 추가합니다.
- 검증: Python unittest 126개, `compileall`, `python -m automated_trading status` 통과. editable 설치형 `automated-trading --help` 및 `automated-trading status`까지 확인했습니다. 구조 변경에 대한 독립 검토는 대기 중입니다.

## 2026-12-02 하네스 재점검 · Codex 자체 검증

| 항목 | 재현 결과와 조치 |
|---|---|
| Graphify | 설치된 0.9.124 실행 파일을 PATH와 uv 기본 위치에서 찾는 프로젝트 실행기를 적용. 로컬 AST 재색인과 실제 MCP 조회에서 `verify_backtest_run`이 `src/automated_trading/backtest/runs.py`를 반환. 새 테스트 심벌도 조회됨. 다섯 도메인이 색인에 있고 삭제된 src 경로는 0개. 새 실행기로 띄운 stdio 서버에서도 초기화와 질의 성공 |
| 자동 갱신 | 검증되지 않은 편집 훅을 제거하고 코드 변경 단위로 한 번 갱신한 뒤 심벌 경로를 확인. 별도의 모델을 이용한 의미 라벨링은 수행하지 않음 |
| 화면과 공개 범위 | 루프백에서 `dashboard/`만 제공. HTML·JS는 HTTP 200, 비밀 파일·Git 구성·SQLite 경로는 404. Playwright 1280px·390px에서 가로 넘침 없음, 기간 선택·모바일 Enter/Esc 확인, 페이지 및 콘솔 오류 0건 |
| 도구 연결 | Codex에서 Graphify·Context7·OpenAI 공식 문서·Playwright를 호출. Claude CLI의 `mcp get playwright`에서 프로젝트 범위 연결 성공. Claude 대화에서 UI 검토를 독립 수행하는 절차는 별도 |
| 무결성과 회귀 | `unittest discover -s tests` 132개 통과, `compileall` 및 CLI `status` 통과. 신규 검사는 외부·하위 디렉터리의 CLI 실행, 하위 소스 해시, 스킬 description, 대시보드 참조와 JS 구문을 포함 |
| 원 보고서 정정 | 현행 활성 릴리스 검사는 실전 허용을 차단하며 서명이나 파일 해시를 인증하지 않음. 일지의 동일성은 디코딩한 텍스트로 확인. LF 고정은 바이트를 사용하는 백테스트 소스 해시의 재현성을 위해 적용 |
| 유지한 구성 | 문서 조회에 실제 사용한 OpenAI MCP, 데이터 캐시 제외 규칙, 스킬 원본·라이선스·참조 자료와 사용자 결정표 보존. 검토 대기열과 단계별 TODO를 분리 |

이 검사는 실계좌, 공급자 인증, 투자 성과 및 운영 승격을 다루지 않았습니다.

실행 캐시 `.playwright-mcp/`와 `.pytest_cache/`는 Git에서 제외했습니다. 로컬 폴더를 정리하는 명령은 실행 환경 정책에서 차단되어 파일은 디스크에 남아 있습니다.

## 2026-12-02 · API 키 입력 전 연구 흐름 자체 검증

- 독립된 테스트 프로세스에서 157개씩 두 번 통과. 합성 후보 100건에 대해 최초 실행·예산·동일 계획 재개·입력 해시 변경 거부를 확인했습니다.
- 회계 대사에서 배당 권리와 지급 현금, 매도 미결제금, 부분 청산의 원가, 합병 대가, 원화 평가, 갭 귀속을 검사했습니다. 시장 데이터와 실제 세율은 입력하지 않았습니다.
- 동일 CSV 동시 등록, 잠금 자료의 개발용 재등록 거부, 해시가 맞아도 CSV와 결과가 다를 때의 거부, 미래 결과 라벨 격리를 확인했습니다.
- Playwright에서 1280px 및 390px에 가로 넘침 없이 합성 출처·두 체결을 표시했습니다. 오류 응답 시 이전 기록을 숨김을 확인했습니다. 실제 손상 파일을 둔 HTTP 회귀 검사에서는 409를, 비밀 경로는 404를 반환했습니다.
- 100건 부하 검사 중 Windows에서 체크포인트 원자 교체가 일시적으로 거부됐습니다. 공유·접근 오류의 재시도 횟수를 제한하고 영구 오류 시 이전 파일을 보존하는 회귀 검사를 추가했습니다.
- 실거래, 실제 무료 계정 인증, 시장 성과, 독립 승인 및 운영 롤백은 미실행입니다. 단계별 근거와 남은 조건은 `docs/OFFLINE_RESEARCH.md`를 참조합니다.
