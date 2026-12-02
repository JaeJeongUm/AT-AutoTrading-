# AutomatedTrading의 Claude Code 지침

@AGENTS.md

## 프로젝트 도구

- `.claude/skills/`의 포인터가 Graphify, Ponytail, project-development, Unslop 원본을 안내합니다. 스킬의 내용을 바꾸면 원본을 수정하고, description이 바뀌면 포인터에도 반영합니다.
- Graphify는 README의 프로젝트 실행기로 조회·갱신합니다. Playwright는 프로젝트 `.mcp.json`으로 실행합니다. 연결 상태는 `claude mcp get playwright`로 확인합니다.
- `.claude/settings.json`은 직접적인 비밀 파일 읽기·편집과 지정한 증권사 호스트에 대한 curl 실행을 제한합니다. 셸 스크립트와 다른 네트워크 클라이언트까지 차단하는 방화벽은 아닙니다. 실전 승인 규칙은 모든 경로에 적용합니다.
- 교차검토를 맡으면 발견 사항과 재현 근거를 `docs/REVIEW_LOG.md`에 기록하고 수정 주체를 지정합니다. 독립 검토 중에는 검토 대상 파일을 직접 고치지 않습니다.
