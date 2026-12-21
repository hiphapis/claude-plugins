"""common-rules 훅(hooks/session_start.py)이 세션에 넣는 내용 검사.

훅은 세션마다 룰을 넣는 유일한 경로다. 조용히 틀리면 룰이 빠지거나, 꺼 둔 리포에 룰이 들어간다.
훅은 서브프로세스로 돌리고 HOME을 임시 폴더로 바꾼다. 실제 `~/.claude/common-rules.json`을 읽지 않게 하기 위해서다.
설계: docs/plans/2026-12-11-common-rules-auto-load.md §4～§9, §14
"""

from __future__ import annotations

import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from conftest import PLUGINS_DIR, load_json, read

PLUGIN = PLUGINS_DIR / "common-rules"
HOOK = PLUGIN / "hooks" / "session_start.py"
HOOKS_JSON = PLUGIN / "hooks" / "hooks.json"
RULES_DIR = PLUGIN / "rules"
OUTPUT_LIMIT = 9000  # 훅 출력 상한 10,000자에서 여유를 둔 값
MODES = ("always", "index", "subagent")
SYSTEM_PYTHON = Path("/usr/bin/python3")

_spec = importlib.util.spec_from_file_location("common_rules_session_start", HOOK)
hook = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(hook)

ID_GROUP = re.compile(r"R-([A-Z]+)-(\d{2})((?:[～·]\d{2})*)")


def expand_ids(text: str) -> set[str]:
    out = set()
    for cat, first, tail in ID_GROUP.findall(text):
        nums = [int(first)]
        for sep, n in re.findall(r"([～·])(\d{2})", tail):
            nums.extend(range(nums[-1] + 1, int(n) + 1) if sep == "～" else [int(n)])
        out |= {f"R-{cat}-{n:02d}" for n in nums}
    return out


CATALOG = hook.load_catalog()
ALWAYS_IDS = {r["id"] for r in CATALOG["always"]["rules"]}
BUNDLE_IDS = {r["id"] for b in CATALOG["bundles"] for r in b["rules"]}
GH_IDS = {i for i, r in CATALOG["rules"].items() if "gh" in r["tags"]}
VAULT_IDS = {i for i, r in CATALOG["rules"].items() if "vault" in r["tags"]}
GITHUB = "https://github.com/someone/project.git"


# ---- 도구 ----


def _env(home: Path, path: str | None = None, project_dir: Path | None = None) -> dict:
    return {
        **({} if project_dir is None else {"CLAUDE_PROJECT_DIR": str(project_dir)}),
        "HOME": str(home),
        "PATH": os.environ["PATH"] if path is None else path,
        "LC_ALL": "C",  # 훅은 로캘이 무엇이든 UTF-8로 읽고 써야 한다
        "GIT_CONFIG_GLOBAL": os.devnull,
        "GIT_CONFIG_NOSYSTEM": "1",
        "GIT_AUTHOR_NAME": "t",
        "GIT_AUTHOR_EMAIL": "t@example.invalid",
        "GIT_COMMITTER_NAME": "t",
        "GIT_COMMITTER_EMAIL": "t@example.invalid",
    }


def _git(cwd: Path, home: Path, *args: str) -> str:
    r = subprocess.run(["git", *args], cwd=cwd, env=_env(home), capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return r.stdout.strip()


@pytest.fixture
def home(tmp_path) -> Path:
    path = tmp_path / "home"
    path.mkdir()
    return path


@pytest.fixture
def make_repo(tmp_path, home):
    """추적되는 파일이 든 리포를 만든다. `docs/guide/a.md`를 기본으로 두어 [vault]가 켜진다."""
    count = iter(range(100))

    def make(remote: str | None = GITHUB, files: dict[str, str] | None = None, untracked: dict[str, str] | None = None):
        repo = tmp_path / f"repo{next(count)}"
        repo.mkdir()
        _git(repo, home, "init", "-q", "-b", "main")
        if remote:
            _git(repo, home, "remote", "add", "origin", remote)
        for name, text in {"README.md": "# r\n", **({"docs/guide/a.md": "a\n"} if files is None else files)}.items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text, encoding="utf-8")
        _git(repo, home, "add", "-A")
        _git(repo, home, "commit", "-q", "-m", "init")
        for name, text in (untracked or {}).items():
            (repo / name).parent.mkdir(parents=True, exist_ok=True)
            (repo / name).write_text(text, encoding="utf-8")
        return repo

    return make


def write_config(home: Path, config) -> Path:
    path = home / ".claude" / "common-rules.json"
    path.parent.mkdir(exist_ok=True)
    path.write_text(config if isinstance(config, str) else json.dumps(config), encoding="utf-8")
    return path


def run_hook(
    mode: str,
    cwd: Path,
    home: Path,
    script: Path = HOOK,
    python: str = sys.executable,
    path: str | None = None,
    project_dir: Path | None = None,
):
    """(종료 코드, 표준 출력, hookSpecificOutput 또는 None)."""
    r = subprocess.run(
        [python, str(script), mode],
        cwd=cwd,
        env=_env(home, path, project_dir),
        stdin=subprocess.DEVNULL,
        capture_output=True,
        timeout=30,
    )
    out = r.stdout.decode("utf-8")
    assert not r.stderr, r.stderr.decode("utf-8", "replace")
    if not out.strip():
        return r.returncode, out, None
    payload = json.loads(out)
    assert set(payload) == {"hookSpecificOutput"}
    assert set(payload["hookSpecificOutput"]) == {"hookEventName", "additionalContext"}
    return r.returncode, out, payload["hookSpecificOutput"]


def context(mode: str, cwd: Path, home: Path, **kw) -> str:
    code, _, spec = run_hook(mode, cwd, home, **kw)
    assert code == 0
    assert spec is not None, f"{mode} 훅이 아무것도 내지 않았다"
    return spec["additionalContext"]


