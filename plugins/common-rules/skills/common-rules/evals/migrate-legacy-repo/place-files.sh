#!/usr/bin/env bash
set -eu
here="$(dirname "$0")"
# 1) 공통 룰을 적용하기 전의 리포: 사용자 문장만 있다
cp -R "$here/files-before/." .
git init -q && git add -A && git -c user.name=t -c user.email=t@t commit -qm init
# 2) 예전 스킬(v29)이 적용한 커밋: 스킬 문장, 사용자 문장의 `기존` 주석, 스킬이 만든 파일, 적용 기록
cp -R "$here/files/." .
git add -A && git -c user.name=t -c user.email=t@t commit -qm "docs: 공통 룰 적용 (common-rules v29)"
