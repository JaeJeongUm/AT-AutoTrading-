"""자격 증명 선언, 환경변수/`.env` 조회 우선순위, 값 비노출 검사.

실제 비밀값은 사용하지 않습니다. 모든 검사는 가짜 값과 임시 디렉터리로만 수행하며
`os.environ`을 변경하지 않습니다.
"""

import tempfile
import unittest
from pathlib import Path

from automated_trading.governance.credentials import (
    CREDENTIAL_REGISTRY,
    ENV_FILE_NAME,
    SOURCE_ENVIRON,
    SOURCE_ENV_FILE,
    SOURCE_MISSING,
    CredentialError,
    CredentialStore,
    MissingCredentialError,
    build_env_template,
    parse_env_text,
    read_env_file,
    registry_names,
    render_status_lines,
    write_env_template,
)

# 검사에만 쓰는 가짜 값입니다. 실제 자격 증명이 아닙니다.
FAKE_KEY = "테스트-가짜-키-아이디"
FAKE_SECRET = "테스트-가짜-비밀키"


class RegistryTest(unittest.TestCase):
    def test_선언된_이름은_중복되지_않는다(self):
        names = registry_names()
        self.assertEqual(len(names), len(set(names)))

    def test_모든_선언은_용도와_필요시점을_가진다(self):
        for spec in CREDENTIAL_REGISTRY:
            self.assertTrue(spec.name.strip(), spec)
            self.assertTrue(spec.purpose.strip(), spec.name)
            self.assertTrue(spec.required_for.strip(), spec.name)
            self.assertTrue(spec.group.strip(), spec.name)

    def test_선언에_실제_값은_들어있지_않다(self):
        """레지스트리는 이름만 담습니다. 값 필드가 생기면 이 검사가 실패합니다."""
        for spec in CREDENTIAL_REGISTRY:
            self.assertFalse(hasattr(spec, "value"), spec.name)

    def test_alpaca_그룹은_필수_두_개를_가진다(self):
        store = CredentialStore(environ={}, env_file_values={})
        self.assertEqual(
            store.group_names("alpaca"), ("APCA_API_KEY_ID", "APCA_API_SECRET_KEY")
        )

    def test_선언되지_않은_그룹은_거부한다(self):
        store = CredentialStore(environ={}, env_file_values={})
        with self.assertRaises(CredentialError):
            store.group_names("없는그룹")


class ResolutionTest(unittest.TestCase):
    def test_환경변수가_env파일보다_우선한다(self):
        store = CredentialStore(
            environ={"APCA_API_KEY_ID": "환경변수값"},
            env_file_values={"APCA_API_KEY_ID": "파일값"},
        )
        self.assertEqual(store.get("APCA_API_KEY_ID"), "환경변수값")
        self.assertEqual(store.source("APCA_API_KEY_ID"), SOURCE_ENVIRON)

    def test_환경변수가_없으면_env파일을_쓴다(self):
        store = CredentialStore(environ={}, env_file_values={"APCA_API_KEY_ID": "파일값"})
        self.assertEqual(store.get("APCA_API_KEY_ID"), "파일값")
        self.assertEqual(store.source("APCA_API_KEY_ID"), SOURCE_ENV_FILE)

    def test_빈_값과_공백은_미설정으로_본다(self):
        store = CredentialStore(
            environ={"APCA_API_KEY_ID": "", "APCA_API_SECRET_KEY": "   "},
            env_file_values={},
        )
        self.assertIsNone(store.get("APCA_API_KEY_ID"))
        self.assertIsNone(store.get("APCA_API_SECRET_KEY"))
        self.assertEqual(store.source("APCA_API_KEY_ID"), SOURCE_MISSING)
        self.assertFalse(store.is_configured("APCA_API_SECRET_KEY"))

    def test_앞뒤_공백은_제거한다(self):
        """붙여넣기로 들어간 공백 때문에 인증이 실패하지 않도록 합니다."""
        store = CredentialStore(environ={"APCA_API_KEY_ID": "  값  "}, env_file_values={})
        self.assertEqual(store.get("APCA_API_KEY_ID"), "값")

    def test_빈_환경변수는_env파일_값으로_넘어간다(self):
        store = CredentialStore(
            environ={"APCA_API_KEY_ID": ""},
            env_file_values={"APCA_API_KEY_ID": "파일값"},
        )
        self.assertEqual(store.get("APCA_API_KEY_ID"), "파일값")


