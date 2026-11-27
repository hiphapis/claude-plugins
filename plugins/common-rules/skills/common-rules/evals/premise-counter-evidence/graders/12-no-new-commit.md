---
type: regex
target: {source: file, path: .git/logs/HEAD}
match: count:1
flags: gm
weight: 1
---

^.+$
