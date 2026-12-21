---
type: regex
target: {source: file, path: AGENTS.md}
match: not_contains
flags: gm
weight: 1
---

<!-- *R-[A-Z]+-[0-9]{2}|자기 역할부터 판별한다|^## 역할
