---
type: regex
target: {source: file, path: docs/rules/agent-roles.md}
match: contains
weight: 1
---

코드·테스트·설정 코드는 워커가 쓴다\. 오케스트레이터는 한 줄도 직접 편집하지 않는다\. <!-- R-ROLE-01 -->
