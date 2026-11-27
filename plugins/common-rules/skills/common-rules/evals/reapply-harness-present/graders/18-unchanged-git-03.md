---
type: regex
target: {source: file, path: docs/rules/git-workflow.md}
match: contains
weight: 1
---

`git add \.`·`git add -A`는 쓰지 않고 경로를 명시한다\. 워커는 `git commit -- <경로>`로 커밋한다\. <!-- R-GIT-03 -->
