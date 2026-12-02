"""등록 원본 해시에 연결된 SQLite 시세 조회용 사본."""

import hashlib
import sqlite3
from contextlib import closing
from dataclasses import fields
from operator import attrgetter
from pathlib import Path

from .market_data import MarketBar
from .models import utc_timestamp

BAR_COLUMNS = tuple(field.name for field in fields(MarketBar))
bar_values = attrgetter(*BAR_COLUMNS)


def row_bytes(row):
    # SQLite는 부호가 있는 0.0도 0.0으로 저장할 수 있습니다.
    return repr(tuple(0.0 if isinstance(value, float) and value == 0 else value for value in row)).encode("utf-8")


class BarCache:
    def __init__(self, path: Path):
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        with closing(sqlite3.connect(path)) as connection:
            connection.executescript("""
                CREATE TABLE IF NOT EXISTS datasets (
                    sha256 TEXT PRIMARY KEY,
                    row_count INTEGER NOT NULL CHECK(row_count > 0),
                    rows_hash TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS bars (
                    sha256 TEXT NOT NULL REFERENCES datasets(sha256),
                    ordinal INTEGER NOT NULL,
                    symbol TEXT NOT NULL,
                    interval TEXT NOT NULL,
                    timestamp_utc TEXT NOT NULL,
                    available_at_utc TEXT NOT NULL,
                    open REAL NOT NULL, high REAL NOT NULL, low REAL NOT NULL,
                    close REAL NOT NULL, volume REAL NOT NULL,
                    currency TEXT NOT NULL, price_basis TEXT NOT NULL, source_id TEXT NOT NULL,
                    PRIMARY KEY(sha256, ordinal)
                ) WITHOUT ROWID;
                CREATE UNIQUE INDEX IF NOT EXISTS bars_symbol_time
                    ON bars(sha256, symbol, interval, timestamp_utc);
            """)

    def populate(self, digest, expected_count, rows):
        """처음 읽는 원본만 적재합니다. 제너레이터 오류도 전체 트랜잭션을 되돌립니다."""
        with closing(sqlite3.connect(self.path, timeout=30)) as connection, connection:
            connection.execute("PRAGMA foreign_keys = ON")
            connection.execute("BEGIN IMMEDIATE")
            existing = connection.execute(
                "SELECT row_count FROM datasets WHERE sha256=?", (digest,)
            ).fetchone()
            if existing is not None:
                if existing[0] != expected_count:
                    raise ValueError("SQLite 시세 행 수와 등록부가 일치하지 않습니다.")
                return
            fingerprint = hashlib.sha256()
            def records():
                for index, bar in enumerate(rows):
                    values = bar_values(bar)
                    fingerprint.update(row_bytes(values))
                    yield digest, index, *values
            connection.execute("INSERT INTO datasets VALUES (?, ?, '')", (digest, expected_count))
            inserted = connection.executemany(
                "INSERT INTO bars VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                records(),
            ).rowcount
            if inserted != expected_count:
                raise ValueError("CSV 행 수와 등록부가 일치하지 않습니다.")
            connection.execute("UPDATE datasets SET rows_hash=? WHERE sha256=?", (fingerprint.hexdigest(), digest))

    def load(self, digest, *, symbol=None, interval=None, start=None, end=None, as_of=None):
        """원본 순서로 조회합니다. 기간은 시작 포함·종료 제외이고 공개 시각은 상한을 포함합니다."""
        clauses = ["sha256=?"]
        params = [digest]
        for predicate, value in (
            ("symbol=?", symbol.strip().upper() if symbol is not None else None),
            ("interval=?", interval),
            ("timestamp_utc>=?", utc_timestamp(start) if start is not None else None),
            ("timestamp_utc<?", utc_timestamp(end) if end is not None else None),
            ("available_at_utc<=?", utc_timestamp(as_of) if as_of is not None else None),
        ):
            if value is not None:
                clauses.append(predicate)
                params.append(value)
        with closing(sqlite3.connect(self.path)) as connection:
            connection.execute("BEGIN")
            metadata = connection.execute(
                "SELECT row_count, rows_hash FROM datasets WHERE sha256=?", (digest,)
            ).fetchone()
            if metadata is None:
                raise ValueError("SQLite 시세 묶음이 없습니다.")
            records = connection.execute(
                "SELECT " + ",".join(BAR_COLUMNS) + " FROM bars WHERE "
                + " AND ".join(clauses) + " ORDER BY ordinal", params,
            )
            bars = []
            fingerprint = hashlib.sha256()
            for row in records:
                if len(clauses) == 1:
                    fingerprint.update(row_bytes(row))
                bars.append(MarketBar(*row))
            if len(clauses) == 1 and (len(bars), fingerprint.hexdigest()) != metadata:
                raise ValueError("SQLite 시세 무결성 오류입니다. 원본에서 조회 DB를 다시 생성하세요.")
            return bars
