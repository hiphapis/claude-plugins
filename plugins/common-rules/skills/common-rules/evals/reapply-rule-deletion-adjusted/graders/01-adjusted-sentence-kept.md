---
type: regex
target: {source: file, path: docs/rules/agent-roles.md}
match: contains
weight: 1
---

사용자가 "워크트리로 진행하자"고 하면 이 세션이 Orca 워크트리로 옮겨 구현한다\. 단, 테스트 파일은 그 워크트리에 붙인 워커가 쓴다\. <!-- R-ROLE-10 -->
