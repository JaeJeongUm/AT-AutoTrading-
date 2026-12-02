"""Alpaca Basic/IEX의 미국 주식 과거 봉을 로컬 CSV로 수집합니다."""

from __future__ import annotations

import csv
import json
import os
import re
import tempfile
import time
from datetime import date, datetime, time as clock_time, timedelta, timezone
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from typing import Any, Iterable, Mapping
from zoneinfo import ZoneInfo

from ..governance.credentials import CredentialStore, MissingCredentialError
from .data_catalog import CSV_FIELDS, DatasetRegistrationError, register_local_csv_dataset
from .models import utc_timestamp


API_URL = "https://data.alpaca.markets/v2/stocks/bars"
CALENDAR_URL = "https://paper-api.alpaca.markets/v3/calendar/IEX"
LICENSE_NAME = "Alpaca Basic IEX: personal non-commercial use; no redistribution"
LICENSE_URL = "https://files.alpaca.markets/disclosures/library/TermsAndConditions.pdf"
MARKET_DATA_DOCS_URL = "https://docs.alpaca.markets/us/docs/historical-stock-data-1"
EASTERN = ZoneInfo("America/New_York")
TIMEFRAMES: Mapping[str, tuple[str, int | None]] = {
    "1Min": ("1m", 1),
    "5Min": ("5m", 5),
    "15Min": ("15m", 15),
    "30Min": ("30m", 30),
    "1Hour": ("1h", 60),
    "1Day": ("1d", None),
}


class AlpacaDataError(RuntimeError):
    """Alpaca 요청, 응답 또는 다운로드 파일을 처리할 수 없습니다."""


def _api_bound(value: str, *, end: bool) -> tuple[str, datetime]:
    value = value.strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        parsed_date = date.fromisoformat(value)
        point = datetime.combine(
            parsed_date,
            clock_time.max if end else clock_time.min,
            tzinfo=timezone.utc,
        )
        return value, point
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as error:
        raise AlpacaDataError("기간은 YYYY-MM-DD 또는 시간대가 포함된 RFC 3339 형식이어야 합니다.") from error
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise AlpacaDataError("시각을 지정할 때는 UTC 오프셋 또는 Z를 포함해야 합니다.")
    normalized = parsed.astimezone(timezone.utc)
    return utc_timestamp(normalized), normalized


def _normalize_symbols(symbols: Iterable[str]) -> list[str]:
    result: list[str] = []
    for item in symbols:
        symbol = item.strip().upper()
        if not re.fullmatch(r"[A-Z][A-Z0-9.-]{0,14}", symbol):
            raise AlpacaDataError(f"미국 주식 종목 기호 형식이 올바르지 않습니다: {symbol!r}")
        if symbol not in result:
            result.append(symbol)
    if not result:
        raise AlpacaDataError("하나 이상의 종목 기호를 지정해야 합니다.")
    return result


def _request_page(
    endpoint: str,
    params: Mapping[str, str | int],
    *,
    api_key: str,
    api_secret: str,
    timeout: float,
) -> dict[str, Any]:
    url = f"{endpoint}?{urlencode(params)}"
    request = Request(url, headers={
        "APCA-API-KEY-ID": api_key,
        "APCA-API-SECRET-KEY": api_secret,
        "Accept": "application/json",
        "User-Agent": "AutomatedTrading-Research/0.1",
    })
    for attempt in range(5):
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise AlpacaDataError("Alpaca 응답이 JSON 객체가 아닙니다.")
            return payload
        except HTTPError as error:
            if error.code == 429 or 500 <= error.code < 600:
                if attempt < 4:
                    retry_after = error.headers.get("Retry-After")
                    try:
                        delay = min(60.0, max(0.5, float(retry_after))) if retry_after else 2.0 ** attempt
                    except ValueError:
                        delay = 2.0 ** attempt
                    time.sleep(delay)
                    continue
            if error.code in {401, 403}:
                raise AlpacaDataError("Alpaca 인증 또는 요청한 자료의 접근 권한 오류입니다. 무료 계정과 로컬 키를 확인하세요.") from error
            if error.code == 429:
                raise AlpacaDataError("Alpaca 요청 한도를 초과했습니다. 잠시 기다린 뒤 다시 실행하세요.") from error
            raise AlpacaDataError(f"Alpaca API 요청이 HTTP {error.code}로 실패했습니다.") from error
        except (URLError, TimeoutError, OSError) as error:
            if attempt < 4:
                time.sleep(2.0 ** attempt)
                continue
            raise AlpacaDataError("Alpaca API 네트워크 요청에 실패했습니다.") from error
        except (UnicodeDecodeError, json.JSONDecodeError) as error:
            raise AlpacaDataError("Alpaca 응답을 UTF-8 JSON으로 읽을 수 없습니다.") from error
    raise AlpacaDataError("Alpaca API 재시도 한도를 초과했습니다.")


