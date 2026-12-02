# 오프라인 연구 실행

설치는 README를 따릅니다. 저장소 루트에서 `automated-trading replay`를 실행하면 `examples/offline/`의 합성 봉과 시나리오로 새 실행을 만듭니다. 입력 경로를 한 번도 지정하지 않아도 전체 과정을 재현할 수 있습니다. 합성 금액과 비용률은 회계 검사용입니다.

전체 회귀 검사는 프로젝트 루트에서 `python -X utf8 scripts/verify_offline.py`로 반복합니다. 새 Python 프로세스 두 개에서 표준 검사를 실행하며 테스트 프로세스의 외부 소켓 연결은 차단합니다. Node.js가 설치돼 있어야 JavaScript 구문 검사까지 실행됩니다.

## 자신의 로컬 자료로 재생

1. UTC 공개 시각과 원주가가 기록된 장중 CSV를 `data/raw/`에 둡니다. README의 `register-data`에 사전에 정한 `--partition development`를 추가합니다. 라이선스 상태가 `CONFIRMED`인 묶음만 실행할 수 있습니다. 미지정·잠금·선정 구간은 구분하여 보존합니다.
2. `examples/offline/scenario.json`을 복사하고 실제 데이터와 연구 조건으로 채웁니다. `sessions`는 거래일별 UTC 개장·폐장, `memberships`는 종목·발행사·시점별 편입 구간과 공개 시각입니다. 부분 편입·편출이나 달력 자료의 원출처 및 완전성은 별도 확인이 필요합니다.
3. `automated-trading replay --dataset-id <ID> --scenario <JSON>`으로 실행합니다. 출력된 폴더를 `verify-run`, `record-run`에 전달합니다. 실행별 JSON, 체결·거래·평가 CSV와 요약은 `reports/generated/runs/`에 저장합니다.

등록 자료는 처음 재생할 때 `data/cache/market-bars.sqlite3`에 적재됩니다. 원본 CSV와 등록부 해시는 실행마다 대조합니다. SQLite는 원본 해시별로 행을 저장하며 전체 재생 시 행 수와 내용 해시를 대조합니다. 조회 DB에 오류가 발생하면 실행을 중단합니다. 원본 경로의 무결성을 확인한 후 조회 DB를 재생성하거나 `replay --storage csv --dataset-id <ID> --scenario <JSON>`으로 직접 비교할 수 있습니다.

개발 구간을 사전에 확정한 Alpaca 수집에는 `download-alpaca --partition development`를 함께 지정할 수 있습니다. 수집 원본과 결과 CSV는 계속 보존됩니다. 현재 재생 명령은 선택한 자료 묶음 전체를 모델에 전달합니다. SQLite에는 종목·기간·공개 시각을 조건으로 조회할 수 있는 인덱스와 조회 기능이 있습니다.

### 선택 입력

| 필드 | 실행 동작 |
|---|---|
| `splits`, `dividends`, `mergers` | 정수주 분할, 순현금배당의 권리·지급, 효력 시각 즉시 지급되는 순현금합병. 배당은 `event_id, symbol, available_at_utc, ex_at_utc, pay_at_utc, currency, net_per_share`이며 선택 입력 `gross_per_share`를 주면 원천 공제액도 기록합니다. 합병은 `symbol, effective_at_utc, available_at_utc, net_cash_per_share, currency` |
| `settlements` | 매도 체결 UTC → 현금 결제 UTC. 미입력 매도대금은 미결제금. 실제 계좌의 결제일을 자동 추정하지 않음 |
| `signals[].limit_price, max_fill_quantity, reason_text` | 다음 시가에서 지정가와 체결 가능 수량을 적용하고 남은 수량은 취소. 사전 고정한 가정에서만 사용 |
| `execution.limit_penetration_rate, max_signal_age_seconds` | 지정가 관통률과 원천 정보가 체결 시점에 허용되는 최대 나이 |
| `risk_limits` | `max_open_positions, max_drawdown, max_session_loss`를 모두 명시하면 모의 신규매수에 적용. 실전 위험 한도와 분리 |
| `fx` | `account_currency, home_currency, starting_home_cash, entry_fee_rate, max_age_seconds, quotes`. 각 환율은 `at_utc, available_at_utc, home_per_account_unit`. 원화 초기 환전 대사와 원화 평가 곡선을 생성하며 출금·재환전은 별도 |
| `followups` | 신호 ID → 사전 지정 관측 종료 봉 UTC. 관측 종가와 실제 공개 시각을 저장하고 결측·미도래를 구분. 미체결 손익을 생성하지 않음 |
| `technologies, regimes` | 명시적 기술 ID 목록과 거래일별 국면 표시. 미제공 국면은 미분류 |