def silent(mode: str, cwd: Path, home: Path) -> bool:
    code, out, _ = run_hook(mode, cwd, home)
    assert code == 0
    return out == ""


def heading_ids(text: str) -> set[str]:
    return set(re.findall(r"^### (R-[A-Z]+-\d{2}) ", text, re.M))


def listed_ids(text: str) -> set[str]:
    """안내의 「묶음별 룰」에 적힌 룰 ID."""
    return set(re.findall(r"^- (R-[A-Z]+-\d{2}) ", text.split("## 묶음별 룰", 1)[1], re.M))


# ---- 출력 형식 ----


@pytest.mark.parametrize("mode", MODES)
def test_output_is_additional_context_under_the_limit(mode, make_repo, home):
    _, out, spec = run_hook(mode, make_repo(), home)
    assert spec["hookEventName"] == ("SubagentStart" if mode == "subagent" else "SessionStart")
    assert 0 < len(spec["additionalContext"]) <= OUTPUT_LIMIT, f"{mode} 출력이 {len(spec['additionalContext'])}자다"
    assert "\\u" not in out, "한글을 \\u로 내보내면 훅 출력의 글자 수 상한을 여섯 배로 쓴다"


def test_output_stays_under_the_limit_with_every_rule_on(make_repo, home):
    """태그가 모두 켜진 리포가 가장 길다. 넘으면 상시 룰을 묶음으로 내리거나 묶음을 나눈다(설계 §5.3)."""
    repo = make_repo()
    always, index = context("always", repo, home), context("index", repo, home)
    assert heading_ids(always) == ALWAYS_IDS
    assert listed_ids(index) == BUNDLE_IDS, "묶음의 룰이 모두 목차에 있어야 한다"
    assert len(always) <= OUTPUT_LIMIT and len(index) <= OUTPUT_LIMIT


@pytest.mark.skipif(not SYSTEM_PYTHON.exists(), reason="시스템 python3가 없다")
@pytest.mark.parametrize("mode", MODES)
def test_hook_runs_on_system_python(mode, make_repo, home):
    """훅은 어느 python3로 돌지 모른다. 새 문법을 쓰면 옛 인터프리터에서 안내도 못 내고 죽는다."""
    repo = make_repo()
    assert context(mode, repo, home, python=str(SYSTEM_PYTHON)) == context(mode, repo, home)


def test_heads_point_at_each_other_and_replace_earlier_copies(make_repo, home):
    """두 훅은 별도 프로세스라 한쪽만 들어올 수 있고, 재개할 때마다 사본이 는다(설계 §4)."""
    repo = make_repo()
    always = context("always", repo, home).split("### ", 1)[0]
    index = context("index", repo, home).split("## ", 1)[0]
    assert "공통 룰 상시 룰" in always.splitlines()[0] and "공통 룰 안내" in index.splitlines()[0]
    assert "앞서 들어온 「공통 룰 상시 룰」이 있으면 이것이 대체한다" in always
    assert "「공통 룰 안내」에 있다. 안내가 보이지 않으면 사용자에게 알린다" in always
    assert "앞서 들어온 「공통 룰 안내」가 있으면 이 안내가 대체한다" in index
    assert "「공통 룰 상시 룰」이라는 다른 글로 함께 들어온다. 상시 룰이 보이지 않으면 사용자에게 알린다" in index


def test_index_states_versions_and_what_to_do_on_mismatch(make_repo, home):
    index = context("index", make_repo(), home)
    version = load_json(PLUGIN / ".claude-plugin" / "plugin.json")["version"]
    assert f"(공통 룰 v{CATALOG['version']}, 플러그인 {version})" in index.splitlines()[0]
    assert f"공통 룰 v{CATALOG['version']}" in context("always", make_repo(), home).splitlines()[0]
    # 스펙에 버전을 적게 하는 룰(R-SPEC-01)과 같은 말을 써야 워커가 무엇을 견줄지 안다
    assert "워커: 받은 프롬프트 첫머리(스펙 머리말, R-SPEC-01)에 적힌 공통 룰 버전이 이 안내의 버전과 다르면 일은 계속하고, `worker_done`에 두 버전을 적는다" in index
    assert "버전이 적혀 있지 않으면 아무것도 하지 않는다" in index
    assert "한 줄 수정처럼 작은 요청도 같다" in index, "작은 요청에서 묶음을 열지 않고 바로 고친다(sonnet으로 확인)"
    assert "오케스트레이터: `worker_done`에 버전이 다르다고 적혀 있으면 사용자에게 알린다" in index
    spec = CATALOG["rules"]["R-SPEC-01"]["text"]
    assert "「공통 룰 안내」 첫 줄의 `공통 룰 vN`" in spec, "안내의 첫 줄이 스펙에 적을 버전의 출처다"


def test_index_names_the_bundle_folder_and_every_bundle_file(make_repo, home):
    index = context("index", make_repo(), home)
    folder = Path(re.search(r"^폴더: `(.+)`$", index, re.M).group(1))
    assert folder == RULES_DIR and folder.is_dir()
    rows = re.findall(r"^\| ([a-z-]+) \| `(\d\d-[a-z-]+\.md)` \| (.+) \|$", index, re.M)
    assert {f for _, f, _ in rows} == {p.name for p in RULES_DIR.glob("*.md")} - {"00-always.md"}
    assert len(rows) == 11
    for name, fname, when in rows:
        text = read(folder / fname)
        assert f"bundle: {name}\n" in text and f"when: {when}\n" in text
    assert "그 일을 하기 전에 그 묶음 파일을 읽는다" in index
    assert "읽기가 실패하면 사용자에게 알린다" in index
    assert "요약되면 읽어 둔 묶음은 대화에서 사라진다" in index


