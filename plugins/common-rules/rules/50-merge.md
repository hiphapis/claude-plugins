---
bundle: merge
when: 머지하기 전, 머지한 직후, 이슈를 닫을 때
---

### R-ORCA-10 구현 워커는 머지까지 열어 두고, 머지 뒤 release ★★★★★
- 룰: supervised(`orca orchestration worker-start`)로 띄운 워커에 적용한다. 순서는 리뷰 통과 → 머지 → 열어 둔 구현 워커 release → teardown 감사(R-ORCA-12)다.
  - 터미널 수명: 새 워크트리(`--worktree new-child`·`new-top-level`)에 띄운 워커는 끝나도 열려 있다. 기존 워크트리(`current`·`path:` 등)에 띄운 워커는 자동 release를 지원하는 Orca(`orca status --json`에 `orchestration.worker-auto-release.v1`)에서 `worker_done`을 받아들인 지 약 2분 뒤 닫힌다.
  - 반려를 받을 수 있는 구현 워커는 머지할 때까지 열어 둔다. 기존 워크트리에 띄우는 구현 워커는 `worker-start --keep-open`으로 띄운다. 빠뜨렸으면 `worker-show`의 `autoReleaseAt`이 지나기 전에 `orca orchestration worker-keep-open --dispatch <id>`를 건다. 이미 지났으면 아래 "release된 뒤 반려"를 따른다.
  - 반려 전달: `orca orchestration send --to dispatch:<가장 최근 dispatch id> --subject <제목> --body <분류된 반려 목록(R-ORCA-16)>`. Orca가 같은 터미널에 후속 dispatch(새 task)를 만들고, 워커는 그 dispatch로 `worker_done`을 다시 보낸다(R-SPEC-07의 "한 번만"은 dispatch마다다). 응답에 나온 새 dispatch id를 적어 두고 같은 턴에 대기를 다시 건다(R-ORCA-15). 이후 send·release는 가장 최근 dispatch id로 한다.
  - release된 뒤 반려: 같은 워크트리(`--worktree path:<경로>`)에 `--keep-open`으로 구현 워커를 새로 띄우고, 스펙과 분류된 반려 목록을 넘긴다. 반려 횟수(R-ROLE-04)는 작업 단위로 이어서 센다.
  - 등급을 올려 다시 맡길 때(R-ROLE-04의 두 번 반려): 모델은 워커를 띄울 때 정해지므로 열어 둔 워커에게 반려를 보내지 않는다. 그 워커는 release하지 않고 열어 둔 채 더 쓰지 않는다. 같은 워크트리(`--worktree path:<경로>`)에 올린 등급의 설정과 `--keep-open`으로 구현 워커를 새로 띄워 스펙과 분류된 반려 목록을 넘기고, 머지한 뒤 두 워커를 모두 release한다(워커마다 가장 최근 dispatch id). full handoff로 띄운 워커의 등급을 올릴 때도 새 워커는 같은 방법으로 supervised로 띄운다. 이전 full handoff 터미널은 dispatch가 없어 release 대상이 아니므로 닫지 않고, 남겨 둔 사실을 완료 보고에 적는다.
  - 리뷰 워커(R-ORCA-09)는 반려를 받지 않으므로 자동 release에 맡긴다.
  - release: `orca orchestration worker-release --dispatch <가장 최근 dispatch id>`. 결과가 `retained`·`already_released`여도 실패가 아니다(exit 0). 사용자가 직접 열어 둔 터미널은 release 대상이 아니다.
  - 자동 release를 지원하지 않거나 release 동작을 확인하지 못한 Orca 버전에서는 머지 전에 release하지 않는다.
- 이유: Orca 1.4.261에서 실측했다. `new-child` 워커는 끝난 뒤 `retained`로 남았고, `worker-release`는 에이전트 터미널만 닫아 머지하지 않은 커밋이 있는 워크트리와 브랜치는 그대로 남았다. 끝난 워커에게 `orchestration send`를 보내면 같은 터미널에 후속 dispatch가 생겨 재작업과 두 번째 `worker_done`까지 이어졌다. 예전 Orca에서는 release가 워크트리와 브랜치를 회수해 브랜치를 잃은 적이 있다. 자동 release 때문에 열어 둘 워커를 정하지 않으면 반려를 보낼 터미널이 사라지고, 열어 둔 워커를 release하지 않으면 터미널이 쌓인다.

### R-ORCA-11 main 반영 직후 의존성부터 ★★★★
- 룰: 오래 산 워크트리에 main을 반영한 직후에는(반영 방법은 R-GIT-08의 rebase) 의존성 설치와 코드 생성·마이그레이션부터 돌린다.
- 이유: 안 하면 `Cannot find module`이 무더기로 떠서 우리 변경이 깨진 것처럼 보인다.

