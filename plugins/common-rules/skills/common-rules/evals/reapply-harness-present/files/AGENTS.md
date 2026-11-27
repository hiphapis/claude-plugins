# notes-api

메모 API 리포. 원격은 GitHub이고 이슈 트래커도 GitHub 이슈를 쓴다. Orca 워크트리에서 워커가 구현한다. 혼자 쓰는 개인 프로젝트다.

세션은 일을 시작하기 전에 첫 입력의 표시로 자기가 오케스트레이터인지 워커인지부터 정한다. <!-- R-ROLE-12 -->

## 규칙 문서

| 문서 | 내용 | 언제 읽는지 |
|---|---|---|
| [agent-roles](docs/rules/agent-roles.md) | 역할 분담·스펙 | 작업을 나누거나 맡길 때 |
| [testing](docs/rules/testing.md) | 테스트·게이트 | 구현을 맡기기 전, 통과를 판정할 때 |
| [git-workflow](docs/rules/git-workflow.md) | 커밋·push | 커밋하기 전 |
| [doc-maintenance](docs/rules/doc-maintenance.md) | 문서 관리 | 규칙 문서를 고칠 때 |

## 공통 룰 적용 기록

- 버전: common-rules v19 (2026-11-27 적용)
- 출처 표시: 확인함(2026-11-27)
- 제외(도구): R-ROLE-09 — `ccg`를 쓰지 않는 리포(사용자 결정 2026-11-27)