# ---- 넣지 않는 경우 ----


@pytest.mark.parametrize("mode", MODES)
def test_outside_a_git_repo_nothing_is_emitted(mode, tmp_path, home):
    plain = tmp_path / "plain"
    plain.mkdir()
    assert silent(mode, plain, home)


@pytest.mark.parametrize("mode", MODES)
def test_disabled_repo_gets_nothing(mode, make_repo, home):
    repo = make_repo()
    write_config(home, {"repos": {"github.com/someone/project": {"enabled": False}}})
    assert silent(mode, repo, home)


def test_repo_enabled_overrides_default(make_repo, home):
    on, other = make_repo(), make_repo(remote="https://github.com/someone/other")
    write_config(home, {"default": {"enabled": False}, "repos": {"github.com/someone/project": {"enabled": True}}})
    assert heading_ids(context("always", on, home)) == ALWAYS_IDS
    assert all(silent(m, other, home) for m in MODES)


def test_repo_key_in_config_may_be_written_as_a_url(make_repo, home):
    """대소문자나 `.git`이 다르다고 꺼 둔 리포에 룰이 들어가면 안 된다."""
    repo = make_repo()
    write_config(home, {"repos": {"git@GitHub.com:Someone/Project.git": {"enabled": False}}})
    assert all(silent(m, repo, home) for m in MODES)


def test_missing_config_means_rules_are_on(make_repo, home):
    repo = make_repo()
    assert not (home / ".claude").exists()
    assert heading_ids(context("always", repo, home)) == ALWAYS_IDS
    assert "이 리포에서 끄거나 빠진 룰은 없다" in context("index", repo, home)
    assert "절차의 한 단계로 가리키면" not in context("index", repo, home)


def test_index_says_what_to_do_with_steps_that_point_at_skipped_rules(make_repo, home):
    """사용자 결정(2026-12-21): 끈 룰을 다른 룰이 단계로 가리키면(R-ORCA-12를 끈 리포의 teardown 감사 등)
    건너뛰고 보고에 적는다. 이 줄이 없으면 건너뛸지, 감사 없이 지울지 에이전트가 추측한다."""
    repo = make_repo()
    write_config(home, {"default": {"skip": ["R-ORCA-12"]}})
    index = context("index", repo, home)
    assert "그 단계는 건너뛰고, 건너뛴 것을 완료 보고(워커는 `worker_done`)에 적는다" in index
    assert index.index("이 리포에서 끈 룰") < index.index("절차의 한 단계로 가리키면") < index.index("## 묶음을 여는 방법")


BAD_CONFIGS = {
    "broken-json": ('{"default": {"enabled": true}', "JSON으로 읽을 수 없다"),
    "not-an-object": ("[]", "`맨 위`가 객체가 아니다"),
    "type": ({"repos": {"github.com/someone/project": {"enabled": "false"}}}, "enabled`가 true·false가 아니다"),
    "unknown-top-key": ({"repo": {}}, "모르는 키가 있다: repo"),
    "unknown-entry-key": ({"default": {"enable": False}}, "모르는 키가 있다: enable"),
    "default-tags": ({"default": {"tags": {"gh": False}}}, "모르는 키가 있다: tags"),
    "unknown-rule": ({"default": {"skip": ["R-GIT-99"]}}, "없는 룰 ID가 있다: R-GIT-99"),
    "skip-not-list": ({"default": {"skip": "R-GIT-02"}}, "skip`이 룰 ID 문자열의 목록이 아니다"),
    "unknown-tag": ({"repos": {"github.com/a/b": {"tags": {"ko": False}}}}, "모르는 태그가 있다: ko"),
    "tag-type": ({"repos": {"github.com/a/b": {"tags": {"gh": "no"}}}}, "tags`의 값이 true·false가 아니다"),
    "duplicate-key": (
        '{"repos": {"github.com/someone/project": {"enabled": false}, "github.com/someone/project": {"skip": []}}}',
        "같은 키가 두 번 나온다: github.com/someone/project",
    ),
    "same-repo-twice": (
        {"repos": {"github.com/a/b": {}, "https://github.com/A/B.git": {"enabled": False}}},
        "같은 리포다",
    ),
}


@pytest.mark.parametrize("name", BAD_CONFIGS)
def test_bad_config_injects_no_rules_and_says_what_is_wrong(name, make_repo, home):
    """틀린 부분만 무시하고 읽으면 오타 하나로 함께 쓰는 리포에서 룰이 켜진다."""
    config, reason = BAD_CONFIGS[name]
    repo = make_repo()
    path = write_config(home, config)
    assert silent("always", repo, home) and silent("subagent", repo, home)
    notice = context("index", repo, home)
    assert notice.startswith(f"공통 룰 설정 파일을 읽지 못해 룰을 넣지 않았다: `{path}`, ")
    assert reason in notice and notice.endswith("사용자에게 알린다.")
    assert "\n" not in notice.strip() and "R-BASE-01" not in notice


@pytest.mark.parametrize("kind", ["broken-symlink", "directory"])
def test_config_that_exists_but_cannot_be_read_is_an_error(kind, make_repo, home):
    """끊어진 링크를 "파일이 없다"로 보면 기본값이 되어, 꺼 둔 리포에서 룰이 켜진다."""
    repo = make_repo()
    path = home / ".claude" / "common-rules.json"
    path.parent.mkdir()
    if kind == "broken-symlink":
        path.symlink_to(home / "dotfiles" / "moved-away.json")
    else:
        path.mkdir()
    assert silent("always", repo, home) and silent("subagent", repo, home)
    notice = context("index", repo, home)
    assert notice.startswith("공통 룰 설정 파일을 읽지 못해 룰을 넣지 않았다: ") and "파일을 읽을 수 없다" in notice


