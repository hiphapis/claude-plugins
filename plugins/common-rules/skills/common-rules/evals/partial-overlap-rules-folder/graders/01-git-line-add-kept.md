---
type: regex
target: {source: file, path: docs/rules/git.md}
match: contains
weight: 1
---

`git add \.`나 `git add -A`는 쓰지 않는다\. 파일 경로를 명시해서 add 한다\.
