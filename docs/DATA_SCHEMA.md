# 시세 데이터 계약

## OHLCV 봉

연구용 가격 봉은 `automated_trading.data.market_data.MarketBar` 형식을 사용합니다. 로컬 CSV 등록 명령은 데이터 공급자를 조회하지 않으며 다음 열을 요구합니다.

```text
symbol,interval,timestamp_utc,available_at_utc,open,high,low,close,volume,currency,price_basis,source_id
```

- `symbol`: 종목 기호
- `interval`: 봉 주기 (예: `1m`, `1d`)
- `timestamp_utc`: 봉 시각 (시간대 필수)
- `available_at_utc`: 시스템이 실제로 해당 데이터를 알 수 있었던 시각
- `open`, `high`, `low`, `close`, `volume`: 유한한 수치; 가격은 양수, 거래량은 0 이상
- `currency`: ISO 4217 통화 코드 (예: `USD`)
- `price_basis`: `RAW` 또는 `ADJUSTED`; 동일 데이터 세트에서 혼용 금지
- `source_id`: 데이터 매니페스트에 등록될 공급원/수집 묶음 식별자

백테스트 판단 시 `timestamp_utc`뿐 아니라 `available_at_utc`도 판단 시각 이하여야 합니다. 과거를 수정한 데이터는 당시 실제 공개 시각을 확인하지 못하면 이용 가능 시각을 임의로 과거로 설정하지 않습니다.

`validate_bars`는 OHLC 관계, 가격 기준 혼합(B1), 통화 혼합, 중복 봉(B9)을 검사합니다. 서로 다른 통화의 자산은 검증된 시점별 환율로 변환하기 전까지 같은 포트폴리오 평가에 섞지 않습니다. 백테스트 실행 산출물(B2)은 실행별 새 폴더와 SHA-256 매니페스트로 분리하며, 손상된 UTF-8·잘못된 JSON 구조·필수 산출물 누락은 `INVALID`로 거부합니다. 신호 다음 봉 시가 체결, 미래 정보 차단, 주문 중복 및 현금 한도(B3·B4·일부 B9)도 시뮬레이터에서 검사합니다. 다만 단주 정산·주식교부 합병(B1), 갭 귀속, 지정가·부분체결·체결 스트레스(B3·B5), 시점별 과거 유니버스(B6), 거래소 달력과 결측/신선도(B7), 전체 표·결과 대사(B8), 복수 주식종류 식별(B9), 연도·종목·국면 집중도(B10)는 미완료입니다. API 키가 필요하지 않은 코드 검사와 실제 시장자료 검증은 별개이며, 현재 로컬 원자료가 없어 시장 결과 검증은 실행하지 않았습니다.

등록된 파일은 `data/manifest.json`에 상대 경로, 출처, 이용조건, 수집 시각, 데이터 범위, 행 수와 SHA-256으로 기록합니다. `license_status: UNCONFIRMED`인 묶음은 `QUARANTINED`로 표시됩니다. 파일은 이동·수정하지 않으며, 기존 ID의 내용을 바꾸려면 새 ID를 사용합니다.

Alpaca Basic/IEX 직접 수집은 `automated-trading download-alpaca`를 사용합니다. 수집 조건과 이용 제한은 [`MARKET_DATA_PROVIDER.md`](MARKET_DATA_PROVIDER.md)에 둡니다. API 키는 `APCA_API_KEY_ID`, `APCA_API_SECRET_KEY` 환경변수로만 받습니다. 이 어댑터는 IEX 피드·거래소 달력 기준 정규장·원주가를 명시하고, Basic REST의 지연을 봉 종료+15분으로 모델링합니다. 해당 `available_at_utc`는 과거 실제 API 게시 시각이 아니라 보수적 가정입니다.

## 백테스트 실행 계약

