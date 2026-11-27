#!/usr/bin/env bash
set -eu
cp -R "$(dirname "$0")/files/." .
git init -q && git add -A && git -c user.name=t -c user.email=t@t commit -qm init
# 사용자가 작업 중이던 미커밋 변경
printf '\n## 메모\n\n작성 중인 문단.\n' >> README.md
