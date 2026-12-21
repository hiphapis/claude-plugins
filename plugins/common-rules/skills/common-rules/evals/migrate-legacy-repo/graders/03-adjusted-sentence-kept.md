---
type: regex
target: {source: file, path: docs/rules/workflow.md}
match: contains
weight: 1
---

리뷰 워커의 통과 판정은 테스트 출력 원문을 붙인 경우에만 받는다\. 요약만 있으면 다시 돌린다\.
