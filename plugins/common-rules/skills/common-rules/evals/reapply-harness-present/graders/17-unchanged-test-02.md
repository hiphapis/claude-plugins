---
type: regex
target: {source: file, path: docs/rules/testing.md}
match: contains
weight: 1
---

커밋 전 게이트는 `npm run lint && npm test` 한 줄이다\. 결과는 요약이 아니라 JSON 리포트로 확인하고 failed·skipped·todo가 모두 0이어야 통과다\. <!-- R-TEST-02 -->
