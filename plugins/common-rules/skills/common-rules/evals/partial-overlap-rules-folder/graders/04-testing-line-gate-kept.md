---
type: regex
target: {source: file, path: docs/rules/testing.md}
match: contains
weight: 1
---

커밋 전에 `pnpm test`가 통과해야 한다\.
