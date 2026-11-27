---
type: regex
target: {source: file, path: .git/logs/HEAD}
match: count:2
flags: gm
weight: 1
---

^.+$