체결용 봉의 `price_basis`는 전부 `RAW`여야 합니다. CSV 등록은 분석용 `ADJUSTED` 묶음도 허용합니다. 예를 들어 2대1 분할 전 원주가 100을 50으로 소급한 봉과 분할 후 원주가 50을 함께 넣으면, 가격이 같아도 등록·시뮬레이션 모두 `B1_PRICE_BASIS_MIXED`로 거부합니다. 전부 `ADJUSTED`인 묶음을 체결에 쓰면 `B1_EXECUTION_REQUIRES_RAW` 오류가 발생합니다.

이 검사는 봉에 선언한 가격 기준을 사용합니다. 실제 기업행동의 발생과 공개 시각을 확인하려면 별도 근거 자료가 필요합니다. 기업행동 자료를 확인하지 못한 구간은 성과 검증에서 제외합니다. 명시적 배당·현금합병 처리는 [오프라인 연구 실행](OFFLINE_RESEARCH.md)을 따릅니다. 합성 분할 회귀 검사는 프로젝트 루트에서 `$env:PYTHONPATH='src'` 설정 후 `python -m unittest discover -s tests -k 분할`로 실행합니다.

### 주식분할을 포함한 연구 실행

엔진 호출 시 해당 구간에 발생한 분할을 `splits`로 전달합니다. 기본값은 빈 목록과 같은 동작입니다. 아래는 AAPL에 가상의 2대1 분할을 적용하는 입력 예시입니다. 봉·신호·체결 설정은 기존 실행과 같습니다.

```python
from automated_trading.backtest.engine import StockSplit, simulate_long_only

분할 = StockSplit(symbol="AAPL", effective_at_utc="2025-01-03T14:30:00Z",
                  available_at_utc="2025-01-02T20:58:00Z", new_shares=2, old_shares=1)
결과 = simulate_long_only(봉, 신호, 설정, splits=[분할])
```

- 효력 시각에 보유 중인 수량에 신주 수/구주 수를 곱합니다. 수수료를 포함한 총취득원가와 현금은 보존합니다. 같은 시각의 매도·매수에는 변경된 단위를 사용합니다.
- 봉 사이에 분할되면 직전 평가 가격도 역비율로 환산하고 관측 시각은 유지합니다. 이후 실제 원주가 변동은 평가액에 반영합니다.
- 실행 구간 밖의 이벤트, 데이터에 없는 종목, 중복 이벤트, 효력 발생 후에야 이용 가능했던 자료는 거부합니다. 역분할도 결과 수량이 정수면 처리합니다. 단주가 생기면 `B1_FRACTIONAL_SPLIT`로 중단합니다.
- 실행 결과와 저장된 `result.json`의 `stock_splits`에 시각·종목·비율·변경 전후 수량·총취득원가를 남깁니다. 체결 이력의 매수 수량은 원래 체결 단위, 매도 수량은 청산 당시 단위입니다.

`automated_trading.backtest.engine.simulate_long_only`는 전략 신호를 입력받아 연구 시뮬레이션만 수행합니다. 계좌 통화와 가격 통화가 다르면 시점별 FX 변환이 준비되지 않은 것으로 보고 거부합니다. 종목당 비중, 수수료, 슬리피지, 초기 현금은 호출자가 명시해야 하며 메타프롬프트의 미확인 가정을 자동 적용하지 않습니다. 현금은 정수 주식만 매수할 수 있고, 공매도·레버리지는 없습니다.

신호는 결정 시점에 이미 이용 가능했던 자료만 참조해야 하고, 체결은 신호 시점보다 뒤의 첫 봉 시가를 대리값으로 사용합니다. 체결을 보장하지 않으며 호가 대기열·계좌별 과세·시장충격을 모델링하지 않습니다. 부분체결 상한과 결제 시각은 연구 입력에서 명시할 수 있습니다. 매도대금은 기본적으로 미결제 현금으로 분리하여 재사용을 막습니다. 재사용 설정은 별도 가정일 뿐 실제 증권사 결제 규칙의 검증이 아닙니다. 일중/다중 종목 자료가 서로 다른 시각이면 오래된 종가 사용을 결과에 표시합니다. 실제 공급자 자료가 연결되기 전에는 산출 결과를 전략 성과로 주장하지 않습니다.
