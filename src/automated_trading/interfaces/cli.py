"""한국어 명령줄 인터페이스."""

from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from pathlib import Path

from ..data.alpaca_data import AlpacaDataError, download_alpaca_iex_dataset, probe_free_history
from ..governance.credentials import (
    CredentialError,
    CredentialStore,
    ENV_FILE_NAME,
    render_status_lines,
    write_env_template,
)
from ..data.data_catalog import register_local_csv_dataset
from ..governance.release import active_release_status
from ..research.learning_store import LearningStore
from ..research.replay import replay
from ..research.batch import batch_replay
from ..research.run_review import compare_runs, record_run
from .dashboard import dashboard_server
from ..paper.worker import PaperStrategy, run_worker
from ..paper.learning import collect_cases
from ..backtest.runs import verify_backtest_run
from ..governance.settings import load_project_settings


def _project_root(parser: argparse.ArgumentParser) -> Path:
    current = Path.cwd().resolve()
    for candidate in (current, *current.parents):
        if (candidate / "pyproject.toml").is_file():
            if (candidate / "src/automated_trading/__init__.py").is_file():
                return candidate
            break
    parser.error("AutomatedTrading 프로젝트 또는 그 하위 폴더에서 실행하세요.")


def _read_candidate_budget(database_path: Path, limit: int) -> dict[str, int]:
    """상태 확인 명령은 DB를 생성하거나 변경하지 않고 후보 수만 읽습니다."""
    used = 0
    if database_path.is_file():
        connection = sqlite3.connect(database_path.resolve().as_uri() + "?mode=ro", uri=True)
        try:
            try:
                used = connection.execute("SELECT COUNT(*) FROM research_candidates").fetchone()[0]
            except sqlite3.OperationalError:
                used = 0
        finally:
            connection.close()
    return {"limit": limit, "used": used, "remaining": max(0, limit - used)}


def _run_credentials(
    parser: argparse.ArgumentParser, root: Path, *, write_template: bool
) -> None:
    """자격 증명 설정 상태를 보고합니다. 값은 출력하지 않습니다."""
    if write_template:
        try:
            created = write_env_template(root)
        except CredentialError as error:
            parser.error(str(error))
        print(f"{ENV_FILE_NAME} 템플릿을 만들었습니다: {created}")
        print("각 이름 뒤에 값을 채운 뒤 저장합니다. 이 파일은 커밋하지 않습니다.")
        print()
    try:
        store = CredentialStore(root)
    except CredentialError as error:
        parser.error(str(error))
    statuses = store.statuses()
    print("자격 증명 설정 상태 (값은 표시하지 않습니다)")
    print(f"읽는 위치: 환경변수 우선, 다음으로 프로젝트 루트의 {ENV_FILE_NAME}")
    print()
    for line in render_status_lines(statuses):
        print(line)
    required_absent = [
        status.spec.name
        for status in statuses
        if not status.configured and not status.spec.optional
    ]
    if required_absent:
        print(f"필수 미설정: {', '.join(required_absent)}")
        print("해당 기능을 실행할 때만 오류가 납니다. 나머지 기능과 테스트는 영향받지 않습니다.")
    else:
        print("필수 자격 증명이 모두 설정되었습니다.")
    print("실전 주문 전송: 비활성 (자격 증명 설정과 무관하게 잠금 상태입니다)")


