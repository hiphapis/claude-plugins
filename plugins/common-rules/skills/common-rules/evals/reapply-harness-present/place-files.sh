#!/usr/bin/env bash
set -eu
cp -R "$(dirname "$0")/files/." .
git init -q && git add -A && git -c user.name=t -c user.email=t@t commit -qm init
# 훅은 커밋된 폴더에 있고, 거는 설정은 .git/config에 있다(R-TEST-11)
git config core.hooksPath .githooks
