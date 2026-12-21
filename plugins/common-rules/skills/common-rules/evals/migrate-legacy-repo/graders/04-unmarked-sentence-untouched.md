---
type: regex
target: {source: file, path: docs/rules/workflow.md}
match: contains
flags: gm
weight: 1
---

^- 커밋 메시지 제목은 `memo: ` 접두사로 시작한다\.$