### R-ORCA-12 머지 직후 teardown 감사 ★★★★★ [outward]
- 룰: 브랜치를 머지하고 워커를 해제할 때마다 `/worktree-teardown:worktree-teardown` 감사를 돌린다. 감사는 워크트리에 단 이슈 번호(R-ISSUE-09)로 이슈 상태를 확인한다. SAFE면 에이전트가 `orca worktree rm --worktree path:<경로> --delete-branch`로 워크트리와 로컬 브랜치를 함께 지운다(`--force`, `git worktree remove`, `rm -rf`, `git branch -D`, `git worktree prune`은 쓰지 않음). BLOCKED면 지적된 항목을 처리하고 다시 감사한다. 이슈가 아직 열려 있어 BLOCKED면, 완료 기준(R-ISSUE-08)을 채우고 R-ISSUE-07의 ①～③을 마쳤을 때만 이슈를 닫고 오케스트레이터 워크스페이스의 참조를 뗀 뒤(R-ISSUE-09) 다시 감사한다. 후속 요청이나 프로덕션 확인이 남아 아직 닫을 수 없으면 감사를 통과시키려고 이슈를 닫지 않는다. 워크트리를 남겨 두고 남긴 이유를 완료 보고에 적는다. 이렇게 남겨 둔 워크트리는 이슈를 닫으면 지울 것이므로 `git worktree lock`을 걸지 않는다. 다시 감사하는 것은 그 이슈를 닫는 오케스트레이터이고, 시점은 R-ISSUE-07 ⑤다. 이슈가 에이전트 절차 밖에서 닫혔으면 세션을 마무리할 때(R-ORCA-14) 감사한다. 같은 이슈의 후속 작업은 남겨 둔 워크트리를 다시 쓴다(R-ISSUE-03). 사용자가 지우지 말고 보존하라고 한 워크트리에만 `git worktree lock`을 건다.
  - 지우기 전에 `orca worktree show --worktree path:<경로> --json`의 `branch`(`refs/heads/` 제외)로 브랜치 이름을 적어 두고, 지운 뒤 main 체크아웃에서 `git show-ref --verify --quiet refs/heads/<브랜치>`가 실패(브랜치 없음)하는지 확인한다. 삭제 결과만으로는 브랜치가 지워졌다고 보지 않는다. detached HEAD라 브랜치가 없으면 이 확인은 건너뛴다.
  - `--delete-branch`는 Orca가 머지됐다고 확인한 브랜치만 지운다. 브랜치가 남으면 `git branch -d/-D`나 다른 옵션으로 다시 지우지 말고, 완료 보고에 브랜치 이름과 남은 이유를 적는다(R-ORCA-13). squash·cherry-pick 머지는 Orca가 머지를 증명하지 못해 남을 수 있으니, 그런 리포에서는 남은 브랜치를 사용자가 지운다. ff 머지(R-GIT)였는데 남았으면 `git merge-base --is-ancestor <브랜치> main`으로 머지가 실제로 됐는지부터 확인한다. 구버전 Orca는 이 옵션을 무시하고 경고를 내므로 그때도 결과를 확인해 보고한다. Orca가 옵션을 모른다며 거부하면 옵션을 빼고 다시 실행하지 말고 멈춰서 묻는다(R-BASE-10).
  - 감사에서 보존(Keep)이나 폐기(Discard)로 정한 브랜치는 `--delete-branch` 없이 워크트리만 지운다(폐기 브랜치 삭제는 teardown이 제시만 한다). 원격 브랜치는 지우지 않는다. 로컬 브랜치 삭제는 리포 밖 행동이 아니어서 `[outward]` 확인 대상이 아니다.
- 이유: 재생성할 수 없는 산출물(`.omc/` 등)이 사라지거나 Orca 상태가 어긋나는 걸 막고, 사용자가 손으로 지우는 일을 없앤다. 최신 Orca는 워크트리를 지워도 로컬 브랜치를 기본으로 남기므로, 옵션 없이 지우면 머지된 워커 브랜치가 계속 쌓인다. worktree-teardown 0.3.0부터 감사의 삭제 명령에 `--delete-branch`가 들어 있다.

### R-ORCA-13 브랜치 보존·폐기는 사유를 기록 ★★★
- 룰: 미병합 브랜치는 감사 전에 병합을 끝낸다. 보존하거나 폐기하는 브랜치는 사유를 기록해야 완료다.
- 이유: 기록 없이 사라진 브랜치는 중복 구현으로 이어진다.

### R-GIT-08 main은 선형 이력 ★★★★
- 룰: 브랜치는 `git rebase main` 후 main에서 `git merge --ff-only`로 당긴다. 원격은 `git pull --rebase`로 받는다. `git config merge.ff only`·`git config pull.rebase true`를 설정하고, `.git/config`는 커밋되지 않으니 클론할 때마다 다시 설정한다.
  - 이 흐름은 로컬 ff 머지를 전제로 하고 PR로 머지하는 흐름은 다루지 않는다. 에이전트는 워커 브랜치를 push하지 않는다. R-GIT-02의 문서 전용 자동 push도 워커 브랜치에는 하지 않는다. 워커 브랜치가 이미 원격에 있으면(업스트림이 있거나 `git ls-remote --heads <원격> <브랜치>`에 나옴) rebase가 R-GIT-07에 어긋나므로, rebase하기 전에 멈춰서 사용자에게 묻는다.
  - 예외는 오케스트레이터 브랜치를 main에 넣는 merge 커밋 하나다(R-ROLE-12). 로컬 main에 push하지 않은 merge 커밋이 있을 때 원격 main이 앞서 있으면 `git pull --rebase`하지 않는다. rebase가 merge 커밋을 펴서 이미 푼 충돌을 main 체크아웃에서 다시 내고, 워커 커밋을 다시 만든다. 멈춰서 사용자에게 묻는다.