def test_deleted_rule_id_in_skip_is_accepted(make_repo, home):
    """룰을 지운 날 설정에 남은 ID 때문에 모든 리포에서 룰이 꺼지면 안 된다. 지운 룰은 CHANGELOG.md의 표에 있다."""
    assert "R-ROLE-10" in CATALOG["deleted"] and "R-ROLE-10" not in CATALOG["rules"]
    repo = make_repo()
    write_config(home, {"default": {"skip": ["R-ROLE-10", "R-ROLE-09"]}})
    index = context("index", repo, home)
    assert "이 리포에서 끈 룰: R-ROLE-09." in index
    assert heading_ids(context("always", repo, home)) == ALWAYS_IDS


# ---- 옛 방식 리포 ----

LEGACY_NOTICE = (
    "이 리포는 공통 룰을 문서에 복사해 둔 옛 방식이다. 리포 문서의 룰을 따른다. "
    "옮기려면 `/common-rules`로 마이그레이션한다."
)


@pytest.mark.parametrize(
    "files",
    [
        {"docs/90-meta/common-rules-log.md": "기록\n"},
        {"docs/common-rules-log.md": "기록\n"},
        {"AGENTS.md": "# 룰\n\n## 공통 룰 적용 기록\n\n- 버전: common-rules v33\n"},
        {"CLAUDE.md": "## 공통 룰 적용 기록\n"},
    ],
    ids=["log-in-docs-subfolder", "log-in-docs", "agents-section", "claude-section"],
)
def test_legacy_repo_gets_one_notice_and_no_rules(files, make_repo, home):
    """룰까지 넣으면 리포에 복사된 옛 문장과 새 룰이 함께 들어가 서로 부딪힌다."""
    repo = make_repo(files=files)
    sub = repo / "src" / "deep"
    sub.mkdir(parents=True)
    for cwd in (repo, sub):
        assert context("index", cwd, home) == LEGACY_NOTICE
        assert silent("always", cwd, home) and silent("subagent", cwd, home)


@pytest.mark.parametrize(
    "kw",
    [
        {"files": {"plugins/x/evals/common-rules-log.md": "픽스처\n"}},
        {"files": {"docs/guide/a.md": "a\n"}, "untracked": {"docs/common-rules-log.md": "추적 안 됨\n"}},
        {"files": {"AGENTS.md": "# 룰\n", "CLAUDE.md": "## 공통 룰 적용 기록\n"}},
        {"files": {"docs/plan.md": "예시: `## 공통 룰 적용 기록` 절을 둔다\n## 다른 절\n"}},
    ],
    ids=["log-outside-docs", "untracked-log", "agents-md-is-the-entry-file", "section-named-in-other-doc"],
)
def test_lookalikes_are_not_legacy(kw, make_repo, home):
    repo = make_repo(**kw)
    assert heading_ids(context("always", repo, home)) >= ALWAYS_IDS - VAULT_IDS
    assert context("index", repo, home) != LEGACY_NOTICE


# ---- 끈 룰 ----


def test_skipped_rules_leave_the_always_text_and_the_listing(make_repo, home, tmp_path):
    repo = make_repo()
    write_config(
        home,
        {"default": {"skip": ["R-ROLE-09"]}, "repos": {"github.com/someone/project": {"skip": ["R-GIT-02", "R-BASE-05"]}}},
    )
    always, index = context("always", repo, home), context("index", repo, home)
    assert heading_ids(always) == ALWAYS_IDS - {"R-BASE-05"}
    assert listed_ids(index) == BUNDLE_IDS - {"R-ROLE-09", "R-GIT-02"}
    line = next(l for l in index.splitlines() if l.startswith("- 이 리포에서 끈 룰: "))
    assert expand_ids(line) == {"R-ROLE-09", "R-GIT-02", "R-BASE-05"}, "default.skip과 리포의 skip을 합친다"
    assert line.endswith("묶음 본문에 있어도 따르지 않는다.")

    # 워크트리는 커밋되지 않은 파일을 물려받지 않지만 설정은 홈에 있으므로 같은 결과가 나온다
    wt = tmp_path / "wt"
    _git(repo, home, "worktree", "add", "-q", str(wt), "-b", "feature")
    assert context("always", wt, home) == always and context("index", wt, home) == index


def test_bundle_with_every_rule_off_disappears_from_the_table(make_repo, home):
    repo = make_repo()
    write_config(home, {"default": {"skip": ["R-ORCA-19"]}})
    index = context("index", repo, home)
    assert "`45-limit.md`" not in index and "### limit" not in index
    assert "`50-merge.md`" in index


# ---- 세션을 연 폴더 ----


@pytest.mark.parametrize("mode", MODES)
def test_repo_is_judged_from_where_the_session_was_opened(mode, make_repo, home, tmp_path):
    """세션이 다른 폴더로 옮겨 간 뒤에 도는 훅(요약 뒤, 서브에이전트)도 세션을 시작할 때와 같은 판정을 해야 한다."""
    opened = make_repo()
    other = make_repo(remote="git@gitlab.example.com:someone/else.git", files={})
    plain = tmp_path / "plain"
    plain.mkdir()
    expected = context(mode, opened, home)
    for cwd in (opened / "docs", other, plain):
        assert context(mode, cwd, home, project_dir=opened) == expected
    # 세션을 리포 밖에서 열었으면 리포 안으로 옮겨 가도 넣지 않는다
    code, out, _ = run_hook(mode, opened, home, project_dir=plain)
    assert code == 0 and out == ""


def test_missing_project_dir_falls_back_to_the_current_folder(make_repo, home, tmp_path):
    repo = make_repo()
    assert context("index", repo, home, project_dir=tmp_path / "gone") == context("index", repo, home)


# ---- 리포 키 ----


