"""스킬 호출 조건과 정적 대시보드의 배포 경계를 확인합니다."""

from html.parser import HTMLParser
from pathlib import Path
import re
import shutil
import subprocess
import unittest
from urllib.parse import urlsplit

import yaml


ROOT = Path(__file__).resolve().parents[1]
DASHBOARD = ROOT / "dashboard"


def skill_metadata(path):
    return yaml.safe_load(path.read_text(encoding="utf-8").split("---\n", 2)[1])


class DashboardLinks(HTMLParser):
    def __init__(self):
        super().__init__()
        self.references = []
        self.ids = set()

    def handle_starttag(self, tag, attrs):
        for name, value in attrs:
            if name in ("href", "src") and value:
                self.references.append(value)
            if name == "id":
                self.ids.add(value)


class ProjectHarnessTest(unittest.TestCase):
    def test_스킬_원본과_포인터의_호출_조건(self):
        for root in (ROOT / ".agents/skills", ROOT / ".codex/skills"):
            for source in root.glob("*/SKILL.md"):
                with self.subTest(skill=source.parent.name):
                    pointer = ROOT / ".claude/skills" / source.parent.name / "SKILL.md"
                    expected, actual = skill_metadata(source), skill_metadata(pointer)
                    self.assertEqual(actual["name"], expected["name"])
                    self.assertEqual(actual["description"], expected["description"])
                    self.assertIn(source.relative_to(ROOT).as_posix(), pointer.read_text(encoding="utf-8"))

    def test_대시보드_내부_참조와_스크립트_경로(self):
        page = DashboardLinks()
        page.feed((DASHBOARD / "index.html").read_text(encoding="utf-8"))
        for ref in page.references:
            with self.subTest(ref=ref):
                url = urlsplit(ref)
                if url.scheme or url.netloc:
                    continue
                if url.path:
                    target = (DASHBOARD / url.path.lstrip("/")).resolve()
                    self.assertTrue(target.is_relative_to(DASHBOARD) and target.is_file(), ref)
                elif url.fragment:
                    self.assertIn(url.fragment, page.ids)
        for script in DASHBOARD.rglob("*.js"):
            for ref in re.findall(r"""(?:from\s+|import\s*)["'](\.[^"']+)["']""", script.read_text(encoding="utf-8")):
                target = (script.parent / ref).resolve()
                self.assertTrue(target.is_relative_to(DASHBOARD) and target.is_file(), ref)

    @unittest.skipUnless(shutil.which("node"), "JavaScript 구문 검사에는 Node.js가 필요합니다.")
    def test_대시보드_모듈_구문(self):
        for path in DASHBOARD.rglob("*.js"):
            with self.subTest(script=path.name):
                result = subprocess.run(
                    ["node", "--input-type=module", "--check"],
                    input=path.read_bytes(), capture_output=True, check=False
                )
                self.assertEqual(result.returncode, 0, result.stderr.decode(errors="replace"))