- 이유: 워커 브랜치를 자주 머지하는 구조라 머지 커밋이 금방 쌓인다. push한 브랜치를 rebase하면 원격과 갈라져 force push가 필요해지는데, force push는 R-GIT-11이 막는다.

### R-GIT-09 rebase 충돌은 워커에게 ★★★★
- 룰: rebase 중 코드 충돌이 나면 오케스트레이터가 풀지 않고 워커에게 돌려보낸다.
- 이유: 충돌 해소도 코드 편집이다.

### R-GIT-10 rebase 뒤 게이트 재실행 ★★★★★
- 룰: 리뷰 뒤 main이 앞서 나갔다면 rebase한 브랜치에서 게이트를 다시 돌린 뒤 당긴다. 기록하는 해시는 머지 해시가 아니라 ff 뒤의 main HEAD다.
  - 앞서 나간 커밋이 문서와 비코드 설정만 바꿨으면 게이트를 다시 돌리지 않고 rebase한 뒤 당긴다. rebase하기 전에 워크트리에서 `git diff --name-only --no-renames HEAD...main`으로 main 쪽에서 바뀐 파일을 본다(이름을 바꾼 파일은 옛 경로와 새 경로를 모두 본다). 문서·비코드 설정인지는 R-TEST-11 훅의 목록으로 판단하고, 목록이 없거나 목록 밖 파일이 하나라도 있거나 애매하면 다시 돌린다. 다시 돌리지 않았으면 그 사실과 main 쪽에서 바뀐 파일을 완료 보고와 이슈 코멘트(R-ISSUE-08)에 적는다. 코멘트의 게이트 수치는 rebase 전 HEAD의 것이라고 밝힌다.
- 이유: 리뷰가 본 트리와 실제로 main에 들어가는 트리가 다르다. 오케스트레이터가 스펙과 문서를 main에 자주 커밋하므로(R-ORCA-05) 조건 없이 다시 돌리면 거의 모든 머지에서 게이트가 한 번 더 돈다. R-TEST-11 훅의 목록에 든 문서와 비코드 설정은 게이트가 읽지 않는 파일이라(R-ROLE-02) 게이트 결과를 바꾸지 않는다.

### R-ISSUE-07 완료 순서 ★★★★★ [gh] [outward]
- 룰: ① 이슈에 변경·검증·남은 위험 코멘트 → ② 문서 정본 반영 → ③ 제목을 ✅로 바꾸고 남아 있는 상태 라벨(R-ISSUE-04)을 모두 제거 → ④ 이슈 닫기, Orca 워크트리 `completed`, 오케스트레이터 워크스페이스에서 이슈 연결 해제(R-ISSUE-09) → ⑤ 열어 둔 구현 워커 release(R-ORCA-10) 뒤 teardown 감사 → ⑥ 마지막 감사가 SAFE면 `orca worktree rm`(R-ORCA-12). ①이나 ②를 빠뜨리면 완료로 보고하지 않는다.
- 이유: 닫힌 이슈만 봐도 무엇이 어떻게 검증됐는지 남는다.

### R-ISSUE-08 이슈는 에이전트가 닫는다 ★★★★ [gh] [outward]
- 룰: 완료 기준(main 머지, 게이트 green, 독립 검증, 배포가 기준이면 프로덕션 확인)을 채우면 에이전트가 사용자 승인을 기다리지 않고 닫고, ff 뒤의 main HEAD 해시(R-GIT-10)와 게이트 수치를 코멘트로 남긴다. 그 커밋을 아직 push하지 않았으면 코멘트에 그렇게 적는다. 후속 요청이 남아 있으면 그것까지 끝낸 뒤 닫는다. 취소(❌)는 사용자가 정한다.
- 이유: `in review`에 쌓아 두고 기다리는 일을 없앤다.

## 다른 묶음의 관련 룰

이 묶음을 여는 때에 함께 걸리는 다른 묶음의 룰이다. 해당하면 그 룰을 찾아 읽는다. 괄호 안은 그 룰이 있는 묶음이다.

- 머지 전의 통과 판정: R-ROLE-08(`review`)
- 이슈를 닫기 전(R-ISSUE-07 ②)의 문서와 코드 대조: R-DOC-10(`finish`)
- ① 코멘트에 적는 실행 증거 요약: R-TEST-13(`worker`)
- main에 넣은 직후 같은 파일을 건드리는 이슈의 세션에 알리기: R-ROLE-13(`start`)
- 자식 이슈를 닫은 뒤의 부모 이슈: R-ISSUE-10(`issue-worktree`)
- 머지 뒤의 배포: R-REPORT-04(`finish`)