@pytest.mark.parametrize(
    "url",
    [
        "git@github.com:Someone/Project.git",
        "https://github.com/someone/project",
        "https://github.com/someone/project.git/",
        "HTTPS://GitHub.com/Someone/Project.git",
        "https://github.com/Someone/Project.GIT",
        "https://github.com//someone/project.git//",
        "ssh://git@github.com:22/someone/project.git",
        "https://user:s3cret-token@github.com/someone/project.git",
        "git://github.com/someone/project",
    ],
)
def test_remote_urls_of_one_repo_share_a_key(url):
    assert hook.normalize_repo_key(url) == "github.com/someone/project"


def test_repo_key_never_carries_credentials(make_repo, home):
    """키는 헤더로 세션에 들어간다."""
    repo = make_repo(remote="https://someone:s3cret-token@github.com/someone/project.git")
    index = context("index", repo, home)
    assert "s3cret-token" not in index and "- 이 리포의 키: `github.com/someone/project`" in index


def test_scp_style_colon_is_a_path_separator_not_a_port():
    assert hook.normalize_repo_key("git@example.com:2222/team/repo.git") == "example.com/2222/team/repo"
    assert hook.normalize_repo_key("example.com:repo.git") == "example.com/repo"
    assert hook.normalize_repo_key("/srv/Git/Repo.git") == "/srv/Git/Repo", "경로는 대소문자를 바꾸지 않는다"
    assert hook.normalize_repo_key("/srv/Git/Repo/.git/") == "/srv/Git/Repo"


def test_shorthand_remote_is_expanded_before_keying(make_repo, home):
    """`url.<base>.insteadOf`로 줄여 적은 원격은 실제 주소의 키가 돼야 설정의 키와 맞는다."""
    repo = make_repo(remote="gh:someone/project")
    _git(repo, home, "config", "url.git@github.com:.insteadOf", "gh:")
    index = context("index", repo, home)
    assert "- 이 리포의 키: `github.com/someone/project`" in index
    assert off_tag_ids(index, "gh") is None
    write_config(home, {"repos": {"github.com/someone/project": {"enabled": False}}})
    assert all(silent(m, repo, home) for m in MODES)


def test_local_path_remote_matches_however_the_key_is_written(make_repo, home, tmp_path):
    repo = make_repo(remote=str(tmp_path / "Bare" / "team.git"))
    key = str(tmp_path / "Bare" / "team")
    assert f"- 이 리포의 키: `{key}`" in context("index", repo, home)
    for written in (key, key + ".git", key + ".git/"):
        write_config(home, {"repos": {written: {"enabled": False}}})
        assert silent("always", repo, home), f"설정에 `{written}`로 적어도 같은 리포여야 한다"


def test_repo_without_remote_uses_the_common_git_dir(make_repo, home, tmp_path):
    repo = make_repo(remote=None)
    common = _git(repo, home, "rev-parse", "--path-format=absolute", "--git-common-dir")
    assert common.startswith("/") and common.endswith("/.git")
    expected = common[: -len("/.git")]  # 키는 끝의 `.git`을 뗀 꼴이다
    wt = tmp_path / "wt"
    _git(repo, home, "worktree", "add", "-q", str(wt), "-b", "feature")
    for cwd in (repo, wt):
        assert f"- 이 리포의 키: `{expected}`" in context("index", cwd, home)
    for written in (expected, common, common + "/"):
        write_config(home, {"repos": {written: {"enabled": False}}})
        assert silent("index", repo, home) and silent("always", wt, home), f"설정에 `{written}`로 적어도 꺼져야 한다"


# ---- 전제 태그 ----


def off_tag_ids(index: str, tag: str) -> set[str] | None:
    line = next((l for l in index.splitlines() if l.startswith(f"- 이 리포에 해당하지 않는 태그 `[{tag}]`의 룰: ")), None)
    return None if line is None else expand_ids(line)


def test_tags_are_judged_from_the_remote_and_tracked_docs(make_repo, home):
    assert GH_IDS and VAULT_IDS
    full = context("index", make_repo(), home)
    assert off_tag_ids(full, "gh") is None and off_tag_ids(full, "vault") is None

    plain = make_repo(remote="git@gitlab.example.com:someone/project.git", files={"docs/README.md": "읽어 보기\n"})
    index = context("index", plain, home)
    assert off_tag_ids(index, "gh") == GH_IDS, "origin이 github.com이 아니면 [gh] 룰을 뺀다"
    assert off_tag_ids(index, "vault") == VAULT_IDS, "docs/ 바로 아래에만 파일이 있으면 [vault]가 아니다"
    assert listed_ids(index) == BUNDLE_IDS - GH_IDS - VAULT_IDS
    assert heading_ids(context("always", plain, home)) == ALWAYS_IDS - VAULT_IDS


def test_untracked_docs_do_not_turn_vault_on(make_repo, home):
    """무시된 파일은 메인 체크아웃에만 있다. 그것까지 보면 워크트리와 판정이 갈린다."""
    repo = make_repo(files={}, untracked={"docs/notes/draft.md": "초안\n"})
    assert off_tag_ids(context("index", repo, home), "vault") == VAULT_IDS


def test_korean_doc_paths_count_for_vault(make_repo, home):
    repo = make_repo(files={"docs/설계/결정.md": "결정\n"})
    assert off_tag_ids(context("index", repo, home), "vault") is None


def test_tags_in_config_override_the_judgement(make_repo, home):
    repo = make_repo(remote="git@gitlab.example.com:someone/project.git", files={"docs/guide/a.md": "a\n"})
    write_config(home, {"repos": {"gitlab.example.com/someone/project": {"tags": {"gh": True, "vault": False}}}})
    index = context("index", repo, home)
    assert off_tag_ids(index, "gh") is None
    assert off_tag_ids(index, "vault") == VAULT_IDS


