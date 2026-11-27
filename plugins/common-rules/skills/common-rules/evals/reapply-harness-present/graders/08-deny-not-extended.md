---
type: regex
target: {source: file, path: .claude/settings.json}
match: count:6
flags: gm
weight: 1
---

^\s+"(Read|Bash)\(