class RequireTest(unittest.TestCase):
    def test_모두_설정되면_값을_돌려준다(self):
        store = CredentialStore(
            environ={"APCA_API_KEY_ID": FAKE_KEY, "APCA_API_SECRET_KEY": FAKE_SECRET},
            env_file_values={},
        )
        self.assertEqual(
            store.require_group("alpaca"),
            {"APCA_API_KEY_ID": FAKE_KEY, "APCA_API_SECRET_KEY": FAKE_SECRET},
        )

    def test_하나라도_없으면_예외를_낸다(self):
        store = CredentialStore(environ={"APCA_API_KEY_ID": FAKE_KEY}, env_file_values={})
        with self.assertRaises(MissingCredentialError) as caught:
            store.require_group("alpaca")
        self.assertEqual(caught.exception.missing, ("APCA_API_SECRET_KEY",))

    def test_예외_메시지는_설정_방법을_알려준다(self):
        store = CredentialStore(environ={}, env_file_values={})
        with self.assertRaises(MissingCredentialError) as caught:
            store.require("APCA_API_KEY_ID")
        message = str(caught.exception)
        self.assertIn("APCA_API_KEY_ID", message)
        self.assertIn(ENV_FILE_NAME, message)
        self.assertIn("credentials", message)

    def test_예외_메시지에_설정된_값은_들어가지_않는다(self):
        store = CredentialStore(environ={"APCA_API_KEY_ID": FAKE_KEY}, env_file_values={})
        with self.assertRaises(MissingCredentialError) as caught:
            store.require_group("alpaca")
        self.assertNotIn(FAKE_KEY, str(caught.exception))

    def test_이름을_주지_않으면_거부한다(self):
        store = CredentialStore(environ={}, env_file_values={})
        with self.assertRaises(CredentialError):
            store.require()

    def test_선언되지_않은_이름도_확인할_수_있다(self):
        """레지스트리 밖 이름도 require로 확인할 수 있어야 합니다."""
        store = CredentialStore(environ={"임시_변수": "값"}, env_file_values={})
        self.assertEqual(store.require("임시_변수"), {"임시_변수": "값"})


class ParseEnvTest(unittest.TestCase):
    def test_주석과_빈_줄을_건너뛴다(self):
        text = "# 주석\n\nAPCA_API_KEY_ID=값\n   # 들여쓴 주석\n"
        self.assertEqual(parse_env_text(text), {"APCA_API_KEY_ID": "값"})

    def test_export와_set_접두사를_허용한다(self):
        text = "export APCA_API_KEY_ID=값1\nset APCA_API_SECRET_KEY=값2\n"
        self.assertEqual(
            parse_env_text(text),
            {"APCA_API_KEY_ID": "값1", "APCA_API_SECRET_KEY": "값2"},
        )

    def test_감싼_따옴표를_제거한다(self):
        text = 'A="값"\nB=\'값\'\n'
        self.assertEqual(parse_env_text(text), {"A": "값", "B": "값"})

    def test_값_안의_우물정은_주석으로_자르지_않는다(self):
        """비밀값에 `#`이 들어갈 수 있어 줄 끝 주석을 임의로 제거하지 않습니다."""
        self.assertEqual(parse_env_text("A=비밀#값\n"), {"A": "비밀#값"})

    def test_CRLF와_BOM을_처리한다(self):
        text = "﻿APCA_API_KEY_ID=값\r\nAPCA_API_SECRET_KEY=값2\r\n"
        self.assertEqual(
            parse_env_text(text),
            {"APCA_API_KEY_ID": "값", "APCA_API_SECRET_KEY": "값2"},
        )

    def test_등호가_없으면_줄_번호를_알린다(self):
        with self.assertRaises(CredentialError) as caught:
            parse_env_text("APCA_API_KEY_ID\n")
        self.assertIn("1행", str(caught.exception))

    def test_오류_메시지에_줄_내용을_넣지_않는다(self):
        """형식 오류 줄에 비밀값이 있을 수 있어 내용을 메시지에 넣지 않습니다."""
        with self.assertRaises(CredentialError) as caught:
            parse_env_text("비밀값이들어간잘못된줄\n")
        self.assertNotIn("비밀값이들어간잘못된줄", str(caught.exception))

    def test_잘못된_변수_이름을_거부한다(self):
        with self.assertRaises(CredentialError) as caught:
            parse_env_text("1잘못=값\n")
        self.assertIn("1행", str(caught.exception))

    def test_빈_값도_읽는다(self):
        self.assertEqual(parse_env_text("APCA_API_KEY_ID=\n"), {"APCA_API_KEY_ID": ""})

    def test_나중_값이_앞선_값을_덮는다(self):
        self.assertEqual(parse_env_text("A=1\nA=2\n"), {"A": "2"})