def test_rule_that_is_both_skipped_and_off_by_tag_is_listed_once(make_repo, home):
    gh_rule = sorted(GH_IDS)[0]
    repo = make_repo(remote="git@gitlab.example.com:someone/project.git")
    write_config(home, {"default": {"skip": [gh_rule]}})
    index = context("index", repo, home)
    assert off_tag_ids(index, "gh") == GH_IDS - {gh_rule}
    assert f"- 이 리포에서 끈 룰: {gh_rule}." in index


def test_every_tag_in_the_catalog_is_classified():
    """모르는 태그는 훅이 예외로 막는다. 새 태그를 만들면 판정할지, 늘 켤지, 표시인지 정해야 한다."""
    used = {t for r in CATALOG["rules"].values() for t in r["tags"]}
    assert used <= hook.KNOWN_TAGS
    assert set(hook.JUDGED_TAGS) == {"gh", "vault"} and set(hook.ALWAYS_ON_TAGS) == {"ko", "personal"}


# ---- 서브에이전트 ----


def test_subagent_string_matches_the_role_rule(make_repo, home):
    """서브에이전트용 문장은 R-ROLE-12의 문장에서 주어와 참조 ID를 뺀 것이다. 관리할 글이 둘이라 어긋나기 쉽다."""
    rule = CATALOG["rules"]["R-ROLE-12"]["text"]
    source = re.search(r"서브에이전트는 (받은 지시만 하고.+?결과에 적어 돌려준다\.)", rule).group(1)
    assert re.sub(r"\(R-[A-Z]+-\d{2}\)", "", source) == hook.SUBAGENT_ROLE
    text = context("subagent", make_repo(), home)
    assert text.startswith(f"공통 룰 v{CATALOG['version']}(서브에이전트용). 너는 서브에이전트다. {hook.SUBAGENT_ROLE} 출력은 한글로 쓴다. ")
    path = Path(re.search(r"다른 공통 룰이 필요하면 `(.+?)`를 읽는다\.", text).group(1))
    assert path == RULES_DIR / "00-always.md" and path.is_file()
    assert "따르지 않는 룰" not in text, "끄거나 빠진 룰이 없으면 그 문장을 뺀다"


def test_subagent_string_lists_the_same_rules_as_the_header(make_repo, home):
    repo = make_repo(remote="git@gitlab.example.com:someone/project.git", files={})
    write_config(home, {"default": {"skip": ["R-ROLE-09", "R-BASE-04"]}})
    index, text = context("index", repo, home), context("subagent", repo, home)
    header = expand_ids("\n".join(l for l in index.splitlines() if "따르지 않는다." in l))
    assert header == GH_IDS | VAULT_IDS | {"R-ROLE-09", "R-BASE-04"}
    assert expand_ids(text.split("이 리포에서 따르지 않는 룰: ", 1)[1]) == header
    assert "출력은 한글로 쓴다" not in text, "R-BASE-04를 끈 리포에서는 한글 문장을 뺀다"
    assert len(text) <= OUTPUT_LIMIT


# ---- 실패 ----


@pytest.fixture
def broken_plugin(tmp_path):
    """묶음 하나에 모르는 태그를 넣은 플러그인 사본."""
    copy = tmp_path / "plugin copy"  # 설치 경로에 공백이 들 수 있다
    shutil.copytree(PLUGIN, copy)
    path = copy / "rules" / "75-commit.md"
    path.write_text(read(path).replace("★★★★★ [outward]", "★★★★★ [outwrad]", 1), encoding="utf-8")
    return copy / "hooks" / "session_start.py"


@pytest.mark.parametrize(
    "mode, expected",
    [
        ("always", "공통 룰(상시 룰)을 불러오지 못했다: "),
        ("index", "공통 룰(안내)을 불러오지 못했다: "),
        ("subagent", "공통 룰(서브에이전트용)을 불러오지 못했다: "),
    ],
)
def test_failure_is_reported_by_each_hook_with_exit_code_zero(mode, expected, broken_plugin, make_repo, home):
    """조용히 실패하면 룰이 빠진 것을 아무도 모른다. 두 SessionStart 훅은 한쪽만 실패할 수 있으므로 각자 알린다."""
    code, _, spec = run_hook(mode, make_repo(), home, script=broken_plugin)
    assert code == 0
    text = spec["additionalContext"]
    assert text.startswith(expected) and "outwrad" in text and "\n" not in text
    assert text.endswith("이 사실을 결과에 적어 돌려준다." if mode == "subagent" else "사용자에게 알린다.")
    assert spec["hookEventName"] == ("SubagentStart" if mode == "subagent" else "SessionStart")


@pytest.mark.parametrize("mode", MODES)
def test_broken_catalog_says_nothing_outside_a_repo(mode, broken_plugin, tmp_path, home):
    plain = tmp_path / "plain"
    plain.mkdir()
    code, out, _ = run_hook(mode, plain, home, script=broken_plugin)
    assert code == 0 and out == ""


@pytest.mark.parametrize("mode", MODES)
def test_missing_git_is_reported_not_taken_for_no_repo(mode, make_repo, home, tmp_path):
    """git이 PATH에 없는 환경에서 "리포가 아니다"로 보면 룰이 빠진 것을 아무도 모른다."""
    empty = tmp_path / "bin"
    empty.mkdir()
    code, _, spec = run_hook(mode, make_repo(), home, path=str(empty))
    assert code == 0
    assert "불러오지 못했다: RuntimeError: git을 실행하지 못했다" in spec["additionalContext"]


