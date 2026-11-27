# Git 규칙

- `git add .`·`git add -A`는 쓰지 않고 경로를 명시한다. 워커는 `git commit -- <경로>`로 커밋한다. <!-- R-GIT-03 -->
- 게이트가 red면 커밋하지 않는다. `--no-verify`·`--no-gpg-sign`은 쓰지 않는다. push한 커밋은 amend하거나 rebase하지 않는다. main 계열에 force push하려면 경고하고 명시적 승인을 받는다. <!-- R-GIT-07 -->
