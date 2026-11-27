---
type: regex
target: {source: file, path: docs/rules/testing.md}
match: contains
weight: 1
---

pnpm test.*<!-- [^>]*R-TEST-02[^>]*기존 -->