def _timestamp(value: str) -> datetime:
    parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError("시간대가 포함되지 않은 시각입니다.")
    return parsed.astimezone(timezone.utc)


def _load_market_calendar(
    start: datetime,
    end: datetime,
    *,
    api_key: str,
    api_secret: str,
    timeout: float,
) -> dict[date, tuple[datetime, datetime]]:
    start_date = start.astimezone(EASTERN).date() - timedelta(days=1)
    end_date = end.astimezone(EASTERN).date() + timedelta(days=1)
    payload = _request_page(
        CALENDAR_URL,
        {"start": start_date.isoformat(), "end": end_date.isoformat(), "timezone": "UTC"},
        api_key=api_key,
        api_secret=api_secret,
        timeout=timeout,
    )
    rows = payload.get("calendar")
    if not isinstance(rows, list):
        raise AlpacaDataError("Alpaca 거래소 달력 응답에 calendar 목록이 없습니다.")
    result: dict[date, tuple[datetime, datetime]] = {}
    try:
        for row in rows:
            session_date = date.fromisoformat(row["date"])
            result[session_date] = (_timestamp(row["core_start"]), _timestamp(row["core_end"]))
    except (KeyError, TypeError, ValueError) as error:
        raise AlpacaDataError("Alpaca 거래소 달력의 정규장 시각이 올바르지 않습니다.") from error
    return result


def probe_free_history(root: Path, symbol: str, start: str, end: str):
    """무료 계정으로 과거 IEX·SIP 읽기 권한을 각각 한 페이지씩 확인합니다."""
    ticker, = _normalize_symbols([symbol])
    begin, first = _api_bound(start, end=False)
    finish, last = _api_bound(end, end=True)
    if first > last or last > datetime.now(timezone.utc) - timedelta(minutes=15):
        raise AlpacaDataError("15분보다 오래된 과거 구간을 시간순으로 지정하세요.")
    store = CredentialStore(root)
    key, secret = store.get("APCA_API_KEY_ID"), store.get("APCA_API_SECRET_KEY")
    if not key or not secret:
        raise AlpacaDataError("로컬 Alpaca 자격 증명이 필요합니다.")
    result = {}
    for feed in ("iex", "sip"):
        try:
            data = _request_page(API_URL, {"symbols":ticker, "timeframe":"1Min", "start":begin, "end":finish,
                                         "limit":1, "adjustment":"raw", "feed":feed}, api_key=key, api_secret=secret, timeout=15)
            bars = data.get("bars")
            if not isinstance(bars, dict):
                raise AlpacaDataError("과거 봉 응답 형식 오류")
            result[feed] = "과거 봉 수신" if bars.get(ticker) else "빈 응답 · 자료 접근 미확정"
        except AlpacaDataError as error:
            result[feed] = str(error)
    return result


def _in_regular_session(
    timestamp: datetime,
    calendar: Mapping[date, tuple[datetime, datetime]],
) -> bool:
    session = calendar.get(timestamp.astimezone(EASTERN).date())
    return session is not None and session[0] <= timestamp < session[1]


