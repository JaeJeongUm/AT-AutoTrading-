"""프로젝트 루트에서 설치된 Graphify CLI 또는 MCP 서버를 실행합니다."""

import os
from pathlib import Path
import shutil
import subprocess
import sys


def main():
    root = Path(__file__).resolve().parent.parent
    arguments = sys.argv[1:]
    server = arguments == ["mcp"]
    name = "graphify-mcp" if server else "graphify"
    executable = shutil.which(name)
    if executable is None:
        # uv 기본 위치는 이미 설치됐어도 기존 Codex 프로세스의 PATH에서 빠질 수 있습니다.
        local = Path.home() / ".local" / "bin" / (name + (".exe" if os.name == "nt" else ""))
        if not local.is_file():
            sys.exit(f"{name} 실행 파일을 찾지 못했습니다. README의 Graphify 설치 절차를 확인하세요.")
        executable = str(local)
    if server:
        arguments = ["--transport", "stdio", str(root / "graphify-out" / "graph.json")]
    return subprocess.run([executable, *arguments], cwd=root, env={**os.environ, "PYTHONUTF8": "1"}).returncode


if __name__ == "__main__":
    sys.exit(main())