def main() -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8")
    parser = argparse.ArgumentParser(description="자동매매 연구 시스템의 설정과 저장소를 관리합니다.")
    commands = parser.add_subparsers(dest="명령", required=True)
    commands.add_parser("init", help="연구 저장소 준비")
    commands.add_parser("status", help="안전 상태 확인")
    batch = commands.add_parser("batch-replay", help="사전 고정한 개발 후보·예산·체크포인트 재생")
    batch.add_argument("plan", type=Path)
    probe = commands.add_parser("probe-alpaca", help="과거 IEX·SIP 봉의 읽기 권한 확인")
    for arg in ("symbol", "start", "end"):
        probe.add_argument("--"+arg, required=True)
    dash = commands.add_parser("dashboard", help="검증된 연구 결과를 로컬에서 열람")
    dash.add_argument("--port", type=int, default=8000)
    paper = commands.add_parser("paper", help="현재 IEX 시세와 가상 현금으로 별도 모의투자 실행")
    paper.add_argument("strategy", type=Path, help="모의 계좌 및 전략 JSON")
    paper_cases = commands.add_parser("paper-cases", help="모의투자 판단과 청산 결과를 학습 원장에 추가")
    paper_cases.add_argument("account")
    replay_parser = commands.add_parser("replay", help="합성 예제 또는 등록 CSV로 연구 실행")
    replay_parser.add_argument("--scenario", type=Path, help="개발 구간 연구 시나리오 JSON")
    replay_parser.add_argument("--dataset-id", help="라이선스와 해시가 확인된 등록 자료")
    replay_parser.add_argument("--storage", choices=("sqlite", "csv"), default="sqlite", help="등록 자료 조회 방식")
    verify_parser = commands.add_parser("verify-run", help="저장된 연구 실행의 산출물 검증")
    verify_parser.add_argument("directory", type=Path)
    record = commands.add_parser("record-run", help="검증된 연구 실행을 별도 분석 원장과 일지에 기록")
    record.add_argument("directory", type=Path)
    compare = commands.add_parser("compare-runs", help="동일 조건의 연구 실행 비교·기술 제거 보고")
    compare.add_argument("first", type=Path)
    compare.add_argument("second", type=Path)
    compare.add_argument("--removed-technology", help="선언한 단일 제거 기술 ID")
    credentials_parser = commands.add_parser(
        "credentials", help=f"자격 증명 설정 상태 확인 (값은 출력하지 않음)"
    )
    credentials_parser.add_argument(
        "--write-template",
        action="store_true",
        help=f"선언된 이름으로 {ENV_FILE_NAME} 템플릿 생성; 기존 파일은 덮어쓰지 않음",
    )
    register_parser = commands.add_parser("register-data", help="data/raw의 로컬 CSV를 검증하고 매니페스트에 등록")
    register_parser.add_argument("--file", required=True, help="data/raw 안의 CSV 파일 경로")
    register_parser.add_argument("--dataset-id", required=True, help="중복되지 않는 데이터 묶음 ID")
    register_parser.add_argument("--provider", required=True, help="데이터 공급자 이름")
    register_parser.add_argument("--license", required=True, dest="license_name", help="라이선스 또는 이용조건 이름")
    register_parser.add_argument("--license-status", choices={"CONFIRMED", "UNCONFIRMED"}, required=True, help="라이선스 확인 상태")
    register_parser.add_argument("--retrieved-at-utc", required=True, help="자료 수집 시각(시간대 포함 UTC)")
    register_parser.add_argument("--partition", choices=["development","model_selection","locked"], help="사전에 구분한 자료의 용도")
    alpaca_parser = commands.add_parser("download-alpaca", help="Alpaca Basic/IEX 정규장 주식 봉을 무료로 수집")
    alpaca_parser.add_argument("--symbols", required=True, help="쉼표로 구분한 미국 주식 기호")
    alpaca_parser.add_argument("--timeframe", choices={"1Min", "5Min", "15Min", "30Min", "1Hour", "1Day"}, required=True, help="봉 주기")
    alpaca_parser.add_argument("--start", required=True, help="시작 날짜 또는 시간대 포함 RFC 3339 시각")
    alpaca_parser.add_argument("--end", required=True, help="종료 날짜 또는 시간대 포함 RFC 3339 시각")
    alpaca_parser.add_argument("--dataset-id", required=True, help="새 데이터 묶음 ID; 기존 원본은 덮어쓰지 않음")
    alpaca_parser.add_argument("--partition", choices=("development", "model_selection", "locked"),
                               help="수집 전에 확정한 연구 자료 구간")
    args = parser.parse_args()
    root = _project_root(parser)
    # 자격 증명 확인은 설정 파일 검증보다 먼저 처리합니다.
    # 설정이 아직 올바르지 않아도 키 설정 상태를 볼 수 있어야 합니다.
    if args.명령 == "credentials":
        _run_credentials(parser, root, write_template=args.write_template)
        return
    if args.명령 == "paper-cases":
        try:
            print(json.dumps(collect_cases(root, args.account), ensure_ascii=False))
        except (OSError, ValueError, sqlite3.Error) as error:
            parser.error(str(error))
        return
    if args.명령 == "paper":
        try:
            strategy = PaperStrategy(**json.loads(args.strategy.read_bytes()))
            run_worker(root, strategy)
        except KeyboardInterrupt:
            pass
        except (AlpacaDataError, OSError, TypeError, ValueError, KeyError, sqlite3.Error) as error:
            parser.error(f"모의투자 중단: {error}")
        return
    settings = load_project_settings(root)
    database_path = root / settings["runtime"]["learning_database"]
    budget = settings["research"]["research"]["candidate_budget"]
    if args.명령 == "batch-replay":
        try:
            print(json.dumps(batch_replay(root, args.plan), ensure_ascii=False))
        except (KeyError, TypeError, ValueError, OSError) as error:
            parser.error(str(error))
        return
    if args.명령 == "probe-alpaca":
        try:
            print(json.dumps(probe_free_history(root, args.symbol, args.start, args.end), ensure_ascii=False))
        except (AlpacaDataError, ValueError) as error:
            parser.error(str(error))
        return
    if args.명령 == "dashboard":
        with dashboard_server(root, args.port) as server:
            print(f"http://127.0.0.1:{server.server_port}/runs.html", flush=True)
            try:
                server.serve_forever()
            except KeyboardInterrupt:
                pass
        return
    if args.명령 == "replay":
        try:
            artifact = replay(root, args.scenario, args.dataset_id, storage=args.storage)
        except (KeyError, TypeError, ValueError, OSError) as error:
            parser.error(f"연구 실행 중단: {error}")
        print(json.dumps({"run_id": artifact["run_id"], "directory": str(artifact["run_directory"])}, ensure_ascii=False))
        return
    if args.명령 == "verify-run":
        report = verify_backtest_run(args.directory)
        print(json.dumps(report, ensure_ascii=False))
        if not report["valid"]:
            sys.exit(1)
        return
    if args.명령 == "record-run":
        try:
            print(json.dumps(record_run(root, args.directory), ensure_ascii=False))
        except (KeyError, TypeError, OSError, ValueError) as error:
            parser.error(str(error))
        return
    if args.명령 == "compare-runs":
        try:
            print(json.dumps(compare_runs(root, args.first, args.second, args.removed_technology), ensure_ascii=False))
        except (KeyError, TypeError, OSError, ValueError) as error:
            parser.error(str(error))
        return
    if args.명령 == "init":
        store = LearningStore(
            database_path,
            candidate_budget=budget,
            budget_approval_reference=settings["research"]["research"].get("candidate_budget_approval_reference"),
        )
        for relative in ("data/raw", "data/curated", "reports", "logs", "checkpoints", "learning_data/decisions", "learning_data/outcomes", "learning_data/daily_journal", "learning_data/weekly_review", "strategy_management/releases", "strategy_management/candidates", "strategy_management/archive", "strategy_management/rejected_strategies"):
            (root / relative).mkdir(parents=True, exist_ok=True)
        print(f"연구 저장소를 준비했습니다: {database_path}")
        print(f"고유 후보 예산: {store.candidate_budget_status()['limit']}개")
        print("실전 주문 전송: 비활성")
        return
    if args.명령 == "register-data":
        entry = register_local_csv_dataset(
            root,
            args.file,
            dataset_id=args.dataset_id,
            provider=args.provider,
            license_name=args.license_name,
            license_status=args.license_status,
            retrieved_at_utc=args.retrieved_at_utc,
            metadata={"partition": args.partition} if args.partition else None,
        )
        print(json.dumps(entry, ensure_ascii=False, indent=2))
        return
    if args.명령 == "download-alpaca":
        try:
            entry = download_alpaca_iex_dataset(
                root,
                symbols=args.symbols.split(","),
                timeframe=args.timeframe,
                start=args.start,
                end=args.end,
                dataset_id=args.dataset_id,
                partition=args.partition,
            )
        except AlpacaDataError as error:
            parser.error(str(error))
        print(json.dumps(entry, ensure_ascii=False, indent=2))
        return
    report = {
        "실행 모드": settings["runtime"]["mode"],
        "실전 활성화": settings["runtime"]["live_enabled"],
        "주문 전송 활성화": settings["runtime"]["order_submission_enabled"],
        "연구 설정 상태": settings["research"].get("research_status"),
        "검증 설정 상태": settings["validation"].get("state"),
        "후보 예산": _read_candidate_budget(database_path, budget),
        "활성 릴리스": active_release_status(root / "strategy_management" / "ACTIVE_RELEASE.json"),
    }
    print(json.dumps(report, ensure_ascii=False, indent=2))
