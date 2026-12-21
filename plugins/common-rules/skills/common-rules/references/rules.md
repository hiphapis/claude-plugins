# 공통 룰 카탈로그 안내

룰 본문은 플러그인 루트의 `rules/` 폴더에 시점별 묶음 파일로 있다. 버전은 `rules/00-always.md` 머리의 `version` 값 한 곳에 적고, 버전별 변경과 지운 룰은 플러그인 루트의 `CHANGELOG.md`에 있다.

이 파일에는 카탈로그의 표시 규칙과 도구 의존 표만 남아 있다. 스킬을 다시 쓸 때 스킬 쪽으로 옮긴다.

- 형식: `### <ID> <제목> <별점> <전제 태그>` 다음에 **룰**과 **이유**를 적는다. 별점은 모든 프로젝트에 기본으로 깔 가치를 나타낸다(★5가 가장 높음).
- Orca 사용이 기본 전제다. 이 룰은 Orca 위에서 오케스트레이터·워커로 일하는 방식을 기준으로 정했으므로, Orca 룰은 태그 없이 모든 리포에 들어간다.
- 전제 태그: `[gh]` GitHub 이슈 사용 · `[vault]` `docs/` 문서 체계 · `[ko]` 한국어 문서 · `[personal]` 개인 선호. 태그가 없으면 모든 리포에 해당한다.
- 처리 표시: `[outward]` 리포 밖으로 나가는 행동(push, 이슈 종료, 배포)을 에이전트가 묻지 않고 하게 만드는 룰. 기존 룰에 대응 문장이 없어도 넣기 전에 사용자에게 확인한다. 룰의 일부만 해당하면(R-ISSUE-07의 ④ 이슈 닫기, R-ORCA-12의 "이슈를 닫고 … 다시 감사") 그 부분만 확인 대상이다.
- 전제 태그가 둘 이상이면 모두 충족해야 한다.
- 도구 의존: 아래 룰은 해당 도구가 있어야 지킬 수 있다. 스킬은 적용할 때 이 표로 도구 유무를 확인한다(SKILL.md 3단계).

  | 도구 | 확인 | 설치 | 기대는 룰 |
  |---|---|---|---|
  | Orca (`orca` CLI) | `command -v orca` | 안내만: 데스크톱 앱 <https://github.com/stablyai/orca> | 카탈로그 전체의 전제. 직접 쓰는 룰: R-ORCA 전부, R-ROLE-06～08·11·13, R-SPEC-05～09, R-ISSUE-06·07·09, R-DOC-11 |
  | `gh` CLI | `command -v gh` | `brew install gh` → 사용자가 `gh auth login` | `[gh]` 룰 |
  | worktree-teardown 플러그인 | 세션 스킬 목록에 `worktree-teardown:worktree-teardown` | `claude plugin install worktree-teardown@hiphapis` → 세션 재시작. 0.3.0 이상이어야 한다(삭제 명령에 `--delete-branch` 포함, R-ORCA-12). 낮으면 `claude plugin update worktree-teardown@hiphapis` | R-ORCA-12, R-ISSUE-07(감사 부분) |
  | oh-my-claudecode `ccg` | 세션 스킬 목록에 `oh-my-claudecode:ccg`, `command -v codex`·`command -v gemini` | `claude plugin install oh-my-claudecode --marketplace Yeachan-Heo/oh-my-claudecode` → 세션 재시작. Codex·Gemini CLI는 안내만 | R-ROLE-09 |
  | `ego-browser` 스킬 | 세션 스킬 목록에 `ego-browser` | 안내만: ego 앱이 함께 설치함 | R-BASE-05, R-TEST-13(R-BASE-05를 끄지 않은 리포의 화면 확인) |
  | humanize-korean 플러그인 | 세션 스킬 목록에 `humanize-korean:humanize-korean` | `claude plugin install humanize-korean --marketplace epoko77-ai/im-not-ai` → 세션 재시작 | R-DOC-07 |
- R-ROLE-04의 모델·effort는 리포가 채울 값이 아니라 의도적으로 내장한 현재값이다. 바뀌면 `rules/30-dispatch.md`의 R-ROLE-04만 고치고 버전을 올린다.