### 원장, 비교, 묶음 재개

`record-run`은 판단·체결·확정 결과를 추가 전용 재생 원장에 기록하고 날짜별 일지 및 실패 사유를 `reports/generated/reviews/`에 저장합니다. 같은 실행을 다시 기록해도 동일 이벤트는 한 번만 남습니다. 원장 시각은 시뮬레이션 기준이며 실제 당시 생성된 매매 신호의 증빙은 별도로 확보해야 합니다.

`automated-trading compare-runs <기준폴더> <비교폴더> [--removed-technology <ID>]`는 동일 자료 해시·코드·비용·계좌 조건을 검사하고 주간 비교 형식으로 보고합니다. 단일 기술 제거는 선언 목록의 차이를 검사합니다. 신호 생성 구현에서 그 기술만 달라졌는지는 독립 검토 대상입니다.

`automated-trading batch-replay <계획.json>`은 사전 고정한 시나리오를 순서대로 처리합니다. 계획에는 `partition: development`, `source_kind: SYNTHETIC` 또는 `REGISTERED_CSV`, `candidates` 배열이 필요합니다. 등록 자료는 `dataset_id`도 지정합니다. 항목마다 계획 파일 기준 `scenario` 경로, 해당 파일 바이트의 `scenario_sha256`, 사전 정의한 `hypothesis`를 둡니다. 코드가 달라지면 새 계획 버전을 사용합니다. 완료된 결과는 재개 전에 다시 검증합니다. 실제 연구 후보 예산은 등록 자료 묶음에서만 소비하며 합성 부하 검사는 분리된 원장을 사용합니다.

## 검증 범위

| 검사 | 오프라인에서 확인하는 항목 | 실자료 검증에 필요한 근거 |
|---|---|---|
| B1 | 가격 기준, 정수주 분할, 순현금배당, 현금합병 | 기업행동 원장·당시 공개 시각. 단주 현금정산·주식교부 합병은 미지원 |
| B2·B8 | 실행 ID, 원본·결과 해시, CSV와 JSON 대사, 자산·현금·비용·낙폭 재계산 | 독립 실행 및 원자료 출처 |
| B3·B4 | 보유 중 관측 종가→다음 세션 시가 손익, 진입 전 갭 제외, 다음 봉 체결 | 결측일을 포함한 여러 세션 사이 변동은 분해할 수 없음. 장중 호가 순서 미확정 |
| B5 | 시가 대리체결, 지정가 관통·미체결·부분체결 수량 상한 및 비용 | 호가, 대기열, 실제 비용과 체결 가능 수량 |
| B6·B7 | 자료 공개·편입 시각, 세션, 휴장·반일장 모의 응답, 관측된 장중 봉 간격, 오래된 가격 및 신호 | 상장폐지 포함 전수 명부, 누락 세션·거래정지와 실제 배포 시각 |
| B9 | 동일 발행사 중복 진입, 현금·미결제금, 사용자 명시 연구 한도 | 발행사 ID와 계좌별 결제 규칙 |
| B10 | 청산 손익의 연도·종목·국면별 합계와 양의 기여 중 최대 비중 | 대표 시장 표본, 위기 구간 및 사전 합격 기준 |

### API 키 입력 후

무료 Alpaca 키는 로컬 `.env`에 입력합니다. `automated-trading credentials`로 설정 상태를 확인한 뒤 다음 명령으로 과거 IEX·SIP를 각각 최대 한 페이지 요청합니다. 빈 응답과 권한 거부는 따로 표시합니다. 외부 요청은 직접 이 명령을 실행할 때 발생합니다.

```powershell
automated-trading probe-alpaca --symbol AAPL --start 2025-01-02T14:30:00Z --end 2025-01-02T14:35:00Z
```