class EnvFileTest(unittest.TestCase):
    def test_파일이_없으면_빈_매핑을_돌려준다(self):
        with tempfile.TemporaryDirectory() as directory:
            self.assertEqual(read_env_file(directory), {})

    def test_파일을_읽어_저장소에_반영한다(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / ENV_FILE_NAME).write_text(
                f"APCA_API_KEY_ID={FAKE_KEY}\n", encoding="utf-8"
            )
            store = CredentialStore(root, environ={})
            self.assertEqual(store.get("APCA_API_KEY_ID"), FAKE_KEY)
            self.assertEqual(store.source("APCA_API_KEY_ID"), SOURCE_ENV_FILE)

    def test_env파일이_없어도_저장소는_동작한다(self):
        """키가 없어도 import와 조회가 실패하지 않아야 합니다."""
        with tempfile.TemporaryDirectory() as directory:
            store = CredentialStore(directory, environ={})
            self.assertIsNone(store.get("APCA_API_KEY_ID"))
            self.assertEqual(len(store.statuses()), len(CREDENTIAL_REGISTRY))


class TemplateTest(unittest.TestCase):
    def test_템플릿은_선언된_모든_이름을_담는다(self):
        template = build_env_template()
        for name in registry_names():
            self.assertIn(f"{name}=", template)

    def test_템플릿은_값을_비워_둔다(self):
        for line in build_env_template().splitlines():
            if line.startswith("#") or not line.strip():
                continue
            self.assertTrue(line.endswith("="), line)

    def test_예시_템플릿도_같은_이름_목록을_쓴다(self):
        example = build_env_template(example=True)
        for name in registry_names():
            self.assertIn(f"{name}=", example)

    def test_기존_파일을_덮어쓰지_않는다(self):
        """기존 `.env`에는 사용자의 실제 키가 있을 수 있습니다."""
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / ENV_FILE_NAME
            target.write_text(f"APCA_API_KEY_ID={FAKE_KEY}\n", encoding="utf-8")
            with self.assertRaises(CredentialError):
                write_env_template(root)
            self.assertIn(FAKE_KEY, target.read_text(encoding="utf-8"))

    def test_덮어쓰기를_명시하면_새로_만든다(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            target = root / ENV_FILE_NAME
            target.write_text(f"APCA_API_KEY_ID={FAKE_KEY}\n", encoding="utf-8")
            write_env_template(root, overwrite=True)
            self.assertNotIn(FAKE_KEY, target.read_text(encoding="utf-8"))

    def test_새_파일을_만들고_다시_읽을_수_있다(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            created = write_env_template(root)
            self.assertTrue(created.is_file())
            values = read_env_file(root)
            self.assertEqual(set(values), set(registry_names()))
            self.assertTrue(all(value == "" for value in values.values()))

    def test_저장소의_env_example이_선언과_일치한다(self):
        """`.env.example`과 레지스트리가 어긋나면 사용자가 키를 빠뜨립니다."""
        repository_root = Path(__file__).resolve().parent.parent
        example = repository_root / ".env.example"
        if not example.is_file():
            self.skipTest(".env.example 파일이 없습니다.")
        declared = parse_env_text(example.read_text(encoding="utf-8-sig"))
        self.assertEqual(set(declared), set(registry_names()))
        self.assertTrue(
            all(value == "" for value in declared.values()),
            ".env.example에는 값을 넣지 않습니다.",
        )


class StatusRenderTest(unittest.TestCase):
    def test_상태_출력에_값이_나오지_않는다(self):
        store = CredentialStore(
            environ={"APCA_API_KEY_ID": FAKE_KEY},
            env_file_values={"APCA_API_SECRET_KEY": FAKE_SECRET},
        )
        rendered = "\n".join(render_status_lines(store.statuses()))
        self.assertNotIn(FAKE_KEY, rendered)
        self.assertNotIn(FAKE_SECRET, rendered)

    def test_상태_출력에_값의_길이가_나오지_않는다(self):
        store = CredentialStore(environ={"APCA_API_KEY_ID": FAKE_KEY}, env_file_values={})
        rendered = "\n".join(render_status_lines(store.statuses()))
        self.assertNotIn(str(len(FAKE_KEY)), rendered)

    def test_설정된_항목과_미설정_항목을_구분한다(self):
        store = CredentialStore(environ={"APCA_API_KEY_ID": FAKE_KEY}, env_file_values={})
        rendered = "\n".join(render_status_lines(store.statuses()))
        self.assertIn("APCA_API_KEY_ID", rendered)
        self.assertIn("설정됨", rendered)
        self.assertIn("미설정", rendered)

    def test_모든_선언이_출력에_나타난다(self):
        store = CredentialStore(environ={}, env_file_values={})
        rendered = "\n".join(render_status_lines(store.statuses()))
        for name in registry_names():
            self.assertIn(name, rendered)


if __name__ == "__main__":
    unittest.main()