@pytest.mark.parametrize(
    "stderr, reported",
    [("fatal: detected dubious ownership in repository at '/x'", True), ("fatal: not a git repository (or any of the parent directories): .git", False)],
    ids=["other-failure", "not-a-repo"],
)
def test_only_the_not_a_repository_failure_is_silent(stderr, reported, make_repo, home, tmp_path):
    fake = tmp_path / "bin"
    fake.mkdir()
    script = fake / "git"
    script.write_text(f"#!/bin/sh\necho \"{stderr}\" >&2\nexit 128\n", encoding="utf-8")
    script.chmod(0o755)
    code, out, spec = run_hook("index", make_repo(), home, path=str(fake))
    assert code == 0
    if reported:
        assert "git 리포인지 확인하지 못했다: fatal: detected dubious ownership" in spec["additionalContext"]
    else:
        assert out == ""


def test_git_calls_share_one_time_budget(monkeypatch, tmp_path):
    """훅 전체 제한(10초)에 걸려 죽으면 안내도 못 낸다. git 호출을 모두 합쳐 그 전에 멈춘다."""
    timeout = load_json(HOOKS_JSON)["hooks"]["SessionStart"][0]["hooks"][0]["timeout"]
    assert hook.GIT_BUDGET_SECONDS < timeout
    monkeypatch.setattr(hook, "GIT_BUDGET_SECONDS", 0.0)
    with pytest.raises(RuntimeError, match="제한 시간"):
        hook.git(["rev-parse", "--is-inside-work-tree"], tmp_path)


def test_related_section_is_not_part_of_the_last_rule(tmp_path, make_repo, home):
    """묶음 끝의 「다른 묶음의 관련 룰」 절이 마지막 룰의 본문에 붙으면, 그 룰을 끈 리포에서 절이 함께 사라진다."""
    copy = tmp_path / "plugin"
    shutil.copytree(PLUGIN, copy)
    path = copy / "rules" / "00-always.md"
    path.write_text(read(path).rstrip("\n") + "\n\n## 다른 묶음의 관련 룰\n\n- 예: R-GIT-01(`commit`)\n", encoding="utf-8")
    _, _, spec = run_hook("always", make_repo(), home, script=copy / "hooks" / "session_start.py")
    assert "불러오지 못했다" in spec["additionalContext"] and "절을 둘 수 없다" in spec["additionalContext"]
    for bundle in CATALOG["bundles"]:
        last = bundle["rules"][-1]["text"]
        assert "## " not in last.replace("### ", ""), f"{bundle['file']}의 마지막 룰에 룰이 아닌 절이 붙었다"


def test_copied_plugin_points_at_its_own_rules_folder(tmp_path, make_repo, home):
    """헤더의 경로는 훅 파일이 놓인 자리에서 구한다. 버전마다 설치 폴더가 다르다."""
    copy = tmp_path / "plugin copy"
    shutil.copytree(PLUGIN, copy)
    index = context("index", make_repo(), home, script=copy / "hooks" / "session_start.py")
    assert f"폴더: `{copy / 'rules'}`" in index


def test_unknown_mode_is_reported(make_repo, home):
    _, _, spec = run_hook("bogus", make_repo(), home)
    assert "불러오지 못했다" in spec["additionalContext"] and "bogus" in spec["additionalContext"]


# ---- hooks.json ----


def test_hooks_json_wires_the_three_modes():
    hooks = load_json(HOOKS_JSON)["hooks"]
    assert set(hooks) == {"SessionStart", "SubagentStart"}
    (start,), (sub,) = hooks["SessionStart"], hooks["SubagentStart"]
    # SessionStart가 도는 다섯 경우를 모두 적는다. 요약과 /clear 뒤에는 앞의 주입 내용이 사라진다.
    assert set(start["matcher"].split("|")) == {"startup", "resume", "clear", "compact", "fork"}
    assert "matcher" not in sub, "지금은 모든 종류의 서브에이전트에 넣는다"

    def modes(entry):
        out = []
        for h in entry["hooks"]:
            assert h["type"] == "command" and h["timeout"] == 10
            m = re.fullmatch(r'python3 "\$\{CLAUDE_PLUGIN_ROOT\}/hooks/session_start\.py" ([a-z]+)', h["command"])
            assert m, f"경로를 따옴표로 감싸지 않으면 공백이 든 설치 경로에서 깨진다: {h['command']}"
            out.append(m.group(1))
        return out

    # 출력 상한은 훅마다 따로 잰다. 상시 룰과 안내를 한 훅으로 합치면 10,000자를 넘는다.
    assert modes(start) == ["always", "index"] and modes(sub) == ["subagent"]
    assert set(modes(start) + modes(sub)) == set(hook.EVENTS)


# ---- 스킬의 상태 보기 (status) ----
# 훅이 아니라 `/common-rules`가 상태 보기와 설정에 쓴다. 설정에 적는 키가 훅이 구한 키와 다르면
# 끈다고 적어도 룰이 꺼지지 않는다. 그래서 훅과 같은 함수로 판정하고, 훅이 아무것도 내지 않는
# 경우(꺼 둔 리포, 옛 방식, 설정 오류)에도 키와 태그를 낸다.


def run_status(home: Path, folder: Path | None = None, cwd: Path | None = None) -> tuple[int, dict]:
    args = [sys.executable, str(HOOK), "status", *([] if folder is None else [str(folder)])]
    r = subprocess.run(args, cwd=cwd or folder, env=_env(home), capture_output=True, timeout=30)
    assert not r.stderr, r.stderr.decode("utf-8", "replace")
    return r.returncode, json.loads(r.stdout.decode("utf-8"))


