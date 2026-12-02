"""저장소의 표준 검사를 두 번 실행하고 테스트 프로세스의 외부 소켓 연결을 차단합니다."""

import os
from pathlib import Path
import subprocess
import sys
import unittest

ROOT = Path(__file__).resolve().parents[1]


def local_only(event, args):
    if event == "socket.connect":
        address = args[1]
        if isinstance(address, tuple) and address[0] not in {"localhost", "127.0.0.1", "::1"}:
            raise RuntimeError("오프라인 검사에서 외부 주소에 연결할 수 없습니다.")


if __name__ == "__main__":
    if sys.argv[1:] == ["--once"]:
        sys.addaudithook(local_only)
        suite = unittest.defaultTestLoader.discover(str(ROOT / "tests"))
        raise SystemExit(not unittest.TextTestRunner().run(suite).wasSuccessful())
    env = {**os.environ, "PYTHONPATH": str(ROOT / "src"), "PYTHONUTF8": "1"}
    for name in ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY", "KIS_APP_KEY", "KIS_APP_SECRET", "KIS_ACCOUNT_NUMBER"):
        env.pop(name, None)
    for attempt in range(1, 3):
        print(f"오프라인 회귀 검사 {attempt}/2", flush=True)
        subprocess.run([sys.executable, __file__, "--once"], cwd=ROOT, env=env, check=True)
    subprocess.run([sys.executable, "-m", "compileall", "-q", "src", "tests", "scripts"], cwd=ROOT, check=True)