def _modeled_available_at(
    timestamp: datetime,
    minutes: int | None,
    calendar: Mapping[date, tuple[datetime, datetime]],
) -> str:
    session_date = timestamp.astimezone(EASTERN).date()
    session = calendar.get(session_date)
    if session is None:
        raise AlpacaDataError("데이터 봉 날짜에 해당하는 거래소 정규장 달력이 없습니다.")
    bar_close = session[1] if minutes is None else min(timestamp + timedelta(minutes=minutes), session[1])
    # Basic REST 데이터의 15분 지연을 보수적으로 반영한 모델입니다.
    available = bar_close + timedelta(minutes=15)
    return utc_timestamp(available)


def download_alpaca_iex_dataset(
    project_root: str | Path,
    *,
    symbols: Iterable[str],
    timeframe: str,
    start: str,
    end: str,
    dataset_id: str,
    partition: str | None = None,
    api_key: str | None = None,
    api_secret: str | None = None,
    timeout: float = 30.0,
) -> dict[str, Any]:
    """무료 IEX 피드의 정규장 봉을 수집하고 라이선스 메타데이터와 등록합니다.

    가격은 조정하지 않고, 봉 종료+15분을 과거 데이터 이용 가능 시각의 보수적
    모델로 사용합니다. 이 시각은 공급자의 실제 과거 배포 로그가 아닙니다.
    """
    root = Path(project_root).resolve()
    normalized_symbols = _normalize_symbols(symbols)
    if partition not in {None, "development", "model_selection", "locked"}:
        raise AlpacaDataError("지원하지 않는 연구 자료 구간입니다.")
    if timeframe not in TIMEFRAMES:
        raise AlpacaDataError("지원 주기는 1Min, 5Min, 15Min, 30Min, 1Hour, 1Day입니다.")
    api_start, start_point = _api_bound(start, end=False)
    api_end, end_point = _api_bound(end, end=True)
    if start_point > end_point:
        raise AlpacaDataError("시작 시각은 종료 시각보다 늦을 수 없습니다.")
    if not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,99}", dataset_id):
        raise AlpacaDataError("dataset_id는 영문자/숫자로 시작하는 1~100자 ID여야 합니다.")
    if timeout <= 0:
        raise AlpacaDataError("timeout은 0보다 커야 합니다.")

    # 자격 증명은 환경변수 또는 Git 제외 대상인 로컬 `.env`에서만 읽습니다.
    # 호출자가 값을 직접 넘기면 그 값을 먼저 사용합니다.
    store = CredentialStore(root)
    key = api_key or store.get("APCA_API_KEY_ID")
    secret = api_secret or store.get("APCA_API_SECRET_KEY")
    absent = [
        name
        for name, value in (("APCA_API_KEY_ID", key), ("APCA_API_SECRET_KEY", secret))
        if not value
    ]
    if absent:
        raise AlpacaDataError(str(MissingCredentialError(absent)))

    raw_dir = root / "data" / "raw" / "alpaca_iex"
    raw_dir.mkdir(parents=True, exist_ok=True)
    destination = raw_dir / f"{dataset_id}.csv"
    if destination.exists():
        raise AlpacaDataError(f"기존 원본을 덮어쓰지 않습니다. 새 dataset_id를 사용하세요: {dataset_id}")

    interval, duration_minutes = TIMEFRAMES[timeframe]
    retrieved_at = utc_timestamp(datetime.now(timezone.utc))
    calendar = _load_market_calendar(
        start_point,
        end_point,
        api_key=key,
        api_secret=secret,
        timeout=timeout,
    )
    temporary_path: str | None = None
    registered = False
    published = False
    row_count = 0
    try:
        with tempfile.NamedTemporaryFile(
            mode="w", encoding="utf-8", newline="", dir=raw_dir,
            prefix=f".{dataset_id}.", suffix=".tmp", delete=False,
        ) as output:
            temporary_path = output.name
            writer = csv.DictWriter(output, fieldnames=sorted(CSV_FIELDS), extrasaction="raise")
            writer.writeheader()
            for offset in range(0, len(normalized_symbols), 50):
                batch = normalized_symbols[offset:offset + 50]
                params: dict[str, str | int] = {
                    "symbols": ",".join(batch),
                    "timeframe": timeframe,
                    "start": api_start,
                    "end": api_end,
                    "limit": 10000,
                    "adjustment": "raw",
                    "asof": "-",
                    "feed": "iex",
                    "sort": "asc",
                }
                page_tokens: set[str] = set()
                while True:
                    payload = _request_page(
                        API_URL,
                        params,
                        api_key=key,
                        api_secret=secret,
                        timeout=timeout,
                    )
                    bars_by_symbol = payload.get("bars")
                    if not isinstance(bars_by_symbol, dict):
                        raise AlpacaDataError("Alpaca 응답에 bars 객체가 없습니다.")
                    for response_symbol, items in bars_by_symbol.items():
                        symbol = str(response_symbol).upper()
                        if symbol not in batch or not isinstance(items, list):
                            raise AlpacaDataError("Alpaca 응답에 요청하지 않은 종목 또는 잘못된 봉 목록이 있습니다.")
                        for item in items:
                            try:
                                timestamp = _timestamp(str(item["t"]))
                                if not (start_point <= timestamp <= end_point):
                                    continue
                                if duration_minutes is None:
                                    if timestamp.astimezone(EASTERN).date() not in calendar:
                                        continue
                                elif not _in_regular_session(timestamp, calendar):
                                    continue
                                writer.writerow({
                                    "symbol": symbol,
                                    "interval": interval,
                                    "timestamp_utc": utc_timestamp(timestamp),
                                    "available_at_utc": _modeled_available_at(timestamp, duration_minutes, calendar),
                                    "open": item["o"],
                                    "high": item["h"],
                                    "low": item["l"],
                                    "close": item["c"],
                                    "volume": item["v"],
                                    "currency": "USD",
                                    "price_basis": "RAW",
                                    "source_id": dataset_id,
                                })
                                row_count += 1
                            except (KeyError, TypeError, ValueError) as error:
                                raise AlpacaDataError("Alpaca 응답에 유효하지 않은 OHLCV 봉이 있습니다.") from error
                    page_token = payload.get("next_page_token")
                    if not page_token:
                        break
                    token = str(page_token)
                    if token in page_tokens:
                        raise AlpacaDataError("Alpaca 페이지 토큰이 반복되어 수집을 중단했습니다.")
                    page_tokens.add(token)
                    params["page_token"] = token
            output.flush()
            os.fsync(output.fileno())
        if row_count == 0:
            raise AlpacaDataError("요청한 기간과 정규장 조건에 맞는 IEX 봉이 없습니다.")
        # 동시 수집도 이미 발행된 원본 파일을 덮어쓰지 못하게 합니다.
        try:
            os.link(temporary_path, destination)
        except FileExistsError as error:
            raise AlpacaDataError("같은 데이터 ID의 원본이 이미 발행되었습니다.") from error
        published = True
        entry = register_local_csv_dataset(
            root,
            destination,
            dataset_id=dataset_id,
            provider="Alpaca Market Data API (IEX)",
            license_name=LICENSE_NAME,
            license_status="CONFIRMED",
            retrieved_at_utc=retrieved_at,
            metadata={
                "feed": "iex",
                "plan": "Basic",
                **({"partition": partition} if partition is not None else {}),
                "session": "US regular session",
                "timeframe": timeframe,
                "requested_symbols": normalized_symbols,
                "adjustment": "raw",
                "availability_model": "bar_close_plus_15_minutes; modeled, not source publication log",
                "universe_limitation": "IEX is a single exchange and is not representative of all US market volume",
                "license_scope": "personal non-commercial local research; no redistribution",
                "license_url": LICENSE_URL,
                "provider_docs_url": MARKET_DATA_DOCS_URL,
                "retrieved_at_utc": retrieved_at,
            },
        )
        registered = True
        return entry
    except DatasetRegistrationError as error:
        raise AlpacaDataError(f"수집 자료를 데이터 매니페스트에 등록하지 못했습니다: {error}") from error
    finally:
        if temporary_path and os.path.exists(temporary_path):
            os.unlink(temporary_path)
        if published and not registered and destination.exists():
            destination.unlink()