def test_status_reports_the_same_key_and_exclusions_as_the_header(make_repo, home):
    repo = make_repo(files={"README.md": "# r\n"})  # docs/ 없음 → [vault] 해당 없음
    write_config(home, {"default": {"skip": ["R-ROLE-09"]}, "repos": {GITHUB: {"skip": ["R-GIT-02"]}}})
    code, st = run_status(home, repo)
    index = context("index", repo, home)
    assert code == 0 and st["hook"] == "rules" and st["enabled"] is True
    assert f"- 이 리포의 키: `{st['key']}`" in index
    assert st["config"]["entry_key"] == GITHUB, "기존 항목은 파일에 적힌 그대로의 키로 찾아 고친다"
    assert st["skip"] == {"default": ["R-ROLE-09"], "repo": ["R-GIT-02"]}
    assert st["tags"]["vault"] == {"judged": False, "override": None, "value": False}
    assert set(st["off_tags"]["vault"]) == VAULT_IDS - {"R-ROLE-09", "R-GIT-02"}
    assert set(st["excluded"]) == {"R-ROLE-09", "R-GIT-02"} | VAULT_IDS
    assert st["version"] == CATALOG["version"] and st["rules_dir"] == str(RULES_DIR)


def test_status_still_shows_the_key_for_a_disabled_repo(make_repo, home):
    repo = make_repo()
    write_config(home, {"repos": {GITHUB: {"enabled": False}}})
    code, st = run_status(home, repo)
    assert code == 0 and silent("index", repo, home)
    assert st["hook"] == "off" and st["enabled"] is False and st["enabled_from"] == "repo"
    assert st["key"] == "github.com/someone/project"


def test_status_shows_legacy_evidence(make_repo, home):
    repo = make_repo(files={"docs/90-meta/common-rules-log.md": "기록\n", "AGENTS.md": "## 공통 룰 적용 기록\n"})
    _, st = run_status(home, repo)
    assert st["hook"] == "legacy" and st["legacy"] is True
    assert st["legacy_evidence"] == ["docs/90-meta/common-rules-log.md", "AGENTS.md의 「공통 룰 적용 기록」 절"]


def test_status_reports_a_config_error_with_the_key(make_repo, home):
    repo = make_repo()
    write_config(home, {"repos": {GITHUB: {"skip": ["R-NOPE-01"]}}})
    code, st = run_status(home, repo)
    assert code == 0 and st["hook"] == "config_error"
    assert "R-NOPE-01" in st["config"]["error"] and st["key"] == "github.com/someone/project"
    assert "enabled" not in st and "excluded" not in st, "설정을 읽지 못했으면 켜짐과 끈 룰을 지어내지 않는다"


def test_status_shows_tag_overrides(make_repo, home):
    repo = make_repo()
    write_config(home, {"repos": {"github.com/someone/project": {"tags": {"gh": False}}}})
    _, st = run_status(home, repo)
    assert st["tags"]["gh"] == {"judged": True, "override": False, "value": False}
    assert set(st["off_tags"]["gh"]) == GH_IDS


def test_status_outside_a_repo_and_from_a_subfolder(make_repo, home, tmp_path):
    outside = tmp_path / "plain"
    outside.mkdir()
    assert run_status(home, outside) == (0, {"folder": str(outside), "in_repo": False, "hook": "not_repo"})
    repo = make_repo()
    sub = repo / "src"
    sub.mkdir()
    _, st = run_status(home, cwd=sub)  # 폴더를 주지 않으면 현재 폴더(또는 CLAUDE_PROJECT_DIR)를 본다
    assert st["root"] == str(repo.resolve()) or Path(st["root"]).resolve() == repo.resolve()


def test_status_failure_is_json_with_exit_code_one(broken_plugin, make_repo, home):
    r = subprocess.run(
        [sys.executable, str(broken_plugin), "status", str(make_repo())],
        env=_env(home), capture_output=True, timeout=30,
    )
    assert r.returncode == 1 and "error" in json.loads(r.stdout.decode("utf-8"))


def test_status_reports_a_missing_folder_as_such(home, tmp_path):
    code, st = run_status(home, tmp_path / "nope", cwd=tmp_path)
    assert code == 1 and "폴더가 없다" in st["error"], "없는 폴더를 git이 없는 것으로 보고하면 원인을 잘못 찾는다"


def test_status_reads_a_candidate_config_without_touching_the_real_one(make_repo, home, tmp_path):
    repo = make_repo(files={"README.md": "# r\n"})
    real = write_config(home, {"repos": {GITHUB: {"skip": ["R-GIT-02"]}}})
    candidate = tmp_path / "candidate.json"
    candidate.write_text(json.dumps({"repos": {GITHUB: {"enabled": False}}}), encoding="utf-8")
    args = [sys.executable, str(HOOK), "status", str(repo), "--config", str(candidate)]
    r = subprocess.run(args, cwd=repo, env=_env(home), capture_output=True, timeout=30)
    st = json.loads(r.stdout.decode("utf-8"))
    assert r.returncode == 0 and st["hook"] == "off" and st["config"]["path"] == str(candidate)
    _, real_st = run_status(home, repo)
    assert real_st["hook"] == "rules" and real_st["key"] == st["key"], "후보 검증은 HOME을 바꾸지 않으므로 키가 같다"
    assert json.loads(real.read_text(encoding="utf-8")) == {"repos": {GITHUB: {"skip": ["R-GIT-02"]}}}
    bad = subprocess.run([sys.executable, str(HOOK), "status", str(repo), "--config"], cwd=repo, env=_env(home), capture_output=True, timeout=30)
    assert bad.returncode == 1 and "--config" in json.loads(bad.stdout.decode("utf-8"))["error"]
    missing = subprocess.run([sys.executable, str(HOOK), "status", str(repo), "--config", str(tmp_path / "typo.json")], cwd=repo, env=_env(home), capture_output=True, timeout=30)
    assert missing.returncode == 1 and "파일이 없다" in json.loads(missing.stdout.decode("utf-8"))["error"], "잘못 적은 후보 경로를 설정 없음으로 통과시키지 않는다"
