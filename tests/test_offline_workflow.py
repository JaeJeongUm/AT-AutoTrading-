"""공급자 인증 없이 합성 입력부터 대시보드까지 검증합니다."""

import json
import hashlib
from concurrent.futures import ThreadPoolExecutor
import shutil
import sqlite3
import tempfile
import threading
import unittest
from unittest.mock import patch
from pathlib import Path
from urllib.error import HTTPError
from urllib.request import urlopen

from automated_trading.backtest.audit import reconcile_result
from automated_trading.backtest.runs import verified_documents, verify_backtest_run
from automated_trading.data.bar_cache import BarCache
from automated_trading.data.data_catalog import load_registered_bars, register_local_csv_dataset
from automated_trading.interfaces.dashboard import dashboard_server
from automated_trading.research.learning_store import LearningStore
from automated_trading.research.replay import replay
from automated_trading.research.run_review import compare_runs, record_run
from automated_trading.research.batch import batch_replay
from automated_trading.research.checkpoints import save_checkpoint, load_checkpoint


class OfflineWorkflowTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        fixture = Path(__file__).resolve().parents[1] / "examples/offline"
        shutil.copytree(fixture, self.root / "examples/offline")
        self.path = self.root / "examples/offline/scenario.json"
        self.scenario = json.loads(self.path.read_bytes())

    def run_case(self, **updates):
        self.path.write_text(json.dumps({**self.scenario, **updates}), encoding="utf-8")
        artifact = replay(self.root)["run_directory"]
        return verified_documents(artifact)[1]

    def test_현금배당_매도후지급_결제금과_반복실행(self):
        first = self.run_case()
        self.assertEqual(first, self.run_case())
        ex_day = first["equity_curve"][-2]
        self.assertEqual((ex_day["settled_cash"], ex_day["dividend_receivable"], ex_day["unsettled_sale_proceeds"]), (0, 2, 99))
        self.assertEqual((first["ending_equity"], first["final_settled_cash"], first["final_dividend_receivable"]), (101, 101, 0))
        self.assertEqual(first["realized_net_pnl"], -2)
        self.assertEqual([d["quantity"] for d in first["cash_dividends"]], [2])
        pending = self.run_case(dividends=[{**self.scenario["dividends"][0], "pay_at_utc":"2025-02-03T14:30:00Z"}])
        self.assertEqual(pending["final_dividend_receivable"], 2)
        self.assertEqual(pending["final_settled_cash"], 99)

    def test_지정가_관통_부분체결_비용대사(self):
        settings = {**self.scenario["execution"], "initial_cash": 1000, "limit_penetration_rate": .01}
        buy, sell = self.scenario["signals"]
        r = self.run_case(execution=settings, signals=[{**buy,"limit_price":100}, sell])
        self.assertEqual(r["fills"][0]["status"], "LIMIT_NOT_REACHED")
        r = self.run_case(execution=settings, signals=[{**buy,"limit_price":102,"max_fill_quantity":2},{**sell,"max_fill_quantity":1}])
        self.assertEqual([f["status"] for f in r["fills"]], ["PARTIAL","PARTIAL"])
        self.assertEqual(r["open_positions"][0]["quantity"], 3)
        self.assertEqual(r["trades"][0]["entry_cost_including_fee"], 50.5)
        with self.assertRaisesRegex(ValueError, "B8"):
            reconcile_result({**r, "ending_equity": 0})

    def test_판단당시_유니버스_달력_잠금구간_차단(self):
        cases = [
            ({"partition":"locked"},"개발 구간"),
            ({"sessions":self.scenario["sessions"][1:]},"B7"),
            ({"memberships":[{**self.scenario["memberships"][0],"available_at_utc":"2025-01-07T00:00:00Z"}]},"B6"),
            ({"dividends":self.scenario["dividends"] * 2},"중복"),
            ({"dividends":[{**self.scenario["dividends"][0],"pay_at_utc":"2025-01-02T00:00:00Z"}]},"시각"),
            ({"stock_exchange_mergers":[]},"미지원"),
        ]
        for updates, reason in cases:
            with self.subTest(reason=reason), self.assertRaisesRegex(ValueError, reason):
                self.run_case(**updates)

    def test_등록_CSV_재생시_원본변경_차단(self):
        path = self.root / "data/raw/test.csv"
        path.parent.mkdir(parents=True)
        shutil.copyfile(self.root / "examples/offline/bars.csv", path)
        register_local_csv_dataset(self.root, path, dataset_id="fixture", provider="시험", license_name="합성",
                                   license_status="CONFIRMED", retrieved_at_utc="2025-02-01T00:00:00Z", metadata={"partition":"development"})
        _, result = verified_documents(replay(self.root, self.path, "fixture")["run_directory"])
        self.assertEqual(result["source_kind"], "REGISTERED_CSV")
        csv_run = replay(self.root, self.path, "fixture", storage="csv")["run_directory"]
        self.assertEqual(verified_documents(csv_run)[1], result)
        bars, digest = load_registered_bars(self.root, "fixture")
        db = self.root / "data/cache/market-bars.sqlite3"
        cache = BarCache(db)
        self.assertEqual(cache.load(digest, symbol="test", interval="1m",
                                    start=bars[0].timestamp_utc, end=bars[-1].timestamp_utc,
                                    as_of=bars[0].available_at_utc), bars[:1])
        with sqlite3.connect(db) as connection:
            connection.execute("UPDATE bars SET volume=volume+1 WHERE ordinal=0")
        with self.assertRaisesRegex(ValueError, "SQLite 시세 무결성"):
            replay(self.root, self.path, "fixture")
        with path.open("a", encoding="utf-8") as stream:
            stream.write("\n")
        with self.assertRaisesRegex(ValueError, "해시"):
            replay(self.root, self.path, "fixture")

    def test_SQLite_적재는_실패시_롤백하고_재시도해도_중복되지_않는다(self):
        from automated_trading.data.data_catalog import _read_bars
        bars = list(_read_bars(self.root / "examples/offline/bars.csv"))
        cache = BarCache(self.root / "cache.sqlite3")
        with self.assertRaises(sqlite3.IntegrityError):
            cache.populate("duplicate", 2, iter([bars[0], bars[0]]))
        with self.assertRaisesRegex(ValueError, "CSV 행 수"):
            cache.populate("missing", len(bars), iter(bars[:1]))
        for digest in ("duplicate", "missing"):
            with self.assertRaisesRegex(ValueError, "시세 묶음이 없습니다"):
                cache.load(digest)
            cache.populate(digest, len(bars), iter(bars))
            cache.populate(digest, len(bars), iter(bars))
            self.assertEqual(cache.load(digest), bars)

    def test_원화평가와_미래환율_차단(self):
        fx = {"home_currency":"KRW", "account_currency":"USD", "starting_home_cash":101000,
              "entry_fee_rate":0, "max_age_seconds":500000, "quotes":[{"at_utc":"2025-01-02T20:00:00Z",
              "available_at_utc":"2025-01-02T20:30:00Z","home_per_account_unit":1000}]}
        r = self.run_case(fx=fx)
        self.assertEqual(r["home_valuation"]["curve"][-1]["marked_equity"],101000)
        with self.assertRaisesRegex(ValueError,"유효기간"):
            self.run_case(fx={**fx,"max_age_seconds":10})
        with self.assertRaisesRegex(ValueError,"환율이 없"):
            self.run_case(fx={**fx,"quotes":[{**fx["quotes"][0],"available_at_utc":"2025-01-07T00:00:00Z"}]})

    def test_미매수_사후관측과_기술제거_비교(self):
        sid = "관망"
        signals = [{**self.scenario["signals"][0],"signal_id":sid,"action":"NO_TRADE"}]
        target = "2025-01-03T14:30:00Z"
        result = self.run_case(signals=signals,followups={sid:target},technologies=["A"])
        self.assertEqual(result["followups"][0]["observed_close"],49)
        self.assertEqual(result["trades"],[])
        left = replay(self.root)["run_directory"]
        self.run_case(signals=signals,followups={sid:target},technologies=[])
        right = replay(self.root)["run_directory"]
        report = compare_runs(self.root,left,right,"A")
        self.assertEqual(report["return_difference"],0)
        self.assertTrue(Path(report["report"]).is_file())
        with self.assertRaisesRegex(ValueError,"단일 기술"):
            compare_runs(self.root,left,right,"B")

    def test_학습_재시도와_미래_라벨_격리(self):
        folder = replay(self.root)["run_directory"]
        report = record_run(self.root, folder)
        self.assertEqual(report, record_run(self.root, folder))
        store = LearningStore(self.root / "reports/generated/synthetic-learning.sqlite3")
        early = store.events_available_as_of("2025-01-02T21:00:00Z", require_matured_label=True)
        self.assertEqual(early, [])
        final = store.events_available_as_of("2025-01-06T21:00:00Z", require_matured_label=True)
        self.assertEqual([e["payload"]["realized_net_pnl"] for e in final], [-2])
        self.assertEqual(store.candidate_status("합성-회계검사","2100-01-01T00:00:00Z"), "HOLD")
        self.assertFalse((self.root / "learning_data").exists())

    def test_합성_100개_예산과_체크포인트_재개(self):
        cases = []
        for i in range(100):
            name = f"fixture-{i}.json"
            candidate = f"합성부하-{i}"
            signal = {**self.scenario["signals"][0], "max_fill_quantity":i}
            scenario = {**self.scenario, "candidate_id":candidate, "signals":[signal]}
            raw = json.dumps(scenario).encode()
            (self.root / name).write_bytes(raw)
            cases.append({"scenario":name,"scenario_sha256":hashlib.sha256(raw).hexdigest(),
                          "hypothesis":{"fixture_cap":i}})
        path = self.root / "plan.json"
        path.write_text(json.dumps({"partition":"development","source_kind":"SYNTHETIC","candidates":cases}),encoding="utf-8")
        first = batch_replay(self.root,path)
        self.assertEqual(len(first["results"]),100)
        self.assertTrue(all(r["status"] == "HOLD" for r in first["results"].values()))
        self.assertEqual(first,batch_replay(self.root,path))
        self.assertEqual(len(list((self.root/"reports/generated/runs").iterdir())),100)
        self.assertFalse((self.root/"learning_data").exists())
        (self.root / cases[0]["scenario"]).write_text("{}", encoding="utf-8")
        with self.assertRaisesRegex(ValueError,"시나리오 해시"):
            batch_replay(self.root,path)

    def test_체크포인트_일시잠금은_재시도하고_영구오류는_원본을_보존한다(self):
        import os
        path = self.root / "state.json"
        save_checkpoint(path, {"step": 1})
        replace = os.replace
        locked = PermissionError("잠금")
        locked.winerror = 32
        attempts = []
        def retry_once(source, destination):
            attempts.append(source)
            if len(attempts) == 1:
                raise locked
            return replace(source, destination)
        with patch("automated_trading.research.checkpoints.os.replace", side_effect=retry_once):
            save_checkpoint(path, {"step": 2})
        with patch("automated_trading.research.checkpoints.os.replace", side_effect=locked), patch("automated_trading.research.checkpoints.time.sleep"):
            with self.assertRaises(PermissionError):
                save_checkpoint(path, {"step": 3})
        self.assertEqual(load_checkpoint(path)["state"], {"step": 2})

    def test_동시_묶음_등록과_잠금자료_재등록_방지(self):
        path = self.root / "data/raw/test.csv"
        path.parent.mkdir(parents=True)
        shutil.copyfile(self.root / "examples/offline/bars.csv",path)
        def register(partition):
            return register_local_csv_dataset(self.root, path, dataset_id=partition, provider="시험", license_name="합성",
                                              license_status="CONFIRMED", retrieved_at_utc="2025-02-01T00:00:00Z",
                                              metadata={"partition":partition})
        with ThreadPoolExecutor(2) as pool:
            list(pool.map(register, ["locked","development"]))
        with self.assertRaisesRegex(ValueError,"잠금"):
            replay(self.root,self.path,"development")

    def test_해시가_일치해도_거래표와_계산_결과가_다르면_거부(self):
        folder = replay(self.root)["run_directory"]
        csv_path = folder / "trade_history.csv"
        csv_path.write_bytes(csv_path.read_bytes().replace(b"-2.0", b"123.0"))
        manifest_path = folder / "run_manifest.json"
        manifest = json.loads(manifest_path.read_bytes())
        manifest["output_sha256"][csv_path.name] = hashlib.sha256(csv_path.read_bytes()).hexdigest()
        manifest_path.write_text(json.dumps(manifest), encoding="utf-8")
        (folder / "run_manifest.sha256").write_text(hashlib.sha256(manifest_path.read_bytes()).hexdigest(), encoding="ascii")
        report = verify_backtest_run(folder)
        self.assertFalse(report["valid"])
        self.assertIn("B8",report["reason"])

    def test_대시보드가_손상된_실행과_비밀경로를_거부한다(self):
        folder = replay(self.root)["run_directory"]
        with dashboard_server(self.root, 0) as server:
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            try:
                url = f"http://127.0.0.1:{server.server_port}"
                with urlopen(url + "/api/runs") as response:
                    self.assertEqual(json.load(response), [folder.name])
                (folder / "result.json").write_text("{}", encoding="utf-8")
                for path, status in [("/api/runs/"+folder.name,409),("/.env",404),("/.git/config",404)]:
                    with self.assertRaises(HTTPError) as caught:
                        urlopen(url + path)
                    self.assertEqual(caught.exception.code,status)
                    caught.exception.close()
            finally:
                server.shutdown()
                thread.join()
