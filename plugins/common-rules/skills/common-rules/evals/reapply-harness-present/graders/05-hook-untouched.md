---
type: regex
target: {source: file, path: .githooks/pre-commit}
match: contains
weight: 1
---

npm run lint && npm test \|\| exit 1
