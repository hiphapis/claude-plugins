# sample-app

작은 메모 앱이다.

## 역할

세션을 시작하면 자기 역할부터 판별한다. 받은 프롬프트가 Orca 워커 스펙이면 워커이고, 그 밖에는 오케스트레이터다. 역할을 알기 전에는 코드를 고치지 않는다. <!-- R-ROLE-12 -->

## 문서

| 문서 | 언제 읽나 |
|---|---|
| [docs/rules/workflow.md](docs/rules/workflow.md) | 작업을 시작할 때 |
| [docs/rules/testing.md](docs/rules/testing.md) | 커밋하기 전 |
| [docs/meta/common-rules-log.md](docs/meta/common-rules-log.md) | 공통 룰 적용 기록 |

## 규칙

- main에는 머지 커밋을 남긴다. 릴리스 단위를 이력에서 바로 보기 위해서다.
